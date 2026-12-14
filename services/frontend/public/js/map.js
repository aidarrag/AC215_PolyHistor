// The map (D3): one fixed ring, filtered rather than redrawn.
//   The ring is every theme the lenses found, grouped by idea (the curator's sections, titled along their arc; themes
//   no idea uses sit on a last arc, "Also found"), each a dot coloured by its lens. It is the same for every view of
//   an exhibit, so a painting keeps its bearings whatever the filter. Paintings sit inside, pulled toward the themes
//   they are linked to; pairs (two paintings that say something together) are lines in the proposing lens's colour.
//
//   What is inside the ring follows the buttons above the map (view.scope, view.lenses, view.theme):
//     exhibit   the current exhibit (the default)
//     all       every painting the lenses found: the exhibit's large, the rest small
//     lenses    everything the chosen lenses found; the other lenses' angles go faint. A second lens adds what it
//               found: a painting with lines in two colours was found by both, and the pairs between them show
//               (every lens on is the same as "all")
//     theme     one angle's paintings
//   Changing the filter adds and removes paintings in place: the ones that stay keep their spot, newcomers glide in
//   from their angle on the ring, leavers fade. While there is little to draw (DETAIL_LINES), every painting's lines
//   to its angles show and the angles are named; past that, lines show when a painting is hovered or selected.
//
// Hovering or selecting a painting lights its lines and pairs; a dot's tooltip names its theme, clicking it opens that
// angle. Clicking a line (a pair, or a painting's line to a theme) fades everything but what it connects; clicking it
// again or the background clears it. The layout is settled before it is drawn, then animated to its new positions.
//
// Usage: const m = new ExhibitMap(svgEl, wrapEl, tipEl, { select(id), openTheme(id), background() }, imageUrl); m.render(model, view)
//   view: { scope: "exhibit" | "all", lenses: [lens ids] (empty: every lens), theme: theme id or null,
//           ideas: [{id, title, themes: [theme]}] (every theme, grouped), exhibit: [ids], candidates: [ids] (extra
//           paintings: swap suggestions, browsing), selected }
//   m.reset(): forget positions (a new exhibit)

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const surname = (a) => (a ? a.split(" ").slice(-1)[0] : "");
const NEAR = 9;       // how close (px) the pointer must be to a line to pick it
const MOVE = 450;     // ms: paintings gliding to their new places; entering and leaving fade in half that
const DETAIL_LINES = 25;   // up to this many painting -> angle lines, all are drawn; past it, on hover
const NAMED_ANGLES = 10;   // up to this many lit angles are named inside the ring; past it, the dots' tooltips name them
const WHEEL_MAX = 5;       // how far the wheel can zoom in
const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
/** A pair's line: straight, or curved by its bend when the same two paintings have several relations. */
const pairPath = (d) => {
  const { source: s, target: t } = d;
  if (!d.bend) return `M${s.x},${s.y} L${t.x},${t.y}`;
  const cx = (s.x + t.x) / 2 - (t.y - s.y) * d.bend, cy = (s.y + t.y) / 2 + (t.x - s.x) * d.bend;
  return `M${s.x},${s.y} Q${cx},${cy} ${t.x},${t.y}`;
};
/** Fade a selection in (entering elements start at opacity 0) and leave no inline opacity behind, so the CSS
 *  classes (dim, quiet, candidate) rule again afterwards; fade leaving elements out, then remove them. */
const fadeIn = (sel) => sel.interrupt("fade").filter(function () { return this.style.opacity !== ""; })
  .transition("fade").duration(MOVE / 2).style("opacity", 1).on("end", function () { this.style.opacity = ""; });
const fadeOut = (sel) => sel.transition("fade").duration(MOVE / 2).style("opacity", 0).remove();

