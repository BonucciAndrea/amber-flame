"""Speedscope's file format (schema `0.0.1`, `evented` profiles).

Speedscope thinks in stack frames arriving and leaving over time, which is not
what this profiler produces -- there is no call stack, there is a tree of
subexpressions with measured totals. The two are reconcilable, and the way to
reconcile them is to lay the tree out as a *synthetic timeline*: give each node
an interval whose width is its total time, and nest its children inside it in
order. Speedscope then shows exactly what the tree means, because a flamegraph
IS a nested-interval picture.

The one thing this must not do is invent time. A node's children are laid out
inside its interval and any remainder is its self time, so every microsecond in
the file was measured. Where children over-run their parent (see the note in
profile.py) the layout clamps them, and the profiler has already recorded a
warning saying so.

Format: https://github.com/jlfwong/speedscope/blob/main/src/lib/file-format-spec.ts
"""

from __future__ import annotations

import json
from typing import Any

from ..profile import Node, Report


def _label(node: Node) -> str:
    text = " ".join(node.text.split())
    if len(text) > 90:
        text = text[:87] + "..."
    return text


def write_speedscope(report: Report, path: str) -> str:
    frames: list[dict[str, Any]] = []
    index: dict[str, int] = {}

    def frame_id(node: Node) -> int:
        key = f"{node.kind}\x00{_label(node)}"
        if key not in index:
            index[key] = len(frames)
            frames.append({"name": _label(node), "file": node.kind})
        return index[key]

    events: list[dict[str, Any]] = []
    # Microseconds: speedscope's own default unit, and enough resolution for an
    # engine whose cheapest measurable expression is around a microsecond.
    cursor = 0.0

    def emit(node: Node, at: float) -> float:
        """Lay `node` out starting at `at` (microseconds); return where it ends.

        Children are placed in order inside the parent's interval. A child that
        would run past the parent's measured total is clamped rather than
        allowed to widen it -- the profiler has already warned about that case,
        and a flamegraph whose child boxes stick out of their parent is a
        flamegraph nobody can read.
        """
        width = node.total * 1e6
        events.append({"type": "O", "frame": frame_id(node), "at": round(at, 3)})
        inner = at
        limit = at + width
        for child in node.children:
            if inner >= limit:
                break
            child_end = emit(child, inner)
            inner = min(child_end, limit)
        end = max(limit, inner)
        events.append({"type": "C", "frame": frame_id(node), "at": round(end, 3)})
        return end

    for root in report.roots:
        cursor = emit(root, cursor) + 1.0     # a microsecond of gap between statements

    profile = {
        "type": "evented",
        "name": report.source,
        "unit": "microseconds",
        "startValue": 0,
        "endValue": round(cursor, 3),
        "events": events,
    }
    document = {
        "$schema": "https://www.speedscope.app/file-format-schema.json",
        "shared": {"frames": frames},
        "profiles": [profile],
        "name": f"amber-flame — {report.source}",
        "activeProfileIndex": 0,
        "exporter": "amber-flame 1.9.6",
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
    return path
