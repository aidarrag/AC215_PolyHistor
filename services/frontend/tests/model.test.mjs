// js/model.js is the one pure module of the page: an ExhibitResponse in, what the graph draws out. These tests run
// with node's own runner (`node --test`, no packages): make test-frontend, and CI's test matrix.
// d3 is only used for colours (d3.hsl), so a two-line stand-in replaces the CDN script.

import assert from "node:assert/strict";
import { test } from "node:test";

globalThis.d3 = {
  hsl: (h, s, l) => (typeof h === "string" ? { h: 20, s: 0.6, l: 0.5 } : { h, s, l, formatHex: () => "#abcdef" }),
};

const { buildModel, support, yearOf, lensPalette, ideasOf, unusedThemes, bestIdea, lensesOf, EVIDENCE_LABEL } =
  await import("../public/js/model.js");

const CSS = { "--lens-visual": "#111111", "--lens-artist": "#222222", "--lens-historical": "#333333", "--lens-literary": "#444444" };

/** A small ExhibitResponse, the shape the agent service returns (packages/polyhistor_schema ExhibitResponse). */
function response(overrides = {}) {
  const link = (artwork_id, theme_id, strength, kind) => ({ artwork_id, theme_id, strength, explanation: "because", evidence: [{ kind, detail: "…" }] });
  return {
    brief: "The modern city, 1860-1930",
    exhibit: ["aic:1", "aic:2"],
    graph: {
      themes: [
        { theme_id: "visual:rain", lens: "visual", name: "Rain", description: "Wet streets", rationale: "r" },
        { theme_id: "visual:night", lens: "visual", name: "Night", description: "Gaslight", rationale: "r" },
        { theme_id: "historical:haussmann", lens: "historical", name: "Haussmann", description: "New boulevards", rationale: "r" },
      ],
      artwork_ids: ["aic:1", "aic:2", "aic:3", "aic:4"],
      links: [
        link("aic:1", "visual:rain", 1.0, "catalog"),
        link("aic:2", "visual:rain", 0.8, "tags"),
        link("aic:3", "visual:rain", 0.5, "image"),
        link("aic:4", "visual:rain", 0.4, "image"),
        link("aic:1", "historical:haussmann", 0.9, "web"),
        link("aic:3", "historical:haussmann", 0.6, "knowledge"),
        link("aic:3", "visual:rain", 0.7, "image"), // the same pair twice: the stronger wins
      ],
    },
    lenses: { visual: { lens: "visual", summary: "s", themes: [], links: [] }, historical: { lens: "historical", summary: "s", themes: [], links: [] } },
    paintings: {
      "aic:1": { artwork_id: "aic:1", title: "Paris Street; Rainy Day", artist: "Caillebotte", date: "1877" },
      "aic:2": { artwork_id: "aic:2", title: "Boulevard", artist: "Pissarro", date: "c. 1897–98" },
      "aic:3": { artwork_id: "aic:3", title: "Night", artist: null, date: null },
    },
    failed_lenses: { literary: "RuntimeError: no valid result after 12 turns" },
    curated_by: "rule",
    pairs: [
      { a: "aic:1", b: "aic:2", type: "visual:echo", explanation: "e", evidence: [{ kind: "image", detail: "d" }], proposed_by: "visual" },
      { a: "aic:2", b: "aic:1", type: "visual:echo", explanation: "e", evidence: [{ kind: "image", detail: "d" }], proposed_by: "curator" },
      { a: "aic:1", b: "aic:9", type: "artist:circle", explanation: "e", evidence: [{ kind: "image", detail: "d" }], proposed_by: "artist" },
    ],
    ...overrides,
  };
}

test("support: grounded for our data, web for a source, inferred for the image or knowledge", () => {
  const link = (...kinds) => ({ evidence: kinds.map((kind) => ({ kind, detail: "" })) });
  assert.equal(support(link("catalog")), "grounded");
  assert.equal(support(link("generated")), "grounded");
  assert.equal(support(link("tags", "image")), "grounded");
  assert.equal(support(link("web", "knowledge")), "web");
  assert.equal(support(link("image")), "inferred");
  assert.equal(support({}), "inferred");
  assert.deepEqual(Object.keys(EVIDENCE_LABEL).sort(), ["catalog", "generated", "image", "knowledge", "tags", "web"]);
});