export class ExhibitMap {
  constructor(svgEl, wrapEl, tipEl, handlers, imageUrl) {
    this.svg = d3.select(svgEl); this.wrap = wrapEl; this.tip = tipEl; this.h = handlers; this.imageUrl = imageUrl;
    this.defs = this.svg.append("defs");
    this.bg = this.svg.append("rect").attr("fill", "transparent");
    // Lines are clicked and hovered by distance: the nearest line within NEAR pixels wins, so lines that cross or run
    // close together never steal each other's clicks; a click away from every line (and every painting) clears
    const onPainting = (ev) => ev.target.closest?.("g.node, g.theme");
    this.svg.on("click", (ev) => {
      if (onPainting(ev)) return;
      this.hideTip();
      const h = this.nearest(...d3.pointer(ev, this.svg.node()));
      if (!h && this.view?.selected) this.h.background?.();   // empty space: back to the whole map (and no line lit)
      this.clickEdge(h);
    }).on("mousemove", (ev) => {
      if (onPainting(ev)) return;
      const h = this.nearest(...d3.pointer(ev, this.svg.node()));
      this.svg.style("cursor", h ? "pointer" : null);
      if (h) { this.showTip(ev, this.tipOf(h)); this.onLine = true; } else if (this.onLine) { this.hideTip(); this.onLine = false; }
    }).on("mouseleave", () => this.hideTip())
      .on("dblclick", (ev) => { if (!onPainting(ev) && this.extent) this.zoomTo(this.home || [0, 0, this.extent.W, this.extent.H], MOVE); });
    svgEl.addEventListener("wheel", (ev) => this.wheel(ev), { passive: false });
    this.gRegions = this.svg.append("g");   // the ideas' arcs
    this.gLinks = this.svg.append("g"); this.gPairs = this.svg.append("g");
    this.gThemes = this.svg.append("g"); this.gNodes = this.svg.append("g");
    this.positions = new Map();   // where each painting was last drawn: it returns there when it is shown again
  }

  /** A new exhibit: forget where the old one's paintings were. */
  reset() { this.positions.clear(); this.filterKey = null; this.edge = null; this.box = null; }

  /** Tuning, read from CSS custom properties on the map's box (css/app.css, :root), so the look is adjusted there:
   *    --node-r     an exhibit painting's radius in a 900 x 600 box (scaled with the box; candidates are smaller)
   *    --charge     how hard paintings push each other apart (more negative: more spread)
   *    --pad        the clear space around a painting (px) in the collision
   *    --ring       the ring's radius as a share of the box (0.42: the ring nearly fills it)
   *    --zoom-max   how far the view zooms in on a few paintings (1: never)
   *    --ring-label the ideas' titles along the ring, px (css draws them; the guide they sit on moves out with them) */
  tuning() {
    const cs = getComputedStyle(this.wrap);
    const num = (name, fallback) => { const v = parseFloat(cs.getPropertyValue(name)); return Number.isFinite(v) ? v : fallback; };
    return { nodeR: num("--node-r", 30), charge: num("--charge", -90), pad: num("--pad", 22), ring: num("--ring", 0.42), zoom: num("--zoom-max", 2.2), label: num("--ring-label", 13) };
  }

  /** The view box that fits what is shown (the paintings and the lit angles), zoomed in up to --zoom-max, never
   *  out past the whole box, keeping the box's aspect so nothing is stretched. */
  fit(nodes, themes, W, H, T, focus, ring) {
    // focus: the selected painting with its partners, when there is one; else everything shown. ring: the whole
    // ring with its titles, when every angle is on, so a ring larger than the box (--ring near 0.5) is shown whole
    let pts = focus?.length ? focus : [...nodes.map((d) => ({ x: d.x1, y: d.y1, r: d.r + 18 })), ...themes.filter((d) => d.on).map((d) => ({ x: d.x, y: d.y, r: 30 }))];
    if (ring) pts = [...pts, { x: ring.cx - ring.RX, y: ring.cy, r: 44 }, { x: ring.cx + ring.RX, y: ring.cy, r: 44 }, { x: ring.cx, y: ring.cy - ring.RY, r: 44 }, { x: ring.cx, y: ring.cy + ring.RY, r: 44 }];
    if (!pts.length) return [0, 0, W, H];
    const pad = 20;
    const x0 = Math.min(...pts.map((q) => q.x - q.r)) - pad, x1 = Math.max(...pts.map((q) => q.x + q.r)) + pad;
    const y0 = Math.min(...pts.map((q) => q.y - q.r)) - pad, y1 = Math.max(...pts.map((q) => q.y + q.r)) + pad;
    // zoom in up to --zoom-max; out only as far as the whole ring needs (never below 0.7)
    const scale = Math.max(ring ? 0.7 : 1, Math.min(T.zoom, W / (x1 - x0), H / (y1 - y0)));
    const w = W / scale, h = H / scale, cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    // inside the box when zoomed in (a cluster at the edge is shown from the edge); centred when zoomed out
    const bx = w >= W ? (W - w) / 2 : Math.max(0, Math.min(W - w, cx - w / 2)), by = h >= H ? (H - h) / 2 : Math.max(0, Math.min(H - h, cy - h / 2));
    return [bx, by, w, h];
  }

