from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("mcp")

from service_copilot.mcp_server import build_server  # noqa: E402


@pytest.fixture
def mcp_server(settings, tools):
    return build_server(settings, tools)


def call(server, name, arguments=None):
    result = asyncio.run(server.call_tool(name, arguments or {}))
    # FastMCP 1.x returns (content_blocks, structured_payload) for structured tools.
    if isinstance(result, tuple):
        _, structured = result
        if isinstance(structured, dict) and "result" in structured:
            return structured["result"]
        return structured
    return json.loads(result[0].text)


def test_mcp_exposes_read_and_write_tools(mcp_server):
    tools = asyncio.run(mcp_server.list_tools())
    names = {tool.name for tool in tools}
    assert {
        "list_devices",
        "list_parts",
        "get_device",
        "get_warranty",
        "list_work_orders",
        "create_work_order",
        "order_part",
        "escalate_work_order",
    } <= names


def test_mcp_read_tools_reuse_tool_service(mcp_server):
    warranty = call(mcp_server, "get_warranty", {"device_id": "KR-1024"})
    assert warranty["ok"] is True
    assert warranty["data"]["in_warranty"] is True

    missing = call(mcp_server, "get_warranty", {"device_id": "KR-9999"})
    assert missing["ok"] is False
    assert missing["error"] == "device_not_found"


def test_mcp_normal_order_executes(mcp_server, tools):
    result = call(
        mcp_server,
        "order_part",
        {"device_id": "KR-1024", "part_no": "P-FAN-01"},
    )
    assert result["ok"] is True
    assert len(tools.part_orders) == 1
    assert tools.part_orders[0]["part_no"] == "P-FAN-01"


def test_mcp_expensive_order_returns_approval_required_without_executing(mcp_server, tools):
    result = call(
        mcp_server,
        "order_part",
        {"device_id": "KR-1024", "part_no": "P-MAIN-03"},
    )
    assert result["status"] == "approval_required"
    assert result["reasons"]
    assert result["preview"]
    assert tools.part_orders == []
    assert tools.parts["P-MAIN-03"]["stock"] == 2


def test_mcp_urgent_work_order_returns_approval_required(mcp_server, tools):
    result = call(
        mcp_server,
        "create_work_order",
        {"device_id": "KR-1024", "summary": "设备断电", "priority": "紧急"},
    )
    assert result["status"] == "approval_required"
    assert "WO-1005" not in tools.work_orders


def test_mcp_normal_work_order_executes(mcp_server, tools):
    result = call(
        mcp_server,
        "create_work_order",
        {"device_id": "KR-1024", "summary": "屏幕无显示"},
    )
    assert result["ok"] is True
    assert "WO-1005" in tools.work_orders
