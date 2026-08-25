"""A self-contained interactive flamegraph.

One file, no network, no build step: the SVG is embedded and a small script adds
the three things a static picture cannot do — hover for exact figures, click to
zoom into a subtree, and a sortable table of where the self time actually went.

Everything is inlined deliberately. A profile report is something you attach to
an issue, drop in a bucket, or open six months later; a file that fetches a
charting library from a CDN is a file that stops working the first time it is
opened somewhere without that CDN, which is exactly when you need it.
"""

from __future__ import annotations

import json
from html import escape

from ..profile import Node, Report
from .svg import _fmt


def _tree(node: Node) -> dict:
    return {
        "text": " ".join(node.text.split()),
        "kind": node.kind,
        "total": node.total,
        "self": node.self_time,
        "parse": node.trace.parse,
        "execute": node.trace.execute,
        "arena": node.trace.arena_peak,
        "note": node.leaf_reason,
        "over": node.over_attributed,
        "children": [_tree(child) for child in node.children],
    }


def write_html(report: Report, path: str) -> str:
    payload = {
        "source": report.source,
        "engine": report.engine,
        "backend": report.backend,
        "repeats": report.repeats,
        "total": report.total,
        "wall": report.wall_seconds,
        "warnings": report.warnings,
        "roots": [_tree(root) for root in report.roots],
    }
    hot_rows = "".join(
        f"<tr><td class='n'>{i + 1}</td><td class='k {escape(node.kind)}'>{escape(node.kind)}</td>"
        f"<td class='e'>{escape(' '.join(node.text.split())[:110])}</td>"
        f"<td class='n'>{_fmt(node.self_time)}</td>"
        f"<td class='n'>{_fmt(node.total)}</td>"
        f"<td class='n'>{node.self_time / (report.total or 1) * 100:.1f}%</td></tr>"
        for i, node in enumerate(report.hot(20))
    )
    warnings_html = "".join(f"<li>{escape(w)}</li>" for w in report.warnings)

    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>amber-flame — {escape(report.source)}</title>