  render(M, view) {
    const W = this.wrap.clientWidth || 600, H = this.wrap.clientHeight || 360, cx = W / 2, cy = H / 2;
    const T = this.tuning(), scaleR = Math.sqrt((W * H) / (900 * 600));   // sizes grow with the box
    this.svg.interrupt("layout");
    const inExhibit = new Set(view.exhibit);
    const lensOn = new Set(view.lenses || []);
    const lensOk = (lens) => !lensOn.size || lensOn.has(lens);
    // The filter decides the layout; a selection or swap suggestions within the same filter keep every painting put
    const filterKey = `${view.theme ? "theme:" + view.theme : lensOn.size ? "lens:" + [...lensOn].sort().join(",") : view.scope}|${W}x${H}`;
    const sameFilter = this.filterKey === filterKey;
    if (!sameFilter) this.edge = null;
    this.filterKey = filterKey;

    // ---- the ring: every theme, grouped by idea, in the same place for every view of the exhibit ----
    const RX = W * T.ring, RY = H * T.ring, GAP = 1;
    const slots = Math.max(1, view.ideas.reduce((n, idea) => n + idea.themes.length, 0) + GAP * view.ideas.length);
    const angle = (k) => -Math.PI / 2 + (2 * Math.PI * (k + 0.5)) / slots;
    const themes = []; this.arcs = []; let k = 0;
    view.ideas.forEach((idea) => {
      const first = k;
      idea.themes.forEach((t) => { const a = angle(k++); themes.push({ t, a, x: cx + RX * Math.cos(a), y: cy + RY * Math.sin(a) }); });
      if (idea.themes.length) this.arcs.push({ idea, a0: angle(first) - Math.PI / slots, a1: angle(k - 1) + Math.PI / slots });
      k += GAP;
    });
    this.ring = { RX, RY, cx, cy };
    const at = new Map(themes.map((d) => [d.t.id, d]));
    const themeOn = (t) => (view.theme ? t.id === view.theme : lensOk(t.lens));   // the angles this view is about
    themes.forEach((d) => { d.on = themeOn(d.t); });
    this.arcs.forEach((a) => { a.on = a.idea.themes.some(themeOn); });

    // ---- which paintings: the exhibit, every candidate, all the chosen lenses found, or one angle's ----
    let ids;
    if (view.theme) ids = M.links.filter((l) => l.theme_id === view.theme).map((l) => l.artwork_id);
    else if (lensOn.size) ids = M.links.filter((l) => lensOn.has(l.lens)).map((l) => l.artwork_id);
    else if (view.scope === "all") ids = [...M.paintings.keys()];
    else ids = [...view.exhibit];
    const found = new Set(ids);   // the exhibit's first, so each painting's start offset is stable between views
    ids = [...new Set([...view.exhibit.filter((id) => found.has(id)), ...ids, ...view.candidates])].filter((id) => M.paintings.has(id));
    const shown = new Set(ids);
    const links = M.links.filter((l) => shown.has(l.artwork_id) && at.get(l.theme_id)?.on);
    const detail = links.length <= DETAIL_LINES;   // small enough: every line shows; otherwise lines on hover
    const named = detail && themes.filter((d) => d.on).length <= NAMED_ANGLES;   // few angles: their names fit inside
    const target = (id) => {
      const mine = links.filter((l) => l.artwork_id === id).map((l) => at.get(l.theme_id));
      if (!mine.length) return { x: cx, y: cy };
      return { x: cx + 0.5 * (d3.mean(mine, (d) => d.x) - cx), y: cy + 0.5 * (d3.mean(mine, (d) => d.y) - cy) };
    };
    const many = ids.length > 30, big = Math.round(T.nodeR * (many ? 0.7 : 1) * scaleR), small = Math.round(big * 0.45);
    // With angles named inside the ring, paintings keep off the names: fixed, invisible circles along each name
    // take part in the collision (about 6 px a character at 11.5 px)
    const guards = [];
    if (named) themes.filter((d) => d.on && d.t.label).forEach((d) => {
      const w = Math.min(26, d.t.label.length) * 6.2, c = Math.cos(d.a), ax = d.x - 14 * c, ay = d.y - 14 * Math.sin(d.a);
      const left = c > 0.35 ? ax - w : c < -0.35 ? ax : ax - w / 2;   // where the text starts, by its anchor
      for (let x = left + 8; x < left + w; x += 16) guards.push({ guard: true, r: 8, x, y: ay, fx: x, fy: ay, tx: x, ty: ay });
    });
    // A painting starts where it was last drawn; one new to the map glides in from its strongest angle on the ring.
    // The simulation starts beside the target, offset by a fixed amount per painting (no randomness: the same exhibit
    // always gets the same map)
    const nodes = ids.map((id, i) => {
      const prev = this.positions.get(id), t = target(id), jx = ((i * 37) % 41) - 20, jy = ((i * 23) % 41) - 20;
      const best = links.filter((l) => l.artwork_id === id).sort((a, b) => b.strength - a.strength)[0];
      const from = best ? at.get(best.theme_id) : { x: cx, y: cy };
      return { id, p: M.paintings.get(id), cand: !inExhibit.has(id), tx: t.x, ty: t.y, r: inExhibit.has(id) ? big : small,
               x: prev?.x ?? t.x + jx, y: prev?.y ?? t.y + jy, x0: prev?.x ?? from.x, y0: prev?.y ?? from.y };
    });
    const byId = new Map(nodes.map((d) => [d.id, d]));
    // The pairs among the paintings shown: with lenses chosen, those lenses' kinds (proposed by a lens, or by the
    // curator with its types); on one angle, every pair among its paintings
    const pairs = M.pairs.filter((p) => byId.has(p.a) && byId.has(p.b) && (view.theme || lensOk(p.lens)))
      .map((p) => ({ p, source: byId.get(p.a), target: byId.get(p.b) }));
    // Two paintings with several relations (e.g. circle and influence): each its own curve, so every one shows and
    // can be clicked. bend: 0 is a straight line; others curve to alternate sides
    const together = new Map();
    pairs.forEach((d) => { const key = [d.p.a, d.p.b].sort().join("|"); together.set(key, [...(together.get(key) || []), d]); });
    together.forEach((ds) => ds.forEach((d, i) => { d.bend = (i - (ds.length - 1) / 2) * 0.75 * (d.p.a < d.p.b ? 1 : -1); }));
    const lineData = links.filter((l) => byId.has(l.artwork_id)).map((l) => ({ l, node: byId.get(l.artwork_id), theme: at.get(l.theme_id) }));

    // ---- idea arcs: a band along the ring behind each idea's themes, its title curved along it ----
    const arcPts = (a0, a1, dr, reverse) => {
      const pts = d3.range(0, 41).map((i) => a0 + ((a1 - a0) * i) / 40).map((a) => [cx + (RX + dr) * Math.cos(a), cy + (RY + dr) * Math.sin(a)]);
      return "M" + (reverse ? pts.reverse() : pts).map((p) => p.join(",")).join("L");
    };
    // The ring changes between views (the exhibit view has no "Also found" arc): arcs and dots glide to their new
    // places, newcomers fade in where they belong, leavers fade out
    const region = this.gRegions.selectAll("g.reg").data(this.arcs, (d) => d.idea.id).join((e) => {
      const g = e.append("g").attr("class", "reg").style("opacity", 0);
      g.append("path").attr("class", "arc-band").attr("d", (d) => arcPts(d.a0, d.a1, 0, false));
      g.append("path").attr("class", "arc-guide"); g.append("text").attr("class", "region-label").append("textPath"); return g;
    }, (u) => u, (x) => fadeOut(x));
    fadeIn(region);
    region.classed("off", (d) => !d.on);
    region.select("path.arc-band").transition("ring").duration(MOVE).attr("d", (d) => arcPts(d.a0, d.a1, 0, false));
    // titles read left to right: on the lower half the guide runs the other way
    region.select("path.arc-guide").attr("id", (d) => "arc-" + d.idea.id).attr("fill", "none")
      .attr("d", (d) => { const mid = (d.a0 + d.a1) / 2, low = Math.sin(mid) > 0.2; return arcPts(d.a0, d.a1, low ? 14 + T.label : 4 + T.label, low); });   // a bigger title sits further out
    // the title is cut to what its arc can hold: measured, since an ellipse's arcs are shorter at the ends than an
    // average radius says (a long title at the right end came out missing its first and last letters)
    region.select("textPath").attr("href", (d) => "#arc-" + d.idea.id).attr("startOffset", "50%").attr("text-anchor", "middle")
      .each(function (d) {
        const room = d3.select(this.parentNode.parentNode).select("path.arc-guide").node().getTotalLength() - 10;
        const el = d3.select(this).text(d.idea.title);
        let n = d.idea.title.length;
        while (n > 8 && this.getComputedTextLength() > room) el.text(clip(d.idea.title, --n));
      });
    region.select("text").selectAll("title").data((d) => [d]).join("title").text((d) => d.idea.title);

    // ---- theme dots: faint when outside the chosen lenses or angle, still there and still clickable ----
    const theme = this.gThemes.selectAll("g.theme").data(themes, (d) => d.t.id).join((e) => {
      const g = e.append("g").attr("class", "theme").style("opacity", 0).attr("transform", (d) => `translate(${d.x},${d.y})`);
      g.append("circle"); g.append("text"); return g;
    }, (u) => u, (x) => fadeOut(x));
    fadeIn(theme);
    theme.transition("ring").duration(MOVE).attr("transform", (d) => `translate(${d.x},${d.y})`);
    theme.classed("off", (d) => !d.on).style("cursor", "pointer")
      .on("click", (ev, d) => this.h.openTheme(d.t.id))   // a dot opens its angle (the open one again: closes it)
      .on("mouseenter", (ev, d) => this.showTip(ev, `<b>${esc(d.t.label)}</b> <span class="k">· ${esc(M.LENS[d.t.lens]?.label || d.t.lens)}</span><br>${esc(d.t.summary || "")}<br><span class="k">${view.theme === d.t.id ? "Click to close this angle" : "Click for this angle alone"}</span>`))
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());
    theme.select("circle").attr("r", (d) => (view.theme === d.t.id ? 9 : 7)).attr("fill", (d) => M.LENS[d.t.lens]?.color || "#888");
    // Names only when few angles are lit, inside the ring, toward the centre; otherwise the
    // dot's tooltip gives the theme
    theme.select("text").text((d) => (named && d.on ? clip(d.t.label, 26) : ""))
      .attr("text-anchor", (d) => (Math.cos(d.a) > 0.35 ? "end" : Math.cos(d.a) < -0.35 ? "start" : "middle"))
      .attr("x", (d) => -14 * Math.cos(d.a)).attr("y", (d) => -14 * Math.sin(d.a) + 4);

