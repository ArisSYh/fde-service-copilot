from __future__ import annotations

from service_copilot.planner import Plan
from service_copilot.policy import PolicyEngine


def test_urgent_work_order_requires_approval(tools) -> None:
    decision = PolicyEngine(tools).evaluate(
        Plan(
            intent="create_work_order",
            device_id="KR-1024",
            priority="紧急",
            summary="设备断电",
        )
    )
    assert decision.requires_approval is True
    assert "紧急" in decision.reasons[0]


def test_normal_work_order_does_not_require_approval(tools) -> None:
    decision = PolicyEngine(tools).evaluate(
        Plan(intent="create_work_order", device_id="KR-1024", priority="普通")
    )
    assert decision.requires_approval is False


def test_expensive_part_requires_approval(tools) -> None:
    decision = PolicyEngine(tools).evaluate(
        Plan(intent="order_part", device_id="KR-1024", part_no="P-MAIN-03")
    )
    assert decision.requires_approval is True
    assert "8,600" in decision.reasons[0]


def test_out_of_warranty_part_requires_approval_even_when_cheap(tools) -> None:
    decision = PolicyEngine(tools).evaluate(
        Plan(intent="order_part", device_id="KR-7710", part_no="P-PWR-02")
    )
    assert decision.requires_approval is True
    assert any("过保" in reason for reason in decision.reasons)


def test_in_warranty_cheap_part_is_auto_executed(tools) -> None:
    decision = PolicyEngine(tools).evaluate(
        Plan(intent="order_part", device_id="KR-1024", part_no="P-FAN-01")
    )
    assert decision.requires_approval is False


def test_read_and_escalation_do_not_trigger_policy(tools) -> None:
    engine = PolicyEngine(tools)
    assert engine.evaluate(Plan(intent="get_warranty", device_id="KR-1024")).requires_approval is False
    assert (
        engine.evaluate(
            Plan(
                intent="escalate_work_order",
                work_order_id="WO-1001",
                reason="需要二线支持",
            )
        ).requires_approval
        is False
    )
