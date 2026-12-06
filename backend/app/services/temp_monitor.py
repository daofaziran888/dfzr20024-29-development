"""温湿度监控领域服务：温度/湿度范围验证，关联库房管理。

在原有正常测量之外，补充缺测复测所需的读取状态区分：
- 有效：拿到了可判定的温湿度读数（即使超标，也是有效测量依据）；
- 读取失败：传感器通信中断等临时故障，本周期没有拿到读数；
- 读数无效：读数越界/不可信，不能作为任何环境依据。

库房环境判定只承认“已确认 + 读取状态有效”的测量；待确认、已撤回、
读取失败、读数无效的记录都不能当作正常测量依据。
"""
from __future__ import annotations
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 读取状态取值。
READ_OK = "有效"
READ_FAILED = "读取失败"
READ_INVALID = "读数无效"
READ_STATES = [READ_OK, READ_FAILED, READ_INVALID]

# 库房缺测类型（办理页在进入同一复测任务前需要先区分）。
GAP_NO_DATA = "没有数据"
GAP_INVALID = "读数无效"
GAP_READ_FAILED = "临时读取失败"
GAP_PENDING_BACKFILL = "补录读数待确认"


def parse_temp_humidity(values: dict[str, Any]) -> tuple[float | None, float | None, list[str]]:
    """校验温湿度读数，返回 (温度, 湿度, 错误信息)。"""
    errors: list[str] = []
    temp: float | None = None
    hum: float | None = None

    temp_str = str(values.get("温度", "")).strip().rstrip("℃")
    if temp_str:
        try:
            temp = float(temp_str)
            if temp < -10 or temp > 60:
                errors.append(f"温度 {temp_str}℃ 超出合理范围，请输入-10~60℃之间的值")
        except ValueError:
            errors.append(f"温度 '{temp_str}' 不是有效数值")

    hum_str = str(values.get("湿度", "")).strip().rstrip("%RH").rstrip("%")
    if hum_str:
        try:
            hum = float(hum_str)
            if hum < 0 or hum > 100:
                errors.append(f"湿度 {hum_str}% 超出合理范围，请输入0~100之间的值")
        except ValueError:
            errors.append(f"湿度 '{hum_str}' 不是有效数值")
    return temp, hum, errors


def confirmed_valid_rows(room_no: str) -> list[dict[str, Any]]:
    """该库房已确认且读数有效的环境数据，按记录时间倒序。"""
    rows = [
        row for row in store.rows("temp_monitor")
        if str(row.get("库房编号", "")).strip() == room_no
        and row.get("status") == "已确认"
        and (row.get("读取状态") or READ_OK) == READ_OK
    ]
    return sorted(rows, key=lambda row: str(row.get("记录时间", "")), reverse=True)


def pending_backfill_rows(room_no: str) -> list[dict[str, Any]]:
    """该库房尚未确认的补录有效读数（草稿/待确认都不能当作本库房的正常依据）。"""
    return [
        row for row in store.rows("temp_monitor")
        if str(row.get("库房编号", "")).strip() == room_no
        and row.get("status") in ("草稿", "待确认")
        and (row.get("读取状态") or READ_OK) == READ_OK
    ]


def latest_valid_basis(room_no: str) -> dict[str, Any] | None:
    rows = confirmed_valid_rows(room_no)
    return rows[0] if rows else None


