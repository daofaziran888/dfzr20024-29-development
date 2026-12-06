"""缺测复测与移库环境核验业务测试。

直接调用领域服务（不依赖 httpx/TestClient），既可由 pytest 收集，
也可独立运行：.venv/bin/python -I tests/test_environment_retest.py
"""
from __future__ import annotations

import copy
import os
import sys

# 必须在导入任何 app 模块（app.store 单例会在导入时确定数据库路径）之前指定独立测试库。
os.environ.setdefault("WORKBENCH_DB", os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "runtime", "test_environment.sqlite3")))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.seed import SEED_ROWS  # noqa: E402
from app.services.storage import StorageService  # noqa: E402
from app.services.storage_move import (  # noqa: E402
    VERIFY_BLOCKED,
    VERIFY_HOLD,
    VERIFY_PASS,
    VERIFY_WAIT,
    StorageMoveService,
)
from app.services.temp_monitor import (  # noqa: E402
    GAP_INVALID,
    GAP_NO_DATA,
    GAP_READ_FAILED,
    READ_FAILED,
    READ_INVALID,
    READ_OK,
    TempMonitorService,
    classify_room,
)
from app.services.temp_retest import (  # noqa: E402
    ST_CLAIMED,
    ST_DONE,
    ST_MEASURED,
    ST_PENDING,
    TempRetestService,
)
from app.store import store  # noqa: E402

storage_svc = StorageService()
temp_svc = TempMonitorService()
retest_svc = TempRetestService()
move_svc = StorageMoveService()


def reset_data() -> None:
    """每个用例前把全部模块恢复成示例数据。"""
    import json
    import sqlite3

    db_path = store.path
    if db_path.exists():
        db_path.unlink()
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
        )
        db.executemany(
            "INSERT INTO modules VALUES (?,?)",
            [
                (name, json.dumps(copy.deepcopy(seed_rows), ensure_ascii=False))
                for name, seed_rows in SEED_ROWS.items()
            ],
        )


# ---------- 1. 没有确认测量与正常测量必须区分 ----------

def test_room_classification_distinguishes_unknown_and_normal():
    reset_data()
    k001 = classify_room("K001")
    assert k001["环境状态"] == "正常依据"
    assert k001["依据读数ID"] == 1  # 只承认本库房已确认有效读数

    k2 = classify_room("K2")  # 没有任何记录
    assert k2["环境状态"] == "未知环境"
    assert k2["缺测类型"] == GAP_NO_DATA
    assert k2["依据读数ID"] is None

    k3 = classify_room("K3")  # 仅一条读取失败
    assert k3["环境状态"] == "未知环境"
    assert k3["缺测类型"] == GAP_READ_FAILED

    k4 = classify_room("K4")  # 读数无效且已撤回
    assert k4["环境状态"] == "未知环境"
    assert k4["缺测类型"] == GAP_INVALID


def test_other_rooms_readings_never_count_as_basis():
    reset_data()
    # K2 没有任何本库房读数；K001 的正常测量不能借给 K2。
    k2 = classify_room("K2")
    assert k2["环境状态"] == "未知环境"
    overview = {item["库房编号"]: item for item in storage_svc.environment_overview()}
    assert overview["K001"]["环境状态"] == "正常依据"
    assert overview["K2"]["环境状态"] == "未知环境"
    assert overview["K3"]["有效复测任务"] == ""


def test_failed_reading_creation_and_invalid_reading_cannot_confirm():
    reset_data()
    entry, missing = temp_svc.create_entry({
        "库房编号": "K2", "记录时间": "2026-12-06 09:00",
        "设备编号": "TH-009", "读取状态": READ_FAILED,
    })
    assert missing == []
    assert entry["读取状态"] == READ_FAILED
    # 临时读取失败不是有效测量，库房仍未知。
    assert classify_room("K2")["环境状态"] == "未知环境"

    bad, missing = temp_svc.create_entry({
        "库房编号": "K2", "记录时间": "2026-12-06 10:00",
        "温度": "99.9", "湿度": "120", "设备编号": "TH-009",
        "读取状态": READ_INVALID,
    })
    assert missing  # 越界数值直接拒绝登记
    invalid, _ = temp_svc.create_entry({
        "库房编号": "K4", "记录时间": "2026-12-06 10:00",
        "温度": "20", "湿度": "50", "设备编号": "TH-010",
        "读取状态": READ_INVALID,
    })
    temp_svc.run_action(invalid["id"], "提交确认")
    outcome, message = temp_svc.run_action(invalid["id"], "提交环境数据")
    assert outcome is None and "不能确认" in message


# ---------- 2. 安排复测、交接单与幂等 ----------

