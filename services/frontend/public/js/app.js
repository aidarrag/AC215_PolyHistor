// The curator's page: state, actions and rendering. A brief in; an exhibit out, organised as ideas (the curator's
// sections), each with its angles (the lenses' themes, coloured by lens) and its paintings; a map of the same
// structure; and a panel for one painting: why it's here, what each lens saw, its pairs, and swap / remove / add.
// Owners: Alex (first version), Moksha (this simplified version). What the agents send: ExhibitResponse
// (packages/polyhistor_schema); how the page reads it: js/model.js.

import { DataService } from "./data-service.js";
import { EVIDENCE_LABEL, bestIdea, buildModel, ideasOf, support, unusedThemes } from "./model.js";
import { ExhibitMap } from "./map.js";

const LAST_KEY = "polyhistor-last-exhibit";   // the last response, so a reload doesn't re-run the agents
const JOB_KEY = "polyhistor-job";              // a run in progress, so a reload picks it up again
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const byline = (p) => [p.artist || "Unknown artist", p.date].filter(Boolean).join(", ");

// ---------- state ----------
const S = {
  resp: null, M: null, ideas: [], ideaOf: new Map(),   // ideaOf: painting -> the idea (section) it belongs to
  exhibit: [], selected: null, swapping: false, browsing: false,
  scope: "exhibit",   // the map shows the current exhibit, or "all": every painting the lenses found...
  only: new Set(),    // ...or, when lenses are chosen above the map, everything those lenses found
  theme: null,   // the panel shows: a painting (selected) > a theme (clicked angle) > the chosen lenses
  lenses: [], records: new Map(), near: null, busy: false,   // near: image neighbours in the pool, fetched on first use
  keep: new Set(),   // paintings the user chose (swapped in, added, or marked Keep): a refinement keeps them
};
const map = new ExhibitMap($("#map"), $("#mapWrap"), $("#tip"), { select: (id) => select(id), openTheme: (t) => openTheme(t), background: () => back() }, DataService.imageUrl);
const P = (id) => S.M.paintings.get(id);
const inExhibit = (id) => S.exhibit.includes(id);
const ideaById = (id) => S.ideas.find((i) => i.id === id);

/** The curator's role (anchor / support / bridge) in words a curator reads, or "" when it adds nothing:
 *  an anchor is the idea's key work; a bridge also ties to another idea, named; a support needs no label. */
function roleLabel(id) {
  const role = S.M.pickOf.get(id)?.role;
  if (role === "anchor") return "Key work";
  if (role !== "bridge") return "";
  const own = S.ideaOf.get(id), themes = P(id).themes;
  const other = S.ideas.filter((i) => i.id !== own)
    .map((i) => ({ i, s: i.themes.reduce((sum, t) => sum + (themes[t.id]?.strength || 0), 0) }))
    .sort((a, b) => b.s - a.s)[0];
  return other && other.s > 0 ? `Also: ${other.i.title}` : "";
}

function setStatus(msg, kind) { const s = $("#status"); s.textContent = msg || ""; s.className = "status" + (kind === "error" ? " error" : ""); }

// ---------- load a response ----------
function load(resp) {
  S.resp = resp; S.M = buildModel(resp, S.lenses); S.near = null;
  S.ideas = ideasOf(S.M);
  S.ideaOf = new Map([...S.M.paintings.keys()].map((id) => [id, bestIdea(S.M, S.ideas, id)]));
  Object.entries(S.M.bench).forEach(([idea, ids]) => ids.forEach((id) => !S.M.pickOf.has(id) && S.ideaOf.set(id, idea)));   // a bench painting: its idea
  S.exhibit = [...resp.exhibit]; S.selected = null; S.swapping = false; S.browsing = false; S.theme = null;
  S.scope = "exhibit"; S.only = new Set(); S.keep = new Set();
  map.reset();
  $("#brief").value = resp.brief;
  render();
}

