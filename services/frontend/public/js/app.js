// The page: state, actions and render functions. One state object (S), one render per region, actions that change
// S and re-render. The React version turns each render function into a component and S into a store.
import { DataService } from "./data-service.js";
import { buildModel, lensesOf, EVIDENCE_LABEL } from "./model.js";
import { ConceptGraph } from "./graph.js";

const $ = (sel) => document.querySelector(sel);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
// Every string from the API or the agents goes through esc() before it is put into markup.
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const shortName = (a) => { if (!a) return "Unknown"; const p = a.split(" "); return p.length > 2 && /^(van|von|de|da|del)$/i.test(p[p.length - 2]) ? p.slice(-2).join(" ") : p[p.length - 1]; };
const fmt = (n) => (Math.round(n * 100) / 100).toFixed(2);
const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
const LAST_KEY = "polyhistor-last-exhibit";   // the last response, so a reload doesn't re-run the agents

// ---------- state ----------
const S = {
  resp: null, M: null,                 // the ExhibitResponse and the model built from it
  allLenses: [], fakeLenses: [],       // from GET /agent/health
  exhibit: [], locked: new Set(), hoverTheme: null, selected: null, hover: null, replacing: null,
  arrange: "force", showPool: false, weights: {}, pane: "lenses", records: new Map(),   // records: Artwork by id, fetched on demand
  pair: null, log: [], counts: { lock: 0, add: 0, remove: 0, swap: 0, pair: 0 }, busy: false,
};
const graph = new ConceptGraph($("#graph"), $("#graphWrap"), $("#tip"), {
  toggleLock: (t) => toggleLock(t), toggleLensLock: (l) => toggleLensLock(l),
  select: (id) => selectNode(id, true), hover: (id) => { S.hover = id; graph.style(gstate()); markCard(id, !!id); },
  hoverTheme: (t) => { S.hoverTheme = t; graph.style(gstate()); }, background: () => { if (S.selected || S.replacing) { S.selected = null; S.replacing = null; renderAll(); } },
}, DataService.imageUrl);
const gstate = () => ({ exhibit: new Set(S.exhibit), locked: S.locked, hoverTheme: S.hoverTheme, selected: S.selected, hover: S.hover, arrange: S.arrange, showPool: S.showPool, weights: S.weights });

// ---------- derived ----------
const inExhibit = (id) => S.exhibit.includes(id);
const P = (id) => S.M.paintings.get(id);
const edgesFor = (id) => S.M.edges.filter((e) => e.a === id || e.b === id);
/** Relevance as the page ranks it: the orchestrator's score, plus a nudge from the session's lens weights for the
 *  painting's links to the rest of the exhibit (locked themes count more). The orchestrator's number stays visible. */
function score(id) {
  const base = P(id)?.score ?? 0; let s = base;
  edgesFor(id).forEach((e) => { const other = e.a === id ? e.b : e.a; if (inExhibit(other) && (!S.locked.size || S.locked.has(e.theme))) s += 0.15 * e.weight * (S.weights[e.lens] ?? 0.25) * 4; });
  return s;
}

// ---------- log & toast ----------
function logIt(msg) { const d = new Date(); S.log.unshift({ t: d.toTimeString().slice(0, 5), msg }); if (S.log.length > 40) S.log.pop(); }
let toastT;
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 2400); }
document.addEventListener("click", (e) => { const b = e.target.closest("[data-toast]"); if (b) toast(b.dataset.toast); });
function setStatus(message, kind) {
  const s = $("#status"); s.className = "status" + (kind === "error" ? " error" : "");
  s.replaceChildren(); if (kind === "busy") s.appendChild(el("span", "spin")); s.appendChild(document.createTextNode(message));
}
function setStep(n) { document.querySelectorAll("#stepper .step").forEach((s) => { const k = Number(s.dataset.step); s.classList.toggle("done", k < n); s.classList.toggle("current", k === n); }); }