    // ---- painting -> theme lines ----
    const line = this.gLinks.selectAll("line.tlink").data(lineData, (d) => `${d.l.artwork_id}|${d.l.theme_id}`)
      .join((e) => e.append("line").style("opacity", detail ? 0 : null), (u) => u, fadeOut)
      .attr("class", detail ? "tlink" : "tlink quiet").attr("stroke", (d) => M.LENS[d.l.lens]?.color || "#888");
    if (detail) fadeIn(line); else line.style("opacity", null);   // quiet lines are the CSS's to show and hide

    // ---- pairs ----
    const pairTip = (d) => `<b>${esc(d.p.label.replace(/-/g, " "))}</b> <span class="k">· ${esc(M.LENS[d.p.lens]?.label || d.p.lens)} · proposed by ${esc(d.p.proposed_by)}</span><br>${esc(d.source.p.title)} ↔ ${esc(d.target.p.title)}<br>${esc(d.p.explanation)}`;
    const linkTip = (d) => `<b>${esc(d.node.p.title)}</b> → ${esc(d.theme.t.label)}<br>${esc(d.l.explanation)}`;
    const pair = this.gPairs.selectAll("path.pair").data(pairs, (d) => `${d.p.a}|${d.p.b}|${d.p.type}`)
      .join((e) => e.append("path").style("opacity", 0), (u) => u, fadeOut)
      .attr("class", "pair").attr("stroke", (d) => M.LENS[d.p.lens]?.color || "#888");
    fadeIn(pair);
    // every line the pointer can pick (see nearest())
    this.lines = [...pairs.map((d) => ({ kind: "pair", key: `p|${d.p.a}|${d.p.b}|${d.p.type}`, d, ends: [d.p.a, d.p.b] })),
                  ...(detail ? lineData : []).map((d) => ({ kind: "link", key: `l|${d.l.artwork_id}|${d.l.theme_id}`, d, ends: [d.l.artwork_id], theme: d.l.theme_id }))];
    this.tipOf = (h) => (h.kind === "pair" ? pairTip(h.d) : linkTip(h.d));