// ---------- actions ----------
function select(id) { S.selected = id; S.swapping = false; S.browsing = false; render(); }
/** Open an angle: its paintings on the map, its page in the panel. The open angle again closes it. */
function openTheme(themeId) { S.theme = S.theme === themeId ? null : themeId; S.selected = null; S.swapping = false; S.browsing = false; render(); }
function back() { S.selected = null; S.swapping = false; S.browsing = false; render(); }   // to the theme or lenses it came from
/** What the map shows, in words: for the map's title and the panel's Back link. */
const lensNames = (ids) => ids.map((l) => S.M.LENS[l]?.label || l).join(" + ");
/** Every link to a theme, strongest first. */
const themeLinks = (themeId) => S.M.links.filter((l) => l.theme_id === themeId).sort((a, b) => b.strength - a.strength);
/** The paintings a lens found. */
const lensPaintings = (lens) => [...new Set(S.M.links.filter((l) => l.lens === lens).sort((a, b) => b.strength - a.strength).map((l) => l.artwork_id))];
function remove(id) { S.exhibit = S.exhibit.filter((x) => x !== id); S.keep.delete(id); S.selected = null; render(); }
function add(id) {
  if (inExhibit(id)) return;
  S.exhibit.push(id); S.keep.add(id);
  S.M.pickOf.set(id, { artwork_id: id, section_id: S.ideaOf.get(id), role: "support", reason: "Added by you." });
  S.browsing = false; render();
}
/** The incoming painting takes the outgoing one's place, idea and role, so the exhibit keeps its shape. */
function swap(outId, inId) {
  const i = S.exhibit.indexOf(outId); if (i < 0) return;
  S.exhibit[i] = inId; S.keep.delete(outId); S.keep.add(inId);
  const pick = S.M.pickOf.get(outId);
  S.ideaOf.set(inId, S.ideaOf.get(outId));
  S.M.pickOf.set(inId, { artwork_id: inId, section_id: S.ideaOf.get(outId), role: pick?.role || "support",
                         reason: `Swapped in by you for "${P(outId).title}".` });
  S.M.pickOf.delete(outId);
  S.selected = inId; S.swapping = false; S.browsing = false; render();
}

/** Replacements for a painting, best first: the curator's bench for its idea, then paintings linked to the idea's
 *  angles, then ones that pair with the rest of the exhibit. Every other painting the lenses found is allowed. */
function alternatives(outId) {
  const idea = ideaById(S.ideaOf.get(outId)), angleIds = new Set((idea?.themes || []).map((t) => t.id));
  const bench = S.M.bench[idea?.id] || [], rest = S.exhibit.filter((x) => x !== outId);
  return [...S.M.paintings.keys()].filter((id) => !inExhibit(id)).map((id) => {
    const q = P(id), onBench = bench.indexOf(id);
    const angles = Object.values(q.themes).filter((l) => angleIds.has(l.theme_id)).sort((a, b) => b.strength - a.strength);
    const pairs = S.M.pairs.filter((p) => (p.a === id && rest.includes(p.b)) || (p.b === id && rest.includes(p.a)));
    const score = (onBench >= 0 ? 3 - 0.2 * onBench : 0) + angles.reduce((s, l) => s + l.strength, 0) + 0.5 * pairs.length + 0.1 * q.score;
    const why = onBench >= 0 ? `The curator's alternate for "${idea.title}"`
      : angles.length ? `Also seen as "${S.M.THEME[angles[0].theme_id].label}"`
      : pairs.length ? `Pairs with ${P(pairs[0].a === id ? pairs[0].b : pairs[0].a).title}` : "Found by the lenses for another idea";
    return { id, score, why };
  }).sort((a, b) => b.score - a.score);
}

// ---------- rendering ----------
function render() {
  renderExhibit(); renderLensFilter(); renderPanel();
  if (!S.M) return;
  // One ring for the exhibit: every theme, grouped by idea. What's inside follows the buttons above the map: the
  // exhibit (default), every candidate, the chosen lenses' paintings, or an angle's
  const candidates = S.browsing ? [...S.M.paintings.keys()] : S.swapping && S.selected ? alternatives(S.selected).slice(0, 5).map((a) => a.id) : [];
  if (S.selected && !inExhibit(S.selected)) candidates.push(S.selected);
  // The exhibit view is the curator's ideas alone. The themes no idea uses sit on a last arc, "Also found", when a
  // lens, every painting or an angle is shown (a painting's links to them are in its panel, "Also connects to")
  const onRing = new Set(S.ideas.flatMap((i) => i.themes.map((t) => t.id)));
  const plain = !S.theme && !S.only.size && S.scope !== "all";
  const rest = plain ? [] : S.M.themes.filter((t) => !onRing.has(t.id));
  const ideas = rest.length ? [...S.ideas, { id: "_rest", title: "Also found", idea: "", themes: rest }] : S.ideas;
  const lenses = [...S.only], t = S.M.THEME[S.theme];
  let title;
  if (S.theme) title = `"${t.label}": its ${themeLinks(S.theme).length} paintings`;
  else if (lenses.length) {
    const found = new Set(S.M.links.filter((l) => S.only.has(l.lens)).map((l) => l.artwork_id));
    const shared = [...found].filter((id) => lenses.every((l) => P(id).lenses.has(l))).length;
    title = `${lenses.length === 1 ? `The ${lensNames(lenses).toLowerCase()} lens` : lensNames(lenses)}: ${S.M.themes.filter((x) => S.only.has(x.lens)).length} angles, ${found.size} paintings`
      + (lenses.length > 1 ? ` (${shared} found by ${lenses.length > 2 ? "all of them" : "both"})` : "");
  } else title = S.scope === "all" ? `Every painting the lenses found: ${S.M.paintings.size}` : "Map of the exhibit";
  $("#mapTitle").textContent = title;
  const drawn = map.render(S.M, { scope: S.scope, lenses, theme: S.theme, ideas, exhibit: S.exhibit, candidates, selected: S.selected });
  // The note: what size means (when not everything is in the exhibit), and whether lines are drawn or on hover
  const sizes = S.theme || lenses.length || S.scope === "all" || candidates.length ? "Large: in the exhibit · " : "";
  const how = drawn.detail ? "lines: a painting's links to the angles" : "hover a painting for its angles";
  $("#mapNote").textContent = sizes + how[0][sizes ? "toLowerCase" : "toUpperCase"]() + how.slice(1);
}

