/* Versions page: review the proposal with buttons instead of editing YAML. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let families = [];

function render() {
  const q = $("filter").value.trim().toLowerCase();
  const shown = families.filter((f) => !q || f.subject.toLowerCase().includes(q) || f.members.some((m) => m.rel.toLowerCase().includes(q)));
  $("families").innerHTML = shown.map((f) => {
    const options = [["accept", `accept: ${f.canonical.split("/").pop()} is current`], ["skip", "skip (no decision)"], ["review", "review later"],
      ...f.members.filter((m) => m.rel !== f.canonical).map((m) => [`override:${m.rel}`, `override: ${m.rel.split("/").pop()} is current`])];
    const rows = f.members.map((m) => `<tr><td>${m.version_group}</td><td>${esc(m.role)}</td><td>${esc(m.rel)}${m.copies ? ` (+${m.copies.length})` : ""}</td>` +
      `<td>${esc(m.version || "")}</td><td>${esc(m.date || "")} <span class="meta">${esc(m.date_source || "")}</span></td></tr>`).join("");
    const notes = (f.change_notes || []).map((n) => `<div>${esc(n).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")}</div>`).join("");
    return `<div class="family" data-id="${esc(f.id)}">
      <h3>${esc(f.subject)} <span class="conf-${esc(f.confidence)}">· ${esc(f.confidence)}</span> <span class="meta">· ${esc(f.kind)}</span></h3>
      <div class="meta">${esc((f.reasons || []).join("; "))}</div>
      <label>Decision <select data-id="${esc(f.id)}">${options.map(([v, l]) => `<option value="${esc(v)}" ${v === f.action ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
      <span class="receipt" id="r-${esc(f.id)}"></span>
      <table><tr><th>#</th><th>role</th><th>file</th><th>version</th><th>date</th></tr>${rows}</table>
      ${notes ? `<div class="notes">${notes}</div>` : ""}
    </div>`;
  }).join("");
  for (const sel of document.querySelectorAll("select[data-id]")) sel.onchange = () => save(sel.dataset.id, sel.value);
}

async function save(id, action) {
  const r = await fetch("/api/versions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ family: id, action }) });
  const body = await r.json();
  const receipt = document.getElementById("r-" + id);
  receipt.textContent = body.ok ? `saved · registry now ${body.registry.documents} documents` : body.error;
  receipt.className = body.ok ? "receipt" : "receipt bad";
  const fam = families.find((f) => f.id === id);
  if (body.ok && fam) fam.action = action;
}

fetch("/api/versions").then((r) => r.json()).then((d) => {
  families = d.families;
  const by = (c) => families.filter((f) => f.confidence === c).length;
  $("summary").textContent = d.note || `${families.length} families (high ${by("high")}, medium ${by("medium")}, low ${by("low")}) · proposal ${d.generated_at}`;
  render();
});
$("filter").addEventListener("input", render);