def test_arrange_retest_creates_handover_and_is_idempotent():
    reset_data()
    task, message = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_NO_DATA, "安排人": "值班员张工",
    })
    assert task is not None
    assert task["status"] == ST_PENDING
    assert task["经办范围"] == ["K2"]
    first_no = task["任务号"]

    # 断线重试 / 重复办理：返回原任务号与原经办范围，不重复开单。
    again, message = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_NO_DATA, "安排人": "值班员张工",
    })
    assert again["id"] == task["id"]
    assert again["任务号"] == first_no
    assert again["经办范围"] == ["K2"]
    assert "原任务号" in message
    assert len(retest_svc.active_tasks("K2")) == 1

    # 同一次缺测办理不允许换一种缺测类型再开一张单。
    conflict, msg = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_READ_FAILED,
    })
    assert conflict is None and "只能对应一张复测任务" in msg

    # 已有正常测量依据的库房不再开单。
    refused, msg = retest_svc.arrange_retest({
        "库房编号": "K001", "缺测类型": GAP_NO_DATA,
    })
    assert refused is None and "无需安排缺测复测" in msg


def test_arrange_requires_known_room_and_gap_type():
    reset_data()
    assert retest_svc.arrange_retest({"库房编号": "K2"})[0] is None
    assert retest_svc.arrange_retest({"库房编号": "NOPE", "缺测类型": GAP_NO_DATA})[0] is None
    assert retest_svc.arrange_retest({"库房编号": "K2", "缺测类型": "乱写"})[0] is None


# ---------- 3. K2 冲突全景：领取 → 补录确认 → 移库核验冲突 ----------

def _prepare_claimed_k2_task():
    task, _ = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_NO_DATA, "安排人": "值班员张工",
    })
    claimed, _ = retest_svc.claim_task(task["id"], "复测员周勤")
    return claimed


def test_k2_conflict_between_backfill_confirm_and_field_claim():
    reset_data()
    task = _prepare_claimed_k2_task()
    assert task["status"] == ST_CLAIMED and task["领取人"] == "复测员周勤"

    # 馆员申请将甲册移入 K2。
    move, missing = move_svc.create_entry({
        "古籍编号": "BK-JIA", "目标库房": "K2", "申请人": "馆员李芳",
    })
    assert missing == []
    # 此时库房仍无确认测量：待复测（任务已领取但没有结果，先看待复测/冲突前置）。
    entry, _ = move_svc.run_action(move["id"], "环境核验")
    assert entry["环境核验状态"] in (VERIFY_WAIT, VERIFY_HOLD)

    # 另一人补录 K2 的有效读数并一路确认。
    backfill, _ = temp_svc.create_entry({
        "库房编号": "K2", "记录时间": "2026-12-06 11:00",
        "温度": "21.0", "湿度": "50.0", "设备编号": "TH-BACKFILL",
        "读取状态": READ_OK,
    })
    # 未确认前不能当作正常依据。
    assert classify_room("K2")["环境状态"] in ("未知环境", "补录读数待确认")
    temp_svc.run_action(backfill["id"], "提交确认")
    temp_svc.run_action(backfill["id"], "提交环境数据")
    assert store.find("temp_monitor", backfill["id"])["status"] == "已确认"

    # 再次核验：补录确认与现场复测任务领取冲突 → 明确暂停状态。
    entry, message = move_svc.run_action(move["id"], "环境核验")
    assert entry["环境核验状态"] == VERIFY_HOLD
    assert entry["status"] == VERIFY_HOLD
    assert "冲突" in entry["冲突说明"]
    assert entry["关联复测任务"] == task["任务号"]
    # 暂停状态不允许实际移入。
    blocked, msg = move_svc.run_action(move["id"], "确认移入")
    assert blocked is None and "不能办理实际移入" in msg

    # 复测人员仍能准确核对自己的现场办理责任。
    mine = retest_svc.my_responsibilities("复测员周勤")
    assert len(mine) == 1 and mine[0]["id"] == task["id"]
    # 任务上显式标注冲突来源读数（按当前最新读数实时计算）。
    refreshed = retest_svc.refresh_task_conflict(task["id"])
    assert str(backfill["id"]) in refreshed["冲突说明"]


def test_verdict_only_serves_target_room():
    reset_data()
    task = _prepare_claimed_k2_task()
    # K3 的预检不得使用 K2 的任务或 K001 的读数。
    verdict_k3 = move_svc.evaluate_room("K3")
    assert verdict_k3["关联复测任务"] == ""
    assert verdict_k3["环境核验状态"] in (VERIFY_BLOCKED, VERIFY_WAIT)
    view = retest_svc.room_task_view("K3")
    assert all(row["库房编号"] == "K3" for row in view["全部复测任务"])
    assert view["有效复测任务"] is None


# ---------- 4. 实测、确认、回查与补录不可篡改 ----------

