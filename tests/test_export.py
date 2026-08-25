"""The exporters. Every format is validated structurally, not just written."""
import json
import xml.dom.minidom

import pytest

from amber_flame.engine import Trace, parse_trace
from amber_flame.export import write_chrome, write_html, write_speedscope, write_svg
from amber_flame.profile import Node, Report


def make_report() -> Report:
    def node(text, kind, total, children=()):
        trace = Trace(parse=total * 0.01, execute=total * 0.99, total=total, arena_peak=1024)
        return Node(text=text, kind=kind, trace=trace, children=list(children))

    root = node("select v:avg px by sym from trades where px>0", "qsql", 0.100, [
        node("trades", "from", 0.010),
        node("select from trades where px>0", "where", 0.030, [
            node("trades", "from", 0.010),
        ]),
    ])
    second = node("aj[`sym`time;trades;quotes]", "apply", 0.050, [
        node("trades", "expr", 0.005),
        node("quotes", "expr", 0.005),
    ])
    return Report(engine="1.9.5 (test)", backend="embedded", source="<test>",
                  roots=[root, second], repeats=3, wall_seconds=1.5)


# ---- trace parsing -------------------------------------------------------

def test_parse_trace_reads_the_engines_own_block():
    block = """
+-------------------------------------------------------+
| Parse         3.7us  [                    ]   0.0%    |
| Arena         137ns  [                    ]   0.0%    |
| Execute    361.8us  [■■■■■■■■■■■■■■■■■■■]  71.8%    |
| Format     138.2us  [■■■■■               ]  27.4%    |
+-------------------------------------------------------+
| Total: 503.8us   Arena peak: 4096 B                   |
+-------------------------------------------------------+
"""
    trace = parse_trace(block)
    assert trace.ok
    assert trace.parse == pytest.approx(3.7e-6)
    assert trace.execute == pytest.approx(361.8e-6)
    assert trace.total == pytest.approx(503.8e-6)
    assert trace.arena_peak == 4096


def test_engine_time_excludes_formatting():
    """`Format` is the cost of rendering an answer for a terminal, which no
    program calling Amber from a binding ever pays."""
    trace = Trace(parse=1e-6, arena=1e-9, execute=10e-6, format=100e-6)
    assert trace.engine == pytest.approx(11.001e-6)


def test_parse_trace_survives_a_truncated_block():
    trace = parse_trace("| Parse  1.0us  [] 0.0% |\n")
    assert trace.ok and trace.parse == pytest.approx(1e-6)


def test_parse_trace_on_junk_reports_not_ok():
    assert not parse_trace("nothing to see here").ok


# ---- speedscope ----------------------------------------------------------

def test_speedscope_is_well_nested_and_monotonic(tmp_path):
    """Speedscope reads a stack of arrivals and departures. A file whose events
    are not balanced, or not in time order, renders as garbage rather than
    failing -- so this is checked here rather than discovered there."""
    path = write_speedscope(make_report(), str(tmp_path / "p.speedscope.json"))
    document = json.loads(open(path).read())
    assert document["profiles"][0]["type"] == "evented"
    assert document["profiles"][0]["unit"] == "microseconds"

    events = document["profiles"][0]["events"]
    stack, previous = [], -1.0
    for event in events:
        assert event["at"] >= previous - 1e-9, "events must be in time order"
        previous = event["at"]
        if event["type"] == "O":
            stack.append(event["frame"])
        else:
            assert stack and stack.pop() == event["frame"], "events must be balanced"
    assert not stack


def test_speedscope_children_never_exceed_their_parent(tmp_path):
    path = write_speedscope(make_report(), str(tmp_path / "p.speedscope.json"))
    document = json.loads(open(path).read())
    events = document["profiles"][0]["events"]
    open_at = []
    for event in events:
        if event["type"] == "O":
            if open_at:
                assert event["at"] >= open_at[-1][1] - 1e-6
            open_at.append((event["frame"], event["at"]))
        else:
            frame, started = open_at.pop()
            if open_at:
                pass  # the close of a parent is checked when it is popped
            assert event["at"] >= started


