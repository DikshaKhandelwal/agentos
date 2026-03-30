const state = {
  sessions: [],
  sessionId: null,
  context: [],
  trace: [],
  topology: null,
  fixes: [],
  prompts: [],
  matrix: null,
  replayIndex: null,
  replayTimer: null,
  topologyPositions: {},
  lastCounterfactual: null,
  lastShockwave: null,
};

const qsToken = new URLSearchParams(location.search).get("token");
const storedToken = localStorage.getItem("agentos_token");
const authToken = qsToken || storedToken || "";
if (qsToken) {
  localStorage.setItem("agentos_token", qsToken);
}

const sessionSelect = document.getElementById("session-select");
const pressureChip = document.getElementById("pressure-chip");
const traceScrubber = document.getElementById("trace-scrubber");
const tracePlayBtn = document.getElementById("trace-play");
const traceStep = document.getElementById("trace-step");
const livePill = document.getElementById("live-pill");
const wowStory = document.getElementById("wow-story");
const wowOutput = document.getElementById("wow-output");
const wowCounterfactualChart = document.getElementById("wow-counterfactual-chart");
const wowShockwave = document.getElementById("wow-shockwave");

async function api(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (authToken) {
    headers.set("x-agentos-token", authToken);
  }
  const res = await fetch(path, { ...opts, headers });
  if (!res.ok) {
    throw new Error(`API ${path} failed: ${res.status}`);
  }
  return res.json();
}

async function loadSessions(opts = {}) {
  const { preferLatest = false } = opts;
  state.sessions = await api("/api/sessions");
  sessionSelect.innerHTML = "";
  state.sessions.forEach((session) => {
    const option = document.createElement("option");
    option.value = session.session_id;
    option.textContent = `${session.session_id.slice(0, 8)}... (${session.event_count} events)`;
    sessionSelect.appendChild(option);
  });

  if (state.sessions.length > 0) {
    const currentExists = state.sessions.some((session) => session.session_id === state.sessionId);
    if (preferLatest || !currentExists) {
      state.sessionId = state.sessions[0].session_id;
    } else if (!state.sessionId) {
      state.sessionId = state.sessions[0].session_id;
    }
    sessionSelect.value = state.sessionId;
  }
}

async function loadSessionData() {
  if (!state.sessionId) return;
  const [context, trace, topology, fixes] = await Promise.all([
    api(`/api/sessions/${state.sessionId}/context`),
    api(`/api/sessions/${state.sessionId}/trace`),
    api(`/api/sessions/${state.sessionId}/topology`),
    api(`/api/sessions/${state.sessionId}/fixes`),
  ]);
  state.context = context;
  state.trace = trace;
  state.topology = topology;
  state.fixes = fixes;
  if (state.replayIndex === null || state.replayIndex > Math.max(0, trace.length - 1)) {
    state.replayIndex = Math.max(0, trace.length - 1);
  }
  syncReplayControls();

  renderContext();
  renderTrace();
  renderTopology();
  renderFixes();
}

async function loadPromptData() {
  const [prompts, matrix] = await Promise.all([
    api("/api/prompts"),
    api("/api/prompt-matrix"),
  ]);
  state.prompts = prompts;
  state.matrix = matrix;
  renderPrompts();
  renderMatrix();
}