def test_completed_retest_locks_original_reading():
    reset_data()
    task = _prepare_claimed_k2_task()

    measured, msg = retest_svc.submit_measurement(task["id"], {
        "复测设备": "TH-FIELD-01", "复测时间": "2026-12-06 14:30",
        "复测温度": "20.1", "复测湿度": "49.5",
    })
    assert measured is not None and measured["status"] == ST_MEASURED
    reading_id = measured["复测读数ID"]
    reading = store.find("temp_monitor", reading_id)
    assert reading["记录时间"] == "2026-12-06 14:30"
    assert reading["设备编号"] == "TH-FIELD-01"

    done, msg = retest_svc.confirm_result(task["id"])
    assert done["status"] == ST_DONE
    assert store.find("temp_monitor", reading_id)["status"] == "已确认"

    # 完成后再补录其他读数：任务仍锁定原读数，不会显示为使用另一笔读数。
    extra, _ = temp_svc.create_entry({
        "库房编号": "K2", "记录时间": "2026-12-06 16:00",
        "温度": "22.2", "湿度": "51.0", "设备编号": "TH-OTHER",
        "读取状态": READ_OK,
    })
    temp_svc.run_action(extra["id"], "提交确认")
    temp_svc.run_action(extra["id"], "提交环境数据")
    finished = store.find("temp_retest", task["id"])
    assert finished["复测读数ID"] == reading_id
    assert finished["复测设备"] == "TH-FIELD-01"
    assert finished["复测时间"] == "2026-12-06 14:30"
    # 已完成任务不能作废。
    assert retest_svc.void_task(task["id"], "测试作废")[0] is None

    # 冲突解除后移库申请获得明确的可继续核验状态。
    move, _ = move_svc.create_entry({"古籍编号": "BK-JIA", "目标库房": "K2"})
    entry, _ = move_svc.run_action(move["id"], "环境核验")
    assert entry["环境核验状态"] == VERIFY_PASS
    confirmed, _ = move_svc.run_action(move["id"], "确认移入")
    assert confirmed["status"] == "已移入"


def test_measurement_requires_claim_and_valid_values():
    reset_data()
    task, _ = retest_svc.arrange_retest({"库房编号": "K3", "缺测类型": GAP_READ_FAILED})
    # 未领取不能实测。
    assert retest_svc.submit_measurement(task["id"], {
        "复测设备": "X", "复测时间": "2026-12-06 14:30",
        "复测温度": "20", "复测湿度": "50"})[0] is None
    retest_svc.claim_task(task["id"], "复测员周勤")
    # 缺少时间/设备或越界读数被拒绝。
    assert retest_svc.submit_measurement(task["id"], {
        "复测设备": "", "复测时间": "2026-12-06 14:30"})[0] is None
    assert retest_svc.submit_measurement(task["id"], {
        "复测设备": "X", "复测时间": ""})[0] is None
    bad = retest_svc.submit_measurement(task["id"], {
        "复测设备": "X", "复测时间": "2026-12-06 14:30",
        "复测温度": "200", "复测湿度": "50"})
    assert bad[0] is None and "温度" in bad[1]


# ---------- 5. 作废解除责任，且之后可重新开单 ----------

def test_void_releases_field_responsibility_and_allows_new_task():
    reset_data()
    task = _prepare_claimed_k2_task()
    assert len(retest_svc.my_responsibilities("复测员周勤")) == 1
    voided, _ = retest_svc.void_task(task["id"], "补录读数已确认，现场复测取消")
    assert voided["status"] == "已作废"
    assert retest_svc.my_responsibilities("复测员周勤") == []
    # 旧任务失效后，同库房允许重新安排一张新任务。
    new_task, _ = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_NO_DATA,
    })
    assert new_task["id"] != task["id"]
    assert len(retest_svc.active_tasks("K2")) == 1


# ---------- 6. 待确认补录与复测互斥，缺测类型自动校正 ----------

def test_pending_backfill_blocks_duplicate_retest():
    reset_data()
    _prepare_claimed_k2_task()
    temp_svc.create_entry({
        "库房编号": "K2", "记录时间": "2026-12-06 11:00",
        "温度": "21", "湿度": "50", "设备编号": "TH-X", "读取状态": READ_OK,
    })
    # 已有有效任务时优先返回幂等结果；先作废旧任务，再验证待确认补录拦截开单。
    retest_svc.void_task(retest_svc.active_tasks("K2")[0]["id"], "测试")
    refused, msg = retest_svc.arrange_retest({
        "库房编号": "K2", "缺测类型": GAP_NO_DATA,
    })
    assert refused is None and "冲突" in msg


def test_gap_type_auto_corrected_from_room_snapshot():
    reset_data()
    # K3 实际是临时读取失败，即使前端误传“没有数据”也按核对结论校正。
    task, _ = retest_svc.arrange_retest({
        "库房编号": "K3", "缺测类型": GAP_NO_DATA,
    })
    assert task["缺测类型"] == GAP_READ_FAILED


def test_unknown_room_move_is_blocked_until_retest_done():
    reset_data()
    move, _ = move_svc.create_entry({"古籍编号": "BK-YI", "目标库房": "K4"})
    entry, _ = move_svc.run_action(move["id"], "环境核验")
    assert entry["环境核验状态"] == VERIFY_BLOCKED
    assert entry["依据读数ID"] is None


def _run_all() -> None:
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"\n全部 {len(tests)} 个用例通过")


if __name__ == "__main__":
    _run_all()
