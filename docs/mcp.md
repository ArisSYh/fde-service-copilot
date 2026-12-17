# MCP server

ServiceCopilot 的 `ToolService` 现在有第二个入口：**同一个工具实现，通过 MCP server 暴露给任意 MCP client**（Claude Desktop、Cursor、另一个 chatbot 都可以接）。

```text
ServiceCopilot Agent ──┐
                       ├──> ToolService ──> PolicyEngine
MCP Client ──stdio─────┘        │
                                └──> 设备 / 保修 / 工单 / 备件（演示数据）
```

## 暴露的工具

| 工具 | 类型 | 行为 |
| --- | --- | --- |
| `list_devices` | 只读 | 列出设备台账摘要 |
| `list_parts` | 只读 | 列出备件目录、价格和库存 |
| `get_device` | 只读 | 查询设备档案 |
| `get_warranty` | 只读 | 查询保修状态 |
| `list_work_orders` | 只读 | 查询工单；不传 `device_id` 返回全部演示工单 |
| `create_work_order` | 写 | 普通工单执行；**紧急工单只返回 `approval_required`，不执行** |
| `order_part` | 写 | 在保低价备件执行；**超阈值/过保备件只返回 `approval_required`，不执行** |
| `escalate_work_order` | 写 | 升级工单（demo 中不触发审批） |

写操作仍然经过 `PolicyEngine`。MCP server **故意不提供**“审批后执行”的工具：否则任何 MCP client 都可以绕过审批。审批执行应由 host app 或受控网关在完成身份/职责校验后调用内部执行接口。

## 运行

MCP Python SDK 要求 **Python >=3.10**；当前主环境 `.venv` 是 Python 3.9.6，所以 MCP server 单独使用 `.venv-mcp`（本机用 Python 3.14 创建）：

```bash
make mcp-install       # 创建 .venv-mcp 并安装 ".[dev,mcp]"
make mcp-test          # MCP server 单测
make mcp-run           # stdio 启动，等待 MCP client 连接
```

手动安装：

```bash
python3.14 -m venv .venv-mcp
.venv-mcp/bin/python -m pip install --upgrade pip setuptools wheel
.venv-mcp/bin/pip install -e ".[dev,mcp]"
.venv-mcp/bin/copilot-mcp
```

如果本机没有 `python3.14` 命令，可以用 `make mcp-install MCP_PYTHON=/path/to/python3.10+` 指定解释器。

`.env` 的 `COPILOT_TODAY` 仍用于固定演示业务日期；MCP server 不调用 LLM，因此不需要 `LLM_*` 配置。

## 接入 Claude Desktop

配置文件（macOS）：

```text
~/Library/Application Support/Claude/claude_desktop_config.json
```

示例（把 `<repo>` 换成项目绝对路径）：

```json
{
  "mcpServers": {
    "service-copilot": {
      "command": "<repo>/.venv-mcp/bin/copilot-mcp",
      "args": []
    }
  }
}
```

或显式用 Python 模块启动：

```json
{
  "mcpServers": {
    "service-copilot": {
      "command": "<repo>/.venv-mcp/bin/python",
      "args": ["-m", "service_copilot.mcp_server"]
    }
  }
}
```

改完后重启 Claude Desktop。它会通过 stdio 启动 server，并通过 `list_tools` 发现上面的 8 个工具。

## 客户端看到什么

调用 `get_warranty("KR-1024")` 会得到：

```json
{
  "ok": true,
  "data": {
    "device_id": "KR-1024",
    "warranty_until": "2027-06-17",
    "warranty_level": "全保",
    "in_warranty": true,
    "days_remaining": 185,
    "days_expired": 0
  }
}
```

调用 `order_part("KR-1024", "P-MAIN-03")` 会得到：

```json
{
  "ok": false,
  "status": "approval_required",
  "error": "approval_required",
  "message": "该操作需要服务经理审批，MCP 直接调用不会执行。",
  "reasons": ["备件单价 ¥8,600 超过审批阈值 ¥3,000 ..."],
  "preview": "为 华东安和医院 的设备 KR-1024 订购「主控板」（P-MAIN-03），金额 ¥8,600"
}
```

## 安全边界与局限

- **没有身份系统**：stdio server 以本机用户身份运行；没有用户/角色/token，`actor` 固定为 `mcp.client`。
- **没有租户隔离**：`list_devices`、`list_work_orders()` 能看到全部演示数据。生产环境必须在客户端/网关或 server 层做数据范围过滤。
- **审批不执行**：高风险动作只返回 `approval_required`；完整审批链仍在 host app / 网关 / 生产控制面。
- **状态在内存**：MCP server 是独立进程，工单/备件库存变化只在该进程内存中，重启即丢失。
- **没有 resources / prompts**：当前只暴露 tools；resources（政策/手册）和 prompts 是下一步。
- **没有审计**：Agent 路径写 `runtime/audit.jsonl`；MCP server 尚未接审计。生产化应在网关/server 边界记录调用者、参数、策略决定与结果。
- **SDK 版本**：`mcp>=1.30,<2` 以匹配课程里的 `FastMCP` API；MCP Python SDK 2.x 把 `FastMCP` 改名为 `MCPServer`，迁移时需改 import/类名。

## 下一步

1. 给 MCP server 加审计和用户身份（由 host/gateway 传入 token）；
2. 加 `resources`（政策/手册）和 `prompts`；
3. 加 `streamable-http` 远端模式 + MCP 网关：工具 allowlist、租户、限流、审批；
4. 把审批执行拆成受保护接口，MCP 只发起、网关只放行已审批动作；
5. 让 ServiceCopilot 自己的 chatbot 也通过 MCP client 调用这些工具，验证“同一套工具，多个客户端”。