// ---------- actions ----------
function bump(lens, d) { if (lens in S.weights) S.weights[lens] = Math.min(1, Math.max(0, S.weights[lens] + d)); }
function addToExhibit(id) {
  if (inExhibit(id)) return;
  S.exhibit.push(id); S.counts.add++;
  P(id).lenses.forEach((l) => bump(l, +0.03));
  logIt(`Added "${P(id).title}" to the exhibit`); renderAll();
}
function removeFromExhibit(id) {
  if (!inExhibit(id)) return;
  S.exhibit = S.exhibit.filter((x) => x !== id); S.counts.remove++;
  P(id).lenses.forEach((l) => bump(l, -0.02));
  logIt(`Removed "${P(id).title}" from the exhibit`);
  if (S.replacing === id) S.replacing = null;
  renderAll();
}
function swap(outId, inId) {
  const i = S.exhibit.indexOf(outId); if (i < 0) return;
  S.exhibit[i] = inId; S.counts.swap++;
  // It takes the outgoing painting's place in its section and its role, so the exhibit keeps its structure
  const pick = S.M.pickOf.get(outId);
  if (pick) { S.M.pickOf.set(inId, { ...pick, artwork_id: inId, reason: `Swapped in by you for "${P(outId).title}".` }); S.M.pickOf.delete(outId); }
  P(inId).lenses.forEach((l) => bump(l, +0.03));
  logIt(`Replaced "${P(outId).title}" with "${P(inId).title}"`);
  S.selected = inId; S.replacing = null; renderAll();
}
function setLock(t, on, quiet) {
  if (on) S.locked.add(t); else S.locked.delete(t);
  S.counts.lock++;
  bump(S.M.THEME[t].lens, on ? 0.02 : -0.01);
  if (!quiet) logIt(`${on ? "Locked" : "Unlocked"} "${S.M.THEME[t].label}"`);
}
function toggleLock(t) { setLock(t, !S.locked.has(t)); renderAll(); }
function toggleLensLock(lens) {
  const ts = S.M.themes.filter((t) => t.lens === lens).map((t) => t.id);
  const allOn = ts.every((t) => S.locked.has(t));
  ts.forEach((t) => setLock(t, !allOn, true));
  logIt(`${allOn ? "Unlocked" : "Locked"} every ${lens} theme`); renderAll();
}
function clearLocks() { S.locked.clear(); logIt("Cleared locked themes"); renderAll(); }
function selectNode(id, switchPane) { S.selected = id; if (switchPane) S.pane = "detail"; renderAll(); }
function pickPair(win, lose) {
  S.counts.pair++;
  P(win).lenses.forEach((l) => bump(l, +0.02)); P(lose).lenses.forEach((l) => bump(l, -0.01));
  logIt(`Preferred "${P(win).title}" over "${P(lose).title}"`);
  S.pair = null; renderAll();
}
function newPair() {
  const pool = [...S.M.paintings.keys()]; if (pool.length < 2) return null;
  const a = pool[Math.floor(Math.random() * pool.length)];
  let b = a, tries = 0; while (b === a && tries++ < 20) b = pool[Math.floor(Math.random() * pool.length)];
  return b === a ? null : [a, b];
}
function rerank() { S.exhibit = [...S.exhibit].sort((x, y) => score(y) - score(x)); logIt("Re-ranked the exhibit by score"); renderAll(); }

// ---------- thumbnails ----------
const missing = new Set();
function thumbHTML(id, cls) {
  const p = P(id), lens = [...p.lenses][0]; const c = S.M.LENS[lens]?.color || "#888";
  return `<div class="thumb ${cls || ""} ${missing.has(id) ? "missing" : ""}" style="--sw:${c}"><img src="${DataService.imageUrl(id)}" alt="${esc(p.title)}" loading="lazy" data-img="${esc(id)}"></div>`;
}
const swStyle = (id) => `--sw:${missing.has(id) ? (S.M.LENS[[...P(id).lenses][0]]?.color || "#888") : `url('${DataService.imageUrl(id)}')`}`;
document.addEventListener("error", (e) => { const t = e.target; if (t && t.tagName === "IMG" && t.dataset.img) { missing.add(t.dataset.img); t.closest(".thumb")?.classList.add("missing"); } }, true);

// ---------- generate ----------
function renderLensPicks() {
  const box = $("#lensPicks"); box.replaceChildren();
  S.allLenses.forEach((id) => {
    const lab = el("label", "lens-pick on"); lab.style.setProperty("--lc", colorOf(id));
    lab.innerHTML = `<input type="checkbox" value="${esc(id)}" checked><span class="dot"></span>${esc(id)}${S.fakeLenses.includes(id) ? ` <span class="fk" title="AGENT_FAKE: this lens answers from the fixture">fake</span>` : ""}`;
    lab.querySelector("input").addEventListener("change", (e) => lab.classList.toggle("on", e.target.checked));
    box.appendChild(lab);
  });
}
function colorOf(lens) { return getComputedStyle(document.documentElement).getPropertyValue({ visual: "--lens-visual", artist: "--lens-artist", historical: "--lens-historical", literary: "--lens-literary" }[lens] || "--lens-5").trim(); }
const numberOrNull = (sel) => { const v = $(sel).value.trim(); return v === "" ? null : Number(v); };

