"""环境复测领域服务：库房缺测复测任务（环境复测交接单）。

业务规则：
1. 库房没有正常测量依据时，办理页先区分“没有数据 / 读数无效 / 临时读取失败”，
   再进入同一张复测任务核对；
2. 同一库房同一次缺测办理只能对应一张有效复测任务，断线重试按库房返回
   原任务号与原经办范围，不会重复开单；
3. 复测结果确认后按原记录时间与设备回查，任务锁定关联的读数ID，之后补录
   其他读数不会改变已完成任务使用的依据；
4. 补录确认与现场复测任务领取发生冲突时，任务保留现场人员的办理责任，
   并显式标注冲突，移库核验据此决定能否继续。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.temp_monitor import (
    GAP_INVALID,
    GAP_NO_DATA,
    GAP_PENDING_BACKFILL,
    GAP_READ_FAILED,
    READ_OK,
    classify_room,
    latest_valid_basis,
    parse_temp_humidity,
)
from app.store import store

# 任务状态。
ST_PENDING = "待领取"
ST_CLAIMED = "已领取"
ST_MEASURED = "已实测"
ST_DONE = "已完成"
ST_VOID = "已作废"
ACTIVE_STATUSES = (ST_PENDING, ST_CLAIMED, ST_MEASURED)

GAP_TYPES = (GAP_NO_DATA, GAP_INVALID, GAP_READ_FAILED)


class TempRetestService(BaseModuleService):
    MODULE = "temp_retest"
    ENTITY = "环境复测任务"
    OPERATION_TERM = "安排复测"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "任务号", "库房编号", "缺测类型", "经办范围", "安排人", "安排时间",
        "领取人", "领取时间", "复测时间", "复测设备", "复测温度", "复测湿度",
        "复测读数ID", "环境结论", "冲突说明", "关联移库申请",
    ]
    REQUIRED_FIELDS = ["库房编号", "缺测类型"]
    STATUS_ORDER = [ST_PENDING, ST_CLAIMED, ST_MEASURED, ST_DONE, ST_VOID]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ---- 基础登记（通用资源接口保留，正式开单走 arrange_retest 以保证幂等） ----
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        if str(values.get("缺测类型")).strip() not in GAP_TYPES:
            return None, [f"缺测类型只能是：{'、'.join(GAP_TYPES)}"]
        rows = store.rows(self.MODULE)
        entry = self._new_task_row(
            rows,
            room_no=str(values["库房编号"]).strip(),
            gap_type=str(values["缺测类型"]).strip(),
            arranger=str(values.get("安排人") or "管理员").strip(),
            scope=[str(values["库房编号"]).strip()],
            move_ref=str(values.get("关联移库申请") or "").strip(),
        )
        rows.append(entry)
        return entry, []

    def _new_task_row(
        self,
        rows: list[dict[str, Any]],
        *,
        room_no: str,
        gap_type: str,
        arranger: str,
        scope: list[str],
        move_ref: str,
    ) -> dict[str, Any]:
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return {
            "id": next_id,
            "任务号": f"RT-{next_id:04d}",
            "库房编号": room_no,
            "缺测类型": gap_type,
            "经办范围": list(scope),
            "安排人": arranger,
            "安排时间": now,
            "领取人": "",
            "领取时间": "",
            "复测时间": "",
            "复测设备": "",
            "复测温度": "",
            "复测湿度": "",
            "复测读数ID": None,
            "环境结论": "",
            "冲突说明": "",
            "关联移库申请": move_ref,
            "status": ST_PENDING,
            "pending": True,
            "abnormal": False,
        }

    def active_tasks(self, room_no: str) -> list[dict[str, Any]]:
        """同一库房当前仍有效的复测任务（未完成、未作废）。"""
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("库房编号", "")).strip() == room_no
            and row.get("status") in ACTIVE_STATUSES
        ]

    # ---- 安排复测（环境复测交接单，断线重试幂等） ----
    def arrange_retest(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        room_no = str(payload.get("库房编号") or "").strip()
        gap_type = str(payload.get("缺测类型") or "").strip()
        arranger = str(payload.get("安排人") or "管理员").strip()
        move_ref = str(payload.get("关联移库申请") or "").strip()
        if not room_no:
            return None, "缺少库房编号，无法安排复测"
        if gap_type not in GAP_TYPES:
            return None, f"缺测类型只能是：{'、'.join(GAP_TYPES)}"
        if not any(str(row.get("库房编号", "")).strip() == room_no
                   for row in store.rows("storage")):
            return None, f"库房 {room_no} 不存在，无法安排复测"

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            # 幂等：同库房已有有效任务时，断线重试/重复办理一律返回原任务号与原经办范围。
            existing = self.active_tasks(room_no)
            if existing:
                task = existing[0]
                if task.get("缺测类型") != gap_type:
                    return None, (
                        f"库房 {room_no} 已存在有效复测任务 {task['任务号']}"
                        f"（缺测类型：{task['缺测类型']}），同一次缺测办理只能对应一张复测任务"
                    )
                if move_ref and move_ref not in str(task.get("关联移库申请", "")):
                    task["关联移库申请"] = (
                        f"{task.get('关联移库申请') or ''},{move_ref}".strip(",")
                    )
                return task, (
                    f"库房 {room_no} 已存在有效复测任务，返回原任务号 {task['任务号']}"
                    f" 与原经办范围 {'、'.join(task['经办范围'])}"
                )

            # 库房已经有正常测量依据时不再开单。
            basis = latest_valid_basis(room_no)
            if basis is not None:
                return None, (
                    f"库房 {room_no} 已有已确认有效读数（记录 {basis['id']}，"
                    f"{basis.get('记录时间', '')} / {basis.get('设备编号', '')}），"
                    "无需安排缺测复测"
                )

            # 办理页必须先区分缺测情形：以实时核对结论校正传入的缺测类型。
            snapshot = classify_room(room_no)
            actual_gap = snapshot["缺测类型"]
            if actual_gap == GAP_PENDING_BACKFILL:
                return None, (
                    f"库房 {room_no} 存在 {snapshot['待确认补录数']} 条尚未确认的补录读数，"
                    "请先处理补录确认与现场复测的冲突，不能重复安排复测"
                )
            if actual_gap in GAP_TYPES and actual_gap != gap_type:
                gap_type = actual_gap

            scope = [room_no]
            task = self._new_task_row(
                rows, room_no=room_no, gap_type=gap_type,
                arranger=arranger, scope=scope, move_ref=move_ref,
            )
            rows.append(task)
            return task, f"已为库房 {room_no} 开具环境复测交接单 {task['任务号']}"

    # ---- 现场人员领取交接单 ----
    def claim_task(self, task_id: int, claimer: str) -> tuple[dict[str, Any] | None, str]:
        claimer = str(claimer or "").strip()
        if not claimer:
            return None, "缺少领取人，无法领取复测任务"
        with store.edit(self.MODULE):
            task = store.find(self.MODULE, task_id)
            if task is None:
                return None, f"环境复测任务 {task_id} 不存在或已归档"
            if task["status"] != ST_PENDING:
                return None, f"任务 {task['任务号']} 当前状态为{task['status']}，不能重复领取"
            task["领取人"] = claimer
            task["领取时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            task["status"] = ST_CLAIMED
            self._refresh_conflict(task)
            return task, f"复测人员 {claimer} 已领取交接单 {task['任务号']}"

    # ---- 现场实测：复测结果生成独立环境数据并回写交接单 ----
    def submit_measurement(self, task_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        device = str(payload.get("复测设备") or "").strip()
        measure_time = str(payload.get("复测时间") or "").strip()
        if not device:
            return None, "缺少复测设备编号"
        if not measure_time:
            return None, "缺少复测记录时间，复测结果须按原记录时间回查"
        # 兼容“复测温度/复测湿度”与“温度/湿度”两种入参，空值（None 或空串）回退。
        temp_value = payload.get("温度") or payload.get("复测温度")
        hum_value = payload.get("湿度") or payload.get("复测湿度")
        normalized = {"温度": temp_value, "湿度": hum_value}
        _, _, errors = parse_temp_humidity(normalized)
        if errors:
            return None, "；".join(errors)

        # 跨模块写不能与复测任务共用一个 sqlite 写事务：先做只读校验。
        task = store.find(self.MODULE, task_id)
        if task is None:
            return None, f"环境复测任务 {task_id} 不存在或已归档"
        if task["status"] not in (ST_CLAIMED, ST_MEASURED):
            return None, f"任务 {task['任务号']} 当前状态为{task['status']}，不能提交实测结果"
        if not task.get("领取人"):
            return None, f"任务 {task['任务号']} 尚未领取，不能提交实测结果"

        room_no = task["库房编号"]
        # 先提交环境数据（独立事务），保证复测读数有自己的记录时间与设备，可按原记录回查。
        from app.services.temp_monitor import TempMonitorService
        reading, missing = TempMonitorService().create_entry({
            "库房编号": room_no,
            "记录时间": measure_time,
            "温度": temp_value,
            "湿度": hum_value,
            "设备编号": device,
            "读取状态": READ_OK,
            "处置措施": f"环境复测任务 {task['任务号']} 现场实测",
        })
        if reading is None:
            return None, f"复测读数登记失败：{'、'.join(missing)}"

        with store.edit(self.MODULE):
            task = store.find(self.MODULE, task_id)
            if task is None or task["status"] not in (ST_CLAIMED, ST_MEASURED):
                return None, (
                    f"复测读数 {reading['id']} 已登记，但任务 {task_id} 状态已变化，"
                    "请核对后再办理交接单"
                )
            task["复测时间"] = measure_time
            task["复测设备"] = device
            task["复测温度"] = reading.get("温度", "")
            task["复测湿度"] = reading.get("湿度", "")
            task["复测读数ID"] = reading["id"]
            task["环境结论"] = "超标" if reading.get("abnormal") else "正常"
            task["status"] = ST_MEASURED
            task["pending"] = True
            self._refresh_conflict(task)
            return task, f"交接单 {task['任务号']} 已登记现场实测读数（环境数据 {reading['id']}）"

    # ---- 确认复测结果：锁定依据，任务完成 ----
    def confirm_result(self, task_id: int) -> tuple[dict[str, Any] | None, str]:
        task = store.find(self.MODULE, task_id)
        if task is None:
            return None, f"环境复测任务 {task_id} 不存在或已归档"
        if task["status"] != ST_MEASURED:
            return None, f"任务 {task['任务号']} 当前状态为{task['status']}，尚无实测结果可确认"
        reading_id = task.get("复测读数ID")
        reading = store.find("temp_monitor", reading_id) if reading_id else None
        if reading is None:
            return None, (
                f"任务 {task['任务号']} 关联的复测读数 {reading_id} 不存在，"
                "无法按原记录时间与设备回查"
            )
        # 先在独立事务里确认复测读数，再完成任务；读数确认后任务锁定该读数，
        # 其他补录读数不得替换已完成复测任务的依据。
        if reading.get("status") != "已确认":
            with store.edit("temp_monitor"):
                reading = store.find("temp_monitor", reading_id)
                reading["status"] = "已确认"
                reading["pending"] = False

        with store.edit(self.MODULE):
            task = store.find(self.MODULE, task_id)
            if task["status"] != ST_MEASURED:
                return None, f"任务 {task['任务号']} 状态已变化，不能确认"
            reading = store.find("temp_monitor", reading_id)
            task["status"] = ST_DONE
            task["pending"] = False
            task["abnormal"] = False
            task["冲突说明"] = ""
            return task, (
                f"复测任务 {task['任务号']} 已完成，确认依据锁定为环境数据 {reading_id}"
                f"（{reading.get('记录时间', '')} / {reading.get('设备编号', '')}）"
            )

    # ---- 作废：冲突解决路径之一，解除现场办理责任 ----
    def void_task(self, task_id: int, reason: str) -> tuple[dict[str, Any] | None, str]:
        reason = str(reason or "").strip() or "补录读数已确认并作为本库房依据，复测任务作废"
        with store.edit(self.MODULE):
            task = store.find(self.MODULE, task_id)
            if task is None:
                return None, f"环境复测任务 {task_id} 不存在或已归档"
            if task["status"] == ST_DONE:
                return None, f"任务 {task['任务号']} 已完成，实际复测结果不能作废"
            if task["status"] == ST_VOID:
                return None, f"任务 {task['任务号']} 已作废，不能重复操作"
            task["status"] = ST_VOID
            task["pending"] = False
            task["abnormal"] = True
            task["冲突说明"] = reason
            return task, f"复测任务 {task['任务号']} 已作废，现场办理责任解除"

    def _refresh_conflict(self, task: dict[str, Any]) -> None:
        """补录确认与现场复测冲突标注。

        任务领取/实测后若库房出现了不属于本任务的有效读数（待确认补录或
        已被确认的补录），显式记录冲突；复测人员仍保有现场办理责任。
        """
        room_no = task["库房编号"]
        linked_id = task.get("复测读数ID")
        foreign_rows = [
            row for row in store.rows("temp_monitor")
            if str(row.get("库房编号", "")).strip() == room_no
            and (row.get("读取状态") or READ_OK) == READ_OK
            and row["id"] != linked_id
        ]
        pending = [row for row in foreign_rows if row.get("status") in ("草稿", "待确认")]
        confirmed = [row for row in foreign_rows if row.get("status") == "已确认"]
        notes: list[str] = []
        if pending:
            notes.append(f"另有 {len(pending)} 条补录读数待确认（"
                         + "、".join(str(r["id"]) for r in pending) + "）")
        if confirmed:
            notes.append(f"另有补录读数已确认（"
                         + "、".join(str(r["id"]) for r in confirmed) + "），不得替换本任务复测依据")
        task["冲突说明"] = "；".join(notes)
        task["abnormal"] = bool(notes)

    # ---- 查询辅助 ----
    def room_task_view(self, room_no: str) -> dict[str, Any]:
        snapshot = classify_room(room_no)
        tasks = [
            row for row in store.rows(self.MODULE)
            if str(row.get("库房编号", "")).strip() == room_no
        ]
        for task in tasks:
            if task.get("status") in ACTIVE_STATUSES:
                self._refresh_conflict(task)
        active = [row for row in tasks if row.get("status") in ACTIVE_STATUSES]
        return {
            "环境核对": snapshot,
            "有效复测任务": active[0] if active else None,
            "全部复测任务": sorted(tasks, key=lambda row: -int(row["id"])),
        }

    def refresh_task_conflict(self, task_id: int) -> dict[str, Any] | None:
        """按当前最新读数重算任务冲突说明，返回任务最新状态。"""
        task = store.find(self.MODULE, task_id)
        if task is not None and task.get("status") in ACTIVE_STATUSES:
            self._refresh_conflict(task)
        return task

    def my_responsibilities(self, claimer: str) -> list[dict[str, Any]]:
        """复测人员核对自己仍需承担的现场办理责任（冲突状态实时计算）。"""
        claimer = str(claimer or "").strip()
        result = [
            row for row in store.rows(self.MODULE)
            if row.get("领取人") == claimer and row.get("status") in (ST_CLAIMED, ST_MEASURED)
        ]
        for task in result:
            self._refresh_conflict(task)
        return result

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": "环境复测交接单", "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "冲突任务": sum(1 for r in rows if r.get("冲突说明")),
        }