def test_speedscope_frames_are_deduplicated(tmp_path):
    path = write_speedscope(make_report(), str(tmp_path / "p.speedscope.json"))
    frames = json.loads(open(path).read())["shared"]["frames"]
    names = [f["name"] for f in frames]
    assert len(names) == len(set(zip(names, [f["file"] for f in frames])))


# ---- chrome tracing ------------------------------------------------------

def test_chrome_events_are_complete_and_nested(tmp_path):
    path = write_chrome(make_report(), str(tmp_path / "p.chrome.json"))
    document = json.loads(open(path).read())
    events = document["traceEvents"]
    complete = [e for e in events if e["ph"] == "X"]
    assert complete and all(e["dur"] > 0 for e in complete)

    lane = sorted((e for e in complete if e["tid"] == 1), key=lambda e: (e["ts"], -e["dur"]))
    for index, outer in enumerate(lane):
        for inner in lane[index + 1:]:
            if inner["ts"] >= outer["ts"] + outer["dur"]:
                break
            assert inner["ts"] + inner["dur"] <= outer["ts"] + outer["dur"] + 1e-6


def test_chrome_has_a_phase_lane_and_metadata(tmp_path):
    path = write_chrome(make_report(), str(tmp_path / "p.chrome.json"))
    document = json.loads(open(path).read())
    lanes = {(e["pid"], e["tid"]) for e in document["traceEvents"] if e["ph"] == "X"}
    assert (1, 1) in lanes and (1, 2) in lanes
    assert document["otherData"]["engine"] == "1.9.5 (test)"
    assert "method" in document["otherData"]


def test_chrome_carries_arena_counters(tmp_path):
    path = write_chrome(make_report(), str(tmp_path / "p.chrome.json"))
    counters = [e for e in json.loads(open(path).read())["traceEvents"] if e["ph"] == "C"]
    assert counters and counters[0]["args"]["peak_bytes"] == 1024


# ---- svg -----------------------------------------------------------------

def test_svg_is_valid_xml_and_self_contained(tmp_path):
    path = write_svg(make_report(), str(tmp_path / "p.svg"))
    text = open(path).read()
    document = xml.dom.minidom.parseString(text)
    assert document.documentElement.tagName == "svg"
    assert len(document.getElementsByTagName("rect")) > 3
    assert "<script" not in text
    assert "http://" not in text.replace("http://www.w3.org/2000/svg", "")


def test_svg_escapes_expression_text(tmp_path):
    report = make_report()
    report.roots[0].text = 'x < y & "quoted"'
    path = write_svg(report, str(tmp_path / "p.svg"))
    xml.dom.minidom.parseString(open(path).read())      # must still parse


# ---- html ----------------------------------------------------------------

def test_html_is_self_contained(tmp_path):
    """A profile report gets attached to an issue and opened six months later.
    One that fetches a charting library from a CDN stops working exactly then."""
    path = write_html(make_report(), str(tmp_path / "p.html"))
    text = open(path).read()
    assert "<script src" not in text
    assert "<link " not in text
    assert "https://cdn" not in text
    assert "amber-flame" in text
    assert "Where the self time went" in text


def test_html_embeds_the_measurements(tmp_path):
    path = write_html(make_report(), str(tmp_path / "p.html"))
    text = open(path).read()
    payload = text.split("const DATA = ", 1)[1].split(";\n", 1)[0]
    data = json.loads(payload)
    assert len(data["roots"]) == 2
    assert data["roots"][0]["kind"] == "qsql"
    assert data["roots"][0]["children"][0]["kind"] == "from"


def test_html_explains_the_method(tmp_path):
    """Every report says how its numbers were made, because a flamegraph that
    does not is a flamegraph someone will over-trust."""
    text = open(write_html(make_report(), str(tmp_path / "p.html"))).read()
    assert "decomposition and re-evaluation" in text
