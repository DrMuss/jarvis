/* Jarvis companion page: the galaxy, the question bar, and the live voice conversation.
   No audio is ever played here: speech is Jarvis's Python voice. ?mute=1 keeps typed answers silent. */
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const params = new URLSearchParams(location.search);
const MUTED_TAB = params.get("mute") === "1";

let Graph, data, bySha = new Map(), byRel = new Map(), neighbours = new Map();
let highlight = new Set(), highlightLinks = new Set(), selected = null, lastInteraction = Date.now();

// ------------------------------------------------------------------ colours
function hue(str) { let h = 0; for (const c of str) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h % 360; }
function groupColour(group) { return `hsl(${hue(group)}, 75%, 66%)`; }
function nodeColour(n) {
  if (highlight.size && !highlight.has(n)) return "rgba(90,100,130,0.25)";
  if (n === selected) return "#ffffff";
  if (n.status === "superseded" || n.status === "near-copy") return "rgba(150,140,120,0.45)";
  return groupColour(n.group);
}

// ------------------------------------------------------------------ the galaxy
async function init() {
  const [status, galaxy] = await Promise.all([fetch("/api/status").then((r) => r.json()), fetch("/api/galaxy").then((r) => r.json())]);
  data = galaxy;
  for (const n of data.nodes) { bySha.set(n.sha, n); byRel.set(n.rel, n); for (const c of n.copies) byRel.set(c, n); neighbours.set(n.id, new Set()); }
  for (const l of data.links) { neighbours.get(l.source).add(l.target); neighbours.get(l.target).add(l.source); }
  $("meta").textContent = `${data.nodes.length.toLocaleString()} documents · ${status.chunks.toLocaleString()} passages · ${status.brain}` +
    ` · ${status.listening ? "listening for “Hey Jarvis”" : "voice loop off (jarvis serve --listen)"} · ${status.root}`;
  $("speak").checked = !MUTED_TAB && !status.muted_by_default;
  $("speak").disabled = MUTED_TAB;
  setStatus(status.listening ? "asleep" : "idle");

  Graph = ForceGraph3D({ controlType: "orbit" })($("galaxy"))
    .backgroundColor("rgba(0,0,0,0)")
    .showNavInfo(false)
    .graphData({ nodes: data.nodes, links: data.links.map((l) => ({ ...l })) })
    .nodeId("id")
    .nodeLabel((n) => `${esc(n.title)}<br><span>${esc(n.rel)}</span>`)
    .nodeVal((n) => 1 + Math.min(6, Math.log2(1 + n.size)))
    .nodeColor(nodeColour)
    .nodeOpacity(0.92)
    .nodeResolution(10)
    .linkColor((l) => (l.kind === "version" ? "rgba(255,210,122,0.65)" : "rgba(127,178,255,0.16)"))
    .linkWidth((l) => (highlightLinks.has(l) ? 1.6 : l.kind === "version" ? 0.6 : 0))
    .linkOpacity(0.5)
    .onNodeClick((n) => focusNode(n, true))
    .onBackgroundClick(clearFocus)
    .cooldownTicks(220);
  Graph.d3Force("charge").strength(-28);
  Graph.controls().addEventListener("start", () => (lastInteraction = Date.now()));
  setTimeout(() => Graph.zoomToFit(1200, 60), 2500);
  idleRotation();
  buildLegend();
}

function idleRotation() {
  let angle = 0;
  setInterval(() => {
    if (!Graph || Date.now() - lastInteraction < 20000 || selected) return;
    const cam = Graph.cameraPosition();
    const r = Math.hypot(cam.x, cam.z) || 900;
    angle = Math.atan2(cam.z, cam.x) + 0.0015;
    Graph.cameraPosition({ x: r * Math.cos(angle), y: cam.y, z: r * Math.sin(angle) });
  }, 40);
}

function refresh() { Graph.nodeColor(Graph.nodeColor()).linkWidth(Graph.linkWidth()); }

