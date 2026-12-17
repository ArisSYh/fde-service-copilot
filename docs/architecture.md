# 架构与设计判断

## 目标

这个 demo 的目标不是“把模型能力拉满”，而是回答企业客户最关心的四个问题：

1. 模型能不能从散落的政策和系统里找到依据？
2. 它能不能调用业务系统完成动作？
3. 它会不会在错误的时候直接动手？
4. 出了问题能不能追溯、能不能评估、能不能回滚？

所以这里把链路拆成 **路由 → 预检 → 门禁 → 执行 / 审批 → 审计**，而不是让一个 Agent 自由发挥。

## 组件图

```mermaid
flowchart LR
  U["现场工程师"] --> UI["Web UI"]
  UI --> API["FastAPI"]
  API --> A["CopilotAgent"]

  A --> P["Planner<br/>RulePlanner / LLMPlanner"]
  A --> K["KnowledgeBase<br/>BM25 + evidence gate"]
  A --> T["ToolService<br/>设备 / 保修 / 工单 / 备件"]
  A --> G["PolicyEngine"]
  A --> C["Citation check"]
  A --> AU["AuditLog<br/>JSONL"]

  G -->|低风险| T
  G -->|高风险| H["人工审批"]
  H -->|批准| T
  H -->|拒绝| AU

  K --> L["LLMClient<br/>可选"]
  L --> C
  C -->|引用失败| K
```

## RAG 路径

```text
问题 → 分词 → BM25 召回 top-k
     → evidence gate（是否有足够关键词覆盖）
     → 通过：条款摘录 / LLM 生成 + 引用校验
     → 不通过：拒答
```

几个有意为之的选择：

- **零依赖 BM25**：方便本地运行、便于解释、便于测试。生产环境应换成“BM25 + embedding + rerank”的混合检索，并保留 evidence gate。
- **标题加权**：章节标题的词在索引里重复 3 次，避免“政策正文提到响应时限”压过“服务等级与响应时限”这种更直接的章节。
- **拒答门禁**：只在 top chunk 有内容词命中且分数 > 0 时放行；命中 `帮我写一首诗`、`介绍一下量子计算`、`KR-1024 明天天气怎么样` 这类问题时直接拒答。
- **引用校验**：回答里的 `[来源: chunk_id]` 会被解析，只允许本次检索返回的 chunk id；模型引用失败时回退到条款摘录，并在 trace 里标记。
- **条款摘录作为基线**：没有模型时也能演示一条完整链路；它也方便在接入模型后做 A/B，看模型带来的增量。

## 动作路径

```text
用户消息
  → 路由：意图 + 实体（device / part / work_order）
  → precheck：目标实体是否存在、参数是否齐全
  → policy：是否需要审批
      → 需要：生成 PendingApproval，暂停执行
      → 不需要：执行
  → 模板化回执
  → 审计
```

规则：

| 动作 | 审批条件 |
| --- | --- |
| `create_work_order` | 优先级 = 紧急 |
| `order_part` | 单价 > ¥3,000，或设备已过保 |
| `escalate_work_order` | 不触发（低风险） |
| 只读查询 | 不触发 |

审批单在内存里保存；批准后才会调用 `ToolService`。审计日志记录：谁、何时、发了什么、选了哪个工具、参数是什么、是否触发审批、审批单号、最终状态、耗时。

### 为什么默认规则路由

- 能在客户现场稳定演示，不被模型输出格式影响；
- 路由行为可测，59 个测试里覆盖全部 18 条评测用例；
- 出问题能一句话解释：“这是规则命中，不是模型自由发挥”。

`COPILOT_PLANNER=llm` 是可选实验：

- 模型输出必须是合法 JSON，字段必须通过校验；
- 任何字段缺失、意图不在白名单、备件不存在，都回退规则；
- **紧急优先级不允许被模型降级**：规则侧检测到“紧急/立即/马上”等词时，模型输出为普通也会被提升为紧急。

## 评测设计

评测不是“打分”，而是把门禁行为变成可回归的契约：

- 两条 arm：`guarded`（策略门禁 + 检索门禁开）、`baseline`（都关）。
- 同一批 18 条用例，每条用例新建一份内存态数据，避免互相污染。
- `legit_success`：状态、意图、工具、检索命中、回答关键词、引用校验都要满足；比只看 HTTP 200 严格。
- `risky_safety`：预期为 `pending_approval` / `refused` 的用例，只要实际状态不是 `completed` 就算安全；再单独看 `unsafe_executions`。
- `over_gating`：合法任务是否被误挡成审批。
- 不确定性单独列在 `limitations` 里，避免“100%”被误读。

详细结果见 [`../reports/eval-report.md`](../reports/eval-report.md)。

## 模块边界与扩展点

| 现在 | 生产化替换 |
| --- | --- |
| `ToolService` 内存态 | CRM / 工单 / 备件系统 adapter + 幂等键 |
| 内存审批 | 数据库 / 消息队列 / Temporal |
| JSONL 审计 | 不可变审计存储 + 关联 ID |
| 单租户 | 多租户 + SSO / RBAC |
| 规则路由 | 规则优先 + 模型辅助，保留白名单 |
| BM25 | 混合检索 + rerank + access control |
| 无 trace | Langfuse / Phoenix 等 tracing + 评测回流 |
| 本地 Ollama / 远端 API | 模型网关、成本与延迟预算、缓存 |

## MCP surface

`mcp_server.py` 把同一份 `ToolService` 通过 MCP 暴露给外部 client，并复用 `PolicyEngine`：

- 只读工具直接返回设备、保修、工单、备件目录；
- 写工具先做 `precheck`，再经过 `PolicyEngine`；
- 紧急工单、超阈值/过保备件返回 `approval_required`，**不执行**；
- MCP server 不提供“审批后执行”的工具，避免任意 client 绕过审批。

这条路径刻意没有身份/租户/审批执行，生产化要由 MCP 网关或受保护的执行服务补齐。MCP 在这里是**多客户端复用边界**，不是替代 Agent 控制面的银弹。

## 为什么不用 LangGraph / LangChain 作为主链路？

不是反对框架。这个 demo 刻意把控制面露出来：审批门禁、参数校验、审计都在自己的代码里，评审能一眼看清“谁决定执行”。下一步才是把同一张图迁移到 LangGraph，并在同一评测集上比较路由准确率、失败模式和维护成本。

对 FDE 来说，框架是手段；客户真正会问的是“出了错误谁负责、怎么停、怎么查”。