function angleChip(t) {
  const lens = S.M.LENS[t.lens];
  const c = el("button", "angle" + (S.theme === t.id ? " on" : ""), `<span class="dot"></span>${esc(t.label)} <span class="lens">· ${esc(lens?.label.toLowerCase() || t.lens)}</span>`);
  c.querySelector(".dot").style.setProperty("--lc", lens?.color || "#888");
  c.title = `${t.summary || ""} (click for every painting on this angle)`;
  c.addEventListener("click", () => openTheme(t.id));
  return c;
}

/** A row of small paintings, each opening its panel. */
function thumbs(ids) {
  const row = el("div", "thumbs");
  ids.forEach((id) => {
    const q = P(id); if (!q) return;
    const b = el("button", "thumb" + (inExhibit(id) ? " in" : ""), `<img alt=""><span>${esc(q.title)}</span>`);
    b.querySelector("img").src = DataService.imageUrl(id);
    b.title = `${q.title}, ${byline(q)}${inExhibit(id) ? " (in the exhibit)" : ""}`;
    b.addEventListener("click", () => select(id));
    row.appendChild(b);
  });
  return row;
}

/** Back from a painting to the theme or lenses it was opened from. */
function backLink(pane) {
  const to = S.theme ? `"${S.M.THEME[S.theme]?.label}"` : S.only.size ? `the ${lensNames([...S.only]).toLowerCase()} lens${S.only.size > 1 ? "es" : ""}`
    : S.scope === "all" ? "every painting found" : null;
  if (!to) return;
  const b = el("button", "link back", `← Back to ${esc(to)}`); b.addEventListener("click", back); pane.appendChild(b);
}

function renderExhibit() {
  const box = $("#exhibit"); box.replaceChildren();
  if (!S.M) {
    box.appendChild(el("div", "empty", `<h1>Start with a brief</h1><p>Describe the exhibit you have in mind: a theme, a place, a period. Four specialist agents read it through different lenses (visual, artists, history, literary references), search the collection, and a curator agent organises what they find into a few ideas, each shown by its strongest paintings.</p><p>Try: <i>The modern city, 1860–1930</i> · <i>Faith and devotion: saints and miracles, 1300–1750</i> · <i>Water and light: rivers, harbours and the sea</i></p>`));
    return;
  }
  box.appendChild(el("h1", null, esc(S.M.brief)));
  if (S.M.argument) {
    const a = el("p", "argument", esc(S.M.argument)); a.title = "Click to read it all";
    a.addEventListener("click", () => a.classList.toggle("open")); box.appendChild(a);
  }
  // Refine: only the curator runs again (~40 s) on the same research, with the user's instruction
  const refineBox = el("form", "refine", `<input name="feedback" placeholder="Tell the curator what to change, e.g. drop the war idea, more Dutch painters" autocomplete="off" required>
    <button class="btn small primary" type="submit">Refine</button><button class="btn small" type="button" data-export>Export</button>
    <div class="k">${S.keep.size ? `${S.keep.size} painting${S.keep.size > 1 ? "s" : ""} you chose will stay in. ` : ""}Paintings you swap in, add or mark Keep stay in.</div>`);
  refineBox.querySelector("[data-export]").addEventListener("click", exportJson);
  refineBox.addEventListener("submit", (e) => { e.preventDefault(); refineExhibit(refineBox.feedback.value.trim()); });
  box.appendChild(refineBox);

  S.ideas.forEach((idea) => {
    const ids = S.exhibit.filter((id) => (S.ideaOf.get(id) || S.ideas[0].id) === idea.id);
    if (!ids.length && S.ideas.length > 1) return;
    const sec = el("section", "idea");
    // The curator's core/supporting rating isn't shown: it set how many paintings each idea got, and the ideas are
    // listed core first, so the page already says it
    if (S.ideas.length > 1 || idea.idea) sec.appendChild(el("h2", null, esc(idea.title)));
    if (idea.idea) sec.appendChild(el("p", "text", esc(idea.idea)));
    const angles = el("div", "angles"); idea.themes.forEach((t) => angles.appendChild(angleChip(t))); sec.appendChild(angles);
    const cards = el("div", "cards");
    ids.forEach((id) => {
      const p = P(id);
      const card = el("div", "card" + (S.selected === id ? " selected" : ""), `<img alt="" loading="lazy"><div class="body">
        <div class="t">${esc(p.title)}</div><div class="a">${esc(p.artist || "Unknown artist")}</div>
        ${p.date ? `<div class="d">${esc(p.date)}</div>` : ""}</div>`);   // the role is in the painting panel, not on the card
      const img = card.querySelector("img"); img.src = DataService.imageUrl(id); img.onerror = () => { img.style.visibility = "hidden"; };
      card.addEventListener("click", () => select(id));
      cards.appendChild(card);
    });
    sec.appendChild(cards);
    box.appendChild(sec);
  });

  const unused = unusedThemes(S.M);
  if (unused.length) {
    const also = el("div", "also", "Also found by the lenses, not used in this exhibit:");
    const angles = el("div", "angles"); unused.forEach((t) => angles.appendChild(angleChip(t))); also.appendChild(angles);
    box.appendChild(also);
  }
}

