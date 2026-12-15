from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .llm import LLMClient, LLMError, extract_json_object
from .tools import ToolService

DEVICE_ID_RE = re.compile(r"KR-\d{3,4}", re.IGNORECASE)
WORK_ORDER_ID_RE = re.compile(r"WO-\d{4,6}", re.IGNORECASE)

CREATE_WORDS = ("创建", "新建", "开个", "开一个", "发起", "提一个", "报修", "报个")
LIST_WORDS = ("哪些工单", "工单列表", "列出", "查看工单", "查询工单", "工单情况", "什么工单")
ORDER_VERBS = ("订", "下单", "采购", "申请备件", "备件")
REPLACE_WORDS = ("更换", "换一个", "换个")
ESCALATE_WORDS = ("升级", "转二线", "转人工", "上报")
WARRANTY_WORDS = ("保修", "质保", "在保", "过保", "延保", "保修期")
DEVICE_INFO_WORDS = ("设备信息", "型号", "序列号", "设备详情", "在哪个科室", "设备档案", "查一下", "查询设备")
URGENT_WORDS = ("紧急", "加急", "立即", "立刻", "马上", "尽快")

AGENT_INTENTS = {
    "get_device",
    "get_warranty",
    "list_work_orders",
    "create_work_order",
    "order_part",
    "escalate_work_order",
    "rag",
    "clarify",
}


@dataclass
class Plan:
    intent: str
    device_id: Optional[str] = None
    work_order_id: Optional[str] = None
    part_no: Optional[str] = None
    priority: str = "普通"
    summary: str = ""
    reason: str = ""
    question: str = ""


def _contains(message: str, words: List[str] | tuple) -> bool:
    return any(word in message for word in words)


def _normalize(value: Any, pattern: re.Pattern) -> Optional[str]:
    if not isinstance(value, str):
        return None
    match = pattern.search(value.strip())
    return match.group(0).upper() if match else None


class RulePlanner:
    """Deterministic router. Fast, explainable, and the default for the demo."""

    def __init__(self, tools: ToolService) -> None:
        self.tools = tools

    def _find_device(self, message: str) -> Optional[str]:
        return _normalize(message, DEVICE_ID_RE)

    def _find_work_order(self, message: str) -> Optional[str]:
        return _normalize(message, WORK_ORDER_ID_RE)

    def _find_part(self, message: str) -> Optional[str]:
        upper = message.upper()
        for part_no in self.tools.parts:
            if part_no.upper() in upper:
                return part_no
        candidates: List[tuple] = []
        for part_no, part in self.tools.parts.items():
            for keyword in part.get("keywords", []):
                if keyword and keyword in message:
                    candidates.append((len(keyword), keyword, part_no))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        return candidates[0][2]

    def _is_urgent(self, message: str) -> bool:
        return _contains(message, URGENT_WORDS)

    def plan(self, message: str) -> Plan:
        message = (message or "").strip()
        device = self._find_device(message)
        work_order = self._find_work_order(message)
        part = self._find_part(message)
        priority = "紧急" if self._is_urgent(message) else "普通"

        if _contains(message, ESCALATE_WORDS):
            if not work_order and device:
                latest = self.tools.latest_open_work_order(device)
                work_order = latest["work_order_id"] if latest else None
            if work_order:
                return Plan(
                    intent="escalate_work_order",
                    device_id=device,
                    work_order_id=work_order,
                    reason=message,
                    question=message,
                )
            if device:
                return Plan(
                    intent="clarify",
                    device_id=device,
                    reason=f"设备 {device} 当前没有未关闭的工单，请提供要升级的工单号。",
                )
            return Plan(intent="clarify", reason="请提供要升级的工单号或设备编号。")

        explicit_order = _contains(message, ORDER_VERBS)
        replacing = _contains(message, REPLACE_WORDS)
        if part and (explicit_order or (device and replacing)):
            if not device:
                return Plan(
                    intent="clarify",
                    part_no=part,
                    reason="订购或更换备件需要关联设备编号，请补充设备编号。",
                )
            return Plan(
                intent="order_part",
                device_id=device,
                part_no=part,
                question=message,
            )
        if (explicit_order or replacing) and device and not part:
            return Plan(
                intent="clarify",
                device_id=device,
                reason="请补充要订购或更换的备件名称或编号。",
            )

        if "工单" in message or _contains(message, ("报修",)):
            if _contains(message, CREATE_WORDS):
                if not device:
                    return Plan(intent="clarify", reason="创建工单需要设备编号，请补充。")
                return Plan(
                    intent="create_work_order",
                    device_id=device,
                    priority=priority,
                    summary=message,
                    question=message,
                )
            if _contains(message, LIST_WORDS) or "查" in message:
                return Plan(
                    intent="list_work_orders",
                    device_id=device,
                    question=message,
                )
            if work_order:
                return Plan(
                    intent="list_work_orders",
                    device_id=device,
                    question=message,
                )

        if device and _contains(message, CREATE_WORDS):
            return Plan(
                intent="create_work_order",
                device_id=device,
                priority=priority,
                summary=message,
                question=message,
            )

        if device and _contains(message, WARRANTY_WORDS):
            return Plan(intent="get_warranty", device_id=device, question=message)

        if device and _contains(message, DEVICE_INFO_WORDS):
            return Plan(intent="get_device", device_id=device, question=message)

        return Plan(intent="rag", device_id=device, question=message)