test("yearOf: the first four-digit year, or null", () => {
  assert.equal(yearOf("1884–86, border added 1888–89"), 1884);
  assert.equal(yearOf("c. 1877"), 1877);
  assert.equal(yearOf("2010"), 2010);
  assert.equal(yearOf("20th century"), null);
  assert.equal(yearOf(""), null);
  assert.equal(yearOf(null), null);
});

test("lensPalette: one colour per lens from the CSS variables, spares for unknown lenses", () => {
  const p = lensPalette(["visual", "mystery", "artist"], { ...CSS, "--lens-5": "#555555" });
  assert.deepEqual(p, { visual: "#111111", mystery: "#555555", artist: "#222222" });
});

test("buildModel: every lens gets a band, failed and unrequested ones included", () => {
  const M = buildModel(response(), ["visual", "artist", "historical", "literary"], CSS);
  assert.deepEqual(M.lenses.map((l) => l.id), ["visual", "artist", "historical", "literary"]);
  assert.equal(M.LENS.visual.label, "Visual");
  assert.equal(M.LENS.visual.result.summary, "s");
  assert.equal(M.LENS.artist.result, null);
  assert.match(M.LENS.literary.failed, /12 turns/);
  assert.equal(M.brief, "The modern city, 1860-1930");
  assert.deepEqual(M.exhibit, ["aic:1", "aic:2"]);
  assert.equal(M.curatedBy, "rule");
});

test("buildModel: themes keep their lens and count their paintings; a painting keeps its strongest link per theme", () => {
  const M = buildModel(response(), [], CSS);
  assert.deepEqual(M.themes.map((t) => [t.id, t.lens, t.count]), [["visual:rain", "visual", 4], ["visual:night", "visual", 0], ["historical:haussmann", "historical", 2]]);
  assert.equal(M.themes[0].color, "#abcdef", "coloured through d3");
  const p3 = M.paintings.get("aic:3");
  assert.equal(p3.themes["visual:rain"].strength, 0.7, "the stronger of the two links to the same theme");
  assert.equal(p3.themes["visual:rain"].support, "inferred");
  assert.deepEqual([...p3.lenses], ["visual", "historical"]);
  assert.equal(p3.title, "Night");
  assert.equal(M.paintings.get("aic:4").title, "aic:4", "a painting with no summary is shown by its id");
  assert.equal(M.paintings.get("aic:2").year, 1897);
});

test("buildModel: relevance is the sum of link strengths plus half a point per extra lens", () => {
  const M = buildModel(response(), [], CSS);
  assert.equal(M.scores["aic:1"], 1.0 + 0.9 + 0.5);
  assert.equal(M.scores["aic:2"], 0.8);
  assert.equal(M.scores["aic:3"], 0.5 + 0.6 + 0.7 + 0.5, "both links to the same theme count for relevance");
  assert.equal(M.paintings.get("aic:1").score, 2.4);
});

test("buildModel: edges join paintings on a shared theme; grounded when both links are, else only the strongest few", () => {
  const M = buildModel(response(), [], CSS);
  const rain = M.edges.filter((e) => e.theme === "visual:rain");
  const key = (e) => [e.a, e.b].sort().join("|");
  const grounded = rain.filter((e) => e.grounded).map(key);
  assert.deepEqual(grounded, ["aic:1|aic:2"], "catalog + tags evidence on both sides");
  assert.ok(rain.every((e) => e.lens === "visual" && e.weight > 0 && e.weight <= 1));
  const haussmann = M.edges.filter((e) => e.theme === "historical:haussmann");
  assert.equal(haussmann.length, 1);
  assert.equal(haussmann[0].grounded, false, "web + knowledge: not grounded");
  assert.ok(M.edges.every((e) => M.paintings.has(e.a) && M.paintings.has(e.b)));
});