    // ---- paintings ----
    this.defs.selectAll("clipPath").data(nodes, (d) => d.id).join((e) => { const c = e.append("clipPath").attr("id", (d) => "c-" + d.id.replace(/\W/g, "_")); c.append("circle"); return c; })
      .select("circle").attr("r", (d) => d.r - 2);
    const node = this.gNodes.selectAll("g.node").data(nodes, (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "node").style("opacity", 0);
      g.append("circle").attr("class", "ring"); g.append("image").attr("preserveAspectRatio", "xMidYMid slice"); g.append("text");
      return g;
    }, (u) => u, fadeOut);
    node.classed("candidate", (d) => d.cand).style("cursor", "pointer")
      .on("click", (ev, d) => { this.edge = null; this.h.select(d.id); })   // a painting replaces a highlighted line
      .on("mouseenter", (ev, d) => { this.showTip(ev, `<b>${esc(d.p.title)}</b><br>${esc(d.p.artist || "Unknown artist")}${d.p.date ? ", " + esc(d.p.date) : ""}<br><span class="k">${d.cand ? "Not in the exhibit: click to see it and add it" : "In the exhibit"}</span>`); this.focus(d.id); })
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => { this.hideTip(); this.focus(null); });
    node.select("circle.ring").attr("r", (d) => d.r).attr("stroke", (d) => this.ringColor(M, d.id, lensOn));
    node.select("image").attr("href", (d) => this.imageUrl(d.id)).attr("x", (d) => -d.r + 2).attr("y", (d) => -d.r + 2)
      .attr("width", (d) => 2 * d.r - 4).attr("height", (d) => 2 * d.r - 4).attr("clip-path", (d) => `url(#c-${d.id.replace(/\W/g, "_")})`);
    node.select("text").attr("y", (d) => d.r + 12).text((d) => (d.cand ? "" : surname(d.p.artist)));
    fadeIn(node);

    // ---- layout ----
    this.view = view; this.M = M;
    const sim = d3.forceSimulation([...nodes, ...guards])
      .force("collide", d3.forceCollide((d) => (d.guard ? d.r : d.r + (d.cand ? T.pad * (many ? 0.35 : 0.6) : T.pad))))
      .force("charge", d3.forceManyBody().strength((d) => (d.guard ? 0 : T.charge)))
      .force("x", d3.forceX((d) => d.tx).strength(0.18)).force("y", d3.forceY((d) => d.ty).strength(0.18));
    const clamp = (d) => { d.x = Math.max(d.r, Math.min(W - d.r, d.x)); d.y = Math.max(d.r + 16, Math.min(H - d.r - 14, d.y)); };
    // Same filter as before (a painting was selected, swap suggestions appeared): the paintings already there stay
    // exactly where they are and only new ones are placed among them. A new filter is settled from where everything
    // was (300 steps, a few ms), then animated there: what stays makes room, what comes glides in, what goes fades
    if (sameFilter) nodes.forEach((d) => { const p = this.positions.get(d.id); if (p) { d.fx = p.x; d.fy = p.y; } });
    sim.stop();
    const steps = sameFilter && nodes.every((d) => d.fx !== undefined) ? 0 : 300;
    for (let i = 0; i < steps; i++) { sim.tick(); nodes.forEach(clamp); }
    nodes.forEach((d) => {
      if (d.fx !== undefined) { d.x = d.fx; d.y = d.fy; delete d.fx; delete d.fy; }
      clamp(d); d.x1 = d.x; d.y1 = d.y; this.positions.set(d.id, { x: d.x1, y: d.y1 });
    });
    const draw = () => {
      node.attr("transform", (d) => `translate(${d.x},${d.y})`);
      pair.attr("d", pairPath);
      line.attr("x1", (d) => d.node.x).attr("y1", (d) => d.node.y).attr("x2", (d) => d.theme.x).attr("y2", (d) => d.theme.y);
    };
    // ---- zoom: the view settles slowly on what is lit. A selected painting: it and its partners (the paintings it
    // pairs with), up to --zoom-max in; else everything shown (a few paintings on one angle fill the box, the whole
    // exhibit is the ring). The wheel zooms by hand in between (see the constructor); the next selection or filter
    // takes over again
    let focus = null;
    const sel = view.selected && byId.get(view.selected);
    if (sel) {
      const partners = M.pairs.filter((q) => q.a === sel.id || q.b === sel.id).map((q) => byId.get(q.a === sel.id ? q.b : q.a)).filter(Boolean);
      focus = [sel, ...partners].map((d) => ({ x: d.x1, y: d.y1, r: d.r + 40 }));
    }
    this.extent = { W, H };
    const wholeRing = !focus && !view.theme && themes.every((d) => d.on);   // the exhibit or every lens: the ring itself is the picture
    this.zoomTo(this.fit(nodes, themes, W, H, T, focus, wholeRing ? this.ring : null), MOVE * 2);
    if (nodes.some((d) => Math.hypot(d.x1 - d.x0, d.y1 - d.y0) > 0.5)) {
      const ease = d3.easeCubicOut;
      this.svg.transition("layout").duration(MOVE).tween("positions", () => (t) => {
        const e = ease(t); nodes.forEach((d) => { d.x = d.x0 + (d.x1 - d.x0) * e; d.y = d.y0 + (d.y1 - d.y0) * e; }); draw();
      });
    } else draw();
    this.highlight(view.selected);
    return { detail, paintings: ids.length, lines: links.length };   // what was drawn, for the note above the map
  }

  /** A painting's ring: the lens it's most strongly linked to, among the chosen lenses when there are any. */
  ringColor(M, id, lensOn) {
    const links = Object.values(M.paintings.get(id)?.themes || {}).sort((a, b) => b.strength - a.strength);
    const best = links.find((l) => !lensOn.size || lensOn.has(l.lens)) || links[0];
    return M.LENS[best?.lens]?.color || "var(--line-2)";
  }

  /** The line nearest to (x, y) within NEAR pixels, or null. Each line is sampled along its current shape (straight,
   *  or the pair's curve), so the answer matches what is drawn. */
  nearest(x, y) {
    let best = null, bestD = NEAR;
    for (const h of this.lines || []) {
      const s = h.kind === "pair" ? h.d.source : h.d.node, t = h.kind === "pair" ? h.d.target : h.d.theme;
      const bend = h.kind === "pair" ? h.d.bend || 0 : 0;
      const qx = (s.x + t.x) / 2 - (t.y - s.y) * bend, qy = (s.y + t.y) / 2 + (t.x - s.x) * bend;
      for (let i = 0; i <= 60; i++) {
        const u = i / 60, px = (1 - u) ** 2 * s.x + 2 * (1 - u) * u * qx + u * u * t.x, py = (1 - u) ** 2 * s.y + 2 * (1 - u) * u * qy + u * u * t.y;
        const dd = Math.hypot(px - x, py - y);
        if (dd < bestD) { bestD = dd; best = h; }
      }
    }
    return best;
  }

  /** Click a line: only what it connects stays bright (again, or the background: back to normal). */
  clickEdge(h) {
    this.edge = !h || this.edge?.key === h.key ? null : h;
    this.highlight(this.view?.selected);
  }

  /** Light up one painting (selected, or under the pointer): its pairs, its partners and its lines to themes stay
   *  bright, the rest fades. With none, everything is shown evenly. A clicked line overrides both. */
  highlight(id) {
    const { M, view } = this; if (!M) return;
    if (this.edge) {
      const e = this.edge, ends = new Set(e.ends);
      const isPair = (d) => e.kind === "pair" && `p|${d.p.a}|${d.p.b}|${d.p.type}` === e.key;
      const isLink = (d) => e.kind === "link" && `l|${d.l.artwork_id}|${d.l.theme_id}` === e.key;
      this.gNodes.selectAll("g.node").classed("sel", (d) => d.id === view.selected).classed("dim", (d) => !ends.has(d.id))
        .classed("end", (d) => ends.has(d.id));   // the two paintings a clicked line connects
      this.gPairs.selectAll("path.pair").classed("lit", isPair).classed("dim", (d) => !isPair(d));
      this.gLinks.selectAll("line.tlink").classed("lit", isLink).classed("dim", (d) => !isLink(d));
      this.gThemes.selectAll("g.theme").classed("dim", (d) => e.kind === "link" ? d.t.id !== e.theme : false);
      return;
    }
    this.gThemes.selectAll("g.theme").classed("dim", false);
    const mine = (p) => id && (p.a === id || p.b === id);
    const partners = id ? new Set([id, ...M.pairs.filter(mine).flatMap((p) => [p.a, p.b])]) : null;
    this.gNodes.selectAll("g.node").classed("sel", (d) => d.id === view.selected).classed("end", false)
      .classed("dim", (d) => (partners ? !partners.has(d.id) : false));
    this.gPairs.selectAll("path.pair").classed("lit", (d) => mine(d.p)).classed("dim", (d) => (id ? !mine(d.p) : false));
    this.gLinks.selectAll("line.tlink").classed("lit", (d) => d.l.artwork_id === id).classed("dim", (d) => (id ? d.l.artwork_id !== id : false));
  }

  /** Hover shows a painting's lines and pairs; leaving returns to the selection. */
  focus(id) { this.highlight(id || this.view?.selected); }

  showTip(ev, html) {
    if (html != null) this.tip.innerHTML = html;
    const r = this.wrap.getBoundingClientRect();
    this.tip.style.left = Math.min(r.width - 290, ev.clientX - r.left + 14) + "px";
    this.tip.style.top = (ev.clientY - r.top + 14) + "px";
    this.tip.classList.add("show");
  }
  hideTip() { this.tip.classList.remove("show"); }

  /** Show this view box: at once, or gliding there over `ms`. The background rect follows it (clicks on empty space),
   *  and --k keeps text its size on screen whatever the zoom (css: calc(... * var(--k))). */
  zoomTo(box, ms = 0) {
    const { W } = this.extent || { W: box[2] };
    this.bg.attr("x", box[0]).attr("y", box[1]).attr("width", box[2]).attr("height", box[3]);
    this.svg.style("--k", box[2] / W);
    if (ms) { this.fitScale = W / box[2]; this.home = box; }   // what the page chose: the wheel zooms between it and WHEEL_MAX; a double click returns to it
    this.svg.interrupt("zoom");
    if (ms && this.box && this.box.some((v, i) => Math.abs(v - box[i]) > 0.5)) this.svg.transition("zoom").duration(ms).ease(d3.easeCubicInOut).attr("viewBox", box.join(" "));
    else this.svg.attr("viewBox", box.join(" "));
    this.box = box;
  }

  /** The wheel zooms around the pointer, between the whole box and WHEEL_MAX times in; a double click on empty space
   *  goes back to the whole box. */
  wheel(ev) {
    if (!this.extent || !this.box) return;
    ev.preventDefault();
    const { W, H } = this.extent, [bx, by, bw, bh] = this.box;
    const [px, py] = d3.pointer(ev, this.svg.node());   // in view-box units: the point under the pointer stays put
    const factor = Math.exp(-ev.deltaY * 0.0015);
    const scale = Math.max(Math.min(1, this.fitScale || 1), Math.min(WHEEL_MAX, (W / bw) * factor));
    const w = W / scale, h = H / scale;
    const x = Math.max(0, Math.min(W - w, px - ((px - bx) / bw) * w)), y = Math.max(0, Math.min(H - h, py - ((py - by) / bh) * h));
    this.zoomTo([x, y, w, h]);
  }
}
