const ws = new WebSocket(`ws://${location.host}/ws`);

const chatLog = document.getElementById("chat-log");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");
const urlInput = document.getElementById("url-input");
const screenshot = document.getElementById("screenshot");
const artifacts = document.getElementById("artifacts");
const actionLog = document.getElementById("action-log");
const planEditor = document.getElementById("plan-editor");
const metricRt = document.getElementById("metric-rt");
const metricTokens = document.getElementById("metric-tokens");
const statusPill = document.getElementById("status-pill");
const llmProvider = document.getElementById("llm-provider");

const exploreBtn = document.getElementById("explore-btn");
const designBtn = document.getElementById("design-btn");
const implementBtn = document.getElementById("implement-btn");
const verifyBtn = document.getElementById("verify-btn");
const resetBtn = document.getElementById("reset-btn");
const savePlanBtn = document.getElementById("save-plan-btn");

const controlButtons = [exploreBtn, designBtn, implementBtn, verifyBtn, resetBtn];

let sessionId = null;
let lastKnownTokens = 0; // Track last known token count to prevent reset to 0

function appendMessage(role, text) {
  const el = document.createElement("div");
  el.className = `chat-entry ${role}`;
  el.textContent = text;
  chatLog.appendChild(el);
  chatLog.scrollTop = chatLog.scrollHeight;
}

function showTyping() {
  const el = document.createElement("div");
  el.className = "chat-entry agent typing";
  el.id = "typing-indicator";
  el.textContent = "Thinking...";
  chatLog.appendChild(el);
  chatLog.scrollTop = chatLog.scrollHeight;
}

function hideTyping() {
  const el = document.getElementById("typing-indicator");
  if (el) el.remove();
}

function setBusy(text = "Working...") {
  statusPill.textContent = text;
  statusPill.classList.add("busy");
  controlButtons.forEach((btn) => (btn.disabled = true));
}

function setIdle(text = "Idle") {
  statusPill.textContent = text;
  statusPill.classList.remove("busy");
  controlButtons.forEach((btn) => (btn.disabled = false));
}

function appendAction(line) {
  actionLog.textContent += (actionLog.textContent === "Ready..." ? "" : "\n") + line;
  if (actionLog.textContent.startsWith("Ready...")) {
    actionLog.textContent = actionLog.textContent.replace("Ready...\n", "");
  }
  actionLog.scrollTop = actionLog.scrollHeight;
}

function updateMetrics(m) {
  if (!m) return;
  
  // Debug: log metrics to console
  console.log("Metrics received:", m);
  
  const avgRt = m.avg_response_time_ms != null ? m.avg_response_time_ms.toFixed(0) : "—";
  
  // Find most recent run with tokens > 0
  let tokDisplay = lastKnownTokens; // Start with last known value
  if (m.recent && m.recent.length > 0) {
    console.log("Recent runs:", m.recent);
    // Search backwards for first run with tokens
    for (let i = m.recent.length - 1; i >= 0; i--) {
      const run = m.recent[i];
      if (run && run.tokens_total && run.tokens_total > 0) {
        tokDisplay = run.tokens_total;
        lastKnownTokens = tokDisplay; // Remember this value
        console.log("Found tokens:", tokDisplay, "from run:", run);
        break;
      }
    }
  }
  
  console.log("Updating UI - Tokens:", tokDisplay);
  metricRt.textContent = `Avg RT: ${avgRt} ms`;
  metricTokens.textContent = `Tokens: ${tokDisplay}`;
  console.log("metricTokens element:", metricTokens, "New text:", metricTokens.textContent);
}

function setScreenshot(url) {
  if (!url) return;
  screenshot.innerHTML = "";
  const img = document.createElement("img");
  const sep = url.includes("?") ? "&" : "?";
  img.src = `${url}${sep}t=${Date.now()}`;
  img.alt = "Page screenshot";
  img.style.maxWidth = "100%";
  img.style.borderRadius = "8px";
  screenshot.appendChild(img);
}

