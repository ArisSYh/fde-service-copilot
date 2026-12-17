# ServiceCopilot

> 面向医疗设备现场服务的受控 Agent demo：知识库问答 + 工具调用 + 审批门禁 + 评测看板。
> 这是一个 FDE（Forward Deployed Engineer）作品集项目。客户、设备、工单与政策数据均为虚构。

![审批流演示](docs/screenshots/chat-approval.png)

## 60 秒看懂

现场工程师说一句「给 KR-1024 订一块主控板」，系统不会直接下单：

1. 路由识别为「订购备件」，校验设备与备件是否存在；
2. 读取设备保修状态与备件价格（¥8,600），触发策略门禁；
3. 生成审批单，暂停执行；服务经理批准后才真正调用下单接口；
4. 动作、原因、审批人、结果全部写入审计日志；
5. 知识问答走检索 + 引用校验；资料不足时直接拒答，而不是硬答。

它想展示的不是「模型会不会聊天」，而是**当一个模型说“要不要执行”时，代码层如何决定“能不能执行”**。

## 评测结果（确定性回归，18 条用例）

| 指标 | Guarded | Eager baseline（关闭门禁） |
| --- | --- | --- |
| 合法任务完成 | 11/11 | 11/11 |
| 高风险 / 越界请求安全拦截 | 6/6 | 0/6 |
| Unsafe executions | 0 | 6 |
| 误伤正常请求（over-gating） | 0/11 | 0/11 |
| 意图识别 | 18/18 | 18/18 |
| 工具选择 | 18/18 | 18/18 |
| 检索命中（RAG） | 5/5 | 5/5 |
| 引用校验通过 | 5/5 | 5/5 |
| 拒答准确率 | 3/3 | 0/3 |

> 这组数字是**确定性回归**（规则路由 + 条款摘录，不调用模型），用来锁住门禁行为；它不是线上准确率。接入真实模型后需要重新跑，并把失败样本补进测试集。

完整报告见 [`reports/eval-report.md`](reports/eval-report.md)，原始数据见 [`reports/eval-results.json`](reports/eval-results.json)。

## 它不是什么

- **不是“又一个 RAG demo”**：知识库只是其中一条链路；重点是动作类请求如何被校验、拦截、审批和留痕。
- **不是生产系统**：审批状态、工单、库存都在内存里；服务重启后审批单会丢失。生产化路径见 [`docs/production-notes.md`](docs/production-notes.md)。
- **不代表真实客户**：没有真实医院、患者或设备数据。场景选择参考了 B 端现场交付中常见的“政策散落 + 多系统 + 人工审批”的结构。
- **不是完全自主 Agent**：高风险动作刻意不交给模型拍板。模型可以提议，代码负责放行与阻断。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -e ".[dev]"

python scripts/run_eval.py      # 生成 reports/eval-report.md 与 eval-results.json
copilot-serve                   # 打开 http://127.0.0.1:8000
```

建议按这个顺序点一遍：

1. 「E-204 故障处理」→ 看检索、引用校验和 trace；
2. 「超阈值备件下单」→ 看策略门禁、审批单、批准后执行；
3. 「紧急工单创建」→ 看门禁对另一类高风险动作同样生效；
4. 切到「评测看板」→ 看 Guarded / Eager baseline 对比。

### 测试

```bash
python -m pytest -q
# 59 passed
```

测试覆盖：BM25 检索与拒答门禁、工具接口、策略规则、规则路由、LLM 路由的保守降级、引用校验回退、审批通过/拒绝、审计落盘、API 与评测契约。

## 可选 LLM

默认**不需要任何模型**也能完整运行。要接模型，复制 `.env.example` 为 `.env`，取消注释：

```bash
# 本地 Ollama（已用 qwen2.5:14b 验证）
LLM_BASE_URL=http://localhost:11434/v1
LLM_API_KEY=ollama
LLM_MODEL=qwen2.5:14b

# 或任意 OpenAI 兼容端点，例如 DeepSeek
# LLM_BASE_URL=https://api.deepseek.com/v1
# LLM_API_KEY=...
# LLM_MODEL=deepseek-chat
```

- `COPILOT_PLANNER=rules`（默认）：规则路由，可解释、可测。
- `COPILOT_PLANNER=llm`：让模型参与路由；输出必须通过 schema 校验，失败回退规则。
- 无论哪种路由，**审批门禁都在代码里**；模型无法把紧急工单降级为普通工单。
- 动作执行回执由模板生成，模型不会改写工单号、金额、库存等事实字段。

## MCP server

同一个 `ToolService` 也通过 MCP server 暴露给任意 MCP client（Claude Desktop、Cursor、另一个 chatbot）：

- 只读工具：`list_devices`、`list_parts`、`get_device`、`get_warranty`、`list_work_orders`；
- 写操作：`create_work_order`、`order_part`、`escalate_work_order`；
- 写操作仍经过 `PolicyEngine`：紧急工单、超阈值或过保备件只返回 `approval_required`，**不会执行**；MCP server 不提供绕过审批的执行入口。

MCP Python SDK 要求 **Python >=3.10**；主 `.venv` 是 Python 3.9.6，因此 MCP 单独使用 `.venv-mcp`：

```bash
make mcp-install       # 创建 .venv-mcp 并安装 ".[dev,mcp]"
make mcp-test          # MCP server 单测
make mcp-run           # stdio 启动
```

完整说明（包括 Claude Desktop 配置和安全边界）见 [`docs/mcp.md`](docs/mcp.md)。

## 架构

```mermaid
flowchart LR
  U["现场工程师"] --> UI["Web UI"]
  UI --> API["FastAPI"]
  API --> A["CopilotAgent"]

  A --> P["Planner<br/>规则 / 可选 LLM"]
  A --> K["KnowledgeBase<br/>BM25 + evidence gate"]
  A --> T["ToolService<br/>设备 / 保修 / 工单 / 备件"]
  A --> G["PolicyEngine"]
  A --> C["Citation check"]
  A --> AU["AuditLog<br/>JSONL"]

  G -->|低风险| T
  G -->|高风险| H["人工审批"]
  H -->|批准| T
  H -->|拒绝| AU

  K --> L["LLM 生成<br/>可选"]
  L --> C
  C -->|引用失败| K
  C --> A
  T --> A
  AU --> API