def classify_room(room_no: str) -> dict[str, Any]:
    """库房环境核对结论。

    - 没有任何确认测量的库房一律显示“未知环境”，并进一步区分
      没有数据 / 读数无效 / 临时读取失败；
    - 有已确认有效读数时为“正常依据”（读数超标仍属有效测量，依据有效但异常）；
    - 只有未确认补录读数时单独标记“补录读数待确认”，不得当作正常依据。
    结论只使用本库房（同一库房编号）的记录，其他库房的测量不得借用。
    """
    own_rows = [
        row for row in store.rows("temp_monitor")
        if str(row.get("库房编号", "")).strip() == room_no
    ]
    basis = latest_valid_basis(room_no)
    if basis is not None:
        return {
            "库房编号": room_no,
            "环境状态": "正常依据",
            "缺测类型": "",
            "依据读数ID": basis["id"],
            "记录时间": basis.get("记录时间", ""),
            "设备编号": basis.get("设备编号", ""),
            "温度": basis.get("温度", ""),
            "湿度": basis.get("湿度", ""),
            "是否异常": basis.get("是否异常", "否"),
            "待确认补录数": len(pending_backfill_rows(room_no)),
        }

    if not own_rows:
        gap_type = GAP_NO_DATA
    elif any((row.get("读取状态") or READ_OK) == READ_FAILED for row in own_rows) and not any(
        (row.get("读取状态") or READ_OK) == READ_INVALID for row in own_rows
    ):
        gap_type = GAP_READ_FAILED
    else:
        # 读数无效（含全部撤回/无效），或无效与失败并存时按更严重的读数无效处理。
        gap_type = GAP_INVALID

    pending = pending_backfill_rows(room_no)
    return {
        "库房编号": room_no,
        "环境状态": "未知环境" if not pending else GAP_PENDING_BACKFILL,
        "缺测类型": gap_type if not pending else GAP_PENDING_BACKFILL,
        "依据读数ID": None,
        "记录时间": "",
        "设备编号": "",
        "温度": "",
        "湿度": "",
        "是否异常": "",
        "待确认补录数": len(pending),
    }


class TempMonitorService(BaseModuleService):
    MODULE = "temp_monitor"
    ENTITY = "环境数据"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["库房编号", "记录时间", "温度", "湿度", "设备编号", "是否异常",
                   "处置措施", "读取状态"]
    REQUIRED_FIELDS = ["库房编号", "记录时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交环境数据": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        read_state = str(values.get("读取状态") or "").strip() or READ_OK
        if read_state not in READ_STATES:
            return None, [f"读取状态只能是：{'、'.join(READ_STATES)}"]

        # 临时读取失败：本周期没有读数，不做温湿度数值校验。
        if read_state == READ_FAILED:
            temp = hum = None
            if not values.get("处置措施"):
                values["处置措施"] = "传感器临时读取失败，已登记缺测并安排复测"
            if not values.get("是否异常"):
                values["是否异常"] = "是"
            is_abnormal = True
        else:
            temp, hum, errors = parse_temp_humidity(values)
            if errors:
                return None, errors
            # 自动判定是否异常：温度超过16-24℃或湿度超过40-60%RH范围
            is_abnormal = False
            if temp is not None and hum is not None and (
                temp < 16 or temp > 24 or hum < 40 or hum > 60
            ):
                is_abnormal = True
                if not values.get("是否异常"):
                    values["是否异常"] = "是"
                if not values.get("处置措施"):
                    values["处置措施"] = f"环境超标：温度{temp}℃/湿度{hum}%"
            if read_state == READ_INVALID:
                is_abnormal = True
                if not values.get("处置措施"):
                    values["处置措施"] = "读数无效，不能作为环境依据"

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not entry.get("读取状态"):
            entry["读取状态"] = read_state
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = is_abnormal
        rows.append(entry)
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        # 读数无效的记录即使走完流程也不允许变成已确认，防止无效读数被当作正常依据。
        if action == "提交环境数据" and (entry.get("读取状态") or READ_OK) == READ_INVALID:
            return None, "读数无效的环境数据不能确认，请登记有效读数或安排库房复测"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS or (
            (entry.get("读取状态") or READ_OK) in (READ_FAILED, READ_INVALID)
        )
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        storage_rows = store.rows("storage")
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "related_storage": len(storage_rows),
            "读取失败": sum(1 for r in rows if (r.get("读取状态") or READ_OK) == READ_FAILED),
            "读数无效": sum(1 for r in rows if (r.get("读取状态") or READ_OK) == READ_INVALID),
        }
