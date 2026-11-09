// The map of the exhibit (D3): each idea (the curator's section) is a region, its paintings sit inside it, and pairs
// (two paintings that say something together) are lines in the colour of the lens that proposed them. A lens
// filter dims everything that lens didn't see. Candidates (alternates while swapping, or the whole pool) are drawn
// faded inside the idea they'd belong to. Replaces the theme-wheel graph (graph.js): one picture, the same structure
// as the exhibit beside it.
//
// Usage: const m = new ExhibitMap(svgEl, wrapEl, tipEl, { select(id) }, imageUrl); m.render(model, view)
//   view: { ideas: [{id, title, themes}], ideaOf: Map(id -> idea id), exhibit: [ids], candidates: [ids],
//           selected, lens: lens id or null, highlight: [ids] or null (an open theme's or lens's paintings) }

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const surname = (a) => (a ? a.split(" ").slice(-1)[0] : "");

export class ExhibitMap {
  constructor(svgEl, wrapEl, tipEl, handlers, imageUrl) {
    this.svg = d3.select(svgEl); this.wrap = wrapEl; this.tip = tipEl; this.h = handlers; this.imageUrl = imageUrl;
    this.defs = this.svg.append("defs");
    this.gRegions = this.svg.append("g"); this.gPairs = this.svg.append("g"); this.gNodes = this.svg.append("g");
    this.positions = new Map();   // keep paintings where they were between renders
  }

  render(M, view) {
    const W = this.wrap.clientWidth || 600, H = this.wrap.clientHeight || 360;
    this.svg.attr("viewBox", `0 0 ${W} ${H}`);
    const ideas = view.ideas, n = ideas.length;
    // Idea centres on an ellipse (one idea: the middle)
    const centre = new Map(ideas.map((idea, i) => {
      const ang = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(n, 1);
      return [idea.id, n === 1 ? { x: W / 2, y: H / 2 } : { x: W / 2 + (W * 0.3) * Math.cos(ang), y: H / 2 + (H * 0.28) * Math.sin(ang) }];
    }));

    const inExhibit = new Set(view.exhibit);
    const ids = [...view.exhibit, ...view.candidates.filter((id) => !inExhibit.has(id))].filter((id) => M.paintings.has(id));
    const nodes = ids.map((id) => {
      const c = centre.get(view.ideaOf.get(id)) || { x: W / 2, y: H / 2 }, prev = this.positions.get(id);
      return { id, p: M.paintings.get(id), cand: !inExhibit.has(id), tx: c.x, ty: c.y,
               x: prev?.x ?? c.x + (Math.random() - 0.5) * 40, y: prev?.y ?? c.y + (Math.random() - 0.5) * 40, r: inExhibit.has(id) ? 20 : 14 };
    });
    const byId = new Map(nodes.map((d) => [d.id, d]));
    const pairs = M.pairs.filter((p) => byId.has(p.a) && byId.has(p.b)).map((p) => ({ p, source: byId.get(p.a), target: byId.get(p.b) }));

    // Regions: drawn around their paintings on every tick
    const region = this.gRegions.selectAll("g.reg").data(ideas, (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "reg"); g.append("circle").attr("class", "region"); g.append("text").attr("class", "region-label"); return g;
    });
    region.select("text").text((d) => d.title);