$("#briefForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const brief = $("#brief").value.trim(); if (!brief || S.busy) return;
  const lenses = [...document.querySelectorAll("#lensPicks input:checked")].map((i) => i.value);
  const req = { brief, exhibit_size: Math.min(30, Math.max(1, Number($("#size").value) || 10)),
    filters: { date_from: numberOrNull("#dateFrom"), date_to: numberOrNull("#dateTo") }, debug: $("#debug").checked };
  if (lenses.length && lenses.length < S.allLenses.length) req.lenses = lenses;
  S.busy = true; $("#goBtn").disabled = true;
  const real = (req.lenses || S.allLenses).filter((l) => !S.fakeLenses.includes(l));
  setStatus(real.length ? `Running ${(req.lenses || S.allLenses).length} lenses (${real.length} with Claude: 30 s to a few minutes)…` : "Running the fake lenses…", "busy");
  const started = performance.now();
  try {
    const resp = await DataService.exhibits(req);
    load(resp);
    const secs = ((performance.now() - started) / 1000).toFixed(1);
    const failed = Object.keys(resp.failed_lenses || {});
    setStatus(`${resp.exhibit.length} paintings from ${Object.keys(resp.lenses).length} lens${Object.keys(resp.lenses).length === 1 ? "" : "es"} in ${secs} s` + (failed.length ? ` · failed: ${failed.join(", ")}` : ""), failed.length ? "error" : "");
    try { localStorage.setItem(LAST_KEY, JSON.stringify(resp)); } catch { /* storage unavailable */ }
  } catch (err) {
    setStatus(err.status ? `The agents answered ${err.message}` : `The agents are not reachable (${err.message}). Is the app running (make run)?`, "error");
  } finally { S.busy = false; $("#goBtn").disabled = false; }
});
$("#brief").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#briefForm").requestSubmit(); });

function load(resp) {
  S.resp = resp; S.M = buildModel(resp, S.allLenses);
  S.exhibit = [...resp.exhibit]; S.locked = new Set(); S.hoverTheme = null; S.selected = null; S.hover = null; S.replacing = null;
  S.weights = { ...S.M.weights }; S.records = new Map(); S.pair = null; S.pane = "lenses";
  S.counts = { lock: 0, add: 0, remove: 0, swap: 0, pair: 0 }; S.log = [];
  graph.clear(); missing.clear();
  $("#brief").value = resp.brief;
  $("#graphEmpty").hidden = true;
  $("#exhibitSub").classList.toggle("clamp", !!S.M.argument);
  $("#exhibitSub").onclick = () => $("#exhibitSub").classList.toggle("open");
  $("#exhibitSub").title = S.M.argument ? "Click to read the whole opening text" : "";
  $("#exhibitSub").textContent = S.M.argument
    || "The paintings in the checklist, in the orchestrator's order. Select one to see why it belongs; the concept graph on the right holds the whole candidate pool.";
  setStep(2); logIt("Exhibit generated"); renderAll(true);
}

// ---------- controls ----------
function renderControls() {
  const c = $("#controls"); c.replaceChildren();
  if (!S.M) { c.appendChild(el("span", "label", "Lenses on the rim, paintings inside. Lock a theme to see what it holds together.")); return; }
  $("#poolHint").textContent = `${S.M.paintings.size} paintings in the candidate pool · ${S.M.themes.length} themes · ${S.M.edges.length} relationships`;
  if (S.locked.size) {
    c.appendChild(el("span", "label", "Locked:"));
    [...S.locked].map((t) => S.M.THEME[t]).sort((a, b) => a.lens.localeCompare(b.lens)).forEach((t) => {
      const chip = el("span", "lock", `<i></i>${esc(t.label)}`); chip.style.setProperty("--lc", t.color);
      const x = el("button", null, "×"); x.setAttribute("aria-label", `Unlock ${t.label}`); x.addEventListener("click", () => toggleLock(t.id));
      chip.appendChild(x); c.appendChild(chip);
    });
    const clr = el("button", "clear", "Clear"); clr.addEventListener("click", clearLocks); c.appendChild(clr);
  } else {
    c.appendChild(el("span", "label", `Showing ${S.showPool ? "every candidate" : "the exhibit"} and the pairs between paintings. Hover a painting or a dot on the rim to see its links; click a dot to keep a theme.`));
  }
  const ar = el("div", "arrange");
  [["force", "Cluster"], ["timeline", "Timeline"]].forEach(([k, l]) => {
    const b = el("button", S.arrange === k ? "on" : "", l);
    b.addEventListener("click", () => { S.arrange = k; logIt(`Arranged the graph as ${l.toLowerCase()}`); renderAll(true); });
    ar.appendChild(b);
  });
  const pool = el("button", S.showPool ? "on" : "", S.showPool ? "All candidates" : "Exhibit only");
  pool.title = "Show the whole candidate pool, or only the exhibit";
  pool.addEventListener("click", () => { S.showPool = !S.showPool; renderAll(true); });
  ar.appendChild(pool);
  c.appendChild(ar);
}