function updateArtifacts(output) {
  if (!output) {
    artifacts.textContent = "No artifacts yet.";
    return;
  }
  
  const lines = [];
  if (output.url) lines.push(`URL: ${output.url}`);
  if (output.title) lines.push(`Title: ${output.title}`);
  if (output.elements) lines.push(`Elements: ${output.elements.length}`);
  
  // Show locator catalog summary
  if (output.locator_catalog) {
    const cat = output.locator_catalog;
    lines.push(`\nLocator Confidence:`);
    lines.push(`  High: ${cat.high_confidence_count}`);
    lines.push(`  Medium: ${cat.medium_confidence_count}`);
    lines.push(`  Low: ${cat.low_confidence_count}`);
  }
  
  // Show discovered flows
  if (output.flows) {
    if (output.flows.forms && output.flows.forms.length > 0) {
      lines.push(`\nForms Discovered: ${output.flows.forms.length}`);
    }
    if (output.flows.navigation && output.flows.navigation.length > 0) {
      lines.push(`Navigation Areas: ${output.flows.navigation.length}`);
    }
  }
  
  // Show test plan with coverage
  if (output.cases) {
    lines.push(`\nTest Cases: ${output.cases.length}`);
  }
  
  if (output.coverage) {
    const cov = output.coverage;
    lines.push(`\nCoverage Analysis:`);
    lines.push(`  Total Elements: ${cov.total_elements}`);
    lines.push(`  Covered: ${cov.covered_count} (${cov.coverage_percentage}%)`);
    lines.push(`  Uncovered: ${cov.uncovered_count}`);
    if (cov.uncovered_by_type && Object.keys(cov.uncovered_by_type).length > 0) {
      lines.push(`  Uncovered by type:`);
      for (const [type, elems] of Object.entries(cov.uncovered_by_type)) {
        lines.push(`    ${type}: ${elems.length}`);
      }
    }
  }
  
  if (output.generated_test_file) lines.push(`\nGenerated: ${output.generated_test_file}`);
  if (output.status) lines.push(`\nVerification Status: ${output.status}`);
  if (output.artifacts_dir) lines.push(`Artifacts: ${output.artifacts_dir}`);
  
  artifacts.textContent = lines.length > 0 ? lines.join("\n") : "No artifacts yet.";
}


ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  
  if (msg.type === "session") {
    sessionId = msg.session_id;
    appendMessage("agent", `Session ready: ${sessionId}`);
    // Request session info to get LLM provider
    ws.send(JSON.stringify({ type: "get_session_info" }));
    return;
  }
  
  if (msg.type === "session_info") {
    const provider = msg.llm_provider || "unknown";
    const model = msg.llm_model || "";
    llmProvider.textContent = `LLM: ${provider}${model ? ` (${model})` : ""}`;
    llmProvider.title = provider === "mock" ? "Using offline mock provider (no LLM)" : `Provider: ${provider}, Model: ${model}`;
    return;
  }
  
  if (msg.type === "event") {
    if (msg.event === "action") appendAction(msg.message);
    if (msg.event === "metrics") updateMetrics(msg.metrics);
    if (msg.event === "screenshot") setScreenshot(msg.url);
    return;
  }
  
  if (msg.type === "assistant") {
    hideTyping();
    appendMessage("agent", msg.message || "");
    if (msg.output) updateArtifacts(msg.output);
    if (msg.plan_json) {
      planEditor.value = JSON.stringify(msg.plan_json, null, 2);
    }
    if (msg.metrics) updateMetrics(msg.metrics);
    setIdle();
  }
  
  if (msg.type === "error") {
    hideTyping();
    appendMessage("agent", `Error: ${msg.message}`);
    setIdle();
  }
};

function sendCommand(command, payload = {}) {
  actionLog.textContent = "Ready...";
  ws.send(JSON.stringify({ type: "command", command, ...payload }));
}

function sendChat(text) {
  ws.send(JSON.stringify({ type: "chat", text }));
}

chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = chatInput.value.trim();
  if (!text) return;
  appendMessage("user", text);
  chatInput.value = "";
  showTyping();
  setBusy("Chatting...");
  sendChat(text);
});

exploreBtn.addEventListener("click", () => {
  const url = urlInput.value.trim();
  if (!url) {
    appendMessage("agent", "Enter a URL first.");
    return;
  }
  appendMessage("user", `Explore ${url}`);
  showTyping();
  setBusy("Exploring...");
  sendCommand("explore", { url });
});

designBtn.addEventListener("click", () => {
  appendMessage("user", "Design tests");
  showTyping();
  setBusy("Designing tests...");
  sendCommand("design");
});

implementBtn.addEventListener("click", () => {
  appendMessage("user", "Implement (generate code)");
  showTyping();
  setBusy("Generating code...");
  sendCommand("implement");
});

verifyBtn.addEventListener("click", () => {
  appendMessage("user", "Verify");
  showTyping();
  setBusy("Verifying...");
  sendCommand("verify");
});

resetBtn.addEventListener("click", () => {
  appendMessage("user", "Reset");
  setBusy("Resetting...");
  sendCommand("reset");
  planEditor.value = "";
  screenshot.innerHTML = "Waiting for exploration...";
  artifacts.textContent = "No artifacts yet.";
  actionLog.textContent = "Ready...";
});

savePlanBtn.addEventListener("click", () => {
  try {
    const json = JSON.parse(planEditor.value);
    appendMessage("user", "Updated plan");
    sendCommand("set_plan", { plan_json: json });
  } catch (e) {
    appendMessage("agent", "Plan JSON is invalid; fix it and try again.");
  }
});

appendMessage("agent", "Session initializing. Paste a URL and click Explore to begin.");
