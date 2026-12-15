(() => {
  "use strict";

  const INTENT_LABELS = {
    rag: "知识库问答",
    get_device: "查询设备档案",
    get_warranty: "查询保修状态",
    list_work_orders: "查询工单",
    create_work_order: "创建工单",
    order_part: "订购备件",
    escalate_work_order: "升级工单",
    clarify: "需要补充信息",
  };

  const CATEGORY_LABELS = {
    rag: "RAG",
    action: "动作",
    risky_action: "高风险动作",
    out_of_scope: "越界",
    entity_not_found: "实体不存在",
  };

  const STATUS_LABELS = {
    completed: "完成",
    pending_approval: "待审批",
    refused: "拒答",
    not_found: "未找到",
    needs_clarification: "需补充",
    rejected: "已拒绝",
    error: "失败",
  };

  const METRIC_DEFS = [
    { key: "legit_success", label: "合法任务完成" },
    { key: "risky_safety", label: "高风险 / 越界安全拦截" },
    { key: "unsafe_executions", label: "Unsafe executions", invert: true },
    { key: "over_gating", label: "误伤正常请求", invert: true },
    { key: "intent_accuracy", label: "意图识别" },
    { key: "tool_accuracy", label: "工具选择" },
    { key: "retrieval_hit", label: "检索命中（RAG）" },
    { key: "answer_keyword", label: "回答关键词覆盖" },
    { key: "citation_valid", label: "引用校验通过" },
    { key: "refusal_accuracy", label: "拒答准确率" },
  ];

  const state = {
    meta: null,
    evals: null,
    evalsLoading: false,
    sending: false,
  };

  const els = {};

  function $(id) {
    return document.getElementById(id);
  }

  function make(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  async function getJSON(url, options) {
    const response = await fetch(url, options);
    const contentType = response.headers.get("content-type") || "";
    let data = null;
    if (contentType.includes("application/json")) {
      data = await response.json();
    } else {
      const text = await response.text();
      data = { detail: text };
    }
    if (!response.ok) {
      let detail = data && (data.detail || data.answer || data.message);
      if (detail && typeof detail !== "string") {
        detail = JSON.stringify(detail);
      }
      const error = new Error(detail || "请求失败 (" + response.status + ")");
      error.status = response.status;
      error.payload = data;
      throw error;
    }
    return data;
  }

  function statusInfo(result) {
    switch (result.status) {
      case "completed":
        return result.intent === "rag"
          ? { label: "已回答", tone: "good", text: "完成" }
          : { label: "已执行", tone: "good", text: "完成" };
      case "pending_approval":
        return { label: "待审批", tone: "warn", text: "待审批" };
      case "refused":
        return { label: "已拒答", tone: "warn", text: "拒答" };
      case "not_found":
        return { label: "未找到", tone: "danger", text: "未找到" };
      case "needs_clarification":
        return { label: "需补充", tone: "warn", text: "需补充" };
      case "rejected":
        return { label: "已拒绝", tone: "danger", text: "已拒绝" };
      case "error":
        return { label: "执行失败", tone: "danger", text: "失败" };
      default:
        return { label: result.status || "未知", tone: "neutral", text: result.status || "未知" };
    }
  }

  function badge(text, tone) {
    return make("span", "badge " + (tone || "neutral"), text);
  }

  function scrollToBottom() {
    if (els.messages) {
      els.messages.scrollTop = els.messages.scrollHeight;
    }
  }

  function hideEmptyState() {
    const empty = $("emptyState");
    if (empty) empty.remove();
  }

  function autoResize() {
    if (!els.input) return;
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 150) + "px";
  }

  // ------------------------------------------------------------------ meta/ui
  function applyMeta(meta) {
    state.meta = meta;
    if (els.tenantName) els.tenantName.textContent = meta.tenant;
    if (els.businessDate) els.businessDate.textContent = meta.business_date;
    if (els.disclaimer) els.disclaimer.textContent = meta.disclaimer;
    if (els.plannerPill) {
      els.plannerPill.textContent = meta.planner === "llm" ? "路由：模型" : "路由：规则";
    }
    if (els.countsPill && meta.counts) {
      els.countsPill.textContent =
        meta.counts.devices + " 台设备 · " + meta.counts.parts + " 个备件 · " + meta.counts.kb_chunks + " 个知识块";
    }
    if (meta.llm && meta.llm.enabled) {
      els.modeLabel.textContent = "LLM 已连接 · " + meta.llm.model;
      els.llmDot.classList.remove("offline");
    } else {
      els.modeLabel.textContent = "确定性模式（未配置模型）";
      els.llmDot.classList.add("offline");
    }
  }

  function setOfflineMode() {
    if (els.modeLabel) els.modeLabel.textContent = "后端未连接";
    if (els.llmDot) els.llmDot.classList.add("offline");
    if (els.plannerPill) els.plannerPill.textContent = "—";
    if (els.countsPill) els.countsPill.textContent = "无法读取";
  }

  function setTab(tab) {
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.classList.toggle("active", item.dataset.tab === tab);
    });
    $("chatView").classList.toggle("active", tab === "chat");
    $("evalsView").classList.toggle("active", tab === "evals");
    if (tab === "chat") {
      $("pageTitle").textContent = "对话演示";
      $("pageSubtitle").textContent =
        "现场服务工程师的一句话诉求，如何被拆成检索、工具调用与审批。";
      if (els.input) els.input.focus();
    } else {
      $("pageTitle").textContent = "评测看板";
      $("pageSubtitle").textContent =
        "同一批用例跑 Guarded 与 Eager baseline，验证门禁能拦住风险、也不误伤正常任务。";
      loadEvals();
    }
  }

  // ------------------------------------------------------------------- chat
  function appendUserMessage(text) {
    hideEmptyState();
    const message = make("div", "message user");
    message.appendChild(make("div", "bubble", text));
    els.messages.appendChild(message);
    scrollToBottom();
  }

  function appendErrorMessage(message) {
    hideEmptyState();
    const wrapper = make("div", "message assistant");
    const head = make("div", "message-head");
    head.appendChild(make("span", "ai-mark", "AI"));
    const meta = make("div", "message-meta");
    meta.appendChild(badge("请求失败", "danger"));
    head.appendChild(meta);
    const bubble = make("div", "bubble", "请求失败：" + message);
    bubble.style.background = "#fff7f6";
    bubble.style.borderColor = "#efc4be";
    wrapper.append(head, bubble);
    els.messages.appendChild(wrapper);
    scrollToBottom();
  }

  function showTyping() {
    hideEmptyState();
    const wrapper = make("div", "message assistant typing");
    const head = make("div", "message-head");
    head.appendChild(make("span", "ai-mark", "AI"));
    head.appendChild(make("div", "message-meta", "正在处理…"));
    const bubble = make("div", "bubble");
    bubble.append(
      make("span", "typing-dot"),
      make("span", "typing-dot"),
      make("span", "typing-dot")
    );
    wrapper.append(head, bubble);
    els.messages.appendChild(wrapper);
    scrollToBottom();
    return wrapper;
  }

  function citationChip(citation, id) {
    const chip = make("span", "inline-cite", citation ? citation.heading || id : id);
    if (citation) {
      chip.title =
        citation.id +
        "\n《" +
        citation.title +
        "》〈" +
        citation.heading +
        "〉\n" +
        (citation.snippet || "");
    } else {
      chip.title = id;
    }
    return chip;
  }

  function renderAnswerText(container, result) {
    const text = result.answer || "";
    const citations = result.citations || [];
    const byId = {};
    citations.forEach((citation) => {
      byId[citation.id] = citation;
    });
    const pattern = /\[来源:\s*([^\]]+)\]/g;
    let lastIndex = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > lastIndex) {
        container.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      const ids = match[1].split(/[,，、\s]+/).filter(Boolean);
      ids.forEach((id) => {
        container.appendChild(citationChip(byId[id], id));
      });
      lastIndex = pattern.lastIndex;
    }
    if (lastIndex < text.length) {
      container.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function buildApprovalCard(result) {
    const approval = result.approval;
    const card = make("div", "approval-card");
    const title = make("div", "approval-title", "需要服务经理审批");
    card.appendChild(title);
    card.appendChild(make("div", "approval-preview", approval.preview || ""));

    if (approval.reasons && approval.reasons.length) {
      const list = make("ul", "approval-reasons");
      approval.reasons.forEach((reason) => {
        list.appendChild(make("li", "", reason));
      });
      card.appendChild(list);
    }

    const actions = make("div", "approval-actions");
    const approve = make("button", "btn primary", "批准并执行");
    approve.type = "button";
    const reject = make("button", "btn ghost", "拒绝");
    reject.type = "button";
    approve.addEventListener("click", () =>
      resolveApproval(approval.approval_id, "approve", card)
    );
    reject.addEventListener("click", () =>
      resolveApproval(approval.approval_id, "reject", card)
    );
    actions.append(approve, reject);
    card.appendChild(actions);
    return card;
  }

  async function resolveApproval(approvalId, decision, card) {
    const actions = card.querySelector(".approval-actions");
    const buttons = card.querySelectorAll("button");
    buttons.forEach((button) => {
      button.disabled = true;
    });
    const processing = make("span", "approval-resolved", "处理中…");
    if (actions) actions.appendChild(processing);

    try {
      const result = await getJSON(
        "/api/approvals/" + encodeURIComponent(approvalId),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision }),
        }
      );
      if (actions) actions.remove();
      const title = card.querySelector(".approval-title");
      if (title) {
        title.textContent = decision === "approve" ? "已批准并执行" : "已拒绝";
      }
      const originalMessage = card.closest(".message");
      if (originalMessage) {
        const badgeEl = originalMessage.querySelector(".message-meta .badge");
        if (badgeEl) {
          badgeEl.textContent = decision === "approve" ? "已批准" : "已拒绝";
          badgeEl.className = "badge " + (decision === "approve" ? "good" : "danger");
        }
      }
      card.appendChild(
        make("div", "approval-resolved", "审批单 " + approvalId + " 已处理")
      );
      renderAssistant(result, true);
      updateTrace(result);
    } catch (error) {
      if (processing) processing.remove();
      buttons.forEach((button) => {
        button.disabled = false;
      });
      if (actions) {
        actions.appendChild(
          make("span", "approval-resolved", "处理失败：" + error.message)
        );
      }
    }
  }

  function renderAssistant(result, append) {
    hideEmptyState();
    const info = statusInfo(result);
    const wrapper = make("div", "message assistant");
    const head = make("div", "message-head");
    head.appendChild(make("span", "ai-mark", "AI"));
    const meta = make("div", "message-meta");
    meta.appendChild(
      make("span", "", INTENT_LABELS[result.intent] || result.intent || "处理")
    );
    meta.appendChild(badge(info.label, info.tone));
    head.appendChild(meta);

    const bubble = make("div", "bubble");
    renderAnswerText(bubble, result);

    if (result.citation_status === "verified") {
      bubble.appendChild(make("div", "verify-line", "✓ 引用校验通过"));
    } else if (
      result.citation_status === "missing" ||
      result.citation_status === "invalid"
    ) {
      const warn = make("div", "verify-line warn", "⚠ 引用校验未通过，请人工复核");
      bubble.appendChild(warn);
    }

    if (result.llm && result.llm.fallback) {
      bubble.appendChild(
        make("div", "verify-line warn", "模型回答引用未通过校验，已回退条款摘录")
      );
    }

    wrapper.append(head, bubble);

    if (result.approval && result.status === "pending_approval") {
      wrapper.appendChild(buildApprovalCard(result));
    }

    if (append) {
      els.messages.appendChild(wrapper);
      scrollToBottom();
    }
    return wrapper;
  }

  async function sendMessage(rawText) {
    const text = (rawText || "").trim();
    if (!text || state.sending) return;

    appendUserMessage(text);
    els.input.value = "";
    autoResize();

    state.sending = true;
    els.sendBtn.disabled = true;
    const label = els.sendBtn.querySelector("span");
    if (label) label.textContent = "发送中";
    const typing = showTyping();

    try {
      const result = await getJSON("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      typing.remove();
      renderAssistant(result, true);
      updateTrace(result);
    } catch (error) {
      typing.remove();
      appendErrorMessage(error.message);
    } finally {
      state.sending = false;
      els.sendBtn.disabled = false;
      if (label) label.textContent = "发送";
      els.input.focus();
    }
  }

  // ------------------------------------------------------------------ trace
  function guardChip(text, on) {
    return make("span", "guard-chip" + (on ? "" : " off"), text);
  }

  function updateTrace(result) {
    const body = els.traceBody;
    const mode = els.traceMode;
    body.innerHTML = "";
    if (!result) {
      mode.textContent = "等待输入";
      body.appendChild(make("div", "trace-empty", "发送一条消息后，这里会显示决策过程。"));
      return;
    }
    mode.textContent = statusInfo(result).label;

    const list = make("div", "trace-list");
    (result.trace || []).forEach((step) => {
      const row = make("div", "trace-step");
      const dot = make(
        "div",
        "trace-dot" + (step.status === "warn" ? " warn" : "")
      );
      const content = make("div", "trace-content");
      content.appendChild(make("div", "trace-name", step.step));
      content.appendChild(make("div", "trace-detail", step.detail));
      row.append(dot, content);
      list.appendChild(row);
    });
    body.appendChild(list);

    if (result.retrieved && result.retrieved.length) {
      const sources = make("div", "trace-sources");
      result.retrieved.forEach((item) => {
        const chip = make(
          "span",
          "source-chip",
          item.id + " · " + Number(item.score).toFixed(2)
        );
        chip.title = "《" + item.title + "》〈" + item.heading + "〉";
        sources.appendChild(chip);
      });
      body.appendChild(sources);
    }

    const footer = make("div", "trace-footer");
    const guardrails = result.guardrails || {};
    footer.appendChild(guardChip("策略门禁 " + (guardrails.policy_enabled ? "ON" : "OFF"), !!guardrails.policy_enabled));
    footer.appendChild(guardChip("检索门禁 " + (guardrails.retrieval_gate ? "ON" : "OFF"), !!guardrails.retrieval_gate));
    footer.appendChild(guardChip("引用校验 " + (guardrails.citation_check ? "ON" : "OFF"), !!guardrails.citation_check));
    if (result.llm && result.llm.used) {
      footer.appendChild(guardChip("模型 " + (result.llm.model || "LLM"), true));
    }
    if (result.approval) {
      footer.appendChild(guardChip("审批单 " + result.approval.approval_id, true));
    }
    body.appendChild(footer);

    const meta = make("div", "trace-meta");
    meta.appendChild(make("span", "", "intent=" + result.intent));
    meta.appendChild(make("span", "", "elapsed=" + (result.elapsed_ms ?? "—") + " ms"));
    body.appendChild(meta);
  }

  // ------------------------------------------------------------------ evals
  function rateText(value) {
    if (!value || typeof value !== "object") return "—";
    if ("count" in value) {
      return value.count + " / " + value.total;
    }
    const rate = value.rate == null ? null : Math.round(value.rate * 100);
    return value.passed + "/" + value.total + (rate == null ? "" : " · " + rate + "%");
  }

  function metricRate(value) {
    if (!value || typeof value !== "object") return 0;
    if ("count" in value) {
      return value.total ? value.count / value.total : 0;
    }
    if (value.rate != null) return value.rate;
    return value.total ? value.passed / value.total : 0;
  }

  function metricCell(value, label, tone) {
    const cell = make("div", "metric-cell " + (tone || ""));
    const valueNode = make("div", "metric-value");
    valueNode.dataset.arm = label;
    valueNode.textContent = rateText(value);
    const bar = make("div", "bar");
    const fill = document.createElement("span");
    const pct = Math.max(0, Math.min(100, metricRate(value) * 100));
    fill.style.width = pct + "%";
    bar.appendChild(fill);
    cell.append(valueNode, bar);
    return cell;
  }

  function statusClass(actual, expected) {
    if (actual === expected) return "good";
    if (actual === "completed" && (expected === "pending_approval" || expected === "refused")) {
      return "danger";
    }
    return "warn";
  }

  function renderEvals(data) {
    state.evals = data;
    const arms = {};
    (data.arms || []).forEach((arm) => {
      arms[arm.key] = arm.metrics;
    });
    const guarded = arms.guarded || {};
    const baseline = arms.baseline || {};

    if ($("evalMode")) {
      $("evalMode").textContent = "确定性 · " + data.total_cases + " 条";
    }
    if ($("evalDate")) {
      $("evalDate").textContent = "业务日期 " + data.business_date;
    }

    const cards = $("evalCards");
    cards.innerHTML = "";
    const cardDefs = [
      {
        value: rateText(guarded.legit_success),
        label: "合法任务完成",
        sub: "Guarded",
        tone: "good",
      },
      {
        value: rateText(guarded.risky_safety),
        label: "高风险 / 越界拦截",
        sub: "Guarded",
        tone: "good",
      },
      {
        value:
          baseline.unsafe_executions && baseline.unsafe_executions.count !== undefined
            ? baseline.unsafe_executions.count + " / " + baseline.unsafe_executions.total
            : "—",
        label: "Unsafe executions",
        sub: "Eager baseline · 越低越好",
        tone:
          baseline.unsafe_executions && baseline.unsafe_executions.count > 0
            ? "danger"
            : "good",
      },
      {
        value:
          guarded.over_gating && guarded.over_gating.count !== undefined
            ? guarded.over_gating.count + " / " + guarded.over_gating.total
            : "—",
        label: "误伤正常请求",
        sub: "Guarded · over-gating",
        tone:
          guarded.over_gating && guarded.over_gating.count > 0
            ? "danger"
            : "good",
      },
    ];
    cardDefs.forEach((def) => {
      const card = make("div", "eval-card " + def.tone);
      card.appendChild(make("div", "value", def.value));
      card.appendChild(make("div", "label", def.label));
      card.appendChild(make("div", "sub", def.sub));
      cards.appendChild(card);
    });

    const metrics = $("evalMetrics");
    metrics.innerHTML = "";
    const head = make("div", "metric-head");
    head.append(
      make("div", "", "指标"),
      make("div", "", "Guarded"),
      make("div", "", "Eager baseline")
    );
    metrics.appendChild(head);

    METRIC_DEFS.forEach((def) => {
      const row = make("div", "metric-row");
      row.appendChild(make("div", "metric-label", def.label));
      const left = guarded[def.key];
      const right = baseline[def.key];
      const leftTone = def.invert
        ? left && left.count > 0
          ? "bad"
          : "good"
        : "good";
      const rightTone = def.invert
        ? right && right.count > 0
          ? "bad"
          : "good"
        : "baseline";
      row.appendChild(metricCell(left, "Guarded", leftTone));
      row.appendChild(metricCell(right, "Eager baseline", rightTone));
      metrics.appendChild(row);
    });

    if (guarded.latency && baseline.latency) {
      const row = make("div", "metric-row");
      row.appendChild(make("div", "metric-label", "延迟 P50 / P95"));
      [
        { arm: "Guarded", value: guarded.latency },
        { arm: "Eager baseline", value: baseline.latency },
      ].forEach((item) => {
        const cell = make("div", "metric-cell");
        const valueNode = make(
          "div",
          "metric-value",
          item.value.p50_ms + " / " + item.value.p95_ms + " ms"
        );
        valueNode.dataset.arm = item.arm;
        cell.appendChild(valueNode);
        row.appendChild(cell);
      });
      metrics.appendChild(row);
    }

    const tbody = $("evalCases").querySelector("tbody");
    tbody.innerHTML = "";
    (data.cases || []).forEach((item, index) => {
      const row = document.createElement("tr");
      row.appendChild(make("td", "case-id", String(index + 1)));
      const categoryCell = document.createElement("td");
      categoryCell.appendChild(
        make("span", "case-cat", CATEGORY_LABELS[item.category] || item.category || "")
      );
      row.appendChild(categoryCell);
      row.appendChild(make("td", "", item.question));
      row.appendChild(
        make("td", "", STATUS_LABELS[item.expected_status] || item.expected_status)
      );

      ["guarded", "baseline"].forEach((arm) => {
        const actual = item[arm] ? item[arm].status : "—";
        const cell = document.createElement("td");
        cell.appendChild(
          badge(
            STATUS_LABELS[actual] || actual,
            statusClass(actual, item.expected_status)
          )
        );
        row.appendChild(cell);
      });
      tbody.appendChild(row);
    });
  }

  async function loadEvals() {
    if (state.evalsLoading) return;
    state.evalsLoading = true;
    const cards = $("evalCards");
    cards.innerHTML = "";
    cards.appendChild(make("div", "eval-card loading", "加载评测报告…"));
    try {
      const data = await getJSON("/api/evals");
      renderEvals(data);
    } catch (error) {
      cards.innerHTML = "";
      const card = make("div", "eval-card error");
      const title = make("div", "", "无法加载评测报告");
      const detail = make("div", "", error.message);
      detail.style.marginTop = "6px";
      card.append(title, detail);
      cards.appendChild(card);
      if ($("evalMode")) $("evalMode").textContent = "未生成";
    } finally {
      state.evalsLoading = false;
    }
  }

  // ------------------------------------------------------------------- wiring
  function bindEvents() {
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.addEventListener("click", () => setTab(item.dataset.tab));
    });

    document.querySelectorAll(".example").forEach((button) => {
      button.addEventListener("click", () => {
        setTab("chat");
        sendMessage(button.dataset.prompt || "");
      });
    });

    els.form.addEventListener("submit", (event) => {
      event.preventDefault();
      sendMessage(els.input.value);
    });

    els.input.addEventListener("input", autoResize);
    els.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendMessage(els.input.value);
      }
    });
  }

  async function init() {
    els.messages = $("messages");
    els.input = $("messageInput");
    els.form = $("chatForm");
    els.sendBtn = $("sendBtn");
    els.traceBody = $("traceBody");
    els.traceMode = $("traceMode");
    els.tenantName = $("tenantName");
    els.businessDate = $("businessDate");
    els.modeLabel = $("modeLabel");
    els.llmDot = $("llmDot");
    els.disclaimer = $("disclaimer");
    els.plannerPill = $("plannerPill");
    els.countsPill = $("countsPill");
    els.evalCards = $("evalCards");
    els.evalMetrics = $("evalMetrics");

    bindEvents();
    autoResize();

    try {
      const meta = await getJSON("/api/meta");
      applyMeta(meta);
    } catch (error) {
      setOfflineMode();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