// ---------- exhibit grid ----------
function renderGrid() {
  const g = $("#grid"); g.replaceChildren();
  $("#exhibitCount").textContent = S.M ? `${S.exhibit.length} paintings` : "";
  if (!S.M) return;
  const cards = S.exhibit.map((id, i) => [id, i]);
  const groups = S.M.sections.length
    ? [...S.M.sections.map((s) => ({ s, items: cards.filter(([id]) => S.M.pickOf.get(id)?.section_id === s.id) })),
       { s: null, items: cards.filter(([id]) => !S.M.sections.some((s) => S.M.pickOf.get(id)?.section_id === s.id)) }]
    : [{ s: null, items: cards }];
  groups.forEach(({ s, items }) => {
    if (S.M.sections.length && (s || items.length)) {
      const h = el("div", "section-head");
      h.innerHTML = s ? `<h3>${esc(s.title)}<span class="rating">${esc(s.rating)} · ${items.length} of ${s.slots}</span></h3><div class="idea">${esc(s.idea)}</div>`
        : `<h3>Added by you</h3>`;
      g.appendChild(h);
    }
    items.forEach(([id, i]) => renderCard(g, id, i));
  });
  const n = S.M.paintings.size - S.exhibit.length;
  const add = el("div", "card add-card");
  add.innerHTML = `<b>${n} more in the candidate pool</b><span>Dashed nodes in the graph. Lock a theme to see how they connect, then add or swap.</span>`;
  g.appendChild(add);
}
function renderCard(g, id, i) {
    const p = P(id), role = S.M.pickOf.get(id)?.role;
    const card = el("div", "card" + (S.selected === id ? " selected" : "") + (S.hover === id ? " hot" : ""));
    card.dataset.id = id;
    card.innerHTML = `<span class="num">${i + 1}</span>${thumbHTML(id)}
      ${role ? `<div class="role">${esc(role)}</div>` : ""}<div class="t">${esc(p.title)}</div><div class="a">${esc(p.artist || "Unknown artist")}</div>
      <div class="m"><span>${esc(p.date || "")}</span><span title="orchestrator score">${fmt(p.score)}</span></div>
      <div class="lenses">${lensesOf(S.M, id).map((l) => `<span class="dot" style="--lc:${l.color}" title="found by the ${esc(l.label.toLowerCase())} lens"></span>`).join("")}</div>
      <div class="actions"><button class="btn small" data-act="connections">Connections</button><button class="btn small" data-act="replace">Replace</button></div>`;
    card.addEventListener("click", (e) => { const act = e.target.closest("[data-act]"); if (act && act.dataset.act === "replace") S.replacing = id; selectNode(id, true); });
    card.addEventListener("mouseenter", () => { S.hover = id; graph.style(gstate()); });
    card.addEventListener("mouseleave", () => { S.hover = null; graph.style(gstate()); });
    g.appendChild(card);
}
function markCard(id, on) { document.querySelectorAll(".card[data-id]").forEach((c) => c.classList.toggle("hot", on && c.dataset.id === id)); }

// ---------- lenses pane ----------
function renderLenses() {
  const pane = $("#pane-lenses"); pane.replaceChildren();
  if (!S.M) { pane.appendChild(el("div", "exhibit-sub", "Each lens is a specialist curator: it reads the brief its own way, searches the collection several times per theme, looks at the paintings, and explains every link. Their results appear here.")); $("#lensPill").textContent = ""; return; }
  $("#lensPill").textContent = S.M.lenses.filter((l) => l.result).length || "";
  if (S.fakeLenses.length) pane.appendChild(el("div", "note warn", `Fake lenses (AGENT_FAKE): ${esc(S.fakeLenses.join(", "))} answer from a canned fixture, not from Claude.`));
  [...S.M.lenses].sort((a, b) => (b.weight - a.weight)).forEach((l) => {
    const box = el("div", "lens-box" + (l.failed ? " failed" : "")); box.style.setProperty("--lc", l.color);
    if (!l.result) {
      box.innerHTML = `<div class="row"><span class="dot"></span><span class="name">${esc(l.label)}</span><span class="meta">${l.failed ? "failed" : "not run"}</span></div>${l.failed ? `<div class="summary">${esc(l.failed)}</div>` : ""}`;
      pane.appendChild(box); return;
    }
    const r = l.result, nP = new Set(r.links.map((x) => x.artwork_id)).size;
    box.innerHTML = `<div class="row"><span class="dot"></span><span class="name">${esc(l.label)}</span><span class="meta">${r.themes.length} themes · ${nP} paintings · ${r.tool_calls.length} tool calls</span>
        <div class="wbar" title="weight ${fmt(l.weight)}"><i style="width:${Math.round(S.weights[l.id] * 100)}%"></i></div></div>
      <div class="summary">${esc(r.summary)}</div>
      <details><summary>Reasoning</summary><p>${esc(r.reasoning || "(none given)")}</p></details>`;
    r.themes.forEach((t) => {
      const T = S.M.THEME[t.theme_id]; const works = [...S.M.paintings.values()].filter((p) => p.themes[t.theme_id]).sort((x, y) => y.themes[t.theme_id].strength - x.themes[t.theme_id].strength);
      const row = el("div", "theme-row");
      row.innerHTML = `<span class="dot" style="--lc:${T?.color}"></span><div><div class="tn"><button data-lock="${esc(t.theme_id)}">${esc(t.name)}</button>${S.locked.has(t.theme_id) ? ' <span class="meta">· locked</span>' : ""}</div>
        <div class="td">${esc(t.description)}</div>${t.rationale ? `<div class="tr">${esc(t.rationale)}</div>` : ""}
        <div class="chips">${works.map((p) => `<span class="chip ${inExhibit(p.id) ? "in" : ""}"><span class="sw" style="${swStyle(p.id)}"></span><button data-sel="${esc(p.id)}">${esc(shortName(p.artist))}, ${esc(clip(p.title, 26))}</button> ${p.themes[t.theme_id].strength.toFixed(1)}</span>`).join("")}</div></div>`;
      row.querySelector("[data-lock]").addEventListener("click", () => toggleLock(t.theme_id));
      row.querySelectorAll("[data-sel]").forEach((b) => b.addEventListener("click", () => selectNode(b.dataset.sel, true)));
      box.appendChild(row);
    });
    if (l.trace) {
      const tr = el("details", "trace"); tr.innerHTML = `<summary>Trace: ${l.trace.length} turn${l.trace.length === 1 ? "" : "s"}</summary>`;
      l.trace.forEach((turn) => {
        const d = el("div", "turn"); d.innerHTML = `<b>Turn ${turn.turn}</b> ${esc(clip(turn.text, 400))}${(turn.calls || []).map((c) => `<div><code>${esc(c.name)}(${esc(clip(JSON.stringify(c.arguments || {}), 120))})</code> → ${esc(clip(String(c.result ?? ""), 160))}</div>`).join("")}`;
        tr.appendChild(d);
      });
      box.appendChild(tr);
    }
    pane.appendChild(box);
  });
}