/** The buttons above the map: what it shows. Current exhibit (the default) · All lenses · then one toggle per lens:
 *  everything the lenses that are on found, together. All lenses is every toggle on (and turning the last one on
 *  becomes it); turning one off from there leaves the others. */
function renderLensFilter() {
  const f = $("#lensFilter"); f.replaceChildren(); if (!S.M) return;
  const lenses = S.M.lenses.filter((l) => l.result), every = lenses.map((l) => l.id);
  const all = !S.theme && !S.only.size && S.scope === "all";   // every lens on
  const on = (id) => S.only.has(id) || all;
  const clear = () => { S.theme = null; S.selected = null; S.swapping = false; S.browsing = false; };
  const button = (label, lit, title, click, color) => {
    const b = el("button", lit ? "on" : "", `${color ? '<span class="dot"></span>' : ""}${esc(label)}`);
    if (color) b.querySelector(".dot").style.setProperty("--lc", color);
    b.title = title; b.addEventListener("click", () => { click(); render(); }); f.appendChild(b);
  };
  button("Current exhibit", !S.theme && !S.only.size && S.scope === "exhibit", "The exhibit as it stands", () => { S.scope = "exhibit"; S.only = new Set(); clear(); });
  button("All lenses", all, "Every painting the lenses found: every lens on", () => { S.scope = "all"; S.only = new Set(); clear(); });
  f.appendChild(el("span", "sep"));
  lenses.forEach((l) => button(l.label, on(l.id),
    on(l.id) ? `Take the ${l.label.toLowerCase()} lens off the map` : `Everything the ${l.label.toLowerCase()} lens found${S.only.size ? ", with the lenses already on" : "; add another lens to see what they share"}`,
    () => {
      if (all) S.only = new Set(every);   // from every lens on: this one goes off, the others stay
      S.only.has(l.id) ? S.only.delete(l.id) : S.only.add(l.id);
      S.scope = "exhibit";
      if (every.every((id) => S.only.has(id))) { S.only = new Set(); S.scope = "all"; }   // every lens on: that is "All lenses"
      clear();
    }, l.color));
}

