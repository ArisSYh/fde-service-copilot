from __future__ import annotations

from typing import Any, Dict, Optional

from mcp.server.fastmcp import FastMCP

from .config import Settings
from .planner import Plan
from .policy import PolicyEngine
from .tools import ToolService

MCP_ACTOR = "mcp.client"


def build_server(
    settings: Optional[Settings] = None,
    tools: Optional[ToolService] = None,
) -> FastMCP:
    """Expose the same ToolService over the Model Context Protocol.

    Read tools are exposed as-is. Write tools keep the PolicyEngine in the
    loop: a high-risk action returns approval_required and is not executed.
    This preserves the "model proposes, code decides" rule at the MCP boundary.
    """
    settings = settings or Settings.from_env()
    tools = tools or ToolService(settings.data_dir, settings.business_date)
    policy = PolicyEngine(tools)

    server = FastMCP(
        "service-copilot",
        instructions=(
            "ServiceCopilot field-service tools (fictional demo data). "
            "Read tools are safe. High-risk writes return approval_required "
            "and are not executed by this MCP server."
        ),
    )

    def approval_response(plan: Plan, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        decision = policy.evaluate(plan)
        if not decision.requires_approval:
            return None

        device = context.get("device", {})
        part = context.get("part", {})
        if plan.intent == "create_work_order":
            preview = (
                f"为 {device.get('customer', '未知客户')} 的设备 {plan.device_id} "
                f"创建{plan.priority}工单（摘要：{plan.summary}）"
            )
        elif plan.intent == "order_part":
            preview = (
                f"为 {device.get('customer', '未知客户')} 的设备 {plan.device_id} 订购"
                f"「{part.get('name', plan.part_no)}」（{plan.part_no}），"
                f"金额 ¥{int(part.get('price_cny', 0)):,}"
            )
        else:
            preview = plan.question or plan.intent

        return {
            "ok": False,
            "status": "approval_required",
            "error": "approval_required",
            "message": "该操作需要服务经理审批，MCP 直接调用不会执行。",
            "reasons": decision.reasons,
            "preview": preview,
        }

    # ------------------------------------------------------------------ reads
    @server.tool()
    def list_devices() -> Dict[str, Any]:
        """只读：列出设备台账中的设备编号、型号、客户、科室和状态。"""
        rows = [
            {
                "device_id": row["device_id"],
                "model": row["model"],
                "customer": row["customer"],
                "site": row["site"],
                "status": row["status"],
                "warranty_until": row["warranty_until"],
            }
            for _, row in sorted(tools.devices.items())
        ]
        return {"ok": True, "data": rows}

    @server.tool()
    def list_parts() -> Dict[str, Any]:
        """只读：列出备件编号、名称、价格、库存和适用型号。"""
        rows = [
            {
                "part_no": row["part_no"],
                "name": row["name"],
                "price_cny": row["price_cny"],
                "stock": row["stock"],
                "compatible_models": row.get("compatible_models", []),
            }
            for _, row in sorted(tools.parts.items())
        ]
        return {"ok": True, "data": rows}

    @server.tool()
    def get_device(device_id: str) -> Dict[str, Any]:
        """只读：读取设备档案（型号、客户、科室、序列号、保修日期、状态）。"""
        return tools.get_device(device_id)

    @server.tool()
    def get_warranty(device_id: str) -> Dict[str, Any]:
        """只读：读取设备保修状态，按演示业务日期计算是否在保。"""
        return tools.get_warranty(device_id)

    @server.tool()
    def list_work_orders(device_id: Optional[str] = None) -> Dict[str, Any]:
        """只读：读取工单列表；不传 device_id 时返回演示数据中的全部工单。"""
        return tools.list_work_orders(device_id)

    # ----------------------------------------------------------------- writes
    @server.tool()
    def create_work_order(
        device_id: str,
        summary: str,
        priority: str = "普通",
    ) -> Dict[str, Any]:
        """创建工单。priority 为“普通”或“紧急”；紧急工单只返回审批要求，不会执行。"""
        plan = Plan(
            intent="create_work_order",
            device_id=device_id,
            summary=summary,
            priority=priority,
            question=summary,
        )
        precheck = tools.precheck(plan)
        if not precheck.get("ok"):
            return precheck
        approval = approval_response(plan, precheck.get("context", {}))
        if approval is not None:
            return approval
        return tools.create_work_order(device_id, summary, priority, actor=MCP_ACTOR)

    @server.tool()
    def order_part(device_id: str, part_no: str) -> Dict[str, Any]:
        """订购备件。超阈值或过保设备只返回审批要求，不会执行。"""
        plan = Plan(intent="order_part", device_id=device_id, part_no=part_no)
        precheck = tools.precheck(plan)
        if not precheck.get("ok"):
            return precheck
        approval = approval_response(plan, precheck.get("context", {}))
        if approval is not None:
            return approval
        return tools.order_part(device_id, part_no, actor=MCP_ACTOR)

    @server.tool()
    def escalate_work_order(
        work_order_id: str,
        reason: str = "用户要求升级",
    ) -> Dict[str, Any]:
        """将工单升级至二线支持（demo 中不触发审批）。"""
        plan = Plan(
            intent="escalate_work_order",
            work_order_id=work_order_id,
            reason=reason,
            question=reason,
        )
        precheck = tools.precheck(plan)
        if not precheck.get("ok"):
            return precheck
        approval = approval_response(plan, precheck.get("context", {}))
        if approval is not None:
            return approval
        return tools.escalate_work_order(work_order_id, reason, actor=MCP_ACTOR)

    return server


def run() -> None:
    build_server().run()


if __name__ == "__main__":
    run()