// ---------- detail pane ----------
async function fetchRecord(id) {
  if (S.records.has(id)) return S.records.get(id);
  try { const rec = await DataService.artwork(id); S.records.set(id, rec); return rec; } catch { S.records.set(id, null); return null; }
}
function renderDetail() {
  const pane = $("#pane-detail"); pane.replaceChildren();
  if (!S.M) { pane.appendChild(el("div", "exhibit-sub", "Generate an exhibit, then select a painting in the grid or the graph.")); return; }
  if (!S.selected) { pane.appendChild(el("div", "exhibit-sub", "Select a painting in the exhibit or a node in the graph to see its themes, every lens's explanation and evidence, and actions.")); return; }
  const id = S.selected, p = P(id), edges = edgesFor(id), inEx = inExhibit(id), rec = S.records.get(id);
  const head = el("div", "top");
  head.innerHTML = `${thumbHTML(id)}<div><h4>${esc(p.title)}</h4><div class="a">${esc(p.artist || "Unknown artist")}${p.date ? ", " + esc(p.date) : ""}</div>
    <div class="m">${rec ? `${esc([rec.medium, rec.place_of_origin, rec.style].filter(Boolean).join(" · "))}<br>` : ""}Score ${fmt(p.score)} · found by ${lensesOf(S.M, id).map((l) => esc(l.label.toLowerCase())).join(", ")} · ${edges.length} relationship${edges.length === 1 ? "" : "s"}${rec?.source_url ? `<br><a href="${esc(rec.source_url)}" target="_blank" rel="noopener">View the catalog record</a>` : ""}</div>
    <div style="margin-top:8px"><span class="status-chip ${inEx ? "in" : ""}">${inEx ? `In exhibit as #${S.exhibit.indexOf(id) + 1}` : "Candidate"}</span></div></div>`;
  pane.appendChild(head);
  const pick = S.M.pickOf.get(id), section = pick && S.M.sections.find((s) => s.id === pick.section_id);
  if (pick) pane.appendChild(el("div", "exhibit-sub", `<b>${esc(pick.role)}</b> in <b>${esc(section?.title || pick.section_id)}</b>: ${esc(pick.reason)}`));
  const myPairs = S.M.pairs.filter((x) => x.a === id || x.b === id);
  if (myPairs.length) {
    const g = el("div", "conn-group"); g.innerHTML = `<h5>Pairs <span style="color:var(--muted);font-weight:400">· ${myPairs.length}</span></h5>`;
    myPairs.forEach((x) => {
      const other = x.a === id ? x.b : x.a, q = P(other), lc = S.M.LENS[x.lens]?.color || "#888"; const row = el("div", "conn"); row.style.setProperty("--tc", lc);
      row.innerHTML = `<div><span class="who"><button data-go="${esc(other)}">${esc(shortName(q.artist))}, ${esc(q.title)}</button></span> <span class="tp">${esc(x.type)} · by ${esc(x.proposed_by)} · ${inExhibit(other) ? "in exhibit" : "candidate"}</span></div>
        <div class="ev">${esc(x.explanation)}</div>`;
      row.querySelector("[data-go]").addEventListener("click", () => selectNode(other, true));
      g.appendChild(row);
    });
    pane.appendChild(g);
  }
  if (rec === undefined) { fetchRecord(id).then(() => { if (S.selected === id) renderDetail(); }); }
  if (rec?.description) {
    const d = el("div", "desc", esc(rec.description)); pane.appendChild(d);
    const more = el("button", "more", "Read more"); more.addEventListener("click", () => { d.classList.toggle("open"); more.textContent = d.classList.contains("open") ? "Show less" : "Read more"; }); pane.appendChild(more);
  }
  const tags = el("div", "tags");
  Object.values(p.themes).sort((a, b) => b.strength - a.strength).forEach((l) => {
    const th = S.M.THEME[l.theme_id]; const b = el("button", "tag" + (S.locked.has(l.theme_id) ? " locked" : ""), `${esc(th.label)} <span style="opacity:.75">${l.strength.toFixed(1)}</span>`);
    b.style.setProperty("--tc", th.color); b.title = (S.locked.has(l.theme_id) ? "Unlock" : "Lock") + " this theme";
    b.addEventListener("click", () => toggleLock(l.theme_id)); tags.appendChild(b);
  });
  pane.appendChild(tags);
  const acts = el("div", "acts");
  if (inEx) {
    const rm = el("button", "btn small", "Remove from exhibit"); rm.addEventListener("click", () => removeFromExhibit(id));
    const rp = el("button", "btn small" + (S.replacing === id ? " primary" : ""), "Find a replacement"); rp.addEventListener("click", () => { S.replacing = S.replacing === id ? null : id; renderAll(); });
    acts.append(rm, rp);
  } else {
    const ad = el("button", "btn small primary", "Add to exhibit"); ad.addEventListener("click", () => addToExhibit(id)); acts.append(ad);
    if (S.replacing && S.replacing !== id) { const sw = el("button", "btn small", `Use in place of #${S.exhibit.indexOf(S.replacing) + 1}`); sw.addEventListener("click", () => swap(S.replacing, id)); acts.append(sw); }
  }
  pane.appendChild(acts);

  if (inEx && S.replacing === id) {
    const cands = [...S.M.paintings.values()].filter((q) => !inExhibit(q.id)).map((q) => {
      const shared = S.M.edges.filter((e) => (e.a === q.id && e.b === id) || (e.b === q.id && e.a === id));
      const toOthers = S.M.edges.filter((e) => (e.a === q.id && inExhibit(e.b) && e.b !== id) || (e.b === q.id && inExhibit(e.a) && e.a !== id));
      const w = (e) => e.weight * (S.weights[e.lens] ?? 0.25) * 4 * ((S.locked.size && S.locked.has(e.theme)) ? 1.6 : 1);
      // The curator's bench for the outgoing painting's section counts first; pairs with the rest of the exhibit next
      const sec = S.M.pickOf.get(id)?.section_id, bench = sec ? S.M.bench[sec] || [] : [];
      const pairsIn = S.M.pairs.filter((x) => (x.a === q.id && inExhibit(x.b) && x.b !== id) || (x.b === q.id && inExhibit(x.a) && x.a !== id)).length;
      const fit = q.score * 0.3 + shared.reduce((s, e) => s + w(e), 0) * 1.5 + toOthers.reduce((s, e) => s + w(e), 0) * 0.4
        + (bench.includes(q.id) ? 1.5 : 0) + 0.5 * pairsIn;
      return { q, fit, shared, toOthers };
    }).sort((x, y) => y.fit - x.fit).slice(0, 5);
    const box = el("div", "conn-group");
    box.appendChild(el("h5", null, "Replacements, ranked by the section's bench, shared themes, pairs, locked themes and your lens weights"));
    const list = el("div", "swap-list");
    cands.forEach(({ q, fit, shared, toOthers }) => {
      const row = el("div", "swap");
      const why = shared.length ? `shares ${shared.slice(0, 3).map((e) => S.M.THEME[e.theme].label.toLowerCase()).join(", ")}` : toOthers.length ? `${toOthers.length} link${toOthers.length === 1 ? "" : "s"} to the rest of the exhibit` : `score ${fmt(q.score)}, no shared theme`;
      row.innerHTML = `<span class="sw" style="${swStyle(q.id)}"></span><div><div>${esc(shortName(q.artist))}, <i>${esc(q.title)}</i></div><div class="why">${esc(why)} · fit ${fmt(fit)}</div></div>`;
      const b = el("button", "btn small primary", "Replace"); b.addEventListener("click", () => swap(id, q.id));
      row.appendChild(b); list.appendChild(row);
    });
    if (!cands.length) list.appendChild(el("div", "exhibit-sub", "Every painting in the pool is already in the exhibit."));
    box.appendChild(list); pane.appendChild(box);
  }

  // Why it belongs: every lens's links for this painting, with the explanation and the evidence behind it
  S.M.lenses.forEach((l) => {
    const mine = S.M.links.filter((x) => x.artwork_id === id && x.lens === l.id); if (!mine.length) return;
    const g = el("div", "conn-group");
    g.innerHTML = `<h5><span class="dot" style="--lc:${l.color}"></span>${esc(l.label)} <span style="color:var(--muted);font-weight:400">· ${mine.length}</span></h5>`;
    mine.sort((a, b) => b.strength - a.strength).forEach((x) => {
      const t = S.M.THEME[x.theme_id]; const row = el("div", "conn"); row.style.setProperty("--tc", t.color);
      row.innerHTML = `<div><span class="who"><button data-lock="${esc(t.id)}">${esc(t.label)}</button></span> <span class="tp">${S.locked.has(t.id) ? "locked" : ""}</span></div>
        <div class="wbar" title="strength ${x.strength.toFixed(2)}"><i style="width:${Math.round(x.strength * 100)}%"></i></div>
        <div class="ev">${esc(x.explanation)}</div>
        <div class="src"><span class="g ${x.support === "grounded" ? "" : "inf"}" style="color:${t.color}">${x.support}</span>${x.evidence.map((e) => `<span><span class="kind">${esc(EVIDENCE_LABEL[e.kind] || e.kind)}</span> ${esc(clip(e.detail, 160))}${e.source_url ? ` <a href="${esc(e.source_url)}" target="_blank" rel="noopener">source</a>` : ""}</span>`).join("")}</div>`;
      row.querySelector("[data-lock]").addEventListener("click", () => toggleLock(t.id));
      g.appendChild(row);
    });
    pane.appendChild(g);
  });

  // Related paintings through shared themes
  if (edges.length) {
    const g = el("div", "conn-group"); g.innerHTML = `<h5>Related through shared themes <span style="color:var(--muted);font-weight:400">· ${edges.length}</span></h5>`;
    edges.sort((a, b) => (b.grounded - a.grounded) || (b.weight - a.weight)).slice(0, 12).forEach((e) => {
      const other = e.a === id ? e.b : e.a, q = P(other), t = S.M.THEME[e.theme]; const row = el("div", "conn"); row.style.setProperty("--tc", t.color);
      row.innerHTML = `<div><span class="who"><button data-go="${esc(other)}">${esc(shortName(q.artist))}, ${esc(q.title)}</button></span> <span class="tp">${inExhibit(other) ? "in exhibit" : "candidate"} · ${esc(t.label)}</span></div>
        <div class="wbar"><i style="width:${Math.round(e.weight * 100)}%"></i></div>
        <div class="src"><span class="g ${e.grounded ? "" : "inf"}" style="color:${t.color}">${e.grounded ? "grounded" : "inferred"}</span> ${esc(clip((e.a === id ? e.lb : e.la).explanation, 140))}</div>`;
      row.querySelector("[data-go]").addEventListener("click", () => selectNode(other, true));
      g.appendChild(row);
    });
    pane.appendChild(g);
  }
}

