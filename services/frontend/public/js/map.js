// The map (D3), in three layouts, one per question:
//   ideas  (default)  how is the exhibit organised, and why is each painting in it? One ring, cut into arcs by idea
//                     (the curator's sections, titled along their arc); each idea's themes are dots on its arc,
//                     coloured by lens. The exhibit's paintings sit inside, pulled toward the themes they are linked
//                     to; pairs (two paintings that say something together) are lines in the proposing lens's colour.
//                     Hovering or selecting a painting draws its lines to its themes; a dot's tooltip names its theme.
//   lens              what did this lens see? Its themes on a ring, every painting linked to them inside (the
//                     exhibit's large, the rest small), a line from each painting to its themes, and that lens's
//                     kind of pairs among them.
//   theme             what is on this angle? The theme in the middle, all its paintings around it, and their pairs.
// Selecting a painting keeps the layout and lights up its lines and pairs. Clicking a line (a pair, or a painting's
// line to a theme) fades everything but what it connects; clicking it again or the background clears it. Paintings
// keep their positions between layouts, so a switch doesn't jump; each layout is settled before it is drawn.
//
// Usage: const m = new ExhibitMap(svgEl, wrapEl, tipEl, { select(id), openTheme(id), background() }, imageUrl); m.render(model, view)
//   view: { mode: "ideas" | "lens" | "theme", lens, theme, ideas: [{id, title}], ideaOf: Map(id -> idea id),
//           exhibit: [ids], candidates: [ids] (extra paintings in the ideas layout), selected }

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const surname = (a) => (a ? a.split(" ").slice(-1)[0] : "");
const NEAR = 9;   // how close (px) the pointer must be to a line to pick it
const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
/** A pair's line: straight, or curved by its bend when the same two paintings have several relations. */
const pairPath = (d) => {
  const { source: s, target: t } = d;
  if (!d.bend) return `M${s.x},${s.y} L${t.x},${t.y}`;
  const cx = (s.x + t.x) / 2 - (t.y - s.y) * d.bend, cy = (s.y + t.y) / 2 + (t.x - s.x) * d.bend;
  return `M${s.x},${s.y} Q${cx},${cy} ${t.x},${t.y}`;
};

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
    }).on("mouseleave", () => this.hideTip());
    this.gRegions = this.svg.append("g");   // the ideas' arcs
    this.gLinks = this.svg.append("g"); this.gPairs = this.svg.append("g");
    this.gThemes = this.svg.append("g"); this.gNodes = this.svg.append("g");
    this.positions = new Map();   // keep paintings where they were between renders and layouts
  }

  render(M, view) {
    const W = this.wrap.clientWidth || 600, H = this.wrap.clientHeight || 360, cx = W / 2, cy = H / 2;
    this.svg.attr("viewBox", `0 0 ${W} ${H}`); this.bg.attr("width", W).attr("height", H);
    const inExhibit = new Set(view.exhibit);
    if (this.edge && this.view && (this.view.mode !== view.mode || this.view.lens !== view.lens || this.view.theme !== view.theme)) this.edge = null;

    // ---- what each layout draws: its paintings, theme dots (fixed), and painting -> theme lines ----
    let ids, themes = [], links = [], target;
    if (view.mode === "lens" || view.mode === "theme") {
      themes = view.mode === "lens" ? M.themes.filter((t) => t.lens === view.lens) : [M.THEME[view.theme]].filter(Boolean);
      const ring = themes.length === 1 ? [{ x: cx, y: cy }]
        : themes.map((t, i) => { const a = -Math.PI / 2 + (2 * Math.PI * i) / themes.length; return { x: cx + W * 0.34 * Math.cos(a), y: cy + H * 0.38 * Math.sin(a) }; });
      themes = themes.map((t, i) => ({ t, ...ring[i] }));
      const at = new Map(themes.map((d) => [d.t.id, d]));
      links = M.links.filter((l) => at.has(l.theme_id));
      ids = [...new Set(links.map((l) => l.artwork_id))];
      // lens: pulled toward the themes it links to, inside the ring · theme: around the centre
      target = (id) => {
        if (view.mode === "theme") return null;
        const mine = links.filter((l) => l.artwork_id === id).map((l) => at.get(l.theme_id));
        const x = mine.reduce((s, d) => s + d.x, 0) / mine.length, y = mine.reduce((s, d) => s + d.y, 0) / mine.length;
        return { x: cx + 0.55 * (x - cx), y: cy + 0.55 * (y - cy) };
      };
    } else {
      // One ring, cut into arcs by idea: each idea's themes sit together on its arc (dots coloured by lens), with a gap
      // between ideas. The exhibit's paintings sit inside, each pulled toward the themes it is linked to.
      const RX = W * 0.36, RY = H * 0.37, GAP = 1;
      const slots = view.ideas.reduce((n, idea) => n + idea.themes.length, 0) + GAP * view.ideas.length;
      const angle = (k) => -Math.PI / 2 + (2 * Math.PI * (k + 0.5)) / slots;
      let k = 0; this.arcs = [];
      view.ideas.forEach((idea) => {
        const first = k;
        idea.themes.forEach((t) => { const a = angle(k++); themes.push({ t, a, x: cx + RX * Math.cos(a), y: cy + RY * Math.sin(a) }); });
        this.arcs.push({ idea, a0: angle(first) - Math.PI / slots, a1: angle(k - 1) + Math.PI / slots });
        k += GAP;
      });
      this.ring = { RX, RY, cx, cy };
      const at = new Map(themes.map((d) => [d.t.id, d]));
      ids = [...view.exhibit, ...view.candidates.filter((id) => !inExhibit.has(id))];
      const shown = new Set(ids);
      links = M.links.filter((l) => at.has(l.theme_id) && shown.has(l.artwork_id));
      target = (id) => {
        const mine = links.filter((l) => l.artwork_id === id).map((l) => at.get(l.theme_id));
        if (!mine.length) return { x: cx, y: cy };
        const x = mine.reduce((s, d) => s + d.x, 0) / mine.length, y = mine.reduce((s, d) => s + d.y, 0) / mine.length;
        return { x: cx + 0.5 * (x - cx), y: cy + 0.5 * (y - cy) };
      };
    }
    ids = [...new Set(ids)].filter((id) => M.paintings.has(id));   // once each, however many pairs it is in

    // start beside its target, offset by a fixed amount per painting (no randomness: the same exhibit always gets the
    // same map)
    const nodes = ids.map((id, i) => {
      const prev = this.positions.get(id), t = target(id), jx = ((i * 37) % 41) - 20, jy = ((i * 23) % 41) - 20;
      return { id, p: M.paintings.get(id), cand: !inExhibit.has(id), tx: t?.x, ty: t?.y,
               x: prev?.x ?? (t?.x ?? cx) + jx, y: prev?.y ?? (t?.y ?? cy) + jy,
               r: inExhibit.has(id) ? 23 : 12 };
    });
    const byId = new Map(nodes.map((d) => [d.id, d]));
    // In the lens layout only that lens's kind of pair (proposed by the lens, or by the curator with its types)
    const pairs = M.pairs.filter((p) => byId.has(p.a) && byId.has(p.b) && (view.mode !== "lens" || p.lens === view.lens))
      .map((p) => ({ p, source: byId.get(p.a), target: byId.get(p.b) }));
    // Two paintings with several relations (e.g. circle and influence): each its own curve, so every one shows and
    // can be clicked. bend: 0 is a straight line; others curve to alternate sides
    const together = new Map();
    pairs.forEach((d) => { const k = [d.p.a, d.p.b].sort().join("|"); together.set(k, [...(together.get(k) || []), d]); });
    together.forEach((ds) => ds.forEach((d, i) => { d.bend = (i - (ds.length - 1) / 2) * 0.75 * (d.p.a < d.p.b ? 1 : -1); }));
    const lineData = links.filter((l) => byId.has(l.artwork_id)).map((l) => ({ l, node: byId.get(l.artwork_id), theme: themes.find((d) => d.t.id === l.theme_id) }));

    // ---- idea arcs (ideas layout): a band along the ring behind each idea's themes, its title curved along it ----
    const arcPts = (a0, a1, dr, reverse) => {
      const pts = d3.range(0, 41).map((i) => a0 + ((a1 - a0) * i) / 40).map((a) => [cx + (this.ring.RX + dr) * Math.cos(a), cy + (this.ring.RY + dr) * Math.sin(a)]);
      return "M" + (reverse ? pts.reverse() : pts).map((p) => p.join(",")).join("L");
    };
    const arcs = view.mode === "ideas" ? this.arcs : [];
    const region = this.gRegions.selectAll("g.reg").data(arcs, (d) => d.idea.id).join((e) => {
      const g = e.append("g").attr("class", "reg"); g.append("path").attr("class", "arc-band"); g.append("path").attr("class", "arc-guide");
      g.append("text").attr("class", "region-label").append("textPath"); return g;
    });
    region.select("path.arc-band").attr("d", (d) => arcPts(d.a0, d.a1, 0, false));
    // titles read left to right: on the lower half the guide runs the other way
    region.select("path.arc-guide").attr("id", (d) => "arc-" + d.idea.id).attr("fill", "none")
      .attr("d", (d) => { const mid = (d.a0 + d.a1) / 2, low = Math.sin(mid) > 0.2; return arcPts(d.a0, d.a1, low ? 26 : 16, low); });
    region.select("textPath").attr("href", (d) => "#arc-" + d.idea.id).attr("startOffset", "50%").attr("text-anchor", "middle")
      .text((d) => clip(d.idea.title, Math.max(12, Math.round(((d.a1 - d.a0) * (this.ring.RX + this.ring.RY) / 2) / 7))));

    // ---- theme dots (lens and theme layouts) ----
    const theme = this.gThemes.selectAll("g.theme").data(themes, (d) => d.t.id).join((e) => {
      const g = e.append("g").attr("class", "theme"); g.append("circle"); g.append("text"); return g;
    });
    theme.attr("transform", (d) => `translate(${d.x},${d.y})`).style("cursor", view.mode === "theme" ? null : "pointer")
      .on("click", (ev, d) => view.mode !== "theme" && this.h.openTheme(d.t.id))   // a dot opens its angle
      .on("mouseenter", (ev, d) => this.showTip(ev, `<b>${esc(d.t.label)}</b><br>${esc(d.t.summary || "")}${view.mode !== "theme" ? '<br><span class="k">Click for this angle alone</span>' : ""}`))
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());
    theme.select("circle").attr("r", themes.length === 1 ? 9 : 7).attr("fill", (d) => M.LENS[d.t.lens]?.color || "#888");
    // Labels centred on their dot (above in the top half, below in the bottom), so none runs off the edge
    // ideas layout: no names on the ring (the dot's tooltip gives the theme and its description)
    if (view.mode === "ideas") {
      theme.select("text").text("");
    } else theme.select("text").attr("class", null).attr("transform", null).text((d) => clip(d.t.label, 28)).attr("text-anchor", "middle").attr("x", 0)
      .attr("y", (d) => (themes.length === 1 || d.y <= cy ? -13 : 20));

    // ---- painting -> theme lines ----
    const line = this.gLinks.selectAll("line.tlink").data(lineData, (d) => `${d.l.artwork_id}|${d.l.theme_id}`).join("line")
      .attr("class", view.mode === "ideas" ? "tlink quiet" : "tlink").attr("stroke", (d) => M.LENS[d.l.lens]?.color || "#888");

    // ---- pairs ----
    const pairTip = (d) => `<b>${esc(d.p.label.replace(/-/g, " "))}</b> <span class="k">· ${esc(M.LENS[d.p.lens]?.label || d.p.lens)} · proposed by ${esc(d.p.proposed_by)}</span><br>${esc(d.source.p.title)} ↔ ${esc(d.target.p.title)}<br>${esc(d.p.explanation)}`;
    const linkTip = (d) => `<b>${esc(d.node.p.title)}</b> → ${esc(d.theme.t.label)}<br>${esc(d.l.explanation)}`;
    const pair = this.gPairs.selectAll("path.pair").data(pairs, (d) => `${d.p.a}|${d.p.b}|${d.p.type}`).join("path")
      .attr("class", "pair").attr("stroke", (d) => M.LENS[d.p.lens]?.color || "#888");
    // every line the pointer can pick (see nearest())
    this.lines = [...pairs.map((d) => ({ kind: "pair", key: `p|${d.p.a}|${d.p.b}|${d.p.type}`, d, ends: [d.p.a, d.p.b] })),
                  ...lineData.filter(() => view.mode !== "ideas").map((d) => ({ kind: "link", key: `l|${d.l.artwork_id}|${d.l.theme_id}`, d, ends: [d.l.artwork_id], theme: d.l.theme_id }))];
    this.tipOf = (h) => (h.kind === "pair" ? pairTip(h.d) : linkTip(h.d));

    // ---- paintings ----
    this.defs.selectAll("clipPath").data(nodes, (d) => d.id).join((e) => { const c = e.append("clipPath").attr("id", (d) => "c-" + d.id.replace(/\W/g, "_")); c.append("circle"); return c; })
      .select("circle").attr("r", (d) => d.r - 2);
    const node = this.gNodes.selectAll("g.node").data(nodes, (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "node");
      g.append("circle").attr("class", "ring"); g.append("image").attr("preserveAspectRatio", "xMidYMid slice"); g.append("text");
      return g;
    });
    node.classed("candidate", (d) => d.cand).style("cursor", "pointer")
      .on("click", (ev, d) => { this.edge = null; this.h.select(d.id); })   // a painting replaces a highlighted line
      .on("mouseenter", (ev, d) => { this.showTip(ev, `<b>${esc(d.p.title)}</b><br>${esc(d.p.artist || "Unknown artist")}${d.p.date ? ", " + esc(d.p.date) : ""}<br><span class="k">${d.cand ? "Not in the exhibit: click to see it and add it" : "In the exhibit"}</span>`); this.focus(d.id); })
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => { this.hideTip(); this.focus(null); });
    node.select("circle.ring").attr("r", (d) => d.r).attr("stroke", (d) => this.ringColor(M, d.id, view));
    node.select("image").attr("href", (d) => this.imageUrl(d.id)).attr("x", (d) => -d.r + 2).attr("y", (d) => -d.r + 2)
      .attr("width", (d) => 2 * d.r - 4).attr("height", (d) => 2 * d.r - 4).attr("clip-path", (d) => `url(#c-${d.id.replace(/\W/g, "_")})`);
    node.select("text").attr("y", (d) => d.r + 12).text((d) => (d.cand ? "" : surname(d.p.artist)));

    // ---- layout ----
    this.view = view; this.M = M;
    const sim = d3.forceSimulation(nodes).force("collide", d3.forceCollide((d) => d.r + (d.cand ? 11 : 17))).force("charge", d3.forceManyBody().strength(-25));
    if (view.mode === "theme") sim.force("r", d3.forceRadial(Math.min(W, H) * 0.32, cx, cy).strength(0.25));
    else sim.force("x", d3.forceX((d) => d.tx).strength(0.18)).force("y", d3.forceY((d) => d.ty).strength(0.18));
    // Settled before it is drawn: the layout is computed up front (300 steps, a few ms) and drawn once, so nothing
    // drifts under the pointer while the curator clicks
    const draw = () => {
      nodes.forEach((d) => { d.x = Math.max(d.r, Math.min(W - d.r, d.x)); d.y = Math.max(d.r + 16, Math.min(H - d.r - 14, d.y)); this.positions.set(d.id, { x: d.x, y: d.y }); });
      node.attr("transform", (d) => `translate(${d.x},${d.y})`);
      pair.attr("d", pairPath);
      line.attr("x1", (d) => d.node.x).attr("y1", (d) => d.node.y).attr("x2", (d) => d.theme.x).attr("y2", (d) => d.theme.y);
    };
    // Same layout as before (e.g. a painting was selected): the paintings already there stay exactly where they are,
    // and only new ones (a swap's suggestions) are placed among them. A new layout is laid out from scratch.
    const key = `${view.mode}|${view.lens}|${view.theme}|${W}x${H}`;   // a resize lays the map out again
    const sameLayout = this.layoutKey === key;
    this.layoutKey = key;
    if (sameLayout) nodes.forEach((d) => { const p = this.positions.get(d.id); if (p) { d.fx = p.x; d.fy = p.y; } });
    sim.stop();
    const steps = sameLayout && nodes.every((d) => d.fx !== undefined) ? 0 : 300;
    for (let i = 0; i < steps; i++) { sim.tick(); nodes.forEach((d) => { d.x = Math.max(d.r, Math.min(W - d.r, d.x)); d.y = Math.max(d.r + 16, Math.min(H - d.r - 14, d.y)); }); }
    nodes.forEach((d) => { if (d.fx !== undefined) { d.x = d.fx; d.y = d.fy; delete d.fx; delete d.fy; } });
    draw();
    this.highlight(view.selected);
  }

  /** A painting's ring: in the lens layout, that lens's colour; otherwise the lens it's most strongly linked to. */
  ringColor(M, id, view) {
    if (view.mode === "lens") return M.LENS[view.lens]?.color || "var(--line-2)";
    const links = Object.values(M.paintings.get(id)?.themes || {}).sort((a, b) => b.strength - a.strength);
    return M.LENS[links[0]?.lens]?.color || "var(--line-2)";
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
}
