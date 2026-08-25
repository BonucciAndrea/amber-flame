#!/usr/bin/env python3
"""Drive amber-flame from Python, rather than from the command line.

    python3 examples/profile_from_python.py

Useful when the thing you want to profile is generated -- a query built from a
config file, one variant per parameter, a regression check that fails the build
when a query gets slower.
"""
from __future__ import annotations

import amber_flame as af


def main() -> int:
    with af.open_engine() as engine:
        print(f"engine: {engine.version()}\n")
        profiler = af.Profiler(engine, repeats=3, max_depth=5)

        # A comparison of three ways to write the same aggregation. This is the
        # question a profiler is usually asked, and asking it three times in a
        # row with the same setup is the only way to answer it honestly.
        report = profiler.profile_setup_then(
            setup=["gentq 2000000"],
            expressions=[
                "select vwap:wavg[sz;px] by sym from trades",
                "{wavg[x`sz;x`px]}'trades group trades`sym" ,
                "wavg[trades`sz;trades`px]",
            ],
            source="three ways to compute VWAP",
        )

        print(f"{'expression':<58} {'total':>12} {'self':>12}")
        print("-" * 84)
        for root in report.roots:
            text = " ".join(root.text.split())
            print(f"{text[:56]:<58} {root.total * 1e3:>10.3f}ms {root.self_time * 1e3:>10.3f}ms")

        print("\nhottest nodes by self time")
        for index, node in enumerate(report.hot(6), start=1):
            print(f"  {index}. {node.self_time * 1e3:>9.3f}ms  [{node.kind}] "
                  f"{' '.join(node.text.split())[:60]}")

        print("\nwrote:")
        for writer, name in ((af.export.write_html, "vwap.html"),
                             (af.export.write_svg, "vwap.svg"),
                             (af.export.write_speedscope, "vwap.speedscope.json")):
            print("  " + writer(report, name))

        if report.warnings:
            print("\nnotes:")
            for warning in report.warnings:
                print(f"  - {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