// ---------- session pane ----------
function renderSession() {
  const pane = $("#pane-session"); pane.replaceChildren();
  const total = Object.values(S.counts).reduce((a, b) => a + b, 0);
  $("#sessionPill").textContent = total || "";
  if (!S.M) { pane.appendChild(el("div", "exhibit-sub", "Lens weights and the choices you make in a session appear here.")); return; }
  pane.appendChild(el("div", "exhibit-sub", (Object.keys(S.resp.weights || {}).length ? "The orchestrator's weight per lens for this brief (the brain node); " : "The orchestrator sent no lens weights yet (the brain node is not built), so every lens starts equal; ") + "drag to change how much each lens counts in re-ranking and replacements. Locks, adds, removes and pair answers nudge them too; in the product they become training pairs."));
  const w = el("div", "weights");
  S.M.lenses.forEach((l) => {
    w.appendChild(el("div", "name", `<span class="dot" style="--lc:${l.color}"></span>${esc(l.label)}`));
    const r = el("input"); r.type = "range"; r.min = 0; r.max = 1; r.step = 0.01; r.value = S.weights[l.id] ?? 0; r.style.setProperty("--lc", l.color); r.id = "w-" + l.id; r.setAttribute("aria-label", `${l.label} weight`);
    r.addEventListener("input", () => { S.weights[l.id] = Number(r.value); r.nextSibling.textContent = fmt(S.weights[l.id]); });
    r.addEventListener("change", () => { logIt(`Set the ${l.id} weight to ${fmt(S.weights[l.id])}`); renderAll(); });
    w.appendChild(r); w.appendChild(el("div", "v", fmt(S.weights[l.id] ?? 0)));
  });
  pane.appendChild(w);
  if (!S.pair) S.pair = newPair();
  if (S.pair) {
    const [a, b] = S.pair; const pa = P(a), pb = P(b);
    const box = el("div", "pair");
    box.innerHTML = `<div class="q">Quick check: which fits the brief better?</div><div class="ab">
      <button class="opt" data-w="${esc(a)}" data-l="${esc(b)}"><span class="sw" style="${swStyle(a)}"></span><div><b>${esc(pa.title)}</b><span>${esc(shortName(pa.artist))}${pa.year ? ", " + pa.year : ""}</span></div></button>
      <button class="opt" data-w="${esc(b)}" data-l="${esc(a)}"><span class="sw" style="${swStyle(b)}"></span><div><b>${esc(pb.title)}</b><span>${esc(shortName(pb.artist))}${pb.year ? ", " + pb.year : ""}</span></div></button></div>
      <div class="hint">Pairs are sampled from the candidate pool. Each answer is one preference pair; saving them needs user accounts (Milestone 4).</div>`;
    box.querySelectorAll(".opt").forEach((o) => o.addEventListener("click", () => pickPair(o.dataset.w, o.dataset.l)));
    pane.appendChild(box);
  }
  const st = el("div", "stats");
  st.innerHTML = `<span><b>${S.counts.lock}</b> theme locks</span><span><b>${S.counts.add}</b> added</span><span><b>${S.counts.remove}</b> removed</span><span><b>${S.counts.swap}</b> swapped</span><span><b>${S.counts.pair}</b> pairs</span>`;
  pane.appendChild(st);
  const log = el("div", "log");
  S.log.slice(0, 12).forEach((l) => log.appendChild(el("div", null, `<span class="t">${l.t}</span><span>${esc(l.msg)}</span>`)));
  pane.appendChild(log);
}

