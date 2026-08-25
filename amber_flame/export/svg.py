"""A standalone SVG flamegraph.

No JavaScript, no server, no upload. It renders in a browser, in a Markdown
preview, in a pull request and in most image viewers, which makes it the format
to paste into an issue when you want someone else to see the shape of the
problem without installing anything.

Three choices worth stating:

**Width is time, and only time.** Every box's width is its measured total as a
fraction of the whole run. A box you can see is a cost you can feel.

**Colour is the KIND of node, not a hash of its name.** The usual flamegraph
convention -- hash the function name to a warm hue -- exists because in a native
profile the categories are not knowable. Here they are: a ``from`` clause, a
``where`` clause, an application, a plain expression. Colouring by category means
"the red is all `where`" is a thing you can see at a glance instead of a thing
you have to read.

**Boxes narrower than half a pixel are dropped, and counted.** Drawing them
produces a smear that hides the boxes that matter; silently dropping them makes
the picture a lie. The footer says how many went.
"""

from __future__ import annotations

from html import escape

from ..profile import Node, Report

ROW_HEIGHT = 21
PADDING = 16
HEADER = 74
FOOTER = 46
WIDTH = 1180
MIN_BOX = 0.5

# One hue per node kind, dark enough for white text in both browser themes.
COLOURS = {
    "statement": "#c2410c",
    "qsql": "#7c2d12",
    "from": "#0369a1",
    "where": "#7e22ce",
    "apply": "#b45309",
    "expr": "#a16207",
    "error": "#9f1239",
}
FALLBACK = "#57534e"


def _label(node: Node) -> str:
    return " ".join(node.text.split())


def _fmt(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.3f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.3f} ms"
    if seconds >= 1e-6:
        return f"{seconds * 1e6:.1f} µs"
    return f"{seconds * 1e9:.0f} ns"


def write_svg(report: Report, path: str, *, width: int = WIDTH) -> str:
    total = report.total or 1e-12
    plot_width = width - 2 * PADDING
    boxes: list[str] = []
    dropped = 0
    max_depth = 0

    def draw(node: Node, x: float, depth: int, scale: float) -> None:
        nonlocal dropped, max_depth
        box_width = node.total * scale
        if box_width < MIN_BOX:
            dropped += 1 + sum(1 for _ in node.walk()) - 1
            return
        max_depth = max(max_depth, depth)
        y = HEADER + depth * ROW_HEIGHT
        colour = COLOURS.get(node.kind, FALLBACK)
        label = _label(node)
        share = node.total / total * 100
        tip = (f"{label}\n{node.kind} · total {_fmt(node.total)} "
               f"({share:.1f}%) · self {_fmt(node.self_time)}")
        if node.trace.arena_peak:
            tip += f" · arena peak {node.trace.arena_peak:,} B"
        if node.over_attributed:
            tip += "\nchildren measured slower than the whole; self time shown as 0"

        # Roughly 6.6 px per character at 11px monospace; only label a box that
        # can hold something readable.
        text = ""
        capacity = int(box_width / 6.6) - 1
        if capacity >= 4:
            shown = label if len(label) <= capacity else label[: max(1, capacity - 1)] + "…"
            text = (f'<text x="{x + 4:.1f}" y="{y + 14.5:.1f}" '
                    f'font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
                    f'font-size="11" fill="#ffffff">{escape(shown)}</text>')
        boxes.append(
            f'<g><title>{escape(tip)}</title>'
            f'<rect x="{x:.1f}" y="{y}" width="{max(box_width - 1, 0.6):.1f}" '
            f'height="{ROW_HEIGHT - 2}" rx="2" fill="{colour}" fill-opacity="0.92"/>'
            f'{text}</g>'
        )
        inner = x
        for child in node.children:
            child_width = child.total * scale
            if inner + child_width > x + box_width:
                child_width = max(0.0, x + box_width - inner)
            if child_width <= 0:
                break
            draw(child, inner, depth + 1, scale)
            inner += child.total * scale

    scale = plot_width / total
    cursor = float(PADDING)
    for root in report.roots:
        draw(root, cursor, 0, scale)
        cursor += root.total * scale

    height = HEADER + (max_depth + 1) * ROW_HEIGHT + FOOTER
    legend = " ".join(
        f'<rect x="{PADDING + 96 + i * 84}" y="{height - FOOTER + 20}" width="9" height="9" '
        f'rx="2" fill="{colour}"/>'
        f'<text x="{PADDING + 109 + i * 84}" y="{height - FOOTER + 28.5}" font-size="10" '
        f'font-family="ui-monospace,monospace" fill="#78716c">{kind}</text>'
        for i, (kind, colour) in enumerate(
            [(k, v) for k, v in COLOURS.items() if k != "error"])
    )
    note = (f" · {dropped} box{'es' if dropped != 1 else ''} too narrow to draw"
            if dropped else "")

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
     viewBox="0 0 {width} {height}" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">
  <rect width="{width}" height="{height}" fill="#fafaf9"/>
  <text x="{PADDING}" y="26" font-size="15" font-weight="600" fill="#1c1917">amber-flame</text>
  <text x="{PADDING}" y="44" font-size="11" fill="#57534e">{escape(report.source)} · {escape(report.engine)}</text>
  <text x="{PADDING}" y="60" font-size="11" fill="#78716c">total {_fmt(report.total)} · {len(report.roots)} statement(s) · best of {report.repeats}{note}</text>
  <line x1="{PADDING}" y1="{HEADER - 8}" x2="{width - PADDING}" y2="{HEADER - 8}" stroke="#e7e5e4"/>
{chr(10).join('  ' + box for box in boxes)}
  <line x1="{PADDING}" y1="{height - FOOTER + 8}" x2="{width - PADDING}" y2="{height - FOOTER + 8}" stroke="#e7e5e4"/>
  <text x="{PADDING}" y="{height - FOOTER + 28.5}" font-size="10" fill="#78716c">width = time</text>
  {legend}
</svg>
"""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(svg)
    return path
