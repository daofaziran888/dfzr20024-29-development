"""移库申请领域服务：库房管理依据环境复测交接单办理实际移入核验。

核验状态必须明确回答“这张移库申请能否继续核验”：
- 可继续核验：目标库房有本库房的已确认有效读数，且没有冲突中的复测任务；
- 暂停核验（复测冲突）：现场复测任务已领取/实测，同时出现补录读数，
  补录确认与现场复测领取发生冲突，须先解决冲突；
- 待复测：库房环境未知且复测任务尚未领取；
- 不予核验：库房环境未知且没有任何复测任务。
其他库房的正常测量、本库房尚未确认的读数都不能当作本库房的正常依据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.temp_monitor import (
    classify_room,
    latest_valid_basis,
    pending_backfill_rows,
)
from app.services.temp_retest import ACTIVE_STATUSES, ST_CLAIMED, ST_MEASURED
from app.store import store

# 移库申请的环境核验结论（同时写入 status，列表“当前状态”直接可见）。
VERIFY_PASS = "可继续核验"
VERIFY_HOLD = "暂停核验-复测冲突"
VERIFY_WAIT = "待复测"
VERIFY_BLOCKED = "不予核验-环境未知"
VERIFY_DONE = "已移入"

VERIFY_STATUSES = (VERIFY_PASS, VERIFY_HOLD, VERIFY_WAIT, VERIFY_BLOCKED)


class StorageMoveService(BaseModuleService):
    MODULE = "storage_move"
    ENTITY = "移库申请"
    OPERATION_TERM = "环境核验"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "申请单号", "古籍编号", "目标库房", "申请人", "申请时间",
        "环境核验状态", "依据读数ID", "关联复测任务", "冲突说明", "核验时间",
    ]
    REQUIRED_FIELDS = ["古籍编号", "目标库房"]
    STATUS_ORDER = ["草稿", *VERIFY_STATUSES, VERIFY_DONE, "已撤回"]
    ACTION_RULES = {"环境核验": "环境核验", "确认移入": VERIFY_DONE, "撤回申请": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回申请"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        room_no = str(values["目标库房"]).strip()
        if not any(str(row.get("库房编号", "")).strip() == room_no
                   for row in store.rows("storage")):
            return None, [f"目标库房 {room_no} 不存在"]
        rows = store.rows(self.MODULE)
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        entry = {
            "id": next_id,
            "申请单号": f"MV-{next_id:04d}",
            "古籍编号": str(values["古籍编号"]).strip(),
            "目标库房": room_no,
            "申请人": str(values.get("申请人") or "馆员").strip(),
            "申请时间": str(values.get("申请时间") or "").strip()
            or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "环境核验状态": "待核验",
            "依据读数ID": None,
            "关联复测任务": "",
            "冲突说明": "",
            "核验时间": "",
            "status": "草稿",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        return entry, []

    def evaluate_room(self, room_no: str) -> dict[str, Any]:
        """只依据目标库房自身记录给出核验结论。"""
        snapshot = classify_room(room_no)
        retest_rows = [
            row for row in store.rows("temp_retest")
            if str(row.get("库房编号", "")).strip() == room_no
        ]
        active = [row for row in retest_rows if row.get("status") in ACTIVE_STATUSES]
        task = active[0] if active else None
        basis = latest_valid_basis(room_no)
        pending = pending_backfill_rows(room_no)

        result: dict[str, Any] = {
            "目标库房": room_no,
            "环境状态": snapshot["环境状态"],
            "缺测类型": snapshot["缺测类型"],
            "环境核验状态": VERIFY_BLOCKED,
            "依据读数ID": basis["id"] if basis else None,
            "关联复测任务": task["任务号"] if task else "",
            "复测任务状态": task["status"] if task else "",
            "冲突说明": "",
            "待确认补录数": len(pending),
        }

        conflict = bool(
            task and task.get("status") in (ST_CLAIMED, ST_MEASURED)
            and (pending or (basis is not None and basis["id"] != task.get("复测读数ID")))
        )
        if conflict:
            result["环境核验状态"] = VERIFY_HOLD
            result["冲突说明"] = (
                f"复测任务 {task['任务号']} 已由 {task.get('领取人') or '现场人员'} 领取，"
                "同时存在补录读数，补录确认与现场复测冲突；请先作废复测任务或完成现场复测"
            )
        elif basis is not None:
            # 仅承认本库房已确认有效读数；未确认补录与其他库房读数都不算依据。
            result["环境核验状态"] = VERIFY_PASS
            if task and task.get("status") == ST_DONE and basis["id"] == task.get("复测读数ID"):
                result["冲突说明"] = f"依据来自已完成复测任务 {task['任务号']}"
        elif task is not None:
            result["环境核验状态"] = VERIFY_WAIT
            result["冲突说明"] = (
                f"库房环境未知，复测任务 {task['任务号']} 状态为{task['status']}，"
                "须取得复测交接单结果后再核验"
            )
        else:
            result["环境核验状态"] = VERIFY_BLOCKED
            result["冲突说明"] = (
                f"库房 {room_no} 没有任何确认测量（{snapshot['缺测类型'] or '未知环境'}），"
                "须先安排库房复测"
            )
        return result

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "撤回申请":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"移库申请 {entry['申请单号']} 已撤回"

        if action == "确认移入":
            if entry.get("环境核验状态") != VERIFY_PASS:
                return None, (
                    f"移库申请 {entry['申请单号']} 当前核验状态为"
                    f"{entry.get('环境核验状态', '待核验')}，不能办理实际移入"
                )
            entry["status"] = VERIFY_DONE
            entry["pending"] = False
            return entry, f"移库申请 {entry['申请单号']} 已完成实际移入核验"

        if action != "环境核验":
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        # 注意：基类 run_action 已经开启本模块写事务，这里不得再嵌套 edit。
        entry = store.find(self.MODULE, entry_id)
        if entry["status"] == VERIFY_DONE:
            return None, f"移库申请 {entry['申请单号']} 已移入，无需重复核验"
        verdict = self.evaluate_room(entry["目标库房"])
        entry["环境核验状态"] = verdict["环境核验状态"]
        entry["依据读数ID"] = verdict["依据读数ID"]
        entry["关联复测任务"] = verdict["关联复测任务"]
        entry["冲突说明"] = verdict["冲突说明"]
        entry["核验时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry["status"] = verdict["环境核验状态"]
        entry["pending"] = verdict["环境核验状态"] != VERIFY_PASS
        entry["abnormal"] = verdict["环境核验状态"] in (VERIFY_HOLD, VERIFY_BLOCKED)
        return entry, (
            f"移库申请 {entry['申请单号']} 核验结论：{verdict['环境核验状态']}"
            + (f"（{verdict['冲突说明']}）" if verdict["冲突说明"] else "")
        )

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": "移库环境核验单", "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "冲突挂起": sum(1 for r in rows if r.get("环境核验状态") == VERIFY_HOLD),
        }