function flyTo(n, ms = 1500) {
  if (n.x === undefined) return;
  const distance = 120, ratio = 1 + distance / Math.max(1, Math.hypot(n.x, n.y, n.z));
  Graph.cameraPosition({ x: n.x * ratio, y: n.y * ratio, z: n.z * ratio }, n, ms);
}

function focusNode(n, fly) {
  lastInteraction = Date.now();
  selected = n;
  highlight = new Set([n, ...[...neighbours.get(n.id)].map((id) => data.nodes[id])]);
  highlightLinks = new Set(Graph.graphData().links.filter((l) => (l.source.id ?? l.source) === n.id || (l.target.id ?? l.target) === n.id));
  refresh();
  if (fly) flyTo(n);
  showPanel(n);
}

function clearFocus() {
  selected = null; highlight = new Set(); highlightLinks = new Set();
  refresh(); $("panel").hidden = true;
}

function lightCluster(nodes) {
  lastInteraction = Date.now();
  selected = null;
  highlight = new Set(nodes);
  highlightLinks = new Set(Graph.graphData().links.filter((l) => highlight.has(l.source) && highlight.has(l.target)));
  refresh();
  Graph.zoomToFit(1400, 80, (n) => highlight.has(n));
}

// ------------------------------------------------------------------ the side panel
function statusTag(n) {
  const tags = [`<span class="tag">${esc(n.group)}</span>`, `<span class="tag">${esc(n.ext.replace(".", ""))}</span>`];
  if (n.status === "canonical") tags.push('<span class="tag canonical">current version</span>');
  if (n.status === "superseded") tags.push('<span class="tag superseded">superseded</span>');
  if (n.status === "near-copy") tags.push('<span class="tag near-copy">near-copy</span>');
  if (n.copies.length) tags.push(`<span class="tag">+${n.copies.length} identical cop${n.copies.length === 1 ? "y" : "ies"}</span>`);
  return tags.join("");
}

function showPanel(n) {
  $("panel").hidden = false;
  $("p-title").textContent = n.title;
  $("p-path").textContent = n.rel;
  $("p-status").innerHTML = statusTag(n);
  $("p-excerpt").textContent = n.excerpt ? n.excerpt + (n.excerpt.length >= 690 ? " …" : "") : "";
  $("p-receipt").textContent = "";
  $("p-receipt").className = "receipt";
  $("p-open").onclick = () => openFile(n.rel, false);
  $("p-reveal").onclick = () => openFile(n.rel, true);
  const extra = [];
  if (n.superseded_by && byRel.has(n.superseded_by)) extra.push(`Current version: <a data-rel="${esc(n.superseded_by)}">${esc(byRel.get(n.superseded_by).title)}</a>`);
  const near = [...neighbours.get(n.id)].slice(0, 6).map((id) => data.nodes[id]);
  if (near.length) extra.push("Related: " + near.map((m) => `<a data-rel="${esc(m.rel)}">${esc(m.title)}</a>`).join(" · "));
  $("p-extra").innerHTML = extra.join("<br>");
  for (const a of $("p-extra").querySelectorAll("a[data-rel]")) a.onclick = () => focusNode(byRel.get(a.dataset.rel), true);
}

async function openFile(rel, reveal) {
  const r = await fetch("/api/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rel, reveal }) });
  const body = await r.json();
  $("p-receipt").textContent = body.message;                         // a receipt, never a claim
  $("p-receipt").className = body.ok ? "receipt" : "receipt bad";
}

// ------------------------------------------------------------------ legend and find
function buildLegend() {
  const counts = new Map();
  for (const n of data.nodes) counts.set(n.group, (counts.get(n.group) || 0) + 1);
  $("legend").innerHTML = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([g, c]) =>
    `<div class="legend-item" data-group="${esc(g)}"><span class="swatch" style="background:${groupColour(g)}"></span>${esc(g)} <span style="color:var(--dim)">${c}</span></div>`).join("");
  for (const el of $("legend").querySelectorAll(".legend-item")) el.onclick = () => lightCluster(data.nodes.filter((n) => n.group === el.dataset.group));
  $("legend-toggle").onclick = () => ($("legend").hidden = !$("legend").hidden);
  $("find").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const q = e.target.value.trim().toLowerCase();
    if (!q) return clearFocus();
    const found = data.nodes.filter((n) => n.title.toLowerCase().includes(q) || n.rel.toLowerCase().includes(q));
    if (found.length === 1) focusNode(found[0], true);
    else if (found.length) lightCluster(found);
  });
}