function renderPanel() {
  const pane = $("#panel"); pane.replaceChildren();
  if (!S.M) return;
  if (!S.selected && S.theme) return renderTheme(pane);
  if (!S.selected && S.only.size === 1) return renderLens(pane, [...S.only][0]);
  if (!S.selected && S.only.size > 1) return renderLenses(pane);
  if (!S.selected) {
    pane.appendChild(el("p", "hint", S.scope === "all"
      ? "Every painting the lenses found is on the map; the large ones are in the exhibit. Click one to see why it was found and to add it. Choose a lens above the map for what that lens found alone."
      : "Click a painting to see why it's here, its pairs and paintings like it, and to swap or remove it. Click an angle (the coloured chips) for every painting on it. The buttons above the map choose what it shows: a lens brings in everything that lens found; a second lens adds what it found and what the two share."));
    return;
  }
  backLink(pane);
  const id = S.selected, p = P(id), pick = S.M.pickOf.get(id), idea = ideaById(S.ideaOf.get(id)), rec = S.records.get(id);
  const head = el("div", "head", `<img alt=""><div><h3>${esc(p.title)}</h3><div class="by">${esc(byline(p))}</div>
    <div class="meta">${rec ? esc([rec.medium, rec.place_of_origin, rec.style].filter(Boolean).join(" · ")) : ""}</div>
    <div class="meta">${!inExhibit(id) ? "Not in the exhibit" : idea && S.ideas.length > 1
      ? `${pick?.role === "anchor" ? "The key work in" : "In"} <b>${esc(idea.title)}</b>${roleLabel(id).startsWith("Also") ? ` · ${esc(roleLabel(id))}` : ""}` : "In the exhibit"}</div></div>`);
  head.querySelector("img").src = DataService.imageUrl(id);
  pane.appendChild(head);
  if (rec === undefined) DataService.artwork(id).then((r) => { S.records.set(id, r); if (S.selected === id) renderPanel(); }).catch(() => S.records.set(id, null));

  // Actions first: what a curator came here to do
  const acts = el("div", "acts");
  if (inExhibit(id)) {
    const sw = el("button", "btn small" + (S.swapping ? " primary" : ""), "Swap"); sw.addEventListener("click", () => { S.swapping = !S.swapping; S.browsing = false; render(); });
    const rm = el("button", "btn small", "Remove"); rm.addEventListener("click", () => remove(id));
    const kp = el("button", "btn small" + (S.keep.has(id) ? " primary" : ""), S.keep.has(id) ? "Kept" : "Keep");
    kp.title = "A refinement keeps this painting";
    kp.addEventListener("click", () => { S.keep.has(id) ? S.keep.delete(id) : S.keep.add(id); render(); });
    acts.append(sw, rm, kp);
  } else {
    const ad = el("button", "btn small primary", "Add to the exhibit"); ad.addEventListener("click", () => add(id)); acts.append(ad);
  }
  pane.appendChild(acts);

  if (S.swapping && inExhibit(id)) {
    const alts = alternatives(id), shown = S.browsing ? alts : alts.slice(0, 5);
    const box = el("div", "swaps"); box.appendChild(el("h4", null, "Replace it with"));
    shown.forEach((a) => {
      const q = P(a.id), row = el("div", "alt", `<img alt=""><div><div>${esc(q.title)}</div><div class="why">${esc(byline(q))} · ${esc(a.why)}</div></div>`);
      row.querySelector("img").src = DataService.imageUrl(a.id);
      const use = el("button", "btn small primary", "Use"); use.addEventListener("click", () => swap(id, a.id)); row.appendChild(use);
      box.appendChild(row);
    });
    if (!S.browsing && alts.length > 5) {
      const more = el("button", "link", `Browse all ${alts.length} candidates`); more.addEventListener("click", () => { S.browsing = true; render(); });
      box.appendChild(more);
    }
    if (!alts.length) box.appendChild(el("p", "hint", "Every painting the lenses found is already in the exhibit."));
    pane.appendChild(box);
  }

  pane.appendChild(el("h4", null, "Why it's here"));
  const best = Object.values(p.themes).sort((a, b) => b.strength - a.strength)[0];
  // Older curations named sections by id ("ties it to s2") and cited our criteria ("Fit 0.9 with catalog
  // evidence..."): show titles instead of ids, and drop the sentences about criteria (curator.md now asks for neither)
  const reason = (pick?.reason || best?.explanation || "").replace(/\bs(\d+)\b/g, (m) => (ideaById(m) ? `"${ideaById(m).title}"` : m))
    .split(/(?<=[.!?])\s+/).filter((x) => !/\b(fit \d|evidence|lenses? agree|criteria|score)\b/i.test(x)).join(" ");
  pane.appendChild(el("p", "why", esc(reason)));

  // Found by: each lens that found this painting, with its strongest theme for it. Also connects to: its other themes.
  const links = S.M.links.filter((l) => l.artwork_id === id).sort((a, b) => b.strength - a.strength);
  const found = [...new Map(links.map((l) => [l.lens, l])).values()]
    .sort((a, b) => b.strength - a.strength);   // links are sorted, so the first per lens is its strongest
  const others = links.filter((l) => !found.includes(l));
  const evidence = (l) => `<details><summary class="ev">${support(l) === "grounded" ? "Grounded in the data" : support(l) === "web" ? "From a web source" : "Inferred"}: evidence</summary>${l.evidence.map((e) => `<div class="ev">${esc(EVIDENCE_LABEL[e.kind] || e.kind)}: ${esc(e.detail)}${e.source_url ? ` <a href="${esc(e.source_url)}" target="_blank" rel="noopener">source</a>` : ""}</div>`).join("")}</details>`;
  const linkRow = (l, lead) => {
    const t = S.M.THEME[l.theme_id], lens = S.M.LENS[l.lens];
    const row = el("div", "row", `<span class="dot"></span><div><div>${lead(t, lens)}</div><div>${esc(l.explanation)}</div>${evidence(l)}</div>`);
    row.querySelector(".dot").style.setProperty("--lc", lens?.color || "#888");
    row.querySelector("[data-theme]")?.addEventListener("click", () => openTheme(l.theme_id));
    return row;
  };
  if (found.length) {
    pane.appendChild(el("h4", null, "Found by"));
    found.forEach((l) => pane.appendChild(linkRow(l, (t, lens) => `<b>${esc(lens?.label || l.lens)}</b> <span class="k">· <button class="link" data-theme>${esc(t.label)}</button></span>`)));
  }
  if (others.length) {
    pane.appendChild(el("h4", null, "Also connects to"));
    others.forEach((l) => pane.appendChild(linkRow(l, (t, lens) => `<button class="link" data-theme><b>${esc(t.label)}</b></button> <span class="k">· ${esc((lens?.label || l.lens).toLowerCase())}</span>`)));
  }

  const pairs = S.M.pairs.filter((x) => x.a === id || x.b === id);
  if (pairs.length) {
    pane.appendChild(el("h4", null, "Pairs with"));
    pairs.forEach((x) => {
      const other = x.a === id ? x.b : x.a, q = P(other), lens = S.M.LENS[x.lens];
      const row = el("div", "row", `<span class="dot"></span><div><button class="link">${esc(q.title)}</button> <span class="k">· ${esc(x.label.replace(/-/g, " "))}${inExhibit(other) ? "" : " · not in the exhibit"}</span><div>${esc(x.explanation)}</div></div>`);
      row.querySelector(".dot").style.setProperty("--lc", lens?.color || "#888");
      row.querySelector("button").addEventListener("click", () => select(other));
      pane.appendChild(row);
    });
  }

  // Paintings like it: its image neighbours among the paintings the lenses found (CLIP), fetched once per exhibit
  if (S.near === null) {
    S.near = {};
    DataService.neighbours([...S.M.paintings.keys()]).then((n) => { S.near = n; if (S.selected) renderPanel(); }).catch(() => {});
  }
  const looks = (S.near[id] || []).map((n) => n[0]).filter((x) => S.M.paintings.has(x));
  if (looks.length) { pane.appendChild(el("h4", null, "Looks like")); pane.appendChild(thumbs(looks)); }
  const sameArtist = p.artist ? [...S.M.paintings.values()].filter((q) => q.id !== id && q.artist === p.artist).map((q) => q.id) : [];
  if (sameArtist.length) { pane.appendChild(el("h4", null, `More by ${esc(p.artist)}`)); pane.appendChild(thumbs(sameArtist)); }

  if (rec?.description) {
    const d = el("details", "more", `<summary>${rec.description_source === "generated" ? "Description (written by a model from the image)" : "Catalog description"}</summary><p class="desc">${esc(rec.description)}</p>${rec.source_url ? `<a href="${esc(rec.source_url)}" target="_blank" rel="noopener">View the catalog record</a>` : ""}`);
    pane.appendChild(d);
  }
}