// ---------- tabs, theme, full screen, export ----------
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => { S.pane = t.dataset.pane; renderPanes(); $(".lower").classList.remove("collapsed"); $("#collapseBtn").textContent = "Hide"; }));
function renderPanes() {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.dataset.pane === S.pane));
  ["lenses", "detail", "session"].forEach((p) => { $("#pane-" + p).hidden = p !== S.pane; });
}
$("#themeBtn").addEventListener("click", () => {
  const r = document.documentElement; const cur = r.dataset.theme;
  const dark = cur ? cur === "dark" : (window.matchMedia ? matchMedia("(prefers-color-scheme: dark)").matches : false);
  r.dataset.theme = dark ? "light" : "dark";
  try { localStorage.setItem("polyhistor-theme", r.dataset.theme); } catch { /* storage unavailable */ }
  if (S.resp) { const keep = { exhibit: S.exhibit, locked: S.locked, weights: S.weights }; S.M = buildModel(S.resp, S.allLenses); Object.assign(S, keep); renderAll(true); } else renderLensPicks();
});
try { const t = localStorage.getItem("polyhistor-theme"); if (t) document.documentElement.dataset.theme = t; } catch { /* ignore */ }
const aside = $(".concept");
function setFull(on) {
  aside.classList.toggle("full", on);
  $("#fullBtn").textContent = on ? "Exit full screen" : "Full screen";
  if (!on) $(".lower").classList.remove("collapsed");
  setTimeout(() => { if (S.M) graph.render(S.M, gstate(), true); }, 30);
}
$("#fullBtn").addEventListener("click", () => setFull(!aside.classList.contains("full")));
$("#collapseBtn").addEventListener("click", () => { const l = $(".lower"); l.classList.toggle("collapsed"); $("#collapseBtn").textContent = l.classList.contains("collapsed") ? "Show" : "Hide"; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && aside.classList.contains("full")) setFull(false); });
$("#reorderBtn").addEventListener("click", () => { if (S.M) rerank(); });
$("#exportBtn").addEventListener("click", () => {
  if (!S.resp) return;
  const out = { ...S.resp, exhibit: S.exhibit, session: { weights: S.weights, locked: [...S.locked], counts: S.counts, log: S.log } };
  const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `exhibit-${(S.resp.brief || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40)}.json`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000); logIt("Exported the exhibit as JSON");
});

