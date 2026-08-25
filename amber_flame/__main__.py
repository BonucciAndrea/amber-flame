"""``amber-flame`` -- the command line."""

from __future__ import annotations

import argparse
import os
import sys
import webbrowser

from . import __version__
from .engine import open_engine, parse_trace
from .export import write_chrome, write_html, write_speedscope, write_svg
from .profile import Node, Profiler, Report


def _fmt(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.3f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.3f} ms"
    if seconds >= 1e-6:
        return f"{seconds * 1e6:.1f} us"
    return f"{seconds * 1e9:.0f} ns"


def _print_tree(node: Node, total: float, indent: int = 0, out=sys.stdout) -> None:
    share = node.total / total * 100 if total else 0
    bar = "#" * max(0, min(20, round(share / 5)))
    text = " ".join(node.text.split())
    if len(text) > 74 - indent:
        text = text[: 71 - indent] + "..."
    flag = "  <- parts measured slower than the whole" if node.over_attributed else ""
    print(f"  {' ' * indent}{text:<{max(10, 76 - indent)}} "
          f"{_fmt(node.total):>10} {share:5.1f}% {bar:<20} self {_fmt(node.self_time):>10}{flag}",
          file=out)
    for child in node.children:
        _print_tree(child, total, indent + 2, out)


def _print_report(report: Report, out=sys.stdout) -> None:
    print(f"\namber-flame {__version__}  |  {report.engine}", file=out)
    print(f"source: {report.source}  |  best of {report.repeats}  |  "
          f"measured in {report.wall_seconds:.1f}s wall", file=out)
    print("=" * 118, file=out)
    for root in report.roots:
        _print_tree(root, report.total, out=out)
        print("-" * 118, file=out)

    print(f"\nTOTAL {_fmt(report.total)} across {len(report.roots)} statement(s)\n", file=out)
    print("Hottest by SELF time:", file=out)
    for index, node in enumerate(report.hot(10), start=1):
        text = " ".join(node.text.split())
        if len(text) > 78:
            text = text[:75] + "..."
        print(f"  {index:>2}. {_fmt(node.self_time):>10}  "
              f"{node.self_time / (report.total or 1) * 100:5.1f}%  "
              f"[{node.kind}] {text}", file=out)

    if report.warnings:
        print("\nNotes:", file=out)
        for warning in report.warnings:
            print(f"  - {warning}", file=out)


def _write_all(report: Report, base: str, formats: list[str]) -> list[str]:
    written = []
    root, ext = os.path.splitext(base)
    for fmt in formats:
        if fmt == "html":
            written.append(write_html(report, root + ".html"))
        elif fmt == "svg":
            written.append(write_svg(report, root + ".svg"))
        elif fmt == "speedscope":
            written.append(write_speedscope(report, root + ".speedscope.json"))
        elif fmt == "chrome":
            written.append(write_chrome(report, root + ".chrome.json"))
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="amber-flame",
        description="Visual profiler for the Amber columnar time-series engine.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  amber-flame expr "select vwap:wavg[sz;px] by sym from trades" --setup "gentq 10000000"
  amber-flame run bench.k --setup "gentq 5000000" --format html,svg -o bench
  amber-flame parse captured-trace.log -o fromlog
  amber-flame expr "avg trades`px" --remote localhost:5010

