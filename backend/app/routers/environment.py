"""库房环境核对路由：缺测复测交接单与移库环境核验的专项接口。

通用资源路由仍可对 temp_retest / storage_move 做列表、登记、导出；
涉及状态流转与冲突判定的办理动作统一收口在这里，路由层不做业务判断。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.schemas import ActionResult
from app.services.storage import StorageService
from app.services.storage_move import StorageMoveService
from app.services.temp_retest import TempRetestService

router = APIRouter(prefix="/api/environment", tags=["库房环境核对"])

storage_svc = StorageService()
retest_svc = TempRetestService()
move_svc = StorageMoveService()


class RoomPayload(BaseModel):
    库房编号: str
    缺测类型: str | None = None
    安排人: str | None = None
    关联移库申请: str | None = None


class ClaimPayload(BaseModel):
    领取人: str


class MeasurementPayload(BaseModel):
    复测设备: str
    复测时间: str
    复测温度: Any | None = None
    复测湿度: Any | None = None
    温度: Any | None = None
    湿度: Any | None = None


class VoidPayload(BaseModel):
    原因: str | None = None


def _result(outcome: tuple[dict[str, Any] | None, str]) -> ActionResult:
    entry, message = outcome
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/rooms")
def room_overview():
    """库房环境核对窗口：逐库房环境状态、缺测类型与复测任务。"""
    return {"items": storage_svc.environment_overview()}


@router.get("/rooms/{room_no}")
def room_detail(room_no: str):
    """单个库房的环境核对结论与全部复测交接单。"""
    return retest_svc.room_task_view(room_no)


@router.post("/retests", response_model=ActionResult)
def arrange_retest(payload: RoomPayload):
    """安排库房复测并取得环境复测交接单；同库房重复办理返回原任务号。"""
    return _result(retest_svc.arrange_retest(payload.model_dump()))


@router.get("/retests")
def list_retests():
    """环境复测交接单清单。"""
    items, total = retest_svc.list_entries(page=1, size=200)
    return {"items": items, "total": total}


@router.get("/retests/active/{room_no}")
def active_retest(room_no: str):
    """断线重试：返回该库房当前有效复测任务的原任务号与原经办范围。"""
    tasks = retest_svc.active_tasks(room_no)
    if not tasks:
        return {"task": None, "message": f"库房 {room_no} 当前没有有效复测任务"}
    task = tasks[0]
    return {
        "task": task,
        "任务号": task["任务号"],
        "经办范围": task["经办范围"],
        "message": f"返回原任务号 {task['任务号']} 与原经办范围 {'、'.join(task['经办范围'])}",
    }


@router.get("/retests/mine/{claimer}")
def my_retests(claimer: str):
    """复测人员核对自己仍承担的现场办理责任。"""
    return {"items": retest_svc.my_responsibilities(claimer)}


@router.post("/retests/{task_id}/claim", response_model=ActionResult)
def claim_retest(task_id: int, payload: ClaimPayload):
    """现场人员领取复测交接单。"""
    return _result(retest_svc.claim_task(task_id, payload.领取人))


@router.post("/retests/{task_id}/measurements", response_model=ActionResult)
def submit_measurement(task_id: int, payload: MeasurementPayload):
    """提交现场实测结果，生成带原记录时间与设备的环境数据。"""
    return _result(retest_svc.submit_measurement(task_id, payload.model_dump()))


@router.post("/retests/{task_id}/confirm", response_model=ActionResult)
def confirm_retest(task_id: int):
    """确认实际复测结果并锁定复测读数依据。"""
    return _result(retest_svc.confirm_result(task_id))


@router.post("/retests/{task_id}/void", response_model=ActionResult)
def void_retest(task_id: int, payload: VoidPayload):
    """作废复测任务，解除现场办理责任。"""
    return _result(retest_svc.void_task(task_id, payload.原因 or ""))


@router.get("/moves/verdict/{room_no}")
def move_verdict(room_no: str):
    """移库前预检：目标库房当前是否可以继续环境核验。"""
    return move_svc.evaluate_room(room_no)