function renderContext() {
  const canvas = document.getElementById("context-chart");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  if (state.context.length === 0) {
    pressureChip.textContent = "Pressure: --";
    return;
  }

  const maxY = Math.max(...state.context.map((p) => p.limit), 1);
  const stepX = canvas.width / Math.max(1, state.context.length);

  const lanes = [
    ["system", "#d44d24"],
    ["history", "#1c7a72"],
    ["tools", "#996515"],
    ["rag", "#3257b3"],
    ["memory", "#8f5b10"],
  ];

  lanes.forEach(([key, color], laneIndex) => {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    state.context.forEach((point, i) => {
      const x = i * stepX + stepX * 0.5;
      const y = canvas.height - (point.breakdown[key] / maxY) * (canvas.height - 20) - 10 - laneIndex * 0.6;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });

  const latest = state.context[state.context.length - 1];
  pressureChip.textContent = `Pressure: ${latest.pressure_score} | Culprit: ${latest.culprit}`;
  pressureChip.style.borderColor = latest.pressure_score >= 80 ? "#b32222" : "#d8d2c5";

  const preview = document.getElementById("context-preview");
  preview.textContent = JSON.stringify(latest.messages_preview, null, 2);

  canvas.onclick = (evt) => {
    const rect = canvas.getBoundingClientRect();
    const x = evt.clientX - rect.left;
    const idx = Math.min(state.context.length - 1, Math.floor((x / canvas.width) * state.context.length));
    const point = state.context[idx];
    preview.textContent = JSON.stringify(point.messages_preview, null, 2);
  };
}

function renderTrace() {
  const container = document.getElementById("trace-tree");
  container.innerHTML = "";
  if (state.trace.length === 0) {
    container.textContent = "No LLM calls yet.";
    traceStep.textContent = "step 0/0";
    return;
  }

  const lastIndex = state.trace.length - 1;
  const renderUntil = Number.isInteger(state.replayIndex) ? Math.min(lastIndex, state.replayIndex) : lastIndex;
  traceStep.textContent = `step ${renderUntil + 1}/${state.trace.length}`;

  const list = document.createElement("div");
  list.className = "list";
  state.trace.slice(0, renderUntil + 1).forEach((node, idx) => {
    const div = document.createElement("div");
    const eventType = node.type || "llm_call";
    let typeClass = "event-llm";
    if (eventType === "tool_call") typeClass = "event-tool";
    else if (eventType === "error") typeClass = "event-error";
    else if (eventType === "loop_detected") typeClass = "event-loop";
    else if (eventType === "context_mutation") typeClass = "event-context";
    else if (eventType === "completion") typeClass = "event-done";
    
    div.className = `item ${typeClass}`;
    const reasonBadge = `<span class="reason-badge">${node.completion_reason || "---"}</span>`;
    div.innerHTML = `
      <div><strong>#${idx + 1}</strong> ${node.agent_id} | ${node.model} ${reasonBadge}</div>
      <div class="mono">latency=${node.latency_ms}ms tokens=${node.input_tokens}/${node.output_tokens} cost=$${node.cost_usd}</div>
      <div class="event-type-label">${eventType}</div>
      <details>
        <summary>Prompt + Completion</summary>
        <pre>${escapeHtml(node.prompt || "")}</pre>
        <pre>${escapeHtml(node.completion || "")}</pre>
      </details>
    `;
    list.appendChild(div);
  });
  container.appendChild(list);
}

function renderTopology() {
  const svg = document.getElementById("topology");
  svg.innerHTML = "";
  if (!state.topology || state.topology.nodes.length === 0) {
    return;
  }

  const nodes = state.topology.nodes;
  const edges = state.topology.edges;
  const w = Number(svg.getAttribute("width"));
  const h = Number(svg.getAttribute("height"));
  const cx = w / 2;
  const cy = h / 2;
  const radius = Math.min(w, h) * 0.35;

  const positions = {};
  nodes.forEach((node, i) => {
    const angle = (Math.PI * 2 * i) / nodes.length;
    const target = {
      x: cx + Math.cos(angle) * radius,
      y: cy + Math.sin(angle) * radius,
    };
    const current = state.topologyPositions[node.id] || target;
    const smooth = {
      x: current.x + (target.x - current.x) * 0.35,
      y: current.y + (target.y - current.y) * 0.35,
    };
    positions[node.id] = smooth;
    state.topologyPositions[node.id] = smooth;
  });

  edges.forEach((edge) => {
    const s = positions[edge.source];
    const t = positions[edge.target];
    if (!s || !t) return;
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", s.x);
    line.setAttribute("y1", s.y);
    line.setAttribute("x2", t.x);
    line.setAttribute("y2", t.y);
    line.setAttribute("stroke", edge.kind === "handoff" ? "#1c7a72" : "#996515");
    line.setAttribute("stroke-width", Math.max(1, Math.min(8, edge.bytes / 40)));
    line.setAttribute("opacity", "0.6");
    line.style.transition = "all 260ms ease";
    svg.appendChild(line);
  });

  nodes.forEach((node) => {
    const p = positions[node.id];
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", p.x);
    circle.setAttribute("cy", p.y);
    circle.setAttribute("r", "16");
    circle.setAttribute("fill", stateColor(node.state));
    circle.setAttribute("stroke", "#ffffff");
    circle.setAttribute("stroke-width", "2");
    circle.style.filter = "drop-shadow(0 4px 6px #00000022)";
    svg.appendChild(circle);

    const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
    label.setAttribute("x", p.x + 18);
    label.setAttribute("y", p.y + 4);
    label.setAttribute("font-size", "10");
    label.setAttribute("font-family", "IBM Plex Mono, monospace");
    label.textContent = `${node.id} $${node.cost.toFixed(4)}`;
    svg.appendChild(label);
  });

  document.getElementById("topology-cost").textContent = `Total cost: $${state.topology.total_cost}`;
  document.getElementById("loop-hotspots").innerHTML = state.topology.loop_hotspots
    .map((h) => `<div class="item">loop ${h.agent}:${h.context_hash} x${h.count}</div>`)
    .join("");
}

function renderPrompts() {
  const div = document.getElementById("prompt-versions");
  if (!state.prompts.length) {
    div.textContent = "No prompts registered.";
    return;
  }
  div.innerHTML = state.prompts
    .map((p) => `<div class="item"><strong>${p.slug}</strong> v${p.version} by ${p.author}<pre>${escapeHtml(p.content.slice(0, 200))}</pre></div>`)
    .join("");
}

function renderMatrix() {
  const div = document.getElementById("prompt-matrix");
  if (!state.matrix || !state.matrix.versions.length) {
    div.textContent = "No eval results yet.";
    return;
  }

  const header = ["<tr><th>Test</th>", ...state.matrix.versions.map((v) => `<th>${v}</th>`), "</tr>"].join("");
  const rows = state.matrix.tests
    .map((t) => {
      const cells = state.matrix.versions
        .map((v) => {
          const val = state.matrix.matrix[t]?.[v] || "-";
          return `<td class="${val}">${val}</td>`;
        })
        .join("");
      return `<tr><td>${t}</td>${cells}</tr>`;
    })
    .join("");

  div.innerHTML = `<div class="matrix"><table>${header}${rows}</table></div>`;
}

function renderFixes() {
  const div = document.getElementById("fix-ledger");
  if (!state.fixes.length) {
    div.textContent = "No AutoFix entries.";
    return;
  }
  div.innerHTML = state.fixes
    .map(
      (f) => `<div class="item"><strong>${f.fix_type}</strong> (${Math.round(f.confidence * 100)}%)<div class="mono">${f.trigger}</div><pre>${escapeHtml(JSON.stringify(f.change_summary, null, 2))}</pre></div>`
    )
    .join("");
}

function stateColor(stateName) {
  if (stateName === "running") return "#1f61c2";
  if (stateName === "completed") return "#2a7f3f";
  if (stateName === "failed") return "#b32222";
  return "#8b8b8b";
}

function escapeHtml(str) {
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const wsUrl = `${proto}://${location.host}/ws/events${authToken ? `?token=${encodeURIComponent(authToken)}` : ""}`;
  const ws = new WebSocket(wsUrl);
  ws.onopen = () => {
    console.log("✓ WebSocket connected");
    livePill.textContent = "Live";
    livePill.style.opacity = "1";
    livePill.style.background = "#10b981";
    livePill.style.color = "#ffffff";
    livePill.style.borderColor = "#059669";
  };
  ws.onmessage = (message) => {
    const payload = JSON.parse(message.data);
    if (!state.sessionId) return;
    const eventSession = payload.event?.session_id || payload.fix?.session_id;
    if (eventSession !== state.sessionId) return;
    loadSessionData();
  };
  ws.onerror = (error) => {
    console.error("✗ WebSocket error:", error);
    livePill.textContent = "Error";
    livePill.style.background = "#ef4444";
  };
  ws.onclose = () => {
    console.log("✗ WebSocket disconnected, retrying...");
    livePill.textContent = "Offline";
    livePill.style.opacity = "0.6";
    livePill.style.background = "#ffe8de";
    livePill.style.color = "#8c2e12";
    livePill.style.borderColor = "#c84f2f";
    setTimeout(connectWS, 1200);
  };
}

async function seedDemo() {
  const instructions = [
    "DEMO SCRIPT - How to Populate Data",
    "",
    "The dashboard needs real agent trace data. Run the Python demo script:",
    "",
    "1. Open a NEW terminal/command prompt",
    "2. Navigate to: d:/agentos",
    "3. Execute: python demo/demo_agent.py",
    "4. Wait for 'Demo session created' message",
    "5. Return to browser and click 'Refresh'",
    "",
    "This will populate:",
    "- Context Window Budget Manager (with real models)",
    "- Agent Trace Debugger (step-by-step replay)",
    "- Multi-Agent Topology (agent network)",
    "- Prompt Versions (version control)",
    "- AutoFix Ledger (fixes log)",
    "- Wow Lab (AI-powered analytics)",
  ].join("\n");
  alert(instructions);
  console.log(instructions);
}

async function refreshAll() {
  await loadSessions({ preferLatest: true });
  await loadSessionData();
  await loadPromptData();
  wowStory.textContent = "Click Generate Storyline to narrate this run.";
  wowOutput.textContent = "Counterfactual and shockwave results will appear here.";
  clearWowVisuals();
}

function clearWowVisuals() {
  const cctx = wowCounterfactualChart.getContext("2d");
  cctx.clearRect(0, 0, wowCounterfactualChart.width, wowCounterfactualChart.height);
  wowShockwave.innerHTML = "";
}

async function runStoryline() {
  if (!state.sessionId) return;
  const story = await api(`/api/sessions/${state.sessionId}/storyline`);
  const beats = (story.beats || []).map((line, idx) => `${idx + 1}. ${line}`).join("\n");
  const turning = (story.turning_points || []).slice(0, 5).map((p) => `- ${p.type}: ${p.note}`).join("\n");
  wowStory.textContent = `${story.title}\n\n${beats}\n\nTop Turning Points\n${turning || "- none"}`;
}

async function runCounterfactual() {
  if (!state.sessionId) return;
  const result = await api(`/api/sessions/${state.sessionId}/counterfactual`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      summarize_before_step: 3,
      trim_tool_tokens_percent: 40,
      preserve_last_tool_results: 3,
    }),
  });
  state.lastCounterfactual = result;
  wowOutput.textContent = `Counterfactual Projection\n\n${JSON.stringify(result, null, 2)}`;
  renderCounterfactualChart(result);
}