Per-node timing is obtained by decomposition and re-evaluation, using the
engine's own \\trace. Subexpressions are therefore evaluated more than once;
statements that assign are detected and timed whole rather than decomposed.
""")
    parser.add_argument("--version", action="version", version=f"amber-flame {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("-o", "--out", default="amber-flame",
                       help="output basename (default: amber-flame)")
        p.add_argument("-f", "--format", default="html,svg,speedscope,chrome",
                       help="comma-separated: html, svg, speedscope, chrome")
        p.add_argument("--home", default=os.environ.get("AMBER_HOME"),
                       help="directory holding the .k standard library")
        p.add_argument("--remote", default=None, metavar="HOST:PORT",
                       help="profile an amberd instead of an embedded engine "
                            "(measurements then include a network round trip)")
        p.add_argument("-n", "--repeats", type=int, default=3,
                       help="measurements per node; the best is kept (default 3)")
        p.add_argument("--depth", type=int, default=6, help="maximum decomposition depth")
        p.add_argument("--min-us", type=float, default=0.0,
                       help="drop nodes faster than this many microseconds")
        p.add_argument("--no-decompose", action="store_true",
                       help="time each statement whole; no subexpression breakdown")
        p.add_argument("--setup", action="append", default=[], metavar="EXPR",
                       help="run EXPR before profiling, untimed (repeatable)")
        p.add_argument("--open", action="store_true", help="open the HTML report when done")
        p.add_argument("-q", "--quiet", action="store_true", help="write files, print nothing")

    p_expr = sub.add_parser("expr", help="profile one or more expressions")
    p_expr.add_argument("expressions", nargs="+")
    common(p_expr)

    p_run = sub.add_parser("run", help="profile every statement in a .k script")
    p_run.add_argument("script")
    common(p_run)

    p_parse = sub.add_parser("parse", help="convert captured \\trace output into the export formats")
    p_parse.add_argument("logfile", help="a file of \\trace blocks, or - for stdin")
    p_parse.add_argument("-o", "--out", default="amber-flame")
    p_parse.add_argument("-f", "--format", default="html,svg,speedscope,chrome")
    p_parse.add_argument("-q", "--quiet", action="store_true")

    args = parser.parse_args(argv)
    formats = [f.strip() for f in args.format.split(",") if f.strip()]

    if args.command == "parse":
        report = _from_log(args.logfile)
    else:
        try:
            engine = open_engine(home=args.home, remote=args.remote)
        except ImportError as exc:
            print(f"amber-flame: {exc}\n"
                  f"  the embedded backend needs python-amber:  pip install amber\n"
                  f"  or profile a running server:               --remote host:port",
                  file=sys.stderr)
            return 2
        with engine:
            profiler = Profiler(engine, repeats=args.repeats, max_depth=args.depth,
                                min_seconds=args.min_us / 1e6,
                                decompose_enabled=not args.no_decompose)
            if args.command == "expr":
                report = profiler.profile_setup_then(args.setup, args.expressions,
                                                     source="<expressions>")
            else:
                for line in args.setup:
                    engine.run(line)
                report = profiler.profile_script(args.script)

    if not report.roots:
        print("amber-flame: nothing was measured (every statement failed or was empty)",
              file=sys.stderr)
        return 1

    written = _write_all(report, args.out, formats)
    if not args.quiet:
        _print_report(report)
        print("\nWrote:", file=sys.stdout)
        for path in written:
            print(f"  {path}", file=sys.stdout)
        if any(p.endswith(".speedscope.json") for p in written):
            print("\n  Open the .speedscope.json at https://speedscope.app "
                  "(it runs locally; nothing is uploaded)", file=sys.stdout)
        if any(p.endswith(".chrome.json") for p in written):
            print("  Open the .chrome.json at about://tracing or https://ui.perfetto.dev",
                  file=sys.stdout)

    if getattr(args, "open", False):
        for path in written:
            if path.endswith(".html"):
                webbrowser.open("file://" + os.path.abspath(path))
                break
    return 0


def _from_log(path: str) -> Report:
    """Rebuild a report from captured ``\\trace`` output.

    This is the "listen to the engine's trace output" path: run a script with
    tracing on, capture stdout, and turn the result into the same four exports
    without needing an engine at all. There is no expression tree in a captured
    log -- only the per-statement phase breakdown -- so the flamegraph is one
    level deep, which is exactly as much as the log actually knows.
    """
    text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    report = Report(engine="(from captured \\trace output)", backend="log", source=path)
    blocks, current = [], []
    for line in text.splitlines():
        current.append(line)
        if "Total:" in line:
            blocks.append("\n".join(current))
            current = []
    for index, block in enumerate(blocks, start=1):
        trace = parse_trace(block)
        if not trace.ok:
            continue
        label = next((l.strip() for l in block.splitlines()
                      if l.strip() and not l.strip().startswith(("+", "|"))),
                     f"statement {index}")
        node = Node(text=label, kind="statement", trace=trace)
        for name, seconds in (("parse", trace.parse), ("execute", trace.execute)):
            if seconds > 0:
                node.children.append(
                    Node(text=name, kind="expr",
                         trace=parse_trace(""), children=[]))
                node.children[-1].trace.execute = seconds
        report.roots.append(node)
    return report


if __name__ == "__main__":
    raise SystemExit(main())
