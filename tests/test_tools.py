from __future__ import annotations

from datetime import date


def test_warranty_status_is_computed_against_business_date(tools) -> None:
    inside = tools.get_warranty("KR-1024")
    assert inside["ok"] is True
    assert inside["data"]["in_warranty"] is True
    assert inside["data"]["days_remaining"] > 0

    expired = tools.get_warranty("KR-2088")
    assert expired["ok"] is True
    assert expired["data"]["in_warranty"] is False
    assert expired["data"]["days_expired"] == 105


def test_unknown_device_is_an_explicit_error(tools) -> None:
    result = tools.get_warranty("KR-9999")
    assert result["ok"] is False
    assert result["error"] == "device_not_found"
    assert "KR-9999" in result["message"]


def test_create_work_order_allocates_next_id_and_lists_it(tools) -> None:
    result = tools.create_work_order("KR-1024", "测试工单", "普通", "tester")
    assert result["ok"] is True
    assert result["data"]["work_order_id"] == "WO-1005"
    rows = tools.list_work_orders("KR-1024")["data"]
    assert rows[0]["work_order_id"] == "WO-1005"
    assert rows[0]["status"] == "待派工"


def test_order_part_decrements_stock(tools) -> None:
    before = tools.parts["P-FAN-01"]["stock"]
    result = tools.order_part("KR-1024", "P-FAN-01", "tester")
    assert result["ok"] is True
    assert result["data"]["amount_cny"] == 680
    assert tools.parts["P-FAN-01"]["stock"] == before - 1


def test_escalation_updates_work_order(tools) -> None:
    result = tools.escalate_work_order("WO-1001", "需要二线远程诊断", "tester")
    assert result["ok"] is True
    assert result["data"]["status"] == "已升级"
    assert result["data"]["escalations"][-1]["to"] == "二线支持"


def test_precheck_reports_missing_entities(tools) -> None:
    from service_copilot.planner import Plan

    missing_device = tools.precheck(
        Plan(intent="order_part", device_id="KR-9999", part_no="P-FAN-01")
    )
    assert missing_device["ok"] is False
    assert missing_device["error"] == "device_not_found"

    missing_part = tools.precheck(
        Plan(intent="order_part", device_id="KR-1024", part_no="P-NOPE-99")
    )
    assert missing_part["ok"] is False
    assert missing_part["error"] == "part_not_found"