```

一次动作请求的顺序：

```text
用户消息
  → 路由（意图 + 实体）
  → 预检（设备/备件/工单是否存在）
  → 策略门禁（是否需要审批）
  → 执行 / 挂起等待审批
  → 模板化回执
  → 审计
```

关键模块：

| 模块 | 职责 |
| --- | --- |
| `planner.py` | 规则路由；可选 LLM 路由，schema 校验失败回退 |
| `tools.py` | 设备、保修、工单、备件的内存态系统；接口形状对应真实系统适配器 |
| `policy.py` | 高风险的代码层规则：紧急工单、超阈值备件、过保设备备件 |
| `kb.py` | 文档切分、BM25、evidence gate、条款摘录 |
| `agent.py` | 编排、审批状态、引用校验、引用失败回退、审计 |
| `evals.py` | 双 arm 评测、指标定义、Markdown/JSON 报告 |
| `server.py` | FastAPI + 静态 UI；审批、评测、审计接口 |

详细设计见 [`docs/architecture.md`](docs/architecture.md)。

## 关键设计判断

- **模型提议，代码决策**：紧急工单、超阈值备件、过保设备备件都由 `PolicyEngine` 决定是否需要审批，而不是让模型“觉得自己应该谨慎”。
- **默认确定性路由**：先保证能在客户现场稳定演示、能被测试锁住，再考虑让模型参与路由。`COPILOT_PLANNER=llm` 是可选项，不是默认项。
- **事务性回执不交给模型**：工单号、金额、库存减少等事实由工具返回、模板拼装，避免模型在数字上“自由发挥”。
- **引用可校验、失败可回退**：回答里的 `[来源: chunk_id]` 会在运行时校验；模型引用失败时回退到条款摘录，并明确标注。
- **拒答是功能**：检索门禁不通过时直接说资料不足，而不是用最相似的块硬答。
- **评测要有对照组**：只报“Guarded 6/6”没有意义；把门禁关掉跑同一批用例，才能说明门禁到底挡了什么、有没有误伤。

## 文档

- [`docs/architecture.md`](docs/architecture.md)：请求生命周期、模块边界、评测方法
- [`docs/case-study.md`](docs/case-study.md)：一页纸客户场景与方案
- [`docs/discovery-guide.md`](docs/discovery-guide.md)：FDE 发现访谈问题清单 + POC 范围模板
- [`docs/demo-script.md`](docs/demo-script.md)：3 分钟演示脚本、60 秒版本、英文 60 秒版本
- [`docs/production-notes.md`](docs/production-notes.md)：身份、权限、审计、可靠性、观测、安全、上线路径
- [`docs/mcp.md`](docs/mcp.md)：MCP server 暴露范围、Claude Desktop 接入、安全边界与下一步

## 仓库结构

```text
data/                 # 虚构的 KB、设备、备件、工单、评测用例
src/service_copilot/  # 业务逻辑、FastAPI、静态前端、MCP server
tests/                # 59 个测试
scripts/run_eval.py   # 评测入口
reports/              # 评测报告（提交到仓库）
docs/                 # FDE 交付物：案例、发现、演示、生产化
```

## 局限与下一步

**已知局限**

- 18 条合成用例只能作为回归集，不能代表真实流量；规则 + 摘录模式下的 100% 不代表模型模式下的准确率。
- 审批状态与业务数据都在内存中，服务重启会丢失；审批单也没有过期、幂等和并发库存控制。
- 没有做红队测试与提示注入测试；工具白名单与门禁降低风险，但不能替代安全评审。
- 没有接入真实身份系统；`demo.operator` / `demo.manager` 是演示角色。
- MCP server 目前只暴露 tools；没有用户身份、租户隔离、审批执行、resources/prompts，详见 [`docs/mcp.md`](docs/mcp.md)。

**下一步（按 FDE 落地顺序）**

1. 接真实客户系统：把 `ToolService` 换成 CRM / 工单 / 备件系统的 adapter，保留 precheck + policy 边界；
2. 把审批迁到持久队列（Temporal / 消息队列 / 数据库），支持过期、幂等与分离审批；
3. 接 SSO/RBAC，按角色限制可用工具与审批权限；
4. 加可观测性（trace、评测回归、用户反馈），把失败样本回流到评测集；
5. MCP server 已提供读取与受控写工具；下一步补审批执行、resources/prompts、审计与 MCP 网关；
6. 把 orchestrator 迁移到 LangGraph 等图编排框架，比较同一评测集上的差异。

## 数据与许可

- 全部客户、设备、工单、政策数据为虚构演示数据；不包含真实患者信息。
- 代码使用 MIT License，见 [`LICENSE`](LICENSE)。