test("buildModel: TOP_K keeps dense themes readable but never drops a grounded edge", () => {
  const links = [];
  for (let i = 1; i <= 8; i++) links.push({ artwork_id: `aic:${i}`, theme_id: "visual:rain", strength: i / 10, explanation: "", evidence: [{ kind: i <= 2 ? "catalog" : "image", detail: "" }] });
  const resp = response({ graph: { themes: [{ theme_id: "visual:rain", lens: "visual", name: "Rain", description: "" }], artwork_ids: links.map((l) => l.artwork_id), links }, pairs: [] });
  const M = buildModel(resp, [], CSS);
  assert.ok(M.edges.length < 28, `fewer than all 28 pairs (${M.edges.length})`);
  assert.ok(M.edges.some((e) => e.grounded && [e.a, e.b].sort().join("|") === "aic:1|aic:2"), "the grounded pair stays");
  assert.ok(M.edges.some((e) => e.a === "aic:8" || e.b === "aic:8"), "the strongest painting keeps its partners");
});

test("buildModel: pairs are de-duplicated in either order and dropped when a painting is not in the pool", () => {
  const M = buildModel(response(), [], CSS);
  assert.equal(M.pairs.length, 1);
  assert.deepEqual([M.pairs[0].lens, M.pairs[0].label, M.pairs[0].proposed_by], ["visual", "echo", "visual"]);
});

test("buildModel: the curator's sections, picks and bench come through", () => {
  const resp = response({
    curated_by: "curator", argument: "An opening text.",
    sections: [
      { section_id: "s1", title: "Support", idea: "i", rating: "supporting", theme_ids: ["historical:haussmann"] },
      { section_id: "s2", title: "Core", idea: "i", rating: "core", theme_ids: ["visual:rain", "no:such-theme"] },
    ],
    picks: [{ artwork_id: "aic:1", section_id: "s2", role: "anchor", reason: "r" }, { artwork_id: "aic:2", section_id: "s1", role: "support", reason: "r" }],
    bench: { s2: ["aic:3"] },
  });
  const M = buildModel(resp, [], CSS);
  assert.equal(M.curatedBy, "curator");
  assert.equal(M.argument, "An opening text.");
  assert.equal(M.pickOf.get("aic:1").role, "anchor");
  assert.deepEqual(M.bench, { s2: ["aic:3"] });
  const ideas = ideasOf(M);
  assert.deepEqual(ideas.map((i) => i.id), ["s2", "s1"], "core ideas first");
  assert.deepEqual(ideas[0].themes.map((t) => t.id), ["visual:rain"], "an unknown theme id is skipped");
  assert.deepEqual(unusedThemes(M).map((t) => t.id), ["visual:night"]);
  assert.equal(bestIdea(M, ideas, "aic:1"), "s2", "the curator's pick");
  assert.equal(bestIdea(M, ideas, "aic:3"), "s2", "an added painting goes where its themes are strongest (rain 0.7 > haussmann 0.6)");
  assert.equal(bestIdea(M, ideas, "aic:99"), "s2", "unknown painting: the first idea");
});

test("ideasOf without a curator: one idea holding the themes the exhibit's paintings link to", () => {
  const M = buildModel(response(), [], CSS);
  const ideas = ideasOf(M);
  assert.equal(ideas.length, 1);
  assert.equal(ideas[0].id, "all");
  assert.deepEqual(ideas[0].themes.map((t) => t.id), ["visual:rain", "historical:haussmann"], "night has no exhibit painting");
  assert.deepEqual(unusedThemes(M), []);
});

test("lensesOf: the lenses that found a painting, in band order", () => {
  const M = buildModel(response(), ["visual", "artist", "historical"], CSS);
  assert.deepEqual(lensesOf(M, "aic:1").map((l) => l.id), ["visual", "historical"]);
  assert.deepEqual(lensesOf(M, "aic:2").map((l) => l.id), ["visual"]);
  assert.deepEqual(lensesOf(M, "nope"), []);
});

test("buildModel: an empty response is a valid, empty model", () => {
  const M = buildModel({ brief: "x" }, ["visual"], CSS);
  assert.deepEqual(M.exhibit, []);
  assert.equal(M.themes.length, 0);
  assert.equal(M.paintings.size, 0);
  assert.deepEqual(M.edges, []);
  assert.deepEqual(M.pairs, []);
  assert.equal(M.curatedBy, "rule");
  assert.deepEqual(ideasOf(M), [{ id: "all", title: "The exhibit", idea: "", rating: null, themes: [] }]);
});
