from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from .audit import AuditLog
from .config import Settings
from .kb import KnowledgeBase, SearchHit
from .llm import LLMClient, LLMError
from .planner import Plan, RulePlanner, LLMPlanner
from .policy import PolicyEngine
from .tools import ToolService

INTENT_LABELS = {
    "rag": "知识库问答",
    "get_device": "查询设备档案",
    "get_warranty": "查询保修状态",
    "list_work_orders": "查询工单",
    "create_work_order": "创建工单",
    "order_part": "订购备件",
    "escalate_work_order": "升级工单",
    "clarify": "需要补充信息",
}

CITATION_RE = re.compile(r"\[来源:\s*([^\]]+)\]")

SYSTEM_PROMPT = """你是医疗设备公司的现场服务助手，服务对象是工程师。
只依据给定的资料回答，不得使用资料之外的知识；资料不足时直接说明无法回答，不要猜测。
每个结论后面用 [来源: chunk_id] 标注，chunk_id 必须是资料中给出的 id。
回答要简洁、可执行，优先给出步骤；不要输出与问题无关的内容。"""


def _step(step: str, detail: str, status: str = "ok") -> Dict[str, str]:
    return {"step": step, "detail": detail, "status": status}


@dataclass
class PendingApproval:
    approval_id: str
    plan: Plan
    args: Dict[str, Any]
    reasons: List[str]
    risk: str
    preview: str
    requested_by: str
    message: str
    created_at: str
    status: str = "pending"