/** A theme (an angle): what it is, why it answers the brief, its idea, and every painting linked to it. */
function renderTheme(pane) {
  const t = S.M.THEME[S.theme], lens = S.M.LENS[t.lens], idea = S.ideas.find((i) => i.themes.some((x) => x.id === t.id));
  const head = el("div", null, `<h3><span class="dot"></span> ${esc(t.label)}</h3><div class="meta">${esc(lens?.label || t.lens)} lens · ${idea && S.ideas.length > 1 ? `part of <b>${esc(idea.title)}</b>` : "not used in the exhibit's ideas"}</div>
    <p>${esc(t.summary || "")}</p>${t.rationale ? `<p class="why">${esc(t.rationale)}</p>` : ""}`);
  head.querySelector(".dot").style.setProperty("--lc", lens?.color || "#888");
  pane.appendChild(head);
  const links = themeLinks(t.id);
  pane.appendChild(el("h4", null, `Paintings on this angle (${links.length})`));
  links.forEach((l) => {
    const q = P(l.artwork_id);
    const row = el("div", "alt", `<img alt=""><div><button class="link">${esc(q.title)}</button><div class="why">${esc(byline(q))}</div><div class="why">${esc(l.explanation)}</div></div>`);
    row.querySelector("img").src = DataService.imageUrl(l.artwork_id);
    row.querySelector("button").addEventListener("click", () => select(l.artwork_id));
    if (inExhibit(l.artwork_id)) row.appendChild(el("span", "k", "In the exhibit"));
    else { const a = el("button", "btn small", "Add"); a.addEventListener("click", () => add(l.artwork_id)); row.appendChild(a); }
    pane.appendChild(row);
  });
}

