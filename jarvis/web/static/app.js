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
  $("meta").textContent = `${data.nodes.length.toLocaleString()} documents · ${status.chunks.toLocaleString()} passages` +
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

async function openFile(rel, reveal, receipt = "p-receipt") {
  const r = await fetch("/api/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rel, reveal }) });
  const body = await r.json();
  showReceipt(receipt, body);                                        // a receipt, never a claim
}

function showReceipt(id, body) {
  $(id).textContent = body.message || body.error || "";
  $(id).className = body.ok ? "receipt" : "receipt bad";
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
// Jarvis's words are spoken, not printed (they would cover the galaxy): the page shows what he
// heard and numbered links to the files, most relevant first. "open 2" / "read 2" use the same numbers.
const STATUS_TEXT = { asleep: "say “Hey Jarvis”", loading: "one moment…", awake: "listening", "follow-up": "go on…" };
function setStatus(state) {
  $("jarvis-toggle").dataset.state = state;
  $("status").textContent = STATUS_TEXT[state] || state;
  if (["idle", "asleep", "follow-up"].includes(state)) resetReadButton();
  if (!["awake", "follow-up"].includes(state)) setLevel(0);
}

// the ring follows your voice while he listens (level events from the voice loop, ~12 a second)
let levelTimer = null;
function setLevel(level) {
  $("jarvis-toggle").style.setProperty("--level", String(level));
  clearTimeout(levelTimer);
  if (level > 0) levelTimer = setTimeout(() => setLevel(0), 400);
}

// recent answers: kept in this browser only (a convenience; nothing depends on it)
const RECENT_KEY = "jarvis.recent", RECENT_MAX = 10;
let recent = [], viewing = 0;
try { recent = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); } catch { recent = []; }
function saveRecent() { try { localStorage.setItem(RECENT_KEY, JSON.stringify(recent)); } catch { /* private window */ } }

function remember(a, origin, about) {
  if (!(a.files || []).length) return;
  recent.unshift({ question: a.question, origin, about, at: Date.now(), files: a.files });
  recent = recent.slice(0, RECENT_MAX);
  viewing = 0;
  saveRecent();
}

function renderRecentPicker() {
  const picker = $("a-recent");
  picker.hidden = recent.length < 2;
  picker.innerHTML = recent.map((r, i) =>
    `<option value="${i}" ${i === viewing ? "selected" : ""}>${r.origin === "voice" ? "🎙 " : ""}${i === 0 ? "Latest: " : ""}${esc(r.question.slice(0, 70))}${r.about ? " (about " + esc(r.about) + ")" : ""}</option>`).join("");
}
$("a-recent").onchange = () => showRecent(Number($("a-recent").value));
$("recent-toggle").onclick = () => {
  if (!$("answer").hidden) { $("answer").hidden = true; return; }
  if (recent.length) showRecent(viewing);
  else { $("answer").hidden = false; $("a-question").textContent = "No answers yet: ask Jarvis something."; $("a-files").innerHTML = ""; $("a-hint").textContent = ""; }
};

function showRecent(i) {
  viewing = i;
  const r = recent[i];
  renderFiles({ question: r.question, files: r.files }, r.origin, i !== 0, r.about);
}

function startAnswer(question, origin) {
  $("answer").hidden = false;
  $("a-recent").hidden = true;
  $("a-question").hidden = false;
  $("a-question").textContent = (origin === "voice" ? "🎙 " : "") + question;
  $("a-files").innerHTML = "";
  $("a-hint").textContent = "";
  $("a-receipt").textContent = "";
}

function nodeFor(f) { return bySha.get(f.sha) || byRel.get(f.rel); }
function titleFor(rel) { const n = byRel.get(rel); return n ? n.title : rel.split("/").pop(); }

function finishAnswer(a, origin, about) {
  if (!(a.files || []).length) { $("answer").hidden = true; return; }       // small talk: nothing to show
  remember(a, origin, about);
  renderFiles(a, origin, false, about);
  // make the answer prove itself: fly to the source, or light the cluster when it drew on several
  const nodes = [...new Set(a.files.filter((f) => f.cited).map(nodeFor).filter(Boolean))];
  if (nodes.length >= 4) lightCluster(nodes);
  else if (nodes.length) focusNode(nodes[0], true);
}

function renderFiles(a, origin, earlier, about) {
  const files = a.files;
  $("answer").hidden = false;
  $("a-question").textContent = (origin === "voice" ? "🎙 " : "") + a.question + (about ? `  (about ${about})` : "");
  $("a-receipt").textContent = "";
  renderRecentPicker();
  $("a-question").hidden = !$("a-recent").hidden;              // the picker already shows the question
  $("a-files").innerHTML = files.map((f) => `
    <li class="file ${f.cited ? "cited" : ""}" data-rel="${esc(f.rel)}">
      <span class="f-n">${f.n}</span>
      <div class="f-body">
        <a class="f-title" href="#" data-open="${esc(f.rel)}" title="Open ${esc(f.rel)}">${esc(f.title)}</a>
        <div class="f-about">${esc(f.about)}</div>
        ${f.match && f.match !== f.about ? `<div class="f-match" title="The passage that matched your question">“${esc(f.match)}”</div>` : ""}
        <div class="f-path">${esc(f.rel)}${f.page ? " · p" + f.page : ""}${f.label ? " · <i>" + esc(f.label) + "</i>" : ""}</div>
        ${f.current ? `<div class="f-current">Current version: <a href="#" data-open="${esc(f.current)}">${esc(titleFor(f.current))}</a></div>` : ""}
        ${(f.versions || []).length ? `
          <details class="f-versions"><summary>${f.versions.length} other version${f.versions.length === 1 ? "" : "s"} or cop${f.versions.length === 1 ? "y" : "ies"}</summary>
            ${f.versions.map((v) => `<div><a href="#" data-open="${esc(v.rel)}" title="Open ${esc(v.rel)}">${esc(v.title)}</a>
              <span class="f-path">${esc(v.rel)}${v.label ? " · <i>" + esc(v.label) + "</i>" : ""}</span></div>`).join("")}
          </details>` : ""}
      </div>
      <div class="f-actions">
        <button type="button" data-act="read" title="Jarvis reads the matching passage aloud">Read</button>
        <button type="button" data-act="ask" title="Ask your next question about this file only">Ask</button>
        <button type="button" data-act="locate" title="Show it in the galaxy">Find</button>
      </div>
    </li>`).join("");
  for (const link of $("a-files").querySelectorAll("a[data-open]")) link.onclick = (e) => { e.preventDefault(); openFile(link.dataset.open, false, "a-receipt"); };
  for (const li of $("a-files").querySelectorAll("li.file")) {
    const f = files.find((x) => x.rel === li.dataset.rel);
    li.querySelector('[data-act="read"]').onclick = (e) => readFile(f, e.currentTarget);
    li.querySelector('[data-act="ask"]').onclick = () => setScope(f.rel, f.title);
    li.querySelector('[data-act="locate"]').onclick = () => { const n = nodeFor(f); if (n) focusNode(n, true); };
  }
  $("a-hint").textContent = earlier
    ? "An earlier answer: spoken numbers (“open 2”) refer to the latest one."
    : `Click a name to open it, or say “open ${files.length > 1 ? 2 : 1}”, “read it” or “focus on 1”.`;
}

// "ask about this file": the typed questions that follow are answered from that file only, until ×
let scope = null;
function setScope(rel, title) {
  scope = rel ? { rel, title } : null;
  $("scope").hidden = !scope;
  $("scope-title").textContent = scope ? title : "";
  $("question").placeholder = scope ? `Ask about ${title}…` : "Ask Jarvis about anything in the folder…";
  if (scope) $("question").focus();
}
$("scope-clear").onclick = () => setScope(null);

let readingButton = null;
function resetReadButton() { if (readingButton) { readingButton.textContent = "Read"; readingButton.classList.remove("on"); readingButton = null; } }

async function readFile(f, button) {
  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
  if (button === readingButton) { showReceipt("a-receipt", await post("/api/read/stop", {})); resetReadButton(); return; }
  if (MUTED_TAB) { showReceipt("a-receipt", { ok: false, message: "This tab is muted (?mute=1)." }); return; }
  resetReadButton();
  const body = await post("/api/read", { rel: f.rel });
  showReceipt("a-receipt", body);
  if (body.ok) { readingButton = button; button.textContent = "Stop"; button.classList.add("on"); }
}

$("ask").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  $("question").value = "";
  startAnswer(question, "typed");
  const about = scope ? scope.title : null;
  if (about) $("a-question").textContent = `${question}  (about ${about})`;
  setStatus("thinking");
  const response = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, speak: $("speak").checked && !MUTED_TAB, rel: scope ? scope.rel : null }) });
  if (!response.ok) { showReceipt("a-receipt", await response.json()); setStatus("idle"); return; }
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
      if (msg.kind === "answer") finishAnswer(msg, "typed", about);
    }
  }
  setStatus("idle");
});

