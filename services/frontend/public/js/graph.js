// The concept graph (D3): an ellipse of theme dots on the rim, grouped into one colored band per lens, and the
// paintings inside, laid out by a force simulation on the edges from js/model.js. Ported from the MS1 mock-up
// (demo/polyhistor-concept-graph), now fed by ExhibitResponse through buildModel().
//
// Usage: const g = new ConceptGraph(svgEl, wrapEl, tipEl, handlers); g.render(model, state, restart); g.style(state)
//   handlers: { toggleLock(themeId), toggleLensLock(lensId), select(id), hover(id|null), hoverTheme(themeId|null) }
//   state:    { exhibit: Set, locked: Set, hoverTheme, selected, hover, arrange: "force"|"timeline", weights: {lens: n} }

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const shortName = (a) => { if (!a) return "Unknown"; const p = a.split(" "); return p.length > 2 && /^(van|von|de|da|del)$/i.test(p[p.length - 2]) ? p.slice(-2).join(" ") : p[p.length - 1]; };
const fmt = (n) => (Math.round(n * 100) / 100).toFixed(2);

// Points at equal arc length along the ellipse (a, b), with inward normals.
function ellipsePoints(cx, cy, a, b, n, phase) {
  const N = 720, seg = [0];
  for (let i = 1; i <= N; i++) { const t0 = (i - 1) / N * 2 * Math.PI, t1 = i / N * 2 * Math.PI; seg.push(seg[i - 1] + Math.hypot(a * (Math.cos(t1) - Math.cos(t0)), b * (Math.sin(t1) - Math.sin(t0)))); }
  const L = seg[N];
  return Array.from({ length: n }, (_, k) => {
    const target = ((k / n) * L + phase * L) % L;
    let i = seg.findIndex((v) => v >= target); if (i < 1) i = 1;
    const t = ((i - 1) + (target - seg[i - 1]) / (seg[i] - seg[i - 1])) / N * 2 * Math.PI;
    const x = cx + a * Math.cos(t), y = cy + b * Math.sin(t);
    let nx = Math.cos(t) / a, ny = Math.sin(t) / b; const nl = Math.hypot(nx, ny); nx /= nl; ny /= nl;
    return { x, y, nx, ny, t };
  });
}

export class ConceptGraph {
  constructor(svgEl, wrapEl, tipEl, handlers, imageUrl) {
    this.svg = d3.select(svgEl); this.wrap = wrapEl; this.tip = tipEl; this.h = handlers; this.imageUrl = imageUrl;
    this.defs = this.svg.append("defs");
    this.gWheel = this.svg.append("g").attr("class", "wheel");
    this.gAxis = this.svg.append("g").attr("class", "axis");
    this.gLinks = this.svg.append("g").attr("class", "links");
    this.gNodes = this.svg.append("g").attr("class", "nodes");
    this.positions = new Map(); this.missing = new Set(); this.sim = null; this.geom = null;
    this.svg.on("click", () => this.h.background?.());
  }

  clear() { this.positions.clear(); if (this.sim) this.sim.stop(); }

  showTip(ev, html) {
    if (html) this.tip.innerHTML = html;
    const r = this.wrap.getBoundingClientRect();
    let x = ev.clientX - r.left + 12, y = ev.clientY - r.top + 12;
    if (x + 300 > r.width) x = ev.clientX - r.left - 300; if (y + 120 > r.height) y = ev.clientY - r.top - 110;
    this.tip.style.left = Math.max(4, x) + "px"; this.tip.style.top = Math.max(4, y) + "px"; this.tip.style.opacity = 1;
  }
  hideTip() { this.tip.style.opacity = 0; }

