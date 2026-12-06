"""库房管理领域服务：关联调阅记录、温湿度监控与缺测复测。"""
from __future__ import annotations
from typing import Any

from app.services.base import BaseModuleService
from app.services.temp_monitor import classify_room
from app.services.temp_retest import ACTIVE_STATUSES
from app.store import store


class StorageService(BaseModuleService):
    MODULE = "storage"
    ENTITY = "库房位置"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["库房编号", "架号", "层号", "温控范围", "湿度范围", "管理员", "备注"]
    REQUIRED_FIELDS = ["库房编号", "架号", "层号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交库房位置": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def environment_overview(self) -> list[dict[str, Any]]:
        """库房环境核对窗口数据：逐库房给出环境状态、缺测类型与有效复测任务。

        没有任何确认测量的库房显示“未知环境”；其他库房的正常测量以及
        本库房尚未确认的读数都不会被当作本库房的正常依据。
        """
        overview: list[dict[str, Any]] = []
        for room in store.rows(self.MODULE):
            room_no = str(room.get("库房编号", "")).strip()
            snapshot = classify_room(room_no)
            active = [
                row for row in store.rows("temp_retest")
                if str(row.get("库房编号", "")).strip() == room_no
                and row.get("status") in ACTIVE_STATUSES
            ]
            task = active[0] if active else None
            overview.append({
                "库房编号": room_no,
                "管理员": room.get("管理员", ""),
                "环境状态": snapshot["环境状态"],
                "缺测类型": snapshot["缺测类型"],
                "依据读数ID": snapshot["依据读数ID"],
                "记录时间": snapshot["记录时间"],
                "设备编号": snapshot["设备编号"],
                "温度": snapshot["温度"],
                "湿度": snapshot["湿度"],
                "是否异常": snapshot["是否异常"],
                "待确认补录数": snapshot["待确认补录数"],
                "有效复测任务": task["任务号"] if task else "",
                "复测任务状态": task["status"] if task else "",
                "复测领取人": task.get("领取人", "") if task else "",
                "冲突说明": task.get("冲突说明", "") if task else "",
            })
        return overview

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        # 关联调阅记录
        lend_rows = store.rows("lend")
        # 关联温湿度监控
        temp_rows = store.rows("temp_monitor")
        overview = self.environment_overview()
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "related_lend_records": len(lend_rows),
            "related_temp_records": len(temp_rows),
            "未知环境库房": sum(1 for item in overview if item["环境状态"] == "未知环境"),
            "复测中库房": sum(1 for item in overview if item["有效复测任务"]),
        }