function renderAll(restartLayout) {
  renderControls(); renderGrid();
  if (S.M) graph.render(S.M, gstate(), restartLayout);
  renderLenses(); renderDetail(); renderSession(); renderPanes();
  if (S.M && (S.counts.add || S.counts.remove || S.counts.swap || S.counts.lock)) setStep(3);
}
let rT; window.addEventListener("resize", () => { clearTimeout(rT); rT = setTimeout(() => { if (S.M) graph.render(S.M, gstate(), false); }, 120); });

// ---------- boot ----------
async function boot() {
  renderAll();
  try {
    const h = await DataService.agentHealth();
    S.allLenses = h.lenses || []; S.fakeLenses = h.fake_lenses || [];
    $("#health").innerHTML = `<b>Agents</b> ${esc(h.model)}${S.fakeLenses.length ? `<br><span class="fake">fake: ${esc(S.fakeLenses.join(", "))}</span>` : ""}`;
  } catch (err) {
    S.allLenses = ["artist", "historical", "literary", "visual"];
    $("#health").innerHTML = `<b>Agents</b> not reachable`;
    setStatus("The agent service is not reachable yet; it answers once the API has loaded its indexes.", "error");
  }
  try { const a = await DataService.apiHealth(); const v = a.versions || {}; $("#health").innerHTML += `<br><b>Data</b> ${esc(v.dataset_version || "?")} · ${a.catalog_size ?? "?"} paintings`; } catch { $("#health").innerHTML += `<br><b>API</b> not reachable`; }
  renderLensPicks();
  try {
    const last = localStorage.getItem(LAST_KEY);
    if (last) { load(JSON.parse(last)); setStatus("Showing the last generated exhibit from this browser. Generate again for a fresh one."); }
  } catch { /* nothing cached */ }
}
boot();
