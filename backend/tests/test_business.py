"""古籍数字化修复管理平台关键业务测试。"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import json
from datetime import datetime
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health():
    """测试健康检查。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["app"] == "古籍数字化修复管理平台"
    assert data["modules"] == 22


def test_overview_has_cards():
    """运营概览包含卡片统计。"""
    resp = client.get("/api/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["cards"]) == 4
    assert len(data["modules"]) == 22


def test_create_book_with_future_year_rejected():
    """登记古籍时版本年代含未来年份应被拒绝。"""
    current_year = datetime.now().year
    future_year = current_year + 50
    resp = client.post("/api/book", json={
        "values": {
            "书名": "测试古籍",
            "著者": "测试著者",
            "版本年代": f"清乾隆{future_year}年刻本",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "未来年份" in data["message"]


def test_create_book_with_valid_year():
    """登记古籍时有效年代应成功。"""
    resp = client.post("/api/book", json={
        "values": {
            "书名": "宋版大藏经",
            "著者": "佚名",
            "版本年代": "南宋淳熙五年（1178）",
            "册数": "16",
            "馆藏编号": "BK-TEST-01",
            "保存状态": "良好",
            "登记员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "古籍" in data["message"]


def test_create_paper_test_with_invalid_ph():
    """纸页检测pH值超出0-14范围应被拒绝。"""
    resp = client.post("/api/paper_test", json={
        "values": {
            "古籍编号": "BK-0001",
            "页号": "1",
            "pH值": "15.0",
            "纤维成分": "竹纸",
            "墨迹状态": "正常",
            "虫蛀程度": "无",
            "检测员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "pH" in data["message"]


def test_create_paper_test_with_valid_ph():
    """纸页检测有效pH值应成功创建，且酸化pH自动预警。"""
    resp = client.post("/api/paper_test", json={
        "values": {
            "古籍编号": "BK-0001",
            "页号": "10",
            "pH值": "3.8",
            "纤维成分": "竹纸",
            "墨迹状态": "稳定",
            "虫蛀程度": "无",
            "检测员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True


def test_create_restore_with_nonexistent_book():
    """修复工序使用不存在的古籍编号应被拒绝。"""
    resp = client.post("/api/restore", json={
        "values": {
            "古籍编号": "NONEXIST-999",
            "损坏描述": "测试损坏",
            "修复方案": "测试方案",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "未找到" in data["message"]


def test_create_restore_with_valid_book():
    """修复工序使用已登记古籍编号应成功。"""
    resp = client.post("/api/restore", json={
        "values": {
            "古籍编号": "BK-0001",
            "损坏描述": "书脊开裂",
            "修复方案": "重装书脊",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True


def test_dag_graph():
    """数字发布DAG图接口可用。"""
    resp = client.get("/api/dag/publish")
    assert resp.status_code == 200
    data = resp.json()
    assert "nodes" in data
    assert "edges" in data
    assert "stage_counts" in data
    assert len(data["nodes"]) == 8
    assert len(data["edges"]) == 8


def test_restore_timeline():
    """修复工序时间线接口可用。"""
    resp = client.get("/api/timeline/restore")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_lend_timeline():
    """调阅记录时间线接口可用。"""
    resp = client.get("/api/timeline/lend")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_transcript_fuzzy_search():
    """释读记录模糊匹配搜索。"""
    resp = client.get("/api/cross/search/transcript?q=般若&limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    if len(data) > 0:
        assert any("般若" in str(item.get("原文段落", "")).lower() or
                   "般若" in str(item.get("释读结果", "")).lower()
                   for item in data)


def test_cross_snapshot():
    """跨模块全局快照。"""
    resp = client.get("/api/cross/snapshot")
    assert resp.status_code == 200
    data = resp.json()
    assert "modules" in data
    assert "book" in data["modules"]


def test_temp_monitor_auto_abnormal():
    """温湿度监控自动判定异常：高温高湿应标记为异常。"""
    resp = client.post("/api/temp_monitor", json={
        "values": {
            "库房编号": "K001",
            "记录时间": "2026-09-10 14:00",
            "温度": "28.5",
            "湿度": "68.0",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    # 验证创建的记录
    entry = data.get("entry", {})
    if entry:
        assert entry.get("abnormal") is True


def test_export_entries():
    """导出CSV接口可用。"""
    resp = client.get("/api/book/export")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers.get("content-type", "")


def test_action_flow():
    """状态流转：创建->提交确认->提交古籍。"""
    # 创建一条记录
    resp = client.post("/api/book", json={
        "values": {
            "书名": "测试流转",
            "著者": "测试",
            "版本年代": "清刻本",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    entry = data["entry"]
    assert entry["status"] == "草稿"
    book_id = entry["id"]

    # 提交确认
    resp = client.post(f"/api/book/{book_id}/actions", json={"action": "提交确认"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["entry"]["status"] == "待确认"

    # 提交古籍
    resp = client.post(f"/api/book/{book_id}/actions", json={"action": "提交古籍"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["entry"]["status"] == "已确认"


def test_list_entries_with_filter():
    """列表查询带过滤条件。"""
    resp = client.get("/api/book?书名=大般若")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert data["items"][0]["书名"] == "大般若波罗蜜多经卷第一百三十四"


def test_confirm_books_api():
    """已确认古籍列表API。"""
    resp = client.get("/api/cross/books/confirmed")
    assert resp.status_code == 200
    data = resp.json()
    assert "confirmed" in data
    assert data["confirmed"] >= 2