"""Chrome's Trace Event Format -- what ``about://tracing`` and Perfetto read.

Useful when the Amber profile is one lane in a bigger timeline that also has
your application's own spans in it. Everything is emitted as complete events
(``ph: "X"``) with an explicit duration, which is the form both viewers handle
best and the form that survives a round trip through Perfetto.

Two lanes:

* pid 1 / tid 1 -- the **expression tree**, nested exactly as the profiler
  measured it. This is the flamegraph.
* pid 1 / tid 2 -- the **phase breakdown** of each statement (parse, arena,
  execute), so a statement that spends its life in the parser is visible as
  such rather than as one undifferentiated block.

Counter events carry the scratch arena's high-water mark, which shows up as a
graph under the timeline and is the fastest way to see which statement is the
one allocating.

Format: https://docs.google.com/document/d/1CvAClvFfyA5R-PhYUmn5OOQtYMH4h6I0nSsKchNAySU
"""

from __future__ import annotations

import json

from ..profile import Node, Report


def write_chrome(report: Report, path: str) -> str:
    events: list[dict] = [
        {"name": "process_name", "ph": "M", "pid": 1, "tid": 0,
         "args": {"name": f"amber-flame — {report.source}"}},
        {"name": "thread_name", "ph": "M", "pid": 1, "tid": 1,
         "args": {"name": "expression tree"}},
        {"name": "thread_name", "ph": "M", "pid": 1, "tid": 2,
         "args": {"name": "phases"}},
    ]
    cursor = 0.0

    def label(node: Node) -> str:
        text = " ".join(node.text.split())
        return text if len(text) <= 100 else text[:97] + "..."

    def emit(node: Node, at: float, depth: int) -> float:
        width = max(node.total * 1e6, 0.001)   # microseconds; never zero-width
        events.append({
            "name": label(node),
            "cat": node.kind,
            "ph": "X",
            "ts": round(at, 3),
            "dur": round(width, 3),
            "pid": 1,
            "tid": 1,
            "args": {
                "kind": node.kind,
                "total_ms": round(node.total * 1e3, 6),
                "self_ms": round(node.self_time * 1e3, 6),
                "parse_ms": round(node.trace.parse * 1e3, 6),
                "execute_ms": round(node.trace.execute * 1e3, 6),
                "arena_peak_bytes": node.trace.arena_peak,
                "depth": depth,
                **({"note": node.leaf_reason} if node.leaf_reason else {}),
                **({"over_attributed": True} if node.over_attributed else {}),
            },
        })
        inner = at
        limit = at + width
        for child in node.children:
            if inner >= limit:
                break
            inner = min(emit(child, inner, depth + 1), limit)
        return limit

    for root in report.roots:
        start = cursor
        cursor = emit(root, cursor, 0)

        # The phase lane, laid out end to end inside the statement's interval.
        phase_at = start
        for name, seconds in (("parse", root.trace.parse),
                              ("arena", root.trace.arena),
                              ("execute", root.trace.execute)):
            if seconds <= 0:
                continue
            events.append({
                "name": name, "cat": "phase", "ph": "X",
                "ts": round(phase_at, 3), "dur": round(seconds * 1e6, 3),
                "pid": 1, "tid": 2, "args": {"ms": round(seconds * 1e3, 6)},
            })
            phase_at += seconds * 1e6

        if root.trace.arena_peak:
            events.append({"name": "arena", "ph": "C", "ts": round(start, 3), "pid": 1,
                           "args": {"peak_bytes": root.trace.arena_peak}})
            events.append({"name": "arena", "ph": "C", "ts": round(cursor, 3), "pid": 1,
                           "args": {"peak_bytes": 0}})
        cursor += 1.0

    document = {
        "traceEvents": events,
        "displayTimeUnit": "ms",
        "otherData": {
            "tool": "amber-flame 1.9.6",
            "engine": report.engine,
            "backend": report.backend,
            "source": report.source,
            "repeats": report.repeats,
            "method": "decomposition and re-evaluation; see the amber-flame README",
        },
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
    return path