async function runShockwave() {
  if (!state.sessionId) return;
  const events = await api(`/api/sessions/${state.sessionId}/events`);
  const source = [...events].reverse().find((event) => event.type === "tool_call") || events[events.length - 1];
  if (!source) return;
  const sourceId = source.id;
  const result = await api(`/api/sessions/${state.sessionId}/causal-shockwave`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ event_id: sourceId }),
  });
  state.lastShockwave = result;
  wowOutput.textContent = `Causal Shockwave\n\n${JSON.stringify(result, null, 2)}`;
  renderShockwaveGraph(result);
}

async function applyPolicy() {
  if (!state.sessionId) return;
  const payload = {
    summarize_before_step: 3,
    trim_tool_tokens_percent: 40,
    preserve_last_tool_results: 3,
    reason: "Applied from Wow Lab button",
  };
  const result = await api(`/api/sessions/${state.sessionId}/apply-policy`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  wowOutput.textContent = `Policy Applied\n\n${JSON.stringify(result, null, 2)}`;
  await loadSessionData();
}

function renderCounterfactualChart(data) {
  if (!data || !data.baseline || !data.counterfactual) return;
  const ctx = wowCounterfactualChart.getContext("2d");
  const w = wowCounterfactualChart.width;
  const h = wowCounterfactualChart.height;
  ctx.clearRect(0, 0, w, h);

  const metrics = [
    ["Peak Tokens", data.baseline.peak_tokens || 0, data.counterfactual.peak_tokens || 0],
    ["Pressure", data.baseline.peak_pressure || 0, data.counterfactual.peak_pressure || 0],
  ];
  const maxVal = Math.max(...metrics.map((m) => Math.max(m[1], m[2])), 1);
  const groupW = w / metrics.length;

  metrics.forEach((metric, idx) => {
    const [label, base, cf] = metric;
    const x = idx * groupW + 30;
    const barW = 46;
    const baseH = ((h - 60) * base) / maxVal;
    const cfH = ((h - 60) * cf) / maxVal;

    ctx.fillStyle = "#d44d24";
    ctx.fillRect(x, h - 30 - baseH, barW, baseH);
    ctx.fillStyle = "#1c7a72";
    ctx.fillRect(x + 56, h - 30 - cfH, barW, cfH);

    ctx.fillStyle = "#222";
    ctx.font = "12px IBM Plex Mono";
    ctx.fillText(label, x, h - 10);
  });

  ctx.fillStyle = "#d44d24";
  ctx.fillRect(12, 10, 10, 10);
  ctx.fillStyle = "#222";
  ctx.fillText("baseline", 26, 20);
  ctx.fillStyle = "#1c7a72";
  ctx.fillRect(100, 10, 10, 10);
  ctx.fillStyle = "#222";
  ctx.fillText("counterfactual", 114, 20);
}

function renderShockwaveGraph(data) {
  wowShockwave.innerHTML = "";
  if (!data || !data.source) return;
  const w = Number(wowShockwave.getAttribute("width"));
  const h = Number(wowShockwave.getAttribute("height"));
  const cx = w / 2;
  const cy = h / 2;

  const sourceRing = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  sourceRing.setAttribute("cx", String(cx));
  sourceRing.setAttribute("cy", String(cy));
  sourceRing.setAttribute("r", "24");
  sourceRing.setAttribute("class", "shock-ring");
  wowShockwave.appendChild(sourceRing);

  const sourceNode = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  sourceNode.setAttribute("cx", String(cx));
  sourceNode.setAttribute("cy", String(cy));
  sourceNode.setAttribute("r", "10");
  sourceNode.setAttribute("fill", "#d44d24");
  sourceNode.setAttribute("class", "shock-node");
  wowShockwave.appendChild(sourceNode);

  const impacts = data.impacts || [];
  impacts.forEach((impact, idx) => {
    const radius = 58 + impact.depth * 32;
    const angle = (Math.PI * 2 * idx) / Math.max(impacts.length, 1);
    const x = cx + Math.cos(angle) * radius;
    const y = cy + Math.sin(angle) * radius;

    const ring = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    ring.setAttribute("cx", String(cx));
    ring.setAttribute("cy", String(cy));
    ring.setAttribute("r", String(radius));
    ring.setAttribute("class", "shock-ring");
    wowShockwave.appendChild(ring);

    const edge = document.createElementNS("http://www.w3.org/2000/svg", "line");
    edge.setAttribute("x1", String(cx));
    edge.setAttribute("y1", String(cy));
    edge.setAttribute("x2", String(x));
    edge.setAttribute("y2", String(y));
    edge.setAttribute("stroke", "#1c7a72");
    edge.setAttribute("stroke-opacity", "0.5");
    wowShockwave.appendChild(edge);

    const node = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    node.setAttribute("cx", String(x));
    node.setAttribute("cy", String(y));
    node.setAttribute("r", String(6 + impact.propagated_risk * 6));
    node.setAttribute("fill", "#1c7a72");
    node.setAttribute("class", "shock-node");
    wowShockwave.appendChild(node);
  });
}

function syncReplayControls() {
  const max = Math.max(0, state.trace.length - 1);
  traceScrubber.max = String(max);
  traceScrubber.value = String(Math.min(max, state.replayIndex ?? max));
}

function stopReplay() {
  if (state.replayTimer) {
    clearInterval(state.replayTimer);
    state.replayTimer = null;
  }
  tracePlayBtn.textContent = "Play";
}

function startReplay() {
  if (!state.trace.length) return;
  stopReplay();
  state.replayIndex = 0;
  syncReplayControls();
  renderTrace();
  tracePlayBtn.textContent = "Pause";
  state.replayTimer = setInterval(() => {
    const max = Math.max(0, state.trace.length - 1);
    if ((state.replayIndex ?? 0) >= max) {
      stopReplay();
      return;
    }
    state.replayIndex += 1;
    syncReplayControls();
    renderTrace();
  }, 700);
}

sessionSelect.addEventListener("change", async (e) => {
  state.sessionId = e.target.value;
  stopReplay();
  state.replayIndex = null;
  await loadSessionData();
});

traceScrubber.addEventListener("input", (e) => {
  stopReplay();
  state.replayIndex = Number(e.target.value);
  renderTrace();
});

tracePlayBtn.addEventListener("click", () => {
  if (state.replayTimer) {
    stopReplay();
    return;
  }
  startReplay();
});

document.getElementById("refresh").addEventListener("click", refreshAll);
document.getElementById("seed-demo").addEventListener("click", seedDemo);
document.getElementById("wow-story-btn").addEventListener("click", runStoryline);
document.getElementById("wow-counterfactual-btn").addEventListener("click", runCounterfactual);
document.getElementById("wow-shockwave-btn").addEventListener("click", runShockwave);
document.getElementById("wow-apply-policy-btn").addEventListener("click", applyPolicy);

connectWS();
refreshAll();