<style>
  :root {{ color-scheme: light dark;
    --bg:#fafaf9; --fg:#1c1917; --muted:#78716c; --line:#e7e5e4; --card:#ffffff; }}
  @media (prefers-color-scheme: dark) {{ :root {{
    --bg:#1c1917; --fg:#fafaf9; --muted:#a8a29e; --line:#292524; --card:#242020; }} }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--fg);
    font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:28px 20px 60px; }}
  h1 {{ font-size:20px; margin:0 0 2px; letter-spacing:-.01em; }}
  .sub {{ color:var(--muted); font:12px ui-monospace,SFMono-Regular,Menlo,monospace; margin-bottom:20px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
    padding:14px; margin-bottom:18px; overflow-x:auto; }}
  #flame {{ min-height:120px; }}
  .box {{ cursor:pointer; }}
  .box:hover rect {{ fill-opacity:1; stroke:var(--fg); stroke-width:1; }}
  #tip {{ position:fixed; pointer-events:none; opacity:0; transition:opacity .08s;
    background:var(--card); border:1px solid var(--line); border-radius:8px; padding:9px 11px;
    font:11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace; max-width:520px;
    box-shadow:0 8px 26px rgba(0,0,0,.22); z-index:10; white-space:pre-wrap; }}
  table {{ border-collapse:collapse; width:100%; font:12px ui-monospace,SFMono-Regular,Menlo,monospace; }}
  th, td {{ text-align:left; padding:5px 9px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:600; }}
  td.n {{ text-align:right; font-variant-numeric:tabular-nums; }}
  td.e {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:520px; }}
  td.k {{ font-size:11px; opacity:.85; }}
  .bar {{ display:flex; gap:6px; align-items:center; margin-bottom:12px; flex-wrap:wrap; }}
  button {{ font:12px ui-monospace,monospace; padding:4px 11px; border-radius:6px;
    border:1px solid var(--line); background:var(--card); color:var(--fg); cursor:pointer; }}
  button:hover {{ border-color:var(--muted); }}
  .note {{ color:var(--muted); font-size:12px; }}
  ul.warn {{ margin:6px 0 0; padding-left:20px; color:#b45309; font-size:12px; }}
  h2 {{ font-size:13px; text-transform:uppercase; letter-spacing:.05em;
    color:var(--muted); margin:0 0 10px; }}
</style></head><body><div class="wrap">
<h1>amber-flame</h1>
<div class="sub">{escape(report.source)} &middot; {escape(report.engine)} &middot;
  total {_fmt(report.total)} &middot; best of {report.repeats}</div>

<div class="bar">
  <button id="reset">Reset zoom</button>
  <span class="note" id="crumb">click a box to zoom into its subtree</span>
</div>

<div class="card"><div id="flame"></div></div>

<div class="card">
  <h2>Where the self time went</h2>
  <table><thead><tr><th>#</th><th>kind</th><th>expression</th>
    <th class="n">self</th><th class="n">total</th><th class="n">share</th></tr></thead>
    <tbody>{hot_rows}</tbody></table>
</div>

{"<div class='card'><h2>Notes</h2><ul class='warn'>" + warnings_html + "</ul></div>" if warnings_html else ""}

<div class="card note">
  <h2>How these numbers were made</h2>
  <p style="margin:0 0 8px">Amber has no per-node instrumentation, and this tool does not add any —
  a hook inside the evaluator's inner loop would slow down every user who never profiles anything.
  Per-node timing comes from <b>decomposition and re-evaluation</b>: the statement is split into the
  nested subexpressions its own grammar implies, each is timed separately with the engine's
  <code>\\trace</code>, best of {report.repeats}, and a node's <i>self</i> time is its total minus its
  children's.</p>
  <p style="margin:0">That is a real measurement, not a model. What it costs: subexpressions are
  evaluated more than once (so statements that assign are timed whole, never decomposed); shared work
  is counted once per occurrence; and a subexpression timed alone may be compiled differently from
  the same text inside its parent, because the engine folds and fuses. Where the parts measured
  slower than the whole, the note above says so rather than drawing impossible geometry.</p>
</div>

<div id="tip"></div>
<script>
const DATA = {json.dumps(payload)};
const COLOURS = {{statement:"#c2410c",qsql:"#7c2d12",from:"#0369a1",where:"#7e22ce",
                  apply:"#b45309",expr:"#a16207",error:"#9f1239"}};
const ROW = 22, PAD = 6;
const flame = document.getElementById("flame");
const tip = document.getElementById("tip");
const crumb = document.getElementById("crumb");
let focus = null;

function fmt(s) {{
  if (s >= 1) return s.toFixed(3) + " s";
  if (s >= 1e-3) return (s * 1e3).toFixed(3) + " ms";
  if (s >= 1e-6) return (s * 1e6).toFixed(1) + " \\u00b5s";
  return (s * 1e9).toFixed(0) + " ns";
}}

function draw() {{
  const roots = focus ? [focus] : DATA.roots;
  const total = roots.reduce((sum, node) => sum + node.total, 0) || 1e-12;
  const width = Math.max(flame.clientWidth || 1100, 640) - 2 * PAD;
  const scale = width / total;
  let depth = 0;
  const parts = [];

  function box(node, x, level) {{
    const w = node.total * scale;
    if (w < 0.5) return;
    depth = Math.max(depth, level);
    const colour = COLOURS[node.kind] || "#57534e";
    const label = node.text.length * 6.6 < w - 6
      ? node.text
      : (w > 40 ? node.text.slice(0, Math.max(1, Math.floor(w / 6.6) - 2)) + "\\u2026" : "");
    parts.push(
      `<g class="box" data-i="${{parts.length}}">` +
      `<rect x="${{x.toFixed(1)}}" y="${{level * ROW}}" width="${{Math.max(w - 1, .6).toFixed(1)}}" ` +
      `height="${{ROW - 2}}" rx="2" fill="${{colour}}" fill-opacity=".92"/>` +
      (label ? `<text x="${{(x + 4).toFixed(1)}}" y="${{level * ROW + 15}}" font-size="11" ` +
               `font-family="ui-monospace,Menlo,monospace" fill="#fff">` +
               label.replace(/[<>&]/g, c => ({{"<":"&lt;",">":"&gt;","&":"&amp;"}})[c]) + `</text>` : "") +
      `</g>`);
    registry.push(node);
    let inner = x;
    for (const child of node.children) {{
      if (inner >= x + w) break;
      box(child, inner, level + 1);
      inner += child.total * scale;
    }}
  }}

  const registry = [];
  window.__registry = registry;
  let cursor = PAD;
  for (const root of roots) {{ box(root, cursor, 0); cursor += root.total * scale; }}
  flame.innerHTML =
    `<svg width="100%" height="${{(depth + 1) * ROW + 6}}" ` +
    `viewBox="0 0 ${{width + 2 * PAD}} ${{(depth + 1) * ROW + 6}}">${{parts.join("")}}</svg>`;

  flame.querySelectorAll(".box").forEach((element, index) => {{
    const node = registry[index];
    element.addEventListener("mousemove", event => {{
      let text = node.text + "\\n" + node.kind +
        " \\u00b7 total " + fmt(node.total) + " \\u00b7 self " + fmt(node.self) +
        " \\u00b7 " + (node.total / DATA.total * 100).toFixed(1) + "% of run";
      if (node.parse) text += "\\nparse " + fmt(node.parse) + " \\u00b7 execute " + fmt(node.execute);
      if (node.arena) text += "\\narena peak " + node.arena.toLocaleString() + " B";
      if (node.note) text += "\\n" + node.note;
      if (node.over) text += "\\nchildren measured slower than the whole; self shown as 0";
      tip.textContent = text;
      tip.style.opacity = 1;
      tip.style.left = Math.min(event.clientX + 14, innerWidth - 540) + "px";
      tip.style.top = (event.clientY + 16) + "px";
    }});
    element.addEventListener("mouseleave", () => {{ tip.style.opacity = 0; }});
    element.addEventListener("click", () => {{
      if (!node.children.length) return;
      focus = node;
      crumb.textContent = "zoomed: " + node.text.slice(0, 90);
      draw();
    }});
  }});
}}

document.getElementById("reset").addEventListener("click", () => {{
  focus = null; crumb.textContent = "click a box to zoom into its subtree"; draw();
}});
addEventListener("resize", draw);
draw();
</script>
</div></body></html>
"""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(document)
    return path
