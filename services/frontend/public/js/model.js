// ExhibitResponse (packages/polyhistor_schema, the agents' output) -> what the page draws.
//
//   lens      -> a facet of the wheel: one color, one band of themes
//   Theme     -> a dot on the wheel (theme_id, lens, name, description, rationale)
//   PaintingLink (painting -> theme, strength, explanation, evidence) -> a painting's themes, and the edges:
//               two paintings linked to the same theme are an edge on that theme, grounded when both links are
//               (catalog or tags evidence), inferred otherwise (web, image, the model's knowledge)
//   exhibit   -> the ordered checklist; scores -> relevance; weights -> how much each lens counts
//   sections, picks, bench, argument (the orchestrator's curator, when curated_by is "curator") -> the exhibit's
//               ideas, each painting's section and role, alternates per section, the opening text
//   pairs     -> typed painting<->painting relations ("artist:influence", ...) from the lenses and the curator: drawn
//               as their own solid edges, separate from the shared-theme edges
//
// Pure functions: no DOM, no fetch. The React version imports this file unchanged.

const LENS_VARS = { visual: "--lens-visual", artist: "--lens-artist", historical: "--lens-historical", literary: "--lens-literary" };
const EXTRA_VARS = ["--lens-5", "--lens-6", "--lens-7", "--lens-8"];
const LENS_LABELS = { visual: "Visual", artist: "Artists", historical: "Historical", literary: "Literary" };
export const EVIDENCE_LABEL = { catalog: "catalog record", generated: "generated description", tags: "LLM tags", web: "web source", image: "seen in the image", knowledge: "art-historical knowledge" };

/** grounded: our data says so (catalog text, a generated description, tags) · web: a web source does · inferred:
 *  only the image or the model's knowledge. The same rule as PaintingLink.support in models.py (not in the JSON). */
export function support(link) {
  const kinds = new Set((link.evidence || []).map((e) => e.kind));
  return kinds.has("catalog") || kinds.has("generated") || kinds.has("tags") ? "grounded" : kinds.has("web") ? "web" : "inferred";
}

/** The first four-digit year in a date string ("1884–86, border added 1888–89" -> 1884), or null. */
export function yearOf(date) {
  const m = String(date || "").match(/\b(1[0-9]{3}|20[0-9]{2})\b/);
  return m ? Number(m[1]) : null;
}

/** Read the lens colors from the stylesheet, so the graph follows the theme (light/dark). */
export function lensPalette(lensIds, cssVars = {}) {
  const read = (name) => {
    if (cssVars[name]) return cssVars[name];
    if (typeof getComputedStyle === "undefined") return "#888";
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
  };
  let extra = 0;
  return Object.fromEntries(lensIds.map((id) => [id, read(LENS_VARS[id] || EXTRA_VARS[extra++ % EXTRA_VARS.length])]));
}

/** One hue per lens; the themes of a lens drift in lightness so each dot is tellable from its neighbors. */
function themeColors(themes, lensColor) {
  const byLens = new Map();
  themes.forEach((t) => { if (!byLens.has(t.lens)) byLens.set(t.lens, []); byLens.get(t.lens).push(t); });
  byLens.forEach((ts, lens) => {
    const h = d3.hsl(lensColor[lens] || "#888");
    ts.forEach((t, i) => {
      const k = ts.length > 1 ? i / (ts.length - 1) : 0.5;
      t.color = d3.hsl(h.h + (k - 0.5) * 22, Math.min(0.85, h.s + (k - 0.5) * 0.1), Math.max(0.25, Math.min(0.72, h.l + (k - 0.5) * 0.26))).formatHex();
    });
  });
}

/** Pairwise edges: every pair of paintings linked to the same theme. Keep every grounded edge plus each painting's
 *  TOP_K strongest inferred partners per theme, so dense themes don't become a hairball. */
function deriveEdges(themes, paintings, TOP_K = 2) {
  const edges = [];
  themes.forEach((t) => {
    const works = [...paintings.values()].filter((p) => p.themes[t.id]);
    const cand = [];
    for (let i = 0; i < works.length; i++) for (let j = i + 1; j < works.length; j++) {
      const a = works[i], b = works[j], la = a.themes[t.id], lb = b.themes[t.id];
      cand.push({ a: a.id, b: b.id, theme: t.id, lens: t.lens, weight: Math.sqrt(la.strength * lb.strength),
        grounded: la.support === "grounded" && lb.support === "grounded", la, lb });
    }
    const keep = new Set();
    works.forEach((w) => cand.filter((e) => e.a === w.id || e.b === w.id).sort((x, y) => y.weight - x.weight).slice(0, TOP_K).forEach((e) => keep.add(e)));
    cand.forEach((e) => { if (e.grounded || keep.has(e)) edges.push(e); });
  });
  return edges;
}

/** Placeholder score when the orchestrator sent none: the same rule as orchestrator.score_candidates. */
function fallbackScores(links, lensOf) {
  const score = {}, lenses = {};
  links.forEach((l) => { score[l.artwork_id] = (score[l.artwork_id] || 0) + l.strength; (lenses[l.artwork_id] ||= new Set()).add(lensOf[l.theme_id]); });
  return Object.fromEntries(Object.keys(score).map((a) => [a, Math.round((score[a] + 0.5 * (lenses[a].size - 1)) * 1e4) / 1e4]));
}

/**
 * @param {object} resp an ExhibitResponse
 * @param {string[]} allLenses every lens the service offers (so failed or unrequested lenses still get a band)
 * @param {object} cssVars optional {"--lens-visual": "#..."} for tests without a DOM
 */
