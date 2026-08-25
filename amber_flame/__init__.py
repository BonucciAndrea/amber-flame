"""amber-flame -- a visual profiler for the Amber columnar time-series engine.

    amber-flame expr "select vwap:wavg[sz;px] by sym from trades" \
                --setup "gentq 10000000" --open profile.html

Produces a flamegraph of where an Amber expression's time actually goes, plus
Speedscope and Chrome-tracing exports of the same measurements.

The engine has no per-node instrumentation and this tool does not add any: a hook
inside the evaluator's inner loop would slow down every user who never profiles
anything, and the engine's own guardrails keep ``src/b.c`` -- the compiler and
the VM -- off limits for exactly that reason. Per-node timing comes instead from
**decomposition and re-evaluation**, using the engine's own ``\\trace``. The
method, and what it costs, is written out in ``amber_flame/lex.py`` and repeated
in every report this tool produces.
"""

__version__ = "1.9.6"

from . import export
from .engine import EmbeddedEngine, Engine, RemoteEngine, Trace, open_engine, parse_trace
from .lex import decompose, statements, tokenize
from .profile import Node, Profiler, Report

__all__ = [
    "export",
    "Engine", "EmbeddedEngine", "RemoteEngine", "open_engine", "Trace", "parse_trace",
    "Profiler", "Report", "Node",
    "tokenize", "decompose", "statements",
    "__version__",
]
