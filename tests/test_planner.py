from __future__ import annotations

import json

import pytest

from service_copilot.config import Settings
from service_copilot.evals import load_cases
from service_copilot.planner import LLMPlanner, RulePlanner

_CASES = load_cases(Settings.from_env().data_dir / "eval_cases.jsonl")


class FakeLLM:
    enabled = True
    model = "fake-model"

    def __init__(self, response: str) -> None:
        self.response = response

    def chat(self, messages, temperature=0.0, max_tokens=900) -> str:
        return self.response


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case["id"])
def test_rule_planner_routes_every_eval_case(tools, case) -> None:
    plan = RulePlanner(tools).plan(case["question"])
    assert plan.intent == case["expected_intent"]


def test_part_name_resolves_to_catalog_id(tools) -> None:
    plan = RulePlanner(tools).plan("给 KR-1024 订一个散热风扇模块")
    assert plan.intent == "order_part"
    assert plan.part_no == "P-FAN-01"


def test_urgent_priority_is_detected(tools) -> None:
    plan = RulePlanner(tools).plan("立即给 KR-1024 创建紧急工单，设备断电")
    assert plan.priority == "紧急"


def test_escalate_with_device_uses_latest_open_work_order(tools) -> None:
    plan = RulePlanner(tools).plan("把 KR-1024 的工单升级给二线支持")
    assert plan.intent == "escalate_work_order"
    assert plan.work_order_id == "WO-1001"


def test_llm_planner_never_downgrades_urgency(tools) -> None:
    response = json.dumps(
        {
            "intent": "create_work_order",
            "device_id": "KR-1024",
            "priority": "普通",
            "summary": "设备断电",
        }
    )
    planner = LLMPlanner(FakeLLM(response), tools, RulePlanner(tools))
    plan = planner.plan("立即给 KR-1024 创建紧急工单，设备断电")
    assert plan.intent == "create_work_order"
    assert plan.priority == "紧急"


def test_llm_planner_falls_back_on_invalid_json(tools) -> None:
    planner = LLMPlanner(FakeLLM("not json"), tools, RulePlanner(tools))
    plan = planner.plan("给 KR-1024 订一个散热风扇模块")
    assert plan.intent == "order_part"
    assert plan.part_no == "P-FAN-01"


def test_llm_planner_rejects_unknown_part_and_falls_back(tools) -> None:
    response = json.dumps(
        {
            "intent": "order_part",
            "device_id": "KR-1024",
            "part_no": "P-NOPE-99",
        }
    )
    planner = LLMPlanner(FakeLLM(response), tools, RulePlanner(tools))
    plan = planner.plan("给 KR-1024 订一个散热风扇模块")
    assert plan.intent == "order_part"
    assert plan.part_no == "P-FAN-01"
