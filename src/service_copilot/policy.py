from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List

from .tools import ToolService

APPROVAL_THRESHOLD_CNY = 3000


@dataclass
class PolicyDecision:
    requires_approval: bool
    reasons: List[str] = field(default_factory=list)
    risk: str = "low"


class PolicyEngine:
    """High-risk actions are gated in code, not left to the model.

    A model may propose an action; the policy engine decides whether the action
    can execute or needs a human approval. This is the part of the demo that a
    customer's risk team will actually ask about.
    """

    def __init__(self, tools: ToolService, threshold_cny: int = APPROVAL_THRESHOLD_CNY) -> None:
        self.tools = tools
        self.threshold_cny = threshold_cny

    def evaluate(self, plan: Any) -> PolicyDecision:
        reasons: List[str] = []

        if plan.intent == "create_work_order" and plan.priority == "紧急":
            reasons.append(
                "紧急工单需服务经理审批（《紧急工单升级流程》：紧急工单一律需要服务经理审批）"
            )

        if plan.intent == "order_part":
            part = self.tools.parts.get(plan.part_no or "")
            if part:
                price = int(part.get("price_cny", 0))
                if price > self.threshold_cny:
                    reasons.append(
                        f"备件单价 ¥{price:,} 超过审批阈值 ¥{self.threshold_cny:,}"
                        "（《备件订购与返修政策》：单价超过 3,000 元需服务经理审批）"
                    )
            if plan.device_id and not self.tools.is_in_warranty(plan.device_id):
                reasons.append(
                    "设备已过保，备件费用需客户确认（《保修与延保政策》：过保设备备件下单需客户确认并审批）"
                )

        return PolicyDecision(
            requires_approval=bool(reasons),
            reasons=reasons,
            risk="high" if reasons else "low",
        )
