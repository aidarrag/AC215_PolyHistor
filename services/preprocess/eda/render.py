"""HTML pieces for the EDA report: tables, stat tiles and dependency-free charts (HTML bars, inline SVG columns).

Colors follow one rule each: a single series is blue (magnitude); AIC vs WikiArt is blue vs orange (identity),
always in that order, with a legend. Every bar carries a native hover tooltip, and each chart sits next to
the table it was drawn from.
"""

from html import escape

CSS = """
:root { color-scheme: light;
  --surface-0:#f5f5f3; --surface-1:#fcfcfb; --border:#e3e2dd; --grid:#ecebe7;
  --text-primary:#0b0b0b; --text-secondary:#52514e; --text-muted:#76756f;
  --series-1:#2a78d6; --series-2:#eb6834; --track:#ecebe7; --warn:#a15c00; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) { color-scheme: dark;
  --surface-0:#121211; --surface-1:#1a1a19; --border:#2e2e2b; --grid:#262624;
  --text-primary:#f0efec; --text-secondary:#c3c2b7; --text-muted:#9b9a92;
  --series-1:#3987e5; --series-2:#d95926; --track:#262624; --warn:#e0a040; } }
:root[data-theme="dark"] { color-scheme: dark;
  --surface-0:#121211; --surface-1:#1a1a19; --border:#2e2e2b; --grid:#262624;
  --text-primary:#f0efec; --text-secondary:#c3c2b7; --text-muted:#9b9a92;
  --series-1:#3987e5; --series-2:#d95926; --track:#262624; --warn:#e0a040; }
* { box-sizing: border-box; }
body { margin:0; background:var(--surface-0); color:var(--text-primary);
  font:15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif; }
main { max-width:1120px; margin:0 auto; padding:24px 16px 64px; }
header h1 { font-size:26px; margin:0 0 4px; letter-spacing:-0.01em; }
header p { margin:0; color:var(--text-secondary); }
nav { display:flex; flex-wrap:wrap; gap:6px 14px; margin:16px 0 8px; font-size:14px; }
nav a { color:var(--text-secondary); }
section { margin-top:36px; }
h2 { font-size:20px; margin:0 0 4px; }
h3 { font-size:15px; margin:22px 0 8px; }
.lede { color:var(--text-secondary); margin:0 0 14px; max-width:78ch; }
.card { background:var(--surface-1); border:1px solid var(--border); border-radius:10px; padding:16px; }
.grid2 > .card:has(svg.cols), .grid2 > .card:has(table) { grid-column:1 / -1; }   /* charts and tables take a full row */
.grid2 { grid-auto-flow:dense; display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:16px; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(160px, 1fr)); gap:12px; }
.tile { background:var(--surface-1); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }
.tile .v { font-size:24px; font-weight:650; font-variant-numeric:tabular-nums; }
.tile .k { color:var(--text-secondary); font-size:13px; }
.findings { margin:0; padding-left:20px; } .findings li { margin:6px 0; max-width:90ch; }
figure { margin:0; } figcaption { font-weight:600; margin-bottom:8px; }
figcaption span { display:block; font-weight:400; color:var(--text-muted); font-size:13px; }
.hbars { display:grid; gap:2px; }
.hbar { display:grid; grid-template-columns:minmax(90px, 38%) 1fr auto; align-items:center; gap:8px; font-size:13px; padding:1px 2px; border-radius:4px; }
.hbar:hover { background:var(--grid); }
.hbar .lab { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--text-secondary); }
.hbar .track { height:12px; background:var(--track); border-radius:0 4px 4px 0; overflow:hidden; }
.hbar .fill { display:block; height:100%; background:var(--series-1); border-radius:0 4px 4px 0; }
.hbar .val { font-variant-numeric:tabular-nums; color:var(--text-primary); min-width:5ch; text-align:right; }
svg.cols { width:100%; height:auto; display:block; }
svg.cols text { fill:var(--text-muted); font-size:12px; }
svg.cols .gridline { stroke:var(--grid); stroke-width:1; }
svg.cols .s1 { fill:var(--series-1); } svg.cols .s2 { fill:var(--series-2); }
svg.cols rect:hover { opacity:.8; }
.legend { display:flex; gap:14px; font-size:13px; color:var(--text-secondary); margin:4px 0 6px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px; vertical-align:-1px; }
.tablewrap { overflow-x:auto; }
table { border-collapse:collapse; width:100%; font-size:13px; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--border); vertical-align:top; }
th { color:var(--text-secondary); font-weight:600; white-space:nowrap; } th.n { text-align:right; }
td.n { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
td code, p code, li code { font-size:12px; background:var(--grid); padding:1px 4px; border-radius:4px; }
.muted { color:var(--text-muted); } .warn { color:var(--warn); font-weight:600; }
details { margin-top:8px; } summary { cursor:pointer; color:var(--text-secondary); font-size:13px; }
@media (max-width: 520px) { .hbar { grid-template-columns:minmax(80px, 42%) 1fr auto; } }
"""


def e(x) -> str:
    return escape("" if x is None else str(x))


def num(x) -> str:
    if x is None:
        return "–"
    if isinstance(x, float):
        return f"{x:,.1f}" if abs(x) < 100 and x != int(x) else f"{x:,.0f}"
    return f"{x:,}"


