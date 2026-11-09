// The map (D3), in three layouts, one per question:
//   ideas  (default)  how is the exhibit organised? Each idea (the curator's section) is a region with its paintings;
//                     pairs (two paintings that say something together) are lines in the proposing lens's colour.
//   lens              what did this lens see? Its themes on a ring, every painting linked to them inside (the
//                     exhibit's large, the rest small), a line from each painting to its themes (solid: the lens
//                     found it; dashed: the orchestrator's cross-check), and that lens's kind of pairs among them.
//   theme             what is on this angle? The theme in the middle, all its paintings around it, and their pairs.
// Selecting a painting keeps the layout and lights up its lines and pairs. Clicking a line (a pair, or a painting's
// line to a theme) fades everything but what it connects; clicking it again or the background clears it. Paintings
// keep their positions between layouts, so a switch doesn't jump.
//
// Usage: const m = new ExhibitMap(svgEl, wrapEl, tipEl, { select(id), openTheme(id) }, imageUrl); m.render(model, view)
//   view: { mode: "ideas" | "lens" | "theme", lens, theme, ideas: [{id, title}], ideaOf: Map(id -> idea id),
//           exhibit: [ids], candidates: [ids] (extra paintings in the ideas layout), selected }

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const surname = (a) => (a ? a.split(" ").slice(-1)[0] : "");
const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");

export class ExhibitMap {
  constructor(svgEl, wrapEl, tipEl, handlers, imageUrl) {
    this.svg = d3.select(svgEl); this.wrap = wrapEl; this.tip = tipEl; this.h = handlers; this.imageUrl = imageUrl;
    this.defs = this.svg.append("defs");
    this.bg = this.svg.append("rect").attr("fill", "transparent").on("click", () => this.clickEdge(null));
    this.gRegions = this.svg.append("g"); this.gLinks = this.svg.append("g"); this.gPairs = this.svg.append("g");
    this.gHits = this.svg.append("g");   // invisible, wider copies of every line: easy to click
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
      const ideas = view.ideas, n = ideas.length;
      const centre = new Map(ideas.map((idea, i) => {
        const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(n, 1);
        return [idea.id, n === 1 ? { x: cx, y: cy } : { x: cx + W * 0.3 * Math.cos(a), y: cy + H * 0.28 * Math.sin(a) }];
      }));
      ids = [...view.exhibit, ...view.candidates.filter((id) => !inExhibit.has(id))];
      target = (id) => centre.get(view.ideaOf.get(id)) || { x: cx, y: cy };
    }
    ids = ids.filter((id) => M.paintings.has(id));

    const nodes = ids.map((id) => {
      const prev = this.positions.get(id), t = target(id);
      return { id, p: M.paintings.get(id), cand: !inExhibit.has(id), tx: t?.x, ty: t?.y,
               x: prev?.x ?? (t?.x ?? cx) + (Math.random() - 0.5) * 40, y: prev?.y ?? (t?.y ?? cy) + (Math.random() - 0.5) * 40,
               r: inExhibit.has(id) ? 19 : 13 };
    });
    const byId = new Map(nodes.map((d) => [d.id, d]));
    // In the lens layout only that lens's kind of pair (proposed by the lens, or by the curator with its types)
    const pairs = M.pairs.filter((p) => byId.has(p.a) && byId.has(p.b) && (view.mode !== "lens" || p.lens === view.lens))
      .map((p) => ({ p, source: byId.get(p.a), target: byId.get(p.b) }));
    const lineData = links.filter((l) => byId.has(l.artwork_id)).map((l) => ({ l, node: byId.get(l.artwork_id), theme: themes.find((d) => d.t.id === l.theme_id) }));

