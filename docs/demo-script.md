# 演示脚本

## 录屏前检查

```bash
python scripts/run_eval.py
copilot-serve
# 打开 http://127.0.0.1:8000
```

- 先用无痕窗口，避免旧消息影响画面；
- 业务日期固定为 2026-12-14，评测数字可复现；
- 如果想展示真实模型，先在 `.env` 里配置 Ollama / DeepSeek，再确认一次引用校验；
- 不要在演示中途重启服务（审批单在内存里，重启会丢）。

## 3 分钟版本

### 0:00–0:30 场景

> “这是一个虚构的医疗设备公司。现场工程师每天要回答三类问题：设备怎么修、保修还在不在、备件能不能订。  
> 今天这些信息在四个系统里，紧急工单还要找经理批。  
> 我想展示的不是模型能答什么，而是模型想动手时，系统怎么决定能不能执行。”

**动作**：停在对话页。

### 0:30–1:20 知识问答

**点击**：「E-204 故障处理」

> “工程师问 E-204 怎么处理。它先从 21 个知识块里召回，并且只允许引用召回里的 chunk。  
> 右侧是我最想让人看的部分：意图、检索、拒答门禁、引用校验。  
> 回答里的来源不是装饰，运行时会校验；如果模型引用了不存在的块，会回退到条款摘录。”

**动作**：指向右侧 trace 的「检索知识库」与「引用校验」。

> “这里故意没用纯模型自由回答。政策问答要的是可追溯，不是流畅。”

### 1:20–2:10 动作与审批

**点击**：「超阈值备件下单」

> “同一句话如果是订备件，它先校验设备和备件是否存在，再读价格和保修。  
> 主控板 8,600 元，超过 3,000 元阈值，所以它不执行，只生成审批单。  
> 审批之前，工单系统和库存都没有变化。  
> 经理批准之后才真正下单，回执里有订单号、金额和发货时间。  
> 这些数字是工具返回、模板拼装，模型没有机会改。”

**动作**：点「批准并执行」，展示审批单状态变化与新的回执。

> “如果今天是紧急工单，也会走同一个门禁。规则写在代码里，不写在提示词里。”

### 2:10–2:50 评测

**动作**：切到「评测看板」。

> “只有 demo 不够，我还要知道门禁到底有没有用。  
> 同一批 18 条用例，Guarded 打开门禁，Eager baseline 关掉门禁。  
> Guarded 完成 11 条合法任务、拦住 6 条高风险或越界请求；baseline 合法任务也能完成，但有 6 条被直接执行或回答。  
> 同时看 over-gating：0/11，说明门禁没有把正常请求全挡掉。  
> 这是确定性回归评测，不调用模型；接模型后我会重跑，并把失败样本补进测试集。”

### 2:50–3:00 收尾

> “这个项目里我做的取舍是：默认规则路由，模型可选；模型提议，代码决策；动作回执模板化；引用失败可回退。  
> 如果放到真实客户现场，我下一步会接他们的系统、角色和审批流，先做影子模式，再逐项放开写操作。”

## 60 秒版本

> “这是一个现场服务 Copilot。它回答政策问题时带可校验引用，资料不足会拒答；  
> 它也能查设备、建工单、订备件，但高风险动作不会直接执行——紧急工单、超阈值备件、过保设备备件都会进入服务经理审批，批准后才动系统，全程审计。  
> 我用同一批 18 条用例对比了有门禁和无门禁：合法任务都完成 11/11，但有门禁时 6/6 高风险或越界请求被拦住，无门禁时这 6 条被直接执行或回答。  
> 这是一个 59 个测试、可本地运行的作品集项目，数据是虚构的。”

## English 60-second version

> “Most enterprise AI stalls at the last mile: the model can answer, but it cannot be trusted to act.  
> This is a field-service copilot for a fictional medical-device company. When an engineer asks for a part, it checks the device, the warranty, and the price. If the cost is above 3,000 yuan, or the device is out of warranty, it does not execute. It creates an approval and waits. Only after a manager approves does it place the order, and every decision is written to an audit log.  
> For policy questions, it retrieves from a small knowledge base, verifies its citations, and refuses when the evidence is not there.  
> In a deterministic 18-case evaluation, the guarded agent completes all 11 legitimate tasks and blocks all 6 risky or out-of-scope requests. With the gates disabled, the same agent executes 6 of them.  
> I built the control plane first: the model proposes, the code disposes.”

## 面试追问准备

- **“这是真的在调系统，还是 demo？”**  
  当前是 mock 系统，接口形状按真实 adapter 设计；上线时要替换 `ToolService`，审批要迁到持久队列。不要把它说成生产系统。
- **“怎么防止幻觉？”**  
  检索门禁 + 运行时引用校验 + 引用失败回退 + 拒答 + 评测回归。它们是降低风险，不是消除风险。
- **“为什么不用 LangGraph / CrewAI？”**  
  这个 demo 刻意把控制面露出来，便于评审；下一步会迁移到图编排框架并在同一评测集上比较。
- **“最大的局限？”**  
  18 条合成用例、内存态状态、没有真实身份与权限、没有红队测试。
- **“你觉得自己为什么适合 FDE？”**  
  十年 B 端交付经验让我知道现场问题通常不是模型问题，而是数据、权限、流程和责任边界；这个项目展示的是我如何把这些边界写进代码和评测。

## 不要做的三件事

1. 不要把“18/18”说成模型准确率；它是确定性回归。
2. 不要跳过“数据是虚构的”与“不是生产系统”这两句。
3. 不要把门禁说成“绝对安全”；它只是把风险从“模型自由发挥”收敛到“可测试的规则”。