    const pair = this.gPairs.selectAll("path.pair").data(pairs, (d) => `${d.p.a}|${d.p.b}|${d.p.type}`).join("path")
      .attr("class", "pair").attr("stroke", (d) => M.LENS[d.p.lens]?.color || "#888")
      .on("mouseenter", (ev, d) => this.showTip(ev, `<b>${esc(d.p.label.replace(/-/g, " "))}</b> <span class="k">· ${esc(M.LENS[d.p.lens]?.label || d.p.lens)}</span><br>${esc(d.source.p.title)} ↔ ${esc(d.target.p.title)}<br>${esc(d.p.explanation)}`))
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());

    this.defs.selectAll("clipPath").data(nodes, (d) => d.id).join((e) => { const c = e.append("clipPath").attr("id", (d) => "c-" + d.id.replace(/\W/g, "_")); c.append("circle"); return c; })
      .select("circle").attr("r", (d) => d.r - 2);
    const node = this.gNodes.selectAll("g.node").data(nodes, (d) => d.id).join((e) => {
      const g = e.append("g").attr("class", "node");
      g.append("circle").attr("class", "ring");
      g.append("image").attr("preserveAspectRatio", "xMidYMid slice");
      g.append("text");
      return g;
    });
    node.classed("candidate", (d) => d.cand).style("cursor", "pointer")
      .on("click", (ev, d) => this.h.select(d.id))
      .on("mouseenter", (ev, d) => { this.showTip(ev, `<b>${esc(d.p.title)}</b><br>${esc(d.p.artist || "Unknown artist")}${d.p.date ? ", " + esc(d.p.date) : ""}<br><span class="k">${d.cand ? "Candidate: click to see it and add or swap it in" : "In the exhibit"}</span>`); this.focus(d.id); })
      .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => { this.hideTip(); this.focus(null); });
    node.select("circle.ring").attr("r", (d) => d.r).attr("stroke", (d) => this.ringColor(M, d.id, view));
    node.select("image").attr("href", (d) => this.imageUrl(d.id)).attr("x", (d) => -d.r + 2).attr("y", (d) => -d.r + 2)
      .attr("width", (d) => 2 * d.r - 4).attr("height", (d) => 2 * d.r - 4).attr("clip-path", (d) => `url(#c-${d.id.replace(/\W/g, "_")})`);
    node.select("text").attr("y", (d) => d.r + 12).text((d) => (d.cand ? "" : surname(d.p.artist)));

    this.view = view; this.M = M; this.nodes = nodes;
    if (this.sim) this.sim.stop();
    this.sim = d3.forceSimulation(nodes)
      .force("x", d3.forceX((d) => d.tx).strength(0.18)).force("y", d3.forceY((d) => d.ty).strength(0.18))
      .force("collide", d3.forceCollide((d) => d.r + 6)).force("charge", d3.forceManyBody().strength(-30))
      .on("tick", () => {
        nodes.forEach((d) => { d.x = Math.max(d.r, Math.min(W - d.r, d.x)); d.y = Math.max(d.r + 16, Math.min(H - d.r - 14, d.y)); this.positions.set(d.id, { x: d.x, y: d.y }); });
        node.attr("transform", (d) => `translate(${d.x},${d.y})`);
        pair.attr("d", (d) => `M${d.source.x},${d.source.y} L${d.target.x},${d.target.y}`);
        region.each(function (idea) {
          const mine = nodes.filter((d) => view.ideaOf.get(d.id) === idea.id);
          if (!mine.length) { d3.select(this).attr("display", "none"); return; }
          const enc = d3.packEnclose(mine.map((d) => ({ x: d.x, y: d.y, r: d.r + 10 })));
          d3.select(this).attr("display", null);
          d3.select(this).select("circle").attr("cx", enc.x).attr("cy", enc.y).attr("r", enc.r);
          d3.select(this).select("text").attr("x", enc.x).attr("y", Math.max(14, enc.y - enc.r - 6));
        });
      });
    this.applyLens();
  }

  /** A painting's ring: the colour of the lens it is most strongly linked to (or the filtered lens). */
  ringColor(M, id, view) {
    const links = Object.values(M.paintings.get(id)?.themes || {}).sort((a, b) => b.strength - a.strength);
    const lens = view.lens && links.some((l) => l.lens === view.lens) ? view.lens : links[0]?.lens;
    return M.LENS[lens]?.color || "var(--line-2)";
  }

  /** The resting state: the selected painting (if any) stands out with its pairs and partners, the rest fade;
   *  the lens filter then dims what that lens didn't see. */
  applyLens() {
    const { M, view } = this; if (!M) return;
    this.highlight(view.selected);
  }

  /** Light up one painting (the selected one, or the one under the pointer): its pairs and the paintings it pairs
   *  with stay bright, everything else fades. With no painting, only the lens filter applies. */
  highlight(id) {
    const { M, view } = this; if (!M) return;
    const sees = (pid) => !view.lens || Object.values(M.paintings.get(pid)?.themes || {}).some((l) => l.lens === view.lens);
    const mine = (p) => id && (p.a === id || p.b === id);
    const partners = id ? new Set([id, ...M.pairs.filter(mine).flatMap((p) => [p.a, p.b])]) : view.highlight ? new Set(view.highlight) : null;
    this.gNodes.selectAll("g.node").classed("sel", (d) => d.id === view.selected)
      .classed("dim", (d) => (partners ? !partners.has(d.id) : false) || !sees(d.id));
    this.gPairs.selectAll("path.pair").classed("lit", (d) => mine(d.p))
      .classed("dim", (d) => (id ? !mine(d.p) : false) || (view.lens && d.p.lens !== view.lens));
  }

  /** Hover shows a painting's pairs; leaving returns to the selection. */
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
