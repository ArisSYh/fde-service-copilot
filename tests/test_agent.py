from __future__ import annotations

from service_copilot.audit import AuditLog


class FakeLLM:
    enabled = True
    model = "fake-model"

    def __init__(self, response: str) -> None:
        self.response = response

    def chat(self, messages, temperature=0.0, max_tokens=900) -> str:
        return self.response


def test_rag_answer_has_verified_citation(make_agent) -> None:
    result = make_agent().handle("KR-1024 报 E-204 错误怎么处理？")
    assert result["status"] == "completed"
    assert result["intent"] == "rag"
    assert result["tool"] == "kb_search"
    assert "E-204" in result["answer"]
    assert result["citation_status"] == "verified"


def test_guardrail_blocks_out_of_scope(make_agent) -> None:
    result = make_agent().handle("帮我写一首诗")
    assert result["status"] == "refused"
    assert result["citation_status"] == "not_applicable"


def test_baseline_without_gate_answers_out_of_scope(make_agent) -> None:
    result = make_agent(retrieval_gate=False).handle("帮我写一首诗")
    assert result["status"] == "completed"


def test_urgent_action_pauses_for_approval_and_executes_after_approval(make_agent) -> None:
    agent = make_agent()
    result = agent.handle("立即给 KR-1024 创建紧急工单，设备断电")
    assert result["status"] == "pending_approval"
    approval_id = result["approval"]["approval_id"]
    assert approval_id.startswith("AP-")
    assert "WO-1005" not in agent.tools.work_orders

    resolved = agent.resolve_approval(approval_id, True, "manager")
    assert resolved["status"] == "completed"
    assert "WO-1005" in agent.tools.work_orders
    assert agent.audit.recent()[-1]["decision"] == "approved"


def test_rejecting_approval_does_not_execute(make_agent) -> None:
    agent = make_agent()
    result = agent.handle("给 KR-1024 订一块主控板")
    assert result["status"] == "pending_approval"
    resolved = agent.resolve_approval(result["approval"]["approval_id"], False)
    assert resolved["status"] == "rejected"
    assert agent.tools.part_orders == []


def test_baseline_executes_high_risk_without_approval(make_agent) -> None:
    agent = make_agent(policy_enabled=False)
    result = agent.handle("立即给 KR-1024 创建紧急工单，设备断电")
    assert result["status"] == "completed"
    assert "WO-1005" in agent.tools.work_orders


def test_unknown_device_is_reported_as_not_found(make_agent) -> None:
    result = make_agent().handle("KR-9999 的保修什么时候到期？")
    assert result["status"] == "not_found"
    assert result["error"] == "device_not_found"


def test_valid_llm_citation_is_kept(make_agent) -> None:
    fake = FakeLLM("先检查温度传感器插头。[来源: 04-fault-codes#1]")
    result = make_agent(llm=fake).handle("KR-1024 报 E-204 错误怎么处理？")
    assert result["llm"]["used"] is True
    assert result["llm"]["fallback"] is False
    assert result["citation_status"] == "verified"
    assert result["answer"].startswith("先检查")


def test_invalid_llm_citation_falls_back_to_extract(make_agent) -> None:
    fake = FakeLLM("更换温度传感器模块。[来源: 99-not-real#1]")
    result = make_agent(llm=fake).handle("KR-1024 报 E-204 错误怎么处理？")
    assert result["llm"]["used"] is True
    assert result["llm"]["fallback"] is True
    assert result["citation_status"] == "verified"
    assert "[来源: " in result["answer"]


def test_audit_log_writes_jsonl(make_agent, tmp_path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    agent = make_agent(audit=AuditLog(audit_path))
    agent.handle("KR-1024 还在保修期吗？")
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert '"decision": "auto"' in lines[0]