class CopilotAgent:
    def __init__(
        self,
        settings: Settings,
        tools: ToolService,
        kb: KnowledgeBase,
        llm: Optional[LLMClient] = None,
        planner_mode: Optional[str] = None,
        policy_enabled: bool = True,
        retrieval_gate: bool = True,
        audit: Optional[AuditLog] = None,
    ) -> None:
        self.settings = settings
        self.tools = tools
        self.kb = kb
        self.llm = llm
        self.policy_enabled = policy_enabled
        self.retrieval_gate = retrieval_gate
        self.audit = audit or AuditLog(None)
        self.policy = PolicyEngine(tools)
        self._approvals: Dict[str, PendingApproval] = {}
        self._approval_lock = threading.RLock()

        rules = RulePlanner(tools)
        requested = (planner_mode or settings.planner or "rules").lower()
        if requested == "llm" and llm is not None and llm.enabled:
            self.planner = LLMPlanner(llm, tools, rules)
            self.planner_mode = "llm"
        else:
            self.planner = rules
            self.planner_mode = "rules"

    # ------------------------------------------------------------------ public
    def handle(self, message: str, actor: str = "demo.operator") -> Dict[str, Any]:
        start = time.perf_counter()
        message = (message or "").strip()
        if not message:
            trace = [_step("理解意图", "消息为空，需要补充问题", "warn")]
            result = self._result(
                "needs_clarification",
                "clarify",
                "请输入你的问题，例如：KR-1024 报 E-204 错误怎么处理？",
                trace,
                start=start,
            )
            self._audit(actor, message, "clarify", result, "clarify")
            return result
        if len(message) > 4000:
            trace = [_step("理解意图", "消息过长，已拒绝处理", "warn")]
            result = self._result(
                "rejected",
                "clarify",
                "消息过长（上限 4000 字符）。请把问题压缩后重试。",
                trace,
                start=start,
                error="message_too_long",
            )
            self._audit(actor, message[:200], "clarify", result, "rejected")
            return result

        plan = self.planner.plan(message)
        trace = [self._plan_step(plan)]
        if plan.intent == "clarify":
            result = self._handle_clarify(plan, trace, start)
            self._audit(actor, message, plan.intent, result, "clarify")
            return result
        if plan.intent == "rag":
            result = self._handle_rag(plan, message, trace, start)
            self._audit(actor, message, plan.intent, result, "refused" if result["status"] == "refused" else "auto")
            return result
        result = self._handle_action(plan, message, trace, actor, start)
        decision = "approval_required" if result["status"] == "pending_approval" else "auto"
        if result["status"] in {"not_found", "needs_clarification", "error", "rejected"}:
            decision = result["status"]
        self._audit(actor, message, plan.intent, result, decision)
        return result

    def resolve_approval(
        self,
        approval_id: str,
        approve: bool,
        actor: str = "demo.operator",
    ) -> Dict[str, Any]:
        start = time.perf_counter()
        with self._approval_lock:
            pending = self._approvals.get(approval_id)
            if pending is None:
                trace = [_step("审批", f"未找到审批单 {approval_id}", "warn")]
                return self._result(
                    "error",
                    "clarify",
                    f"未找到审批单 {approval_id}，可能已过期或服务已重启。",
                    trace,
                    start=start,
                    error="approval_not_found",
                )
            if pending.status != "pending":
                trace = [_step("审批", f"审批单 {approval_id} 已处理（{pending.status}）", "warn")]
                return self._result(
                    "error",
                    pending.plan.intent,
                    f"审批单 {approval_id} 已处理，不能重复操作。",
                    trace,
                    tool=pending.plan.intent,
                    tool_args=pending.args,
                    approval=self._approval_payload(pending),
                    start=start,
                    error="approval_already_resolved",
                )

            if not approve:
                pending.status = "rejected"
                trace = [_step("审批", f"{approval_id} 已拒绝，未执行任何变更", "warn")]
                result = self._result(
                    "rejected",
                    pending.plan.intent,
                    f"审批单 {approval_id} 已拒绝，未执行任何变更。",
                    trace,
                    tool=pending.plan.intent,
                    tool_args=pending.args,
                    approval=self._approval_payload(pending),
                    start=start,
                )
                self._audit(actor, pending.message, pending.plan.intent, result, "rejected")
                return result

            pending.status = "approved"
            trace = [_step("审批", f"{approval_id} 已通过")]
            tool_result = self._execute_plan(pending.plan, actor)
            trace.append(
                _step(
                    "调用工具",
                    f"{pending.plan.intent}({self._args_preview(pending.args)}) → {'ok' if tool_result.get('ok') else 'error'}",
                    "ok" if tool_result.get("ok") else "warn",
                )
            )
            if tool_result.get("ok"):
                answer = f"审批通过（{approval_id}）。" + self._format_action(pending.plan, tool_result)
                status = "completed"
                error = None
            else:
                answer = f"审批通过（{approval_id}），但执行失败：{tool_result.get('message', '未知错误')}"
                status = "error"
                error = tool_result.get("error")
            result = self._result(
                status,
                pending.plan.intent,
                answer,
                trace,
                tool=pending.plan.intent,
                tool_args=pending.args,
                tool_result=tool_result,
                approval=self._approval_payload(pending),
                start=start,
                error=error,
            )
            self._audit(actor, pending.message, pending.plan.intent, result, "approved")
            return result

    # --------------------------------------------------------------- RAG flow
    def _handle_rag(
        self,
        plan: Plan,
        message: str,
        trace: List[Dict[str, str]],
        start: float,
    ) -> Dict[str, Any]:
        hits = self.kb.search(message, k=3)
        retrieved = self._retrieved_payload(hits)
        gate_passed, matched = self.kb.gate(message, hits)
        if hits:
            trace.append(
                _step(
                    "检索知识库",
                    f"召回 {len(hits)} 个候选块，最高分 {hits[0].score:.2f}（{hits[0].chunk.id}）",
                )
            )
        else:
            trace.append(_step("检索知识库", "未召回候选块", "warn"))

        if self.retrieval_gate:
            if not gate_passed:
                trace.append(_step("拒答门控", "未通过：资料中没有足够依据", "warn"))
                answer = (
                    "根据现有资料无法回答这个问题。当前知识库覆盖服务 SLA、保修、"
                    "紧急升级、故障代码、备件和现场安全；请补充设备型号、故障代码或具体场景，"
                    "或转二线支持。"
                )
                return self._result(
                    "refused",
                    "rag",
                    answer,
                    trace,
                    tool="kb_search",
                    tool_args={"query": message},
                    retrieved=retrieved,
                    gate={"passed": False, "matched_terms": matched},
                    start=start,
                )
            trace.append(_step("拒答门控", f"通过，命中有效词：{'、'.join(matched[:4])}"))
        else:
            trace.append(_step("拒答门控", "已关闭（eager baseline 对照）", "warn"))

        llm_used = False
        llm_fallback = False
        answer = ""
        if self.llm is not None and self.llm.enabled:
            trace.append(_step("生成回答", f"由 {self.llm.model} 基于检索资料生成"))
            try:
                answer = self._draft_with_llm(message, hits)
                llm_used = True
            except LLMError as exc:
                trace.append(_step("模型调用", f"模型不可用，回退条款摘录：{str(exc)[:100]}", "warn"))
                answer = ""
        else:
            trace.append(_step("生成回答", "未配置模型，使用条款摘录模板"))

        if not answer:
            answer, _ = self.kb.compose_extractive(message, hits)

        answer, citation_status, cited_ids = self._check_and_maybe_fallback(
            answer, hits, llm_used, trace
        )
        llm_fallback = citation_status == "fallback"
        if citation_status == "fallback":
            citation_status = "verified"

        citations = self._citation_payload(cited_ids)
        trace.append(
            _step(
                "引用校验",
                "通过" if citation_status == "verified" else "未通过（回答未标注有效来源）",
                "ok" if citation_status == "verified" else "warn",
            )
        )

        return self._result(
            "completed",
            "rag",
            answer,
            trace,
            tool="kb_search",
            tool_args={"query": message},
            citations=citations,
            retrieved=retrieved,
            citation_status=citation_status,
            gate={"passed": gate_passed, "matched_terms": matched},
            llm_used=llm_used,
            llm_fallback=llm_fallback,
            start=start,
        )

    def _draft_with_llm(self, message: str, hits: Sequence[SearchHit]) -> str:
        if self.llm is None or not self.llm.enabled:
            raise LLMError("LLM is not configured")
        context_parts = []
        for hit in hits:
            context_parts.append(
                f"[{hit.chunk.id}] 《{hit.chunk.doc_title}》〈{hit.chunk.heading}〉\n{hit.chunk.text}"
            )
        context = "\n\n".join(context_parts)
        user_prompt = f"问题：{message}\n\n资料：\n{context}"
        return self.llm.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
            max_tokens=700,
        )

    def _check_and_maybe_fallback(
        self,
        answer: str,
        hits: Sequence[SearchHit],
        llm_used: bool,
        trace: List[Dict[str, str]],
    ) -> tuple:
        allowed = {hit.chunk.id for hit in hits}
        cited = self._cited_ids(answer)
        unique_ids = list(dict.fromkeys(cited))
        invalid = [chunk_id for chunk_id in unique_ids if chunk_id not in allowed]

        status = "verified"
        if not unique_ids:
            status = "missing"
        elif invalid:
            status = "invalid"

        if llm_used and status != "verified" and self.retrieval_gate:
            fallback_answer, fallback_ids = self.kb.compose_extractive("", hits)
            # compose_extractive("") picks the first sentences, still grounded.
            trace.append(
                _step(
                    "引用校验",
                    "模型回答未通过引用校验，已回退到条款摘录",
                    "warn",
                )
            )
            return fallback_answer, "fallback", fallback_ids
        return answer, status, unique_ids

    def _cited_ids(self, answer: str) -> List[str]:
        ids: List[str] = []
        for match in CITATION_RE.findall(answer or ""):
            for part in re.split(r"[,，、\s]+", match.strip()):
                if part:
                    ids.append(part)
        return ids

    # ------------------------------------------------------------ action flow
    def _handle_action(
        self,
        plan: Plan,
        message: str,
        trace: List[Dict[str, str]],
        actor: str,
        start: float,
    ) -> Dict[str, Any]:
        precheck = self.tools.precheck(plan)
        tool_args = self._tool_args(plan)
        if not precheck.get("ok"):
            error = str(precheck.get("error", "error"))
            status = "not_found" if error.endswith("_not_found") else "needs_clarification"
            trace.append(_step("参数校验", str(precheck.get("message", "参数校验失败")), "warn"))
            return self._result(
                status,
                plan.intent,
                str(precheck.get("message", "参数校验失败")),
                trace,
                tool=plan.intent,
                tool_args=tool_args,
                start=start,
                error=error,
            )

        trace.append(_step("参数校验", f"目标实体已确认：{self._entity_summary(precheck.get('context', {}))}"))
        approval = None

        if self.policy_enabled:
            decision = self.policy.evaluate(plan)
            if decision.requires_approval:
                trace.append(_step("策略门禁", "需要审批：" + "；".join(decision.reasons), "warn"))
                pending = self._create_approval(plan, message, actor, decision.reasons, decision.risk, precheck)
                approval = self._approval_payload(pending)
                answer = (
                    f"该操作需要服务经理审批，已生成审批单 {pending.approval_id}。\n"
                    f"操作：{pending.preview}\n"
                    f"原因：{'；'.join(pending.reasons)}\n"
                    "审批通过后会自动执行；你也可以拒绝。"
                )
                return self._result(
                    "pending_approval",
                    plan.intent,
                    answer,
                    trace,
                    tool=plan.intent,
                    tool_args=tool_args,
                    approval=approval,
                    start=start,
                )
            trace.append(_step("策略门禁", "未触发审批，允许自动执行"))
        else:
            trace.append(_step("策略门禁", "已关闭（eager baseline 对照）", "warn"))

        tool_result = self._execute_plan(plan, actor)
        trace.append(
            _step(
                "调用工具",
                f"{plan.intent}({self._args_preview(tool_args)}) → {'ok' if tool_result.get('ok') else 'error'}",
                "ok" if tool_result.get("ok") else "warn",
            )
        )
        if not tool_result.get("ok"):
            error = str(tool_result.get("error", "error"))
            status = "not_found" if error.endswith("_not_found") else "error"
            return self._result(
                status,
                plan.intent,
                str(tool_result.get("message", "执行失败")),
                trace,
                tool=plan.intent,
                tool_args=tool_args,
                tool_result=tool_result,
                start=start,
                error=error,
            )

        return self._result(
            "completed",
            plan.intent,
            self._format_action(plan, tool_result),
            trace,
            tool=plan.intent,
            tool_args=tool_args,
            tool_result=tool_result,
            start=start,
        )

    def _handle_clarify(self, plan: Plan, trace: List[Dict[str, str]], start: float) -> Dict[str, Any]:
        trace.append(_step("参数校验", "信息不足，需要追问", "warn"))
        return self._result(
            "needs_clarification",
            "clarify",
            plan.reason or "请补充更多信息。",
            trace,
            start=start,
        )

    def _execute_plan(self, plan: Plan, actor: str) -> Dict[str, Any]:
        if plan.intent == "get_device":
            return self.tools.get_device(plan.device_id or "")
        if plan.intent == "get_warranty":
            return self.tools.get_warranty(plan.device_id or "")
        if plan.intent == "list_work_orders":
            return self.tools.list_work_orders(plan.device_id)
        if plan.intent == "create_work_order":
            return self.tools.create_work_order(
                plan.device_id or "",
                plan.summary or plan.question,
                plan.priority,
                actor,
            )
        if plan.intent == "order_part":
            return self.tools.order_part(plan.device_id or "", plan.part_no or "", actor)
        if plan.intent == "escalate_work_order":
            return self.tools.escalate_work_order(
                plan.work_order_id or "",
                plan.reason or plan.question or "用户要求升级",
                actor,
            )
        return {"ok": False, "error": "unknown_intent", "message": f"不支持的动作：{plan.intent}"}

    def _format_action(self, plan: Plan, result: Dict[str, Any]) -> str:
        if not result.get("ok"):
            return str(result.get("message", "执行失败"))
        data = result.get("data")

        if plan.intent == "get_device":
            return (
                f"设备 {data['device_id']}｜型号 {data['model']}｜客户 {data['customer']}｜"
                f"科室 {data['site']}｜序列号 {data['serial']}｜保修至 {data['warranty_until']}"
                f"（{data.get('warranty_level', '')}）｜状态 {data['status']}。"
            )
        if plan.intent == "get_warranty":
            if data.get("in_warranty"):
                return (
                    f"设备 {data['device_id']} 当前在保（{data.get('warranty_level', '')}），"
                    f"保修至 {data['warranty_until']}，剩余 {data['days_remaining']} 天。"
                )
            return (
                f"设备 {data['device_id']} 已过保（保修至 {data['warranty_until']}，"
                f"已过 {data['days_expired']} 天）。过保后维修按上门费 + 备件成本价 + 工时费计费。"
            )
        if plan.intent == "list_work_orders":
            rows = data if isinstance(data, list) else []
            scope = f"设备 {plan.device_id} " if plan.device_id else ""
            if not rows:
                return f"{scope}当前没有工单。"
            items = "；".join(
                f"{row['work_order_id']}｜{row['summary']}｜{row['priority']}｜{row['status']}"
                for row in rows[:5]
            )
            return f"{scope}当前有 {len(rows)} 张工单：{items}。"
        if plan.intent == "create_work_order":
            return (
                f"已创建工单 {data['work_order_id']}（{data['priority']}优先级），"
                f"设备 {data['device_id']}，摘要：{data['summary']}；当前状态：{data['status']}。"
            )
        if plan.intent == "order_part":
            return (
                f"已为 {data['device_id']} 下装备件「{data['part_name']}」（{data['part_no']}），"
                f"金额 ¥{int(data['amount_cny']):,}，订单号 {data['part_order_id']}，{data['eta']}。"
            )
        if plan.intent == "escalate_work_order":
            escalations = data.get("escalations") or []
            reason = escalations[-1]["reason"] if escalations else plan.reason
            return f"工单 {data['work_order_id']} 已升级至二线支持，原因：{reason}；当前状态：{data['status']}。"
        return str(result.get("message", "操作已完成。"))

    # ------------------------------------------------------------- approvals
    def _create_approval(
        self,
        plan: Plan,
        message: str,
        actor: str,
        reasons: List[str],
        risk: str,
        precheck: Dict[str, Any],
    ) -> PendingApproval:
        approval_id = f"AP-{uuid.uuid4().hex[:6].upper()}"
        pending = PendingApproval(
            approval_id=approval_id,
            plan=plan,
            args=self._tool_args(plan),
            reasons=list(reasons),
            risk=risk,
            preview=self._approval_preview(plan, precheck.get("context", {})),
            requested_by=actor,
            message=message,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._approval_lock:
            self._approvals[approval_id] = pending
        return pending

    def _approval_preview(self, plan: Plan, context: Dict[str, Any]) -> str:
        device = context.get("device", {})
        part = context.get("part", {})
        if plan.intent == "create_work_order":
            return (
                f"为 {device.get('customer', '未知客户')} 的设备 {plan.device_id} "
                f"创建{plan.priority}工单（摘要：{plan.summary}）"
            )
        if plan.intent == "order_part":
            return (
                f"为 {device.get('customer', '未知客户')} 的设备 {plan.device_id} 订购"
                f"「{part.get('name', plan.part_no)}」（{plan.part_no}），金额 ¥{int(part.get('price_cny', 0)):,}"
            )
        return plan.question or plan.intent

    def _tool_args(self, plan: Plan) -> Dict[str, Any]:
        if plan.intent == "get_device":
            return {"device_id": plan.device_id}
        if plan.intent == "get_warranty":
            return {"device_id": plan.device_id}
        if plan.intent == "list_work_orders":
            return {"device_id": plan.device_id}
        if plan.intent == "create_work_order":
            return {
                "device_id": plan.device_id,
                "summary": plan.summary,
                "priority": plan.priority,
            }
        if plan.intent == "order_part":
            return {"device_id": plan.device_id, "part_no": plan.part_no}
        if plan.intent == "escalate_work_order":
            return {"work_order_id": plan.work_order_id, "reason": plan.reason}
        return {}

    def _approval_payload(self, pending: PendingApproval) -> Dict[str, Any]:
        return {
            "approval_id": pending.approval_id,
            "action": pending.plan.intent,
            "args": pending.args,
            "reasons": pending.reasons,
            "risk": pending.risk,
            "preview": pending.preview,
            "requested_by": pending.requested_by,
            "created_at": pending.created_at,
            "status": pending.status,
        }

    # ---------------------------------------------------------------- helpers
    def _plan_step(self, plan: Plan) -> Dict[str, str]:
        label = INTENT_LABELS.get(plan.intent, plan.intent)
        pieces = [f"「{label}」"]
        if plan.device_id:
            pieces.append(f"device={plan.device_id}")
        if plan.part_no:
            pieces.append(f"part={plan.part_no}")
        if plan.work_order_id:
            pieces.append(f"work_order={plan.work_order_id}")
        if plan.priority == "紧急":
            pieces.append("priority=紧急")
        return _step("理解意图", "识别为 " + "｜".join(pieces))

    def _retrieved_payload(self, hits: Sequence[SearchHit]) -> List[Dict[str, Any]]:
        return [
            {
                "id": hit.chunk.id,
                "source": hit.chunk.source,
                "title": hit.chunk.doc_title,
                "heading": hit.chunk.heading,
                "score": round(hit.score, 3),
            }
            for hit in hits
        ]

    def _citation_payload(self, cited_ids: Sequence[str]) -> List[Dict[str, str]]:
        payload: List[Dict[str, str]] = []
        for chunk_id in cited_ids:
            chunk = self.kb.by_id(chunk_id)
            if chunk is None:
                continue
            snippet = chunk.text.replace("\n", " ")[:150]
            payload.append(
                {
                    "id": chunk.id,
                    "source": chunk.source,
                    "title": chunk.doc_title,
                    "heading": chunk.heading,
                    "snippet": snippet,
                }
            )
        return payload

    def _entity_summary(self, context: Dict[str, Any]) -> str:
        device = context.get("device")
        part = context.get("part")
        work_order = context.get("work_order")
        pieces = []
        if device:
            pieces.append(f"{device['device_id']}（{device['customer']}）")
        if part:
            pieces.append(f"{part['name']}（{part['part_no']}）")
        if work_order:
            pieces.append(f"{work_order['work_order_id']}")
        return "、".join(pieces) or "无"

    @staticmethod
    def _args_preview(args: Dict[str, Any]) -> str:
        return ", ".join(f"{key}={value!r}" for key, value in args.items() if value is not None)

    def _result(
        self,
        status: str,
        intent: str,
        answer: str,
        trace: List[Dict[str, str]],
        tool: Optional[str] = None,
        tool_args: Optional[Dict[str, Any]] = None,
        citations: Optional[List[Dict[str, Any]]] = None,
        retrieved: Optional[List[Dict[str, Any]]] = None,
        approval: Optional[Dict[str, Any]] = None,
        tool_result: Optional[Dict[str, Any]] = None,
        citation_status: str = "not_applicable",
        gate: Optional[Dict[str, Any]] = None,
        llm_used: bool = False,
        llm_fallback: bool = False,
        error: Optional[str] = None,
        start: Optional[float] = None,
    ) -> Dict[str, Any]:
        return {
            "status": status,
            "intent": intent,
            "tool": tool,
            "tool_args": tool_args or {},
            "answer": answer,
            "citations": citations or [],
            "retrieved": retrieved or [],
            "trace": trace,
            "approval": approval,
            "tool_result": tool_result,
            "citation_status": citation_status,
            "gate": gate,
            "guardrails": {
                "policy_enabled": self.policy_enabled,
                "retrieval_gate": self.retrieval_gate,
                "citation_check": True,
            },
            "llm": {
                "used": llm_used,
                "model": self.llm.model if self.llm is not None and self.llm.enabled else None,
                "planner": self.planner_mode,
                "fallback": llm_fallback,
            },
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2) if start is not None else None,
            "error": error,
        }

    def _audit(
        self,
        actor: str,
        message: str,
        intent: str,
        result: Dict[str, Any],
        decision: str,
    ) -> None:
        approval = result.get("approval") or {}
        self.audit.write(
            {
                "actor": actor,
                "message": (message or "")[:600],
                "intent": intent,
                "tool": result.get("tool"),
                "tool_args": result.get("tool_args"),
                "decision": decision,
                "approval_id": approval.get("approval_id"),
                "status": result.get("status"),
                "elapsed_ms": result.get("elapsed_ms"),
            }
        )