// live events from the voice loop (jarvis serve --listen)
const events = new EventSource("/api/events");
events.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  if (msg.kind === "status") { setStatus(msg.state); if (msg.state === "thinking" && msg.source !== "typed") startAnswer(msg.question, "voice"); }
  if (msg.kind === "level") setLevel(msg.level);
  if (msg.kind === "heard") $("a-question").textContent = "🎙 " + msg.text;
  if (msg.kind === "answer" && msg.source !== "typed") finishAnswer(msg, "voice");
  if (msg.kind === "stopped") $("a-receipt").textContent = "stopped";
  if (msg.kind === "scope") $("a-hint").textContent = msg.rel ? `🎙 Your next spoken question is about ${msg.title} only.` : "";
};

// ------------------------------------------------------------------ the Jarvis panel: brain, voice, ears, health
let shown = { brain: null, voice: null };

function setBadge(brain, voice) {
  const changed = shown.brain !== null && (shown.brain !== brain || shown.voice !== voice);
  shown = { brain, voice };
  $("badge").textContent = brain;
  $("badge").title = `thinking with ${brain} · speaking as ${voice.split("_")[1] || voice} · click to change`;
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

// ------------------------------------------------------------------ the left-hand panel: what's new, needs your eye
// "Since your last visit" is remembered in this browser only: a visit is a session with no 30-minute gap.
const VISIT_KEY = "jarvis.visit", VISIT_GAP_MS = 30 * 60 * 1000;
let visit = { since: null, lastSeen: null };
try { visit = { ...visit, ...JSON.parse(localStorage.getItem(VISIT_KEY) || "{}") }; } catch { /* private window */ }
if (visit.lastSeen && Date.now() - visit.lastSeen > VISIT_GAP_MS) visit.since = visit.lastSeen;
function touchVisit() { visit.lastSeen = Date.now(); try { localStorage.setItem(VISIT_KEY, JSON.stringify(visit)); } catch { /* ignore */ } }
touchVisit();
setInterval(touchVisit, 5 * 60 * 1000);

function ago(seconds) {
  const s = Math.max(0, Date.now() / 1000 - seconds);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 45) return `${Math.round(s / 86400)} days ago`;
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

async function loadOverview(fresh = false) {
  let o;
  try { o = await fetch("/api/overview" + (fresh ? "?fresh=1" : "")).then((r) => r.json()); } catch { return; }
  if (!o.changes) return;
  const since = visit.since ? visit.since / 1000 : null;
  const newCount = since ? o.changes.filter((c) => c.modified > since).length : 0;
  $("s-new-when").textContent = since ? (newCount ? `${newCount} since your last visit` : `nothing since ${ago(since)}`) : "latest changes";
  $("s-new-list").innerHTML = o.changes.map((c) => `
    <li class="${since && c.modified > since ? "fresh" : ""}">
      <a href="#" data-rel="${esc(c.rel)}" data-sha="${esc(c.sha)}" title="${esc(c.rel)}">${esc(c.title)}</a>
      <div class="s-meta">${ago(c.modified)}${c.others ? ` · +${c.others} other version${c.others === 1 ? "" : "s"}` : ""}</div>
      ${c.about ? `<div class="s-about">${esc(c.about)}</div>` : ""}
    </li>`).join("");
  for (const a of $("s-new-list").querySelectorAll("a[data-rel]")) a.onclick = (e) => {
    e.preventDefault();
    const n = bySha.get(a.dataset.sha) || byRel.get(a.dataset.rel);
    if (n) focusNode(n, true); else openFile(a.dataset.rel, false, "a-receipt");
  };

  const e = o.eye, items = [];
  const disk = e.unindexed.added + e.unindexed.changed + e.unindexed.removed;
  if (e.versions_to_review) items.push(`<a href="/versions">${e.versions_to_review} version group${e.versions_to_review === 1 ? "" : "s"} to review</a>`);
  if (disk) items.push(`${disk} file${disk === 1 ? "" : "s"} changed on disk since the last index ` +
    `<span class="s-meta">(${[e.unindexed.added && e.unindexed.added + " new", e.unindexed.changed && e.unindexed.changed + " edited", e.unindexed.removed && e.unindexed.removed + " removed"].filter(Boolean).join(", ")})</span>` +
    `<div class="s-meta">run <code>uv run jarvis index</code></div>`);
  if (e.without_summary) items.push(`${e.without_summary.toLocaleString()} file${e.without_summary === 1 ? "" : "s"} without a one-line summary<div class="s-meta">run <code>uv run jarvis summarize</code></div>`);
  if (e.preflight_failures) items.push(`<span class="warn">Preflight: ${e.preflight_failures} failing check${e.preflight_failures === 1 ? "" : "s"}</span>`);
  if (e.drill_passed === false) items.push(`<span class="warn">Wi-Fi drill failed: something left this Mac</span>`);
  $("s-eye-count").textContent = items.length ? String(items.length) : "all clear";
  $("s-eye-list").innerHTML = items.map((i) => `<div class="s-item">${i}</div>`).join("") +
    `<div class="s-meta">${e.indexed_at ? "Indexed " + ago(e.indexed_at) : "Never indexed"} · checked ${ago(o.at)}</div>`;
}

// the side panel steps aside while a document's details are open there; each section folds on a click of its heading
function layoutSide() { $("side").hidden = !$("panel").hidden; }
for (const id of ["s-new", "s-eye"]) $(id).querySelector(".s-head").onclick = () => {
  const folded = $(id).classList.toggle("folded");
  $(id).querySelector(".s-head").setAttribute("aria-expanded", String(!folded));
};
new MutationObserver(layoutSide).observe($("panel"), { attributes: true, attributeFilter: ["hidden"] });
layoutSide();
loadOverview();
setInterval(loadOverview, 5 * 60 * 1000);

$("panel-close").onclick = clearFocus;
$("answer-close").onclick = () => ($("answer").hidden = true);

// the reactor's coils: ten segments around the inner ring
$("jarvis-toggle").querySelector(".r-coils").innerHTML = Array.from({ length: 10 }, (_, i) =>
  `<rect x="57" y="25" width="6" height="9" rx="1.5" transform="rotate(${i * 36} 60 60)"/>`).join("");
init().catch((err) => { $("meta").textContent = "Could not load the galaxy: " + err; });
