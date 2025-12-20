const ws = new WebSocket(`ws://${location.host}/ws`);

const chatLog = document.getElementById("chat-log");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");
const urlInput = document.getElementById("url-input");
const screenshot = document.getElementById("screenshot");
const artifacts = document.getElementById("artifacts");
const actionLog = document.getElementById("action-log");
const metricRt = document.getElementById("metric-rt");
const metricTokens = document.getElementById("metric-tokens");
const statusPill = document.getElementById("status-pill");
const llmProvider = document.getElementById("llm-provider");

const exploreBtn = document.getElementById("explore-btn");
const designBtn = document.getElementById("design-btn");
const implementBtn = document.getElementById("implement-btn");
const verifyBtn = document.getElementById("verify-btn");
const resetBtn = document.getElementById("reset-btn");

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
  
  // Show coverage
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

function renderTestPlan(plan) {
  if (!plan || !plan.cases || plan.cases.length === 0) return;
  
  const container = document.createElement("div");
  container.className = "test-plan-container";
  
  const header = document.createElement("div");
  header.className = "test-plan-header";
  header.innerHTML = `<h3>Proposed test cases</h3>`;
  container.appendChild(header);
  
  plan.cases.forEach((testCase, index) => {
    const caseDiv = document.createElement("div");
    caseDiv.className = "test-case";
    
    const titleBar = document.createElement("div");
    titleBar.className = "test-case-title";
    titleBar.innerHTML = `<span class="expand-icon">▸</span> ${testCase.name || `Test Case ${index + 1}`}`;
    
    const detailsDiv = document.createElement("div");
    detailsDiv.className = "test-case-details";
    detailsDiv.style.display = "none";
    
    // Build description
    if (testCase.description) {
      const desc = document.createElement("p");
      desc.textContent = testCase.description;
      desc.className = "test-case-description";
      detailsDiv.appendChild(desc);
    }
    
    // Show priority and tags
    if (testCase.priority || testCase.tags) {
      const meta = document.createElement("div");
      meta.className = "test-case-meta";
      if (testCase.priority) meta.innerHTML += `Priority: ${testCase.priority}`;
      if (testCase.tags && testCase.tags.length > 0) {
        meta.innerHTML += ` | Tags: ${testCase.tags.join(", ")}`;
      }
      detailsDiv.appendChild(meta);
    }
    
    // Build steps table
    if (testCase.steps && testCase.steps.length > 0) {
      const table = document.createElement("table");
      table.className = "test-steps-table";
      
      const thead = document.createElement("thead");
      thead.innerHTML = `
        <tr>
          <th>#</th>
          <th>action</th>
          <th>element_id</th>
          <th>value</th>
          <th>assertion</th>
          <th>locator_hint</th>
          <th>note</th>
        </tr>
      `;
      table.appendChild(thead);
      
      const tbody = document.createElement("tbody");
      testCase.steps.forEach((step, stepIdx) => {
        const row = document.createElement("tr");
        
        // Handle different step formats
        const action = step.action || "";
        const elementId = step.element_id || "";
        const value = step.text || step.value || "";
        const assertion = step.assertion || "";
        const locator = step.locator ? JSON.stringify(step.locator) : "";
        const note = step.note || step.url || "";
        
        row.innerHTML = `
          <td>${stepIdx + 1}</td>
          <td>${action || "-"}</td>
          <td>${elementId || "-"}</td>
          <td>${value || "-"}</td>
          <td>${assertion || "-"}</td>
          <td>${locator || "-"}</td>
          <td>${note || "-"}</td>
        `;
        tbody.appendChild(row);
      });
      table.appendChild(tbody);
      
      detailsDiv.appendChild(table);
    }
    
    // Toggle expand/collapse
    titleBar.addEventListener("click", () => {
      const isExpanded = detailsDiv.style.display !== "none";
      detailsDiv.style.display = isExpanded ? "none" : "block";
      titleBar.querySelector(".expand-icon").textContent = isExpanded ? "▸" : "▾";
    });
    
    caseDiv.appendChild(titleBar);
    caseDiv.appendChild(detailsDiv);
    container.appendChild(caseDiv);
  });
  
  // Replace artifacts content with test plan UI
  artifacts.innerHTML = "";
  artifacts.appendChild(container);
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
    
    // Display test plan with expandable UI if present
    if (msg.plan_json) {
      renderTestPlan(msg.plan_json);
    } else if (msg.output) {
      updateArtifacts(msg.output);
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
  screenshot.innerHTML = "Waiting for exploration...";
  artifacts.textContent = "No artifacts yet.";
  actionLog.textContent = "Ready...";
});

appendMessage("agent", "Session initializing. Paste a URL and click Explore to begin.");