class LLMPlanner:
    """Optional model-assisted router. Invalid or unsafe output falls back to rules."""

    def __init__(self, llm: LLMClient, tools: ToolService, fallback: RulePlanner) -> None:
        self.llm = llm
        self.tools = tools
        self.fallback = fallback

    def plan(self, message: str) -> Plan:
        rule_plan = self.fallback.plan(message)
        if not self.llm.enabled:
            return rule_plan
        parts_text = ", ".join(f"{key}({value['name']})" for key, value in self.tools.parts.items())
        prompt = (
            "你是企业服务工单系统的任务路由器。只输出一个 JSON 对象，不要输出解释。\n"
            "可选 intent：get_device（查设备档案）、get_warranty（查保修）、"
            "list_work_orders（查工单）、create_work_order（创建/报修）、"
            "order_part（订购/更换备件）、escalate_work_order（升级工单）、"
            "rag（政策/流程/故障处理问答）、clarify（信息不足需要追问）。\n"
            "字段：intent, device_id, work_order_id, part_no, priority(普通/紧急), "
            "summary, reason, clarify。不涉及的字段填 null。\n"
            "规则：只在用户明确要求时选择动作类 intent；不要编造设备编号或备件编号；"
            "紧急工单 priority 必须是紧急。\n"
            f"可用设备：{', '.join(sorted(self.tools.devices))}\n"
            f"可用备件：{parts_text}\n"
        )
        try:
            raw = self.llm.chat(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": message},
                ],
                temperature=0.0,
                max_tokens=400,
            )
        except LLMError:
            return rule_plan
        data = extract_json_object(raw)
        if not data:
            return rule_plan
        plan = self._validate(data, message)
        return plan or rule_plan

    def _validate(self, data: Dict[str, Any], message: str) -> Optional[Plan]:
        intent = data.get("intent")
        if not isinstance(intent, str) or intent not in AGENT_INTENTS:
            return None

        device = _normalize(data.get("device_id"), DEVICE_ID_RE)
        work_order = _normalize(data.get("work_order_id"), WORK_ORDER_ID_RE)
        part = data.get("part_no")
        if not isinstance(part, str) or part not in self.tools.parts:
            part = None

        if intent == "clarify":
            return Plan(intent="clarify", reason=str(data.get("clarify") or "请补充更多信息。"))

        if intent == "rag":
            return Plan(intent="rag", device_id=device, question=message)

        if intent in {"get_device", "get_warranty"}:
            if not device:
                return None
            return Plan(intent=intent, device_id=device, question=message)

        if intent == "list_work_orders":
            return Plan(intent=intent, device_id=device, question=message)

        if intent == "create_work_order":
            if not device:
                return None
            # A model is not allowed to downgrade urgency: the deterministic
            # word check still wins.
            priority = "紧急" if ("紧急" in message or data.get("priority") == "紧急") else "普通"
            summary = str(data.get("summary") or "").strip() or message
            return Plan(
                intent=intent,
                device_id=device,
                priority=priority,
                summary=summary,
                question=message,
            )

        if intent == "order_part":
            if not device or not part:
                return None
            return Plan(intent=intent, device_id=device, part_no=part, question=message)

        if intent == "escalate_work_order":
            if not work_order and device:
                latest = self.tools.latest_open_work_order(device)
                work_order = latest["work_order_id"] if latest else None
            if not work_order:
                return None
            return Plan(
                intent=intent,
                device_id=device,
                work_order_id=work_order,
                reason=str(data.get("reason") or message),
                question=message,
            )

        return None