/** A lens: what it found in the brief, how it read it (and what the collection lacked), its angles and paintings. */
function renderLens(pane, lensId) {
  const l = S.M.LENS[lensId], r = l.result;
  const head = el("div", null, `<h3><span class="dot"></span> The ${esc(l.label.toLowerCase())} lens</h3><p>${esc(r.summary)}</p>`);
  head.querySelector(".dot").style.setProperty("--lc", l.color);
  pane.appendChild(head);
  if (r.reasoning) pane.appendChild(el("details", "more", `<summary>How it read the brief, and what the collection lacked</summary><p class="desc">${esc(r.reasoning)}</p>`));
  pane.appendChild(el("h4", null, "Its angles"));
  const chips = el("div", "angles"); S.M.themes.filter((t) => t.lens === l.id).forEach((t) => chips.appendChild(angleChip(t))); pane.appendChild(chips);
  const found = lensPaintings(l.id);
  pane.appendChild(el("h4", null, `Paintings it found (${found.length})`));
  pane.appendChild(el("p", "k", "Outlined: in the exhibit. Click one to open it. Add another lens above the map to see what the two share."));
  pane.appendChild(thumbs(found));
}

/** Two or more lenses together: what they found in common, the pairs between their paintings, each one's summary. */
function renderLenses(pane) {
  const ls = [...S.only].map((id) => S.M.LENS[id]);
  const h = el("h3"); ls.forEach((l, i) => {
    if (i) h.appendChild(document.createTextNode(" + "));
    const dot = el("span", "dot"); dot.style.setProperty("--lc", l.color); h.append(dot, " ", l.label);
  });
  pane.appendChild(h);
  pane.appendChild(el("p", "k", "The map shows everything these lenses found. A painting with lines in more than one colour was found by more than one of them; a line between two paintings is a pair one of them proposed."));
  const shared = [...S.M.paintings.values()].filter((p) => ls.every((l) => p.lenses.has(l.id))).sort((a, b) => b.score - a.score).map((p) => p.id);
  pane.appendChild(el("h4", null, `Found by ${ls.length > 2 ? "all of them" : "both"} (${shared.length})`));
  pane.appendChild(shared.length ? thumbs(shared) : el("p", "hint", "None: these lenses found different paintings."));
  // The pairs among their paintings that join one lens's painting to another's: the connections between the lenses
  const pairs = S.M.pairs.filter((x) => S.only.has(x.lens) && [x.a, x.b].every((id) => ls.some((l) => P(id).lenses.has(l.id))))
    .filter((x) => ![x.a, x.b].every((id) => ls.every((l) => P(id).lenses.has(l.id))) || shared.length < 2);
  if (pairs.length) {
    pane.appendChild(el("h4", null, `Pairs between them (${pairs.length})`));
    pairs.forEach((x) => {
      const lens = S.M.LENS[x.lens];
      const row = el("div", "row", `<span class="dot"></span><div><button class="link" data-a></button> ↔ <button class="link" data-b></button> <span class="k">· ${esc(x.label.replace(/-/g, " "))}</span><div>${esc(x.explanation)}</div></div>`);
      row.querySelector(".dot").style.setProperty("--lc", lens?.color || "#888");
      row.querySelector("[data-a]").textContent = P(x.a).title; row.querySelector("[data-a]").addEventListener("click", () => select(x.a));
      row.querySelector("[data-b]").textContent = P(x.b).title; row.querySelector("[data-b]").addEventListener("click", () => select(x.b));
      pane.appendChild(row);
    });
  }
  ls.forEach((l) => pane.appendChild(el("details", "more", `<summary>What the ${esc(l.label.toLowerCase())} lens found</summary><p class="desc">${esc(l.result.summary)}</p>`)));
}