  // ---- the wheel: lens bands and theme dots on the rim ----
  renderWheel(model, state) {
    const { cx, cy, a, b, W, H } = this.geom;
    this.gWheel.selectAll("*").remove();
    const big = W >= 1000 && H >= 620, roomy = W >= 700 && H >= 440;
    const groups = model.lenses.map((l) => ({ lens: l, themes: model.themes.filter((t) => t.lens === l.id) })).filter((g) => g.themes.length);
    if (!groups.length) return;
    const slots = model.themes.length + groups.length * 1.2;
    const pts = ellipsePoints(cx, cy, a, b, Math.max(8, Math.round(slots * 2)), -0.25);
    let idx = 0; const dotFor = [];
    groups.forEach(({ lens, themes }) => {
      const startIdx = idx;
      themes.forEach((t) => { dotFor.push({ t, p: pts[Math.min(pts.length - 1, Math.round(idx))] }); idx += 2; });
      const band = pts.slice(Math.round(startIdx), Math.round(idx - 2) + 1);
      if (band.length > 1) {
        this.gWheel.append("path").attr("class", "lens-band").attr("d", d3.line().x((d) => d.x).y((d) => d.y).curve(d3.curveCatmullRom)(band))
          .attr("stroke", lens.color).attr("stroke-width", 14).attr("stroke-opacity", 0.14).attr("fill", "none").attr("stroke-linecap", "round")
          .on("click", (ev) => { ev.stopPropagation(); this.h.toggleLensLock(lens.id); })
          .on("mouseenter", (ev) => this.showTip(ev, `<b>${esc(lens.label)} lens</b> · weight ${fmt(state.weights[lens.id] ?? 0)}<span class="src">Click to lock or unlock every ${esc(lens.label.toLowerCase())} theme</span>`))
          .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());
        const m = band[Math.floor(band.length / 2)];
        this.gWheel.append("text").attr("class", "lens-label").attr("fill", lens.color)
          .attr("x", m.x + m.nx * -46).attr("y", m.y + m.ny * -46).attr("text-anchor", Math.abs(m.nx) > 0.5 ? (m.nx > 0 ? "end" : "start") : "middle").attr("dominant-baseline", "middle").text(lens.label);
      } else if (band.length === 1) {
        const m = band[0];
        this.gWheel.append("text").attr("class", "lens-label").attr("fill", lens.color)
          .attr("x", m.x + m.nx * -46).attr("y", m.y + m.ny * -46).attr("text-anchor", Math.abs(m.nx) > 0.5 ? (m.nx > 0 ? "end" : "start") : "middle").attr("dominant-baseline", "middle").text(lens.label);
      }
      idx += 2.4;
    });
    dotFor.forEach(({ t, p }) => {
      const locked = state.locked.has(t.id);
      const g = this.gWheel.append("g").attr("class", "theme-dot" + (locked ? " locked" : "")).attr("data-theme", t.id).attr("transform", `translate(${p.x},${p.y})`);
      g.append("circle").attr("class", "hit").attr("r", 13).attr("fill", "transparent");
      g.append("circle").attr("class", "dot").attr("r", locked ? 7 : 5.5).attr("fill", t.color).attr("stroke", locked ? "var(--ink)" : "none").attr("stroke-width", locked ? 2 : 1);
      const lbl = t.label.length > 28 ? t.label.slice(0, 26) + "…" : t.label;
      const off = 11, lx = -p.nx * off, ly = -p.ny * off;
      const anchor = Math.abs(p.nx) > 0.45 ? (p.nx > 0 ? "end" : "start") : "middle";
      const base = Math.abs(p.nx) > 0.45 ? "middle" : (p.ny > 0 ? "auto" : "hanging");
      g.append("text").attr("class", "theme-label" + (locked ? " locked" : "")).attr("x", lx).attr("y", ly + (base === "hanging" ? 2 : base === "auto" ? -2 : 0))
        .attr("text-anchor", anchor).attr("dominant-baseline", base).style("display", locked || roomy ? null : "none").text(lbl);
      g.on("mouseenter", (ev) => { this.h.hoverTheme(t.id); this.showTip(ev, `<b>${esc(t.label)}</b> · ${esc(model.LENS[t.lens]?.label.toLowerCase() || t.lens)} · ${t.count} painting${t.count === 1 ? "" : "s"}<br>${esc(t.summary)}${t.rationale ? `<br><i>${esc(t.rationale)}</i>` : ""}<span class="src">${state.locked.has(t.id) ? "Locked · click to unlock" : "Click to lock"}</span>`); })
        .on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => { this.h.hoverTheme(null); this.hideTip(); })
        .on("click", (ev) => { ev.stopPropagation(); this.h.toggleLock(t.id); });
    });
  }

  styleWheel(state) {
    if (!this.geom) return;
    const roomy = this.geom.W >= 700 && this.geom.H >= 440;
    this.gWheel.selectAll("g.theme-dot").each(function () {
      const t = this.dataset.theme, locked = state.locked.has(t), on = locked || state.hoverTheme === t;
      const g = d3.select(this);
      g.select("circle.dot").attr("r", on ? 7.5 : 5.5).attr("stroke", locked ? "var(--ink)" : on ? "var(--ink-2)" : "none").attr("stroke-width", locked ? 2 : 1.5);
      g.select("text").style("display", (on || roomy) ? null : "none").classed("locked", on);
    });
  }

  // ---- the graph: paintings and edges ----
  render(model, state, restart) {
    const W = this.wrap.clientWidth || 640, H = this.wrap.clientHeight || 560;
    this.svg.attr("viewBox", `0 0 ${W} ${H}`);
    const cx = W / 2, cy = H / 2, big = W >= 1000 && H >= 620;
    const pad = big ? 22 : 18;
    const a = Math.max(150, W / 2 - pad), b = Math.max(120, H / 2 - pad);
    this.geom = { cx, cy, a, b, W, H };
    this.model = model;
    this.renderWheel(model, state);

    // What is drawn: the exhibit (plus the selected painting) by default, so the graph stays readable; the whole
    // candidate pool with state.showPool. Edges only between drawn paintings.
    const shown = [...model.paintings.values()].filter((p) => state.showPool || state.exhibit.has(p.id) || p.id === state.selected);
    const nodes = shown.map((p) => {
      const prev = this.positions.get(p.id);
      const n = { id: p.id, p, seed: state.exhibit.has(p.id), score: p.score };
      if (prev) { n.x = prev.x; n.y = prev.y; } else { const ang = Math.random() * 6.28, r = Math.random() * 0.6; n.x = cx + r * a * Math.cos(ang); n.y = cy + r * b * Math.sin(ang); }
      return n;
    });
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const ext = d3.extent(nodes, (n) => n.score);
    const rScale = d3.scaleSqrt().domain([Math.min(ext[0] ?? 0, 0.3), Math.max(ext[1] ?? 1, 1)]).range(big ? [12, 26] : [9, 19]).clamp(true);
    nodes.forEach((n) => { n.r = rScale(n.score); });

    const visible = new Set(nodes.map((n) => n.id));
    const edges = model.edges.filter((e) => visible.has(e.a) && visible.has(e.b));
    const groups = d3.group(edges, (e) => [e.a, e.b].sort().join("|"));
    const links = edges.map((e) => {
      const key = [e.a, e.b].sort().join("|"); const grp = groups.get(key); const i = grp.indexOf(e);
      return { e, source: byId.get(e.a), target: byId.get(e.b), off: (i - (grp.length - 1) / 2) * 9, key: key + "|" + e.theme };
    });

    this.defs.selectAll("clipPath").data(nodes, (d) => d.id).join((enter) => { const c = enter.append("clipPath").attr("id", (d) => "clip-" + d.id.replace(/[^a-z0-9]/gi, "_")); c.append("circle"); return c; })
      .select("circle").attr("r", (d) => d.r - 1);

    const link = this.gLinks.selectAll("path.link").data(links, (d) => d.key).join("path")
      .attr("class", (d) => "link" + (d.e.grounded ? "" : " inferred"))
      .attr("stroke", (d) => model.THEME[d.e.theme]?.color || "#888")
      .attr("stroke-width", (d) => 0.8 + 2.6 * d.e.weight * Math.min(1.4, 0.5 + (state.weights[d.e.lens] ?? 0.25) * 2))
      .on("mouseenter", (ev, d) => this.showTip(ev, this.linkTip(d.e))).on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());

    // Pairs: typed painting<->painting relations (lenses' and curator's), solid in the lens's color, always shown
    const pairData = (model.pairs || []).map((p) => ({ p, source: byId.get(p.a), target: byId.get(p.b), key: `${p.a}|${p.b}|${p.type}` }))
      .filter((d) => d.source && d.target);
    const pair = this.gLinks.selectAll("path.pair").data(pairData, (d) => d.key).join("path")
      .attr("class", "pair").attr("stroke", (d) => model.LENS[d.p.lens]?.color || "#888")
      .on("mouseenter", (ev, d) => this.showTip(ev, this.pairTip(d.p))).on("mousemove", (ev) => this.showTip(ev)).on("mouseleave", () => this.hideTip());

    const self = this;
    const node = this.gNodes.selectAll("g.node").data(nodes, (d) => d.id).join((enter) => {
      const g = enter.append("g").attr("class", "node");
      g.append("circle").attr("class", "fill");
      g.append("image").attr("preserveAspectRatio", "xMidYMid slice").attr("clip-path", (d) => `url(#clip-${d.id.replace(/[^a-z0-9]/gi, "_")})`)
        .on("error", function (ev, d) { self.missing.add(d.id); d3.select(this).remove(); });
      g.append("circle").attr("class", "core");
      g.append("text").attr("class", "nm"); g.append("text").attr("class", "yr");
      return g;
    });
    node.call(d3.drag().on("start", (ev, d) => { if (self.sim) self.sim.alphaTarget(0.25).restart(); d.fx = d.x; d.fy = d.y; })
      .on("drag", (ev, d) => { d.fx = ev.x; d.fy = ev.y; })
      .on("end", (ev, d) => { if (self.sim) self.sim.alphaTarget(0); if (state.arrange !== "timeline") { d.fx = null; d.fy = null; } else { d.fx = d.tx; d.fy = null; } }))
      .on("click", (ev, d) => { ev.stopPropagation(); this.h.select(d.id); })
      .on("mouseenter", (ev, d) => { this.h.hover(d.id); const deg = model.edges.filter((e) => e.a === d.id || e.b === d.id).length; this.showTip(ev, `<b>${esc(d.p.title)}</b><br>${esc(d.p.artist || "Unknown artist")}${d.p.date ? ", " + esc(d.p.date) : ""}<span class="src">${state.exhibit.has(d.id) ? "In exhibit" : "Candidate"} · score ${fmt(d.score)} · found by ${[...d.p.lenses].join(", ")} · ${deg} relationship${deg === 1 ? "" : "s"}</span>`); })
      .on("mousemove", (ev) => this.showTip(ev))
      .on("mouseleave", () => { this.h.hover(null); this.hideTip(); });
    node.select("circle.fill").attr("r", (d) => d.r);
    node.select("image").attr("href", (d) => this.missing.has(d.id) ? null : this.imageUrl(d.id)).attr("x", (d) => -d.r).attr("y", (d) => -d.r).attr("width", (d) => 2 * d.r).attr("height", (d) => 2 * d.r);
    node.select("circle.core").attr("r", (d) => d.r);
    node.select("text.nm").attr("y", (d) => d.r + 11).text((d) => shortName(d.p.artist));
    node.select("text.yr").attr("y", (d) => d.r + 21).text((d) => d.p.year ?? "");

    this.gAxis.selectAll("*").remove();
    let xScale = null;
    const dated = nodes.filter((n) => n.p.year != null);
    if (state.arrange === "timeline" && dated.length > 1) {
      const yx = d3.extent(dated, (n) => n.p.year);
      xScale = d3.scaleLinear().domain([yx[0] - 2, yx[1] + 2]).range([cx - a + 90, cx + a - 90]);
      this.gAxis.attr("transform", `translate(0,${cy + b - 60})`).call(d3.axisBottom(xScale).ticks(7).tickFormat(d3.format("d")).tickSize(-4));
    }

    const lay = new Set((state.locked.size ? edges.filter((e) => state.locked.has(e.theme)) : edges).map((e) => e.a + "|" + e.b + "|" + e.theme));
    const lw = (lens) => Math.min(1.5, 0.5 + (state.weights[lens] ?? 0.25) * 2);
    const strengthOf = (d) => lay.has(d.e.a + "|" + d.e.b + "|" + d.e.theme) ? (state.locked.size ? 0.25 + 0.6 * d.e.weight : 0.04 + 0.12 * d.e.weight) * lw(d.e.lens) : 0;
    if (this.sim) this.sim.stop();
    this.sim = d3.forceSimulation(nodes)
      .force("link", d3.forceLink(links).id((d) => d.id).distance((d) => 40 + 80 * (1 - d.e.weight)).strength(strengthOf))
      .force("charge", d3.forceManyBody().strength(xScale ? -90 : -140))
      .force("collide", d3.forceCollide().radius((d) => d.r + 12))
      .alphaDecay(0.03);
    if (xScale) {
      nodes.forEach((n) => { n.tx = n.p.year != null ? xScale(n.p.year) : cx; n.fx = n.tx; });
      this.sim.force("y", d3.forceY(cy).strength(0.05));
    } else {
      nodes.forEach((n) => { n.fx = null; n.fy = null; delete n.tx; });
      this.sim.force("x", d3.forceX(cx).strength(0.05)).force("y", d3.forceY(cy).strength(0.05));
    }
    this.sim.on("tick", () => {
      const inset = big ? 74 : 40;
      nodes.forEach((n) => {
        const ea = a - inset - n.r, eb = b - inset - n.r, dx = n.x - cx, dy = n.y - cy;
        const k = Math.hypot(dx / ea, dy / eb);
        if (k > 1) { n.x = cx + dx / k; n.y = cy + dy / k; }
        this.positions.set(n.id, { x: n.x, y: n.y });
      });
      link.attr("d", (d) => {
        const dx = d.target.x - d.source.x, dy = d.target.y - d.source.y, L = Math.hypot(dx, dy) || 1;
        const mx = (d.source.x + d.target.x) / 2 + (-dy / L) * d.off, my = (d.source.y + d.target.y) / 2 + (dx / L) * d.off;
        return `M${d.source.x},${d.source.y} Q${mx},${my} ${d.target.x},${d.target.y}`;
      });
      pair.attr("d", (d) => `M${d.source.x},${d.source.y} L${d.target.x},${d.target.y}`);
      node.attr("transform", (d) => `translate(${d.x},${d.y})`);
    });
    if (!restart) this.sim.alpha(0.4);
    this.style(state);
  }

  pairTip(p) {
    const A = this.model.paintings.get(p.a), B = this.model.paintings.get(p.b);
    return `<b>${esc(p.label)}</b> · ${esc(this.model.LENS[p.lens]?.label.toLowerCase() || p.lens)} pair · proposed by ${esc(p.proposed_by)}<br>${esc(A?.title)} ↔ ${esc(B?.title)}<br>${esc(p.explanation)}`;
  }

  linkTip(e) {
    const t = this.model.THEME[e.theme], A = this.model.paintings.get(e.a), B = this.model.paintings.get(e.b);
    return `<b>${esc(t?.label)}</b> · ${esc(this.model.LENS[e.lens]?.label.toLowerCase() || e.lens)} · ${e.grounded ? "grounded" : "inferred"} · ${e.weight.toFixed(2)}<br>${esc(A?.title)} ↔ ${esc(B?.title)}<br>${esc(e.la.explanation)}<span class="src">${esc(e.lb.explanation)}</span>`;
  }

  // Visual state that changes on hover, lock and select without re-running the layout
  style(state) {
    const active = new Set(state.locked); if (state.hoverTheme) active.add(state.hoverTheme);
    const focus = state.hover || state.selected;
    const lit = new Set();
    this.gLinks.selectAll("path.link").each(function (d) {
      const byTheme = active.has(d.e.theme), byFocus = focus && (d.e.a === focus || d.e.b === focus);
      let op;
      if (byFocus) op = 0.9; else if (byTheme) op = 0.35 + 0.55 * d.e.weight; else op = 0;   // shared-theme edges only on demand
      if (byFocus || byTheme) { lit.add(d.e.a); lit.add(d.e.b); }
      d3.select(this).attr("stroke-opacity", op).style("pointer-events", byFocus || byTheme ? "auto" : "none");
    });
    this.gLinks.selectAll("path.pair").each(function (d) {
      const byFocus = focus && (d.p.a === focus || d.p.b === focus);
      if (byFocus) { lit.add(d.p.a); lit.add(d.p.b); }
      d3.select(this).attr("stroke-opacity", byFocus ? 0.95 : focus || active.size ? 0.12 : 0.6);
    });
    this.gNodes.selectAll("g.node")
      .classed("sel", (d) => d.id === state.selected).classed("hot", (d) => d.id === state.hover).classed("lit", (d) => lit.has(d.id))
      .classed("cand", (d) => !state.exhibit.has(d.id))
      .classed("dim", (d) => (active.size || focus) && !lit.has(d.id) && d.id !== focus);
    this.styleWheel(state);
  }
}