export function buildModel(resp, allLenses = [], cssVars = {}) {
  const lensIds = [...new Set([...allLenses, ...Object.keys(resp.lenses || {}), ...Object.keys(resp.failed_lenses || {})])];
  const color = lensPalette(lensIds, cssVars);
  const weights = resp.weights && Object.keys(resp.weights).length ? resp.weights : Object.fromEntries(lensIds.map((l) => [l, 1 / Math.max(1, lensIds.length)]));
  const lenses = lensIds.map((id) => ({
    id, label: LENS_LABELS[id] || id, color: color[id],
    result: resp.lenses?.[id] || null, failed: resp.failed_lenses?.[id] || null,
    weight: weights[id] ?? 0, trace: resp.traces?.[id] || null,
  }));
  const lensOf = {};
  const themes = (resp.graph?.themes || []).map((t) => { lensOf[t.theme_id] = t.lens; return { id: t.theme_id, lens: t.lens, label: t.name, summary: t.description, rationale: t.rationale, color: null, count: 0 }; });
  themeColors(themes, color);
  const THEME = Object.fromEntries(themes.map((t) => [t.id, t]));

  const links = (resp.graph?.links || []).map((l) => ({ ...l, support: support(l), lens: lensOf[l.theme_id] }));
  const scores = resp.scores && Object.keys(resp.scores).length ? resp.scores : fallbackScores(links, lensOf);
  const paintings = new Map();
  (resp.graph?.artwork_ids || []).forEach((id) => {
    const s = resp.paintings?.[id] || { artwork_id: id, title: id };
    paintings.set(id, { id, title: s.title || id, artist: s.artist || null, date: s.date || null, year: yearOf(s.date),
      score: scores[id] ?? 0, lenses: new Set(), themes: {} });
  });
  links.forEach((l) => {
    const p = paintings.get(l.artwork_id); if (!p) return;
    p.lenses.add(l.lens);
    const prev = p.themes[l.theme_id];
    if (!prev || l.strength > prev.strength) p.themes[l.theme_id] = l;
  });
  themes.forEach((t) => { t.count = [...paintings.values()].filter((p) => p.themes[t.id]).length; });
  const edges = deriveEdges(themes, paintings);

  // The curator's structure (empty when the rule chose the exhibit) and the typed pairs
  const sections = (resp.sections || []).map((s) => ({ id: s.section_id, title: s.title, idea: s.idea, rating: s.rating,
    themeIds: s.theme_ids, slots: s.slots, why: s.why }));
  const pickOf = new Map((resp.picks || []).map((p) => [p.artwork_id, p]));
  // One pair per two paintings and type, in either order (older responses could repeat a lens's pair as the curator's)
  const seenPair = new Set();
  const pairs = (resp.pairs || []).filter((p) => paintings.has(p.a) && paintings.has(p.b))
    .filter((p) => { const k = [p.a, p.b].sort().join("|") + "|" + p.type; return !seenPair.has(k) && seenPair.add(k); })
    .map((p) => ({ ...p, lens: p.type.split(":")[0], label: p.type.split(":")[1] || p.type }));

  return { brief: resp.brief, exhibit: [...(resp.exhibit || [])], lenses, LENS: Object.fromEntries(lenses.map((l) => [l.id, l])),
    themes, THEME, paintings, links, edges, scores, weights: { ...weights },
    curatedBy: resp.curated_by || "rule", argument: resp.argument || "", sections, pickOf, bench: resp.bench || {},
    pairs, criteria: resp.criteria || {} };
}

/** The lenses that found a painting, in a stable order. */
export const lensesOf = (model, id) => model.lenses.filter((l) => model.paintings.get(id)?.lenses.has(l.id));


// ---- the exhibit as the curator sees it: ideas (sections) -> angles (themes, coloured by lens) -> paintings ----

/** The ideas to show. With the curator: its sections. Without (the rule chose): one idea holding every theme the
 *  exhibit's paintings link to, so the page has a single shape either way. */
export function ideasOf(M) {
  if (M.sections.length) {
    const rank = (s) => (s.rating === "core" ? 0 : 1);   // core ideas first, otherwise the curator's order
    return [...M.sections].sort((a, b) => rank(a) - rank(b))
      .map((s) => ({ ...s, themes: s.themeIds.map((t) => M.THEME[t]).filter(Boolean) }));
  }
  const used = new Set(M.links.filter((l) => M.exhibit.includes(l.artwork_id)).map((l) => l.theme_id));
  return [{ id: "all", title: "The exhibit", idea: "", rating: null, slots: M.exhibit.length, why: "",
            themes: M.themes.filter((t) => used.has(t.id)) }];
}

/** Themes no idea uses: shown faintly as "Also found", so nothing a lens saw is lost. */
export function unusedThemes(M) {
  if (!M.sections.length) return [];
  const used = new Set(M.sections.flatMap((s) => s.themeIds));
  return M.themes.filter((t) => !used.has(t.id));
}

/** The idea a painting belongs to: the curator's choice if it made one, else the idea whose themes it links to
 *  most strongly (for paintings the user adds), else the first idea. */
export function bestIdea(M, ideas, id) {
  const pick = M.pickOf.get(id);
  if (pick) return pick.section_id;
  const p = M.paintings.get(id);
  let best = ideas[0]?.id, top = 0;
  ideas.forEach((idea) => {
    const s = idea.themes.reduce((sum, t) => sum + (p?.themes[t.id]?.strength || 0), 0);
    if (s > top) { top = s; best = idea.id; }
  });
  return best;
}