function exportJson() {
  const data = { ...S.resp, exhibit: S.exhibit, picks: S.exhibit.map((id) => S.M.pickOf.get(id)).filter(Boolean) };
  const a = el("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  a.download = "polyhistor-exhibit.json"; a.click();
}

// ---------- generate ----------
function renderLensPicks() {
  const box = $("#lensPicks"); box.replaceChildren();
  S.lenses.forEach((l) => box.appendChild(el("label", "lens-pick", `<input type="checkbox" value="${esc(l)}" checked> ${esc(l)}`)));
}
const num = (sel) => { const v = $(sel).value.trim(); return v === "" ? null : Number(v); };

// A run is a job in the agent (2–3 minutes): start it, then ask for it every 2 s and show each stage as it finishes
const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
function showProgress(job) {
  const s = $("#status"); s.className = "status progress"; s.replaceChildren();
  const refining = job.progress[0]?.message.startsWith("The curator is reworking");
  s.appendChild(el("div", "now", `<span class="spin"></span>${refining ? "Refining" : "Making"} “${esc(job.brief)}” · ${mmss(job.seconds)} · usually ${refining ? "under a minute" : "2–3 minutes"}`));
  job.progress.forEach((p, i) => s.appendChild(el("div", i === job.progress.length - 1 ? "step current" : "step done",
    `<span class="t">${mmss(p.seconds)}</span>${esc(p.message)}`)));
}
async function follow(id) {
  S.busy = true; $("#go").disabled = true;
  try {
    for (;;) {
      const job = await DataService.job(id);
      if (job.status === "running") { showProgress(job); await new Promise((r) => setTimeout(r, 2000)); continue; }
      if (job.status === "failed") throw new Error(job.error);
      try { localStorage.setItem(LAST_KEY, JSON.stringify(job.result)); } catch { /* storage unavailable */ }
      load(job.result); setStatus("");
      return;
    }
  } catch (err) {
    setStatus(`Couldn't make the exhibit: ${err.message}`, "error");
  } finally {
    try { localStorage.removeItem(JOB_KEY); } catch { /* storage unavailable */ }
    S.busy = false; $("#go").disabled = false;
  }
}
async function refineExhibit(feedback) {
  if (!feedback || S.busy) return;
  try {
    const { id } = await DataService.refine({ exhibit: { ...S.resp, exhibit: S.exhibit }, feedback,
                                              keep: [...S.keep].filter(inExhibit) });
    try { localStorage.setItem(JOB_KEY, id); } catch { /* storage unavailable */ }
    follow(id);
  } catch (err) { setStatus(`Couldn't refine the exhibit: ${err.message}`, "error"); }
}
$("#briefForm").addEventListener("submit", async (e) => {
  e.preventDefault(); if (S.busy) return;
  const lenses = [...document.querySelectorAll("#lensPicks input:checked")].map((i) => i.value);
  const req = { brief: $("#brief").value.trim(), lenses: lenses.length ? lenses : null, exhibit_size: num("#size") || 10,
                filters: { date_from: num("#from"), date_to: num("#to") } };
  try {
    const { id } = await DataService.startExhibit(req);
    try { localStorage.setItem(JOB_KEY, id); } catch { /* storage unavailable */ }
    follow(id);
  } catch (err) { setStatus(`Couldn't start the exhibit: ${err.message}`, "error"); }
});
window.addEventListener("resize", () => S.M && render());

// The divider between the exhibit and the map: drag it to give one side more room (kept in the browser). The map is
// laid out again as it goes, once a frame, and settles when the drag ends
const SIDE_KEY = "polyhistor-side";
const setSide = (px) => {   // a bad value would make the grid invalid and stack the page, so only a number is set
  if (Number.isFinite(px)) document.documentElement.style.setProperty("--side", Math.round(Math.max(340, Math.min(window.innerWidth * 0.7, px))) + "px");
};
try { setSide(parseFloat(localStorage.getItem(SIDE_KEY))); } catch { /* storage unavailable */ }
$("#divider").addEventListener("pointerdown", (e) => {
  e.preventDefault(); const bar = e.currentTarget; bar.setPointerCapture(e.pointerId); bar.classList.add("dragging"); document.body.classList.add("resizing");
  let pending = null;
  const move = (ev) => { setSide(window.innerWidth - ev.clientX - 3); if (!pending) pending = requestAnimationFrame(() => { pending = null; S.M && render(); }); };
  const up = () => {
    bar.removeEventListener("pointermove", move); bar.classList.remove("dragging"); document.body.classList.remove("resizing");
    try { localStorage.setItem(SIDE_KEY, parseInt(getComputedStyle(document.documentElement).getPropertyValue("--side"))); } catch { /* storage unavailable */ }
    S.M && render();
  };
  bar.addEventListener("pointermove", move); bar.addEventListener("pointerup", up, { once: true }); bar.addEventListener("pointercancel", up, { once: true });
});

async function boot() {
  render();
  try { const h = await DataService.agentHealth(); S.lenses = h.lenses || []; }
  catch { S.lenses = ["artist", "historical", "literary", "visual"]; setStatus("The agents aren't reachable yet: they start once the API has loaded its indexes.", "error"); }
  renderLensPicks();
  try { const last = localStorage.getItem(LAST_KEY); if (last) load(JSON.parse(last)); } catch { /* nothing saved */ }
  let running = null; try { running = localStorage.getItem(JOB_KEY); } catch { /* storage unavailable */ }
  if (running) follow(running);   // a run was in progress when the page was closed or reloaded
}
boot();