// ------------------------------------------------------------------ answers (typed and spoken)
function setStatus(state) { $("status").dataset.state = state; $("status").textContent = state === "asleep" ? "say “Hey Jarvis”" : state === "loading" ? "one moment…" : state; }

function startAnswer(question, origin) {
  $("answer").hidden = false;
  $("a-question").textContent = (origin === "voice" ? "🎙 " : "") + question;
  $("a-text").textContent = "";
  $("a-sources").innerHTML = "";
  $("a-timing").textContent = "";
}

function finishAnswer(a) {
  $("a-text").textContent = a.text;
  const cited = new Set(a.cited);
  $("a-sources").innerHTML = a.sources.map((s) =>
    `<div class="source ${cited.has(s.number) ? "cited" : ""}" data-sha="${esc(s.sha)}" data-rel="${esc(s.rel)}"><b>[${s.number}]</b> ${esc(s.title)} · ${esc(s.rel)}${s.page ? " · p" + s.page : ""} <i>${esc(s.label)}</i></div>`).join("");
  for (const el of $("a-sources").querySelectorAll(".source")) el.onclick = () => { const n = bySha.get(el.dataset.sha) || byRel.get(el.dataset.rel); if (n) focusNode(n, true); };
  const t = a.seconds || {};
  $("a-timing").textContent = Object.entries(t).map(([k, v]) => `${k} ${v}s`).join(" · ");
  // make the answer prove itself: fly to the source, or light the cluster when it drew on several
  const nodes = [...new Set(a.sources.filter((s) => cited.has(s.number)).map((s) => bySha.get(s.sha) || byRel.get(s.rel)).filter(Boolean))];
  if (nodes.length >= 4) lightCluster(nodes);
  else if (nodes.length) focusNode(nodes[0], true);
}

$("ask").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  $("question").value = "";
  startAnswer(question, "typed");
  setStatus("thinking");
  const response = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, speak: $("speak").checked && !MUTED_TAB }) });
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const line = buffer.slice(0, cut).replace(/^data: /, ""); buffer = buffer.slice(cut + 2);
      const msg = JSON.parse(line);
      if (msg.kind === "token") $("a-text").textContent += msg.text;
      if (msg.kind === "answer") finishAnswer(msg);
    }
  }
  setStatus("idle");
});

// live events from the voice loop (jarvis serve --listen)
const events = new EventSource("/api/events");
let voiceTurn = false;
events.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  if (msg.kind === "status") { setStatus(msg.state); if (msg.state === "thinking" && msg.source !== "typed") { voiceTurn = true; startAnswer(msg.question, "voice"); } }
  if (msg.kind === "heard") $("a-question").textContent = "🎙 " + msg.text;
  if (msg.kind === "token" && voiceTurn) $("a-text").textContent += msg.text;
  if (msg.kind === "answer" && msg.source !== "typed") { voiceTurn = false; finishAnswer(msg); }
  if (msg.kind === "stopped") $("a-timing").textContent = "stopped";
};

// ------------------------------------------------------------------ the Jarvis panel: brain, voice, ears, health
let shown = { brain: null, voice: null };

function setBadge(brain, voice) {
  const changed = shown.brain !== null && (shown.brain !== brain || shown.voice !== voice);
  shown = { brain, voice };
  $("badge").textContent = `brain ${brain} · voice ${voice.split("_")[1] || voice}`;
  if (changed) { $("badge").classList.add("flash"); setTimeout(() => $("badge").classList.remove("flash"), 5000); }  // only when it really changed
}