def pct(x, digits=0) -> str:
    return "–" if x is None else f"{x * 100:.{digits}f}%"


def tiles(items: list[tuple[str, str]]) -> str:
    return (
        '<div class="tiles">'
        + "".join(f'<div class="tile"><div class="v">{e(v)}</div><div class="k">{e(k)}</div></div>' for k, v in items)
        + "</div>"
    )


def table(headers: list[str], rows: list[list], numeric: set[int] = frozenset(), raw_html: bool = False) -> str:
    head = "".join(f"<th{' class=n' if i in numeric else ''}>{e(h)}</th>" for i, h in enumerate(headers))
    body = "".join(
        "<tr>"
        + "".join(f"<td{' class=n' if i in numeric else ''}>{c if raw_html else e(c)}</td>" for i, c in enumerate(r))
        + "</tr>"
        for r in rows
    )
    return f'<div class="tablewrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def hbars(rows: list[tuple[str, float]], title: str, note: str = "", fmt=num, total: float | None = None) -> str:
    """Horizontal bars, one series. rows = [(label, value)], already sorted."""
    if not rows:
        return f"<figure><figcaption>{e(title)}<span>no values</span></figcaption></figure>"
    top = max(v for _, v in rows) or 1
    out = []
    for label, v in rows:
        share = f" ({v / total:.1%})" if total else ""
        out.append(
            f'<div class="hbar" title="{e(label)}: {e(fmt(v))}{share}"><span class="lab">{e(label)}</span>'
            f'<span class="track"><span class="fill" style="width:{100 * v / top:.1f}%"></span></span>'
            f'<span class="val">{e(fmt(v))}</span></div>'
        )
    return f'<figure><figcaption>{e(title)}<span>{e(note)}</span></figcaption><div class="hbars">{"".join(out)}</div></figure>'


def columns(
    bins: list[tuple[str, float]],
    title: str,
    note: str = "",
    series2: list[float] | None = None,
    names: tuple[str, str] = ("AIC", "WikiArt"),
    fmt=num,
    every: int = 1,
) -> str:
    """Vertical columns in inline SVG. One series, or two side by side (blue, orange) with a legend."""
    w, h, left, bottom, top_pad = 1000, 250, 56, 34, 8
    n = len(bins)
    if not n:
        return ""
    vals1 = [v for _, v in bins]
    vmax = max(vals1 + (series2 or [])) or 1
    plot_w, plot_h = w - left - 6, h - bottom - top_pad
    slot = plot_w / n
    k = 2 if series2 is not None else 1
    bar_w = max(1.0, (slot - 2) / k - (1 if k == 2 else 0))
    parts = []
    for i in range(3 + 1):  # recessive grid: 0, 1/3, 2/3, max
        y = top_pad + plot_h * (1 - i / 3)
        parts.append(
            f'<line class="gridline" x1="{left}" x2="{w - 6}" y1="{y:.1f}" y2="{y:.1f}"/>'
            f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{e(fmt(vmax * i / 3))}</text>'
        )
    for i, (label, v) in enumerate(bins):
        x0 = left + i * slot + 1
        for j, (val, cls, name) in enumerate(
            [(v, "s1", names[0])] + ([(series2[i], "s2", names[1])] if series2 is not None else [])
        ):
            bh = plot_h * val / vmax
            x = x0 + j * (bar_w + 2)
            y = top_pad + plot_h - bh
            r = min(4, bar_w / 2, bh)
            # rounded top only: path with arcs at the data end, square at the baseline
            d = (
                (
                    f"M{x:.1f},{top_pad + plot_h:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
                    f"H{x + bar_w - r:.1f} Q{x + bar_w:.1f},{y:.1f} {x + bar_w:.1f},{y + r:.1f} V{top_pad + plot_h:.1f} Z"
                )
                if bh > 0
                else ""
            )
            tip = f"{label}: {fmt(val)}" + (f" ({name})" if series2 is not None else "")
            if d:
                parts.append(f'<path class="{cls}" d="{d}"><title>{e(tip)}</title></path>')
            parts.append(
                f'<rect x="{x:.1f}" y="{top_pad}" width="{bar_w:.1f}" height="{plot_h}" fill="transparent"><title>{e(tip)}</title></rect>'
            )
        if i % every == 0:
            parts.append(
                f'<text x="{x0 + (slot - 2) / 2:.1f}" y="{h - bottom + 16}" text-anchor="middle">{e(label)}</text>'
            )
    legend = ""
    if series2 is not None:
        legend = (
            f'<div class="legend"><span><i style="background:var(--series-1)"></i>{e(names[0])}</span>'
            f'<span><i style="background:var(--series-2)"></i>{e(names[1])}</span></div>'
        )
    return (
        f"<figure><figcaption>{e(title)}<span>{e(note)}</span></figcaption>{legend}"
        f'<svg class="cols" viewBox="0 0 {w} {h}" role="img" aria-label="{e(title)}">{"".join(parts)}</svg></figure>'
    )


def page(title: str, subtitle: str, nav: list[tuple[str, str]], body: str) -> str:
    links = "".join(f'<a href="#{a}">{e(t)}</a>' for a, t in nav)
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(title)}</title><style>{CSS}</style></head><body><main><header><h1>{e(title)}</h1><p>{subtitle}</p></header>"
        f"<nav>{links}</nav>{body}</main></body></html>"
    )