    // ---- regions (ideas layout only) ----
    const region = this.gRegions.selectAll("g.reg").data(view.mode === "ideas" ? view.ideas : [], (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "reg"); g.append("circle").attr("class", "region"); g.append("text").attr("class", "region-label"); return g;
    });
    region.select("text").text((d) => d.title);

    // ---- theme dots (lens and theme layouts) ----
    const theme = this.gThemes.selectAll("g.theme").data(themes, (d) => d.t.id).join((e) => {
      const g = e.append("g").attr("class", "theme"); g.append("circle"); g.append("text"); return g;
    });
    theme.attr("transform", (d) => `translate(${d.x},${d.y})`).style("cursor", view.mode === "lens" ? "pointer" : null)
      .on("click", (ev, d) => view.mode === "lens" && this.h.openTheme(d.t.id))
      .on("mouseenter", (ev, d) => this.showTip(ev, `<b>${esc(d.t.label)}</b><br>${esc(d.t.summary || "")}${view.mode === "lens" ? '<br><span class="k">Click for this angle alone</span>' : ""}`))
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());
    theme.select("circle").attr("r", themes.length === 1 ? 9 : 7).attr("fill", (d) => M.LENS[d.t.lens]?.color || "#888");
    // Labels centred on their dot (above in the top half, below in the bottom), so none runs off the edge
    theme.select("text").text((d) => clip(d.t.label, 28)).attr("text-anchor", "middle").attr("x", 0)
      .attr("y", (d) => (themes.length === 1 || d.y <= cy ? -13 : 20));

    // ---- painting -> theme lines (solid: the lens found it; dashed: the cross-check) ----
    const line = this.gLinks.selectAll("line.tlink").data(lineData, (d) => `${d.l.artwork_id}|${d.l.theme_id}`).join("line")
      .attr("class", (d) => "tlink" + (d.l.added_by === "orchestrator" ? " cross" : "")).attr("stroke", (d) => M.LENS[d.l.lens]?.color || "#888");

    // ---- pairs ----
    const pairTip = (d) => `<b>${esc(d.p.label.replace(/-/g, " "))}</b> <span class="k">· ${esc(M.LENS[d.p.lens]?.label || d.p.lens)} · proposed by ${esc(d.p.proposed_by)}</span><br>${esc(d.source.p.title)} ↔ ${esc(d.target.p.title)}<br>${esc(d.p.explanation)}`;
    const linkTip = (d) => `<b>${esc(d.node.p.title)}</b> → ${esc(d.theme.t.label)}<br><span class="k">${d.l.added_by === "orchestrator" ? "connected in the cross-check" : "found by the lens"}</span><br>${esc(d.l.explanation)}`;
    const pair = this.gPairs.selectAll("path.pair").data(pairs, (d) => `${d.p.a}|${d.p.b}|${d.p.type}`).join("path")
      .attr("class", "pair").attr("stroke", (d) => M.LENS[d.p.lens]?.color || "#888");
    // the click targets: one wide invisible stroke per pair and per painting -> theme line
    const hits = [...pairs.map((d) => ({ kind: "pair", key: `p|${d.p.a}|${d.p.b}|${d.p.type}`, d, ends: [d.p.a, d.p.b] })),
                  ...lineData.map((d) => ({ kind: "link", key: `l|${d.l.artwork_id}|${d.l.theme_id}`, d, ends: [d.l.artwork_id], theme: d.l.theme_id }))];
    const hit = this.gHits.selectAll("path.hit").data(hits, (h) => h.key).join("path").attr("class", "hit")
      .on("click", (ev, h) => { ev.stopPropagation(); this.clickEdge(h); })
      .on("mouseenter", (ev, h) => this.showTip(ev, h.kind === "pair" ? pairTip(h.d) : linkTip(h.d)))
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());

    // ---- paintings ----
    this.defs.selectAll("clipPath").data(nodes, (d) => d.id).join((e) => { const c = e.append("clipPath").attr("id", (d) => "c-" + d.id.replace(/\W/g, "_")); c.append("circle"); return c; })
      .select("circle").attr("r", (d) => d.r - 2);
    const node = this.gNodes.selectAll("g.node").data(nodes, (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "node");
      g.append("circle").attr("class", "ring"); g.append("image").attr("preserveAspectRatio", "xMidYMid slice"); g.append("text");
      return g;
    });
    node.classed("candidate", (d) => d.cand).style("cursor", "pointer")
      .on("click", (ev, d) => this.h.select(d.id))
      .on("mouseenter", (ev, d) => { this.showTip(ev, `<b>${esc(d.p.title)}</b><br>${esc(d.p.artist || "Unknown artist")}${d.p.date ? ", " + esc(d.p.date) : ""}<br><span class="k">${d.cand ? "Not in the exhibit: click to see it and add it" : "In the exhibit"}</span>`); this.focus(d.id); })
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => { this.hideTip(); this.focus(null); });
    node.select("circle.ring").attr("r", (d) => d.r).attr("stroke", (d) => this.ringColor(M, d.id, view));
    node.select("image").attr("href", (d) => this.imageUrl(d.id)).attr("x", (d) => -d.r + 2).attr("y", (d) => -d.r + 2)
      .attr("width", (d) => 2 * d.r - 4).attr("height", (d) => 2 * d.r - 4).attr("clip-path", (d) => `url(#c-${d.id.replace(/\W/g, "_")})`);
    node.select("text").attr("y", (d) => d.r + 12).text((d) => (d.cand ? "" : surname(d.p.artist)));

    // ---- layout ----
    this.view = view; this.M = M;
    if (this.sim) this.sim.stop();
    const sim = d3.forceSimulation(nodes).force("collide", d3.forceCollide((d) => d.r + 5)).force("charge", d3.forceManyBody().strength(-25));
    if (view.mode === "theme") sim.force("r", d3.forceRadial(Math.min(W, H) * 0.32, cx, cy).strength(0.25));
    else sim.force("x", d3.forceX((d) => d.tx).strength(0.18)).force("y", d3.forceY((d) => d.ty).strength(0.18));
    this.sim = sim.on("tick", () => {
      nodes.forEach((d) => { d.x = Math.max(d.r, Math.min(W - d.r, d.x)); d.y = Math.max(d.r + 16, Math.min(H - d.r - 14, d.y)); this.positions.set(d.id, { x: d.x, y: d.y }); });
      node.attr("transform", (d) => `translate(${d.x},${d.y})`);
      pair.attr("d", (d) => `M${d.source.x},${d.source.y} L${d.target.x},${d.target.y}`);
      hit.attr("d", (h) => (h.kind === "pair" ? `M${h.d.source.x},${h.d.source.y} L${h.d.target.x},${h.d.target.y}` : `M${h.d.node.x},${h.d.node.y} L${h.d.theme.x},${h.d.theme.y}`));
      line.attr("x1", (d) => d.node.x).attr("y1", (d) => d.node.y).attr("x2", (d) => d.theme.x).attr("y2", (d) => d.theme.y);
      region.each(function (idea) {
        const mine = nodes.filter((d) => view.ideaOf.get(d.id) === idea.id);
        if (!mine.length) { d3.select(this).attr("display", "none"); return; }
        const enc = d3.packEnclose(mine.map((d) => ({ x: d.x, y: d.y, r: d.r + 10 })));
        d3.select(this).attr("display", null).select("circle").attr("cx", enc.x).attr("cy", enc.y).attr("r", enc.r);
        d3.select(this).select("text").attr("x", enc.x).attr("y", Math.max(14, enc.y - enc.r - 6));
      });
    });
    this.highlight(view.selected);
  }

  /** A painting's ring: in the lens layout, that lens's colour; otherwise the lens it's most strongly linked to. */
  ringColor(M, id, view) {
    if (view.mode === "lens") return M.LENS[view.lens]?.color || "var(--line-2)";
    const links = Object.values(M.paintings.get(id)?.themes || {}).sort((a, b) => b.strength - a.strength);
    return M.LENS[links[0]?.lens]?.color || "var(--line-2)";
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
      this.gNodes.selectAll("g.node").classed("sel", (d) => d.id === view.selected).classed("dim", (d) => !ends.has(d.id));
      this.gPairs.selectAll("path.pair").classed("lit", isPair).classed("dim", (d) => !isPair(d));
      this.gLinks.selectAll("line.tlink").classed("lit", isLink).classed("dim", (d) => !isLink(d));
      this.gThemes.selectAll("g.theme").classed("dim", (d) => e.kind === "link" ? d.t.id !== e.theme : false);
      return;
    }
    this.gThemes.selectAll("g.theme").classed("dim", false);
    const mine = (p) => id && (p.a === id || p.b === id);
    const partners = id ? new Set([id, ...M.pairs.filter(mine).flatMap((p) => [p.a, p.b])]) : null;
    this.gNodes.selectAll("g.node").classed("sel", (d) => d.id === view.selected).classed("dim", (d) => (partners ? !partners.has(d.id) : false));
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