async function loadJarvis() {
  const j = await fetch("/api/jarvis").then((r) => r.json());
  setBadge(j.brain, j.voice);
  $("j-brains").innerHTML = j.shelf.map((b) => `
    <div class="brain ${b.current ? "current" : ""}">
      <div><b>${esc(b.model)}</b>${b.current ? ' <span class="tag canonical">thinking with this</span>' : ""}
        <div class="facts">${esc(b.parameters || "")} parameters · ${esc(b.size_gb)} GB · ${b.context ? esc(Math.round(b.context / 1000)) + "k context · " : ""}${esc(b.quantization || "")}${b.loaded ? " · in memory" : ""}</div></div>
      <button type="button" data-model="${esc(b.model)}" ${b.current ? "disabled" : ""}>Use</button>
    </div>`).join("");
  for (const button of $("j-brains").querySelectorAll("button[data-model]")) button.onclick = () => switchBrain(button.dataset.model, button);
  $("j-voice").innerHTML = j.voices.map((v) => `<option value="${esc(v.name)}" ${v.name === j.voice ? "selected" : ""}>${esc(v.label)} (${esc(v.name)})</option>`).join("");
  $("j-ears").innerHTML = `Ears: <b>${esc(j.ears)}</b> · wake word <b>“${esc(j.wake_word)}”</b> · ${j.listening ? "<b>listening</b>" : "voice loop off (start with <code>jarvis serve --listen</code>)"}<br>` +
    `Search: <b>${esc(j.embed)}</b> · ${j.index.documents.toLocaleString()} documents · ${j.index.chunks.toLocaleString()} passages` +
    (j.muted ? "<br>Started with <b>--mute</b>: nothing will be spoken." : "");
  const p = j.preflight, d = j.drill;
  const budget = p && p.budget ? Object.entries(p.budget).map(([k, v]) => `${esc(k)} ${Number(v).toFixed(2)}s`).join(" · ") : "";
  $("j-health").innerHTML =
    (p ? `Preflight ${esc(p.at.replace("T", " "))}: <b>${p.counts.PASS} pass, ${p.counts.FAIL} fail, ${p.counts.WARN} warn</b><br>${budget}` : "No preflight yet: run <code>uv run jarvis preflight</code>") + "<br>" +
    (d ? `Wi-Fi drill ${esc(d.at.replace("T", " "))}: <b>${d.passed ? "PASS, nothing left this Mac" : "FAIL, " + d.external + " outside hosts"}</b>` : "No drill yet: run <code>uv run jarvis drill</code>");
}

async function switchBrain(model, button) {
  button.disabled = true;
  $("j-brain-receipt").className = "receipt";
  $("j-brain-receipt").textContent = `One moment: loading ${model}…`;
  const r = await fetch("/api/brain", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model, default: $("j-brain-default").checked }) });
  const body = await r.json();
  $("j-brain-receipt").textContent = body.message;
  $("j-brain-receipt").className = body.ok ? "receipt" : "receipt bad";
  loadJarvis();
}

$("j-voice").onchange = async () => {
  const r = await fetch("/api/voice", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice: $("j-voice").value, default: $("j-voice-default").checked }) });
  const body = await r.json();
  $("j-voice-receipt").textContent = body.message;
  $("j-voice-receipt").className = body.ok ? "receipt" : "receipt bad";
  loadJarvis();
};
$("j-preview").onclick = async () => {
  if (MUTED_TAB) { $("j-voice-receipt").textContent = "This tab is muted (?mute=1)."; return; }
  $("j-voice-receipt").textContent = "Speaking…";
  const body = await fetch("/api/voice/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((r) => r.json());
  $("j-voice-receipt").textContent = body.message;
};
$("jarvis-toggle").onclick = () => { $("jarvis").hidden = !$("jarvis").hidden; if (!$("jarvis").hidden) loadJarvis(); };
$("jarvis-close").onclick = () => ($("jarvis").hidden = true);
events.addEventListener("message", (e) => { const msg = JSON.parse(e.data); if (msg.kind === "brain" || msg.kind === "voice") loadJarvis(); });
loadJarvis();

$("panel-close").onclick = clearFocus;
init().catch((err) => { $("meta").textContent = "Could not load the galaxy: " + err; });
