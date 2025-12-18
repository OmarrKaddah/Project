const ws = new WebSocket(`ws://${location.host}/ws`);

const messagesEl = document.getElementById("messages");
const outputEl = document.getElementById("output");
const actionsEl = document.getElementById("actions");
const planEl = document.getElementById("plan");

const avgRtEl = document.getElementById("avgRt");
const avgTokensEl = document.getElementById("avgTokens");
const itersEl = document.getElementById("iters");
const recentRowsEl = document.getElementById("recentRows");
const liveViewEl = document.getElementById("liveView");
const caseRowsEl = document.getElementById("caseRows");

let sessionId = null;

function addMessage(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = `<div class="meta">${role}</div><div class="text"></div>`;
  div.querySelector(".text").textContent = text;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setOutput(obj) {
  outputEl.textContent = typeof obj === "string" ? obj : JSON.stringify(obj, null, 2);
}

function renderCasesFromPlan(plan) {
  caseRowsEl.innerHTML = "";
  const cases = (plan && plan.cases) || [];
  cases.forEach((c) => {
    const tr = document.createElement("tr");
    const steps = (c.steps || []).length;
    tr.innerHTML = `<td>${c.id || ""}</td><td>${c.name || ""}</td><td>${steps}</td>`;
    caseRowsEl.appendChild(tr);
  });
}

function appendAction(line) {
  actionsEl.textContent += (actionsEl.textContent ? "\n" : "") + line;
  actionsEl.scrollTop = actionsEl.scrollHeight;
}

function setMetrics(m) {
  if (!m) return;
  avgRtEl.textContent = m.avg_response_time_ms != null ? `${m.avg_response_time_ms.toFixed(0)} ms` : "—";
  avgTokensEl.textContent = m.avg_tokens_total != null ? `${m.avg_tokens_total.toFixed(0)}` : "—";
  itersEl.textContent = m.iterations != null ? `${m.iterations}` : "—";
  recentRowsEl.innerHTML = "";
  (m.recent || []).slice().reverse().forEach((r) => {
    const tr = document.createElement("tr");
    const ms = r.duration_ms != null ? `${Math.round(r.duration_ms)}` : "";
    const tok = r.tokens_total != null ? `${r.tokens_total}` : "";
    tr.innerHTML = `<td>${r.phase || ""}</td><td>${ms}</td><td>${tok}</td>`;
    recentRowsEl.appendChild(tr);
  });
}

function setLiveScreenshot(url) {
  if (!url) return;
  const sep = url.includes("?") ? "&" : "?";
  liveViewEl.src = `${url}${sep}t=${Date.now()}`;
}

ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.type === "session") {
    sessionId = msg.session_id;
    addMessage("assistant", `Session ready: ${sessionId}`);
    return;
  }
  if (msg.type === "event") {
    if (msg.event === "action") appendAction(msg.message);
    if (msg.event === "metrics") setMetrics(msg.metrics);
    if (msg.event === "screenshot") setLiveScreenshot(msg.url);
    return;
  }
  if (msg.type === "assistant") {
    addMessage("assistant", msg.message || "");
    if (msg.output) setOutput(msg.output);
    if (msg.plan_json) {
      planEl.value = JSON.stringify(msg.plan_json, null, 2);
      renderCasesFromPlan(msg.plan_json);
    }
    if (msg.metrics) setMetrics(msg.metrics);
  }
  if (msg.type === "error") {
    addMessage("assistant", `Error: ${msg.message}`);
  }
};

function sendCommand(command, payload = {}) {
  actionsEl.textContent = "";
  ws.send(JSON.stringify({ type: "command", command, ...payload }));
}

function sendChat(text) {
  ws.send(JSON.stringify({ type: "chat", text }));
}

document.getElementById("btnExplore").onclick = () => {
  const url = document.getElementById("url").value.trim();
  if (!url) return;
  addMessage("user", `Explore ${url}`);
  sendCommand("explore", { url });
};
document.getElementById("btnDesign").onclick = () => {
  addMessage("user", "Design tests");
  sendCommand("design");
};
document.getElementById("btnImplement").onclick = () => {
  addMessage("user", "Implement (generate code)");
  sendCommand("implement");
};
document.getElementById("btnVerify").onclick = () => {
  addMessage("user", "Verify");
  sendCommand("verify");
};
document.getElementById("btnReset").onclick = () => {
  addMessage("user", "Reset");
  sendCommand("reset");
};
document.getElementById("btnSavePlan").onclick = () => {
  try {
    const json = JSON.parse(planEl.value);
    addMessage("user", "Updated plan");
    sendCommand("set_plan", { plan_json: json });
    renderCasesFromPlan(json);
  } catch (e) {
    addMessage("assistant", "Plan JSON is invalid; fix it and try again.");
  }
};

document.getElementById("btnSend").onclick = () => {
  const input = document.getElementById("chatInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  addMessage("user", text);
  sendChat(text);
};
document.getElementById("chatInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") document.getElementById("btnSend").click();
});
