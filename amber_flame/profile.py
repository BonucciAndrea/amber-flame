"""Turn an Amber expression, or a script, into a timed tree.

The measurement loop is deliberately boring, because the interesting decisions
have already been made in :mod:`amber_flame.lex`:

1. Decompose the statement into the nested subexpressions its grammar implies.
2. Time each node with the engine's own ``\\trace``, best-of-N.
3. Self time = total minus the sum of the children's totals, floored at zero.

Step 3 is where a decomposition profiler can produce nonsense, so it is worth
being precise about what "floored at zero" hides. A node whose children measure
slower than the node itself gets a self time of zero and a note in the report --
that happens when the engine fuses or constant-folds the children inside the
parent but not in isolation, and it is a real, reportable fact about the engine
rather than a bug in the arithmetic. Silently allowing a negative self time
would produce a flamegraph with impossible geometry; silently clamping without
saying so would hide the one thing that tells you the decomposition was lossy.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .engine import Engine, Trace
from .lex import Span, assigns, decompose, statements


@dataclass
class Node:
    """One timed subexpression."""
    text: str
    kind: str
    trace: Trace
    children: list["Node"] = field(default_factory=list)
    #: Set when the children measured slower than this node -- see the module
    #: docstring. The flamegraph shows zero self time and the report says why.
    over_attributed: bool = False
    #: Set when this node was measured but not decomposed further.
    leaf_reason: str = ""

    @property
    def total(self) -> float:
        return self.trace.engine

    @property
    def child_total(self) -> float:
        return sum(child.total for child in self.children)

    @property
    def self_time(self) -> float:
        return max(0.0, self.total - self.child_total)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def count(self) -> int:
        return 1 + sum(child.count() for child in self.children)


@dataclass
class Report:
    """Everything one profiling run produced."""
    engine: str
    backend: str
    source: str
    roots: list[Node] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    wall_seconds: float = 0.0
    repeats: int = 1

    @property
    def total(self) -> float:
        return sum(root.total for root in self.roots)

    def hot(self, limit: int = 15) -> list[Node]:
        """The nodes with the most SELF time -- where the engine actually is."""
        nodes = [n for root in self.roots for n in root.walk()]
        nodes.sort(key=lambda n: n.self_time, reverse=True)
        return nodes[:limit]


class Profiler:
    """Measure expressions against one engine."""

    def __init__(self, engine: Engine, *, repeats: int = 3, max_depth: int = 6,
                 min_seconds: float = 0.0, decompose_enabled: bool = True):
        self.engine = engine
        self.repeats = max(1, repeats)
        self.max_depth = max_depth
        self.min_seconds = min_seconds
        self.decompose_enabled = decompose_enabled
        self.warnings: list[str] = []

    # ---- measurement -----------------------------------------------------

    def measure(self, expression: str) -> Trace:
        """Best-of-N.

        The minimum, not the mean: a profiler is looking for the cost of the
        work, and every sample above the minimum is the cost of the work PLUS
        something else -- a scheduler slice, a page fault, a cache that another
        process just evicted. The mean measures the machine's mood; the minimum
        measures the program.
        """
        best: Trace | None = None
        for _ in range(self.repeats):
            trace = self.engine.trace(expression)
            if not trace.ok:
                return trace
            if best is None or trace.engine < best.engine:
                best = trace
        return best or Trace(ok=False, error="no measurement")

    # ---- one statement ---------------------------------------------------

    def profile_expression(self, expression: str) -> Node | None:
        expression = expression.strip()
        if not expression:
            return None

        decomposable = self.decompose_enabled
        reason = ""
        if assigns(expression):
            # Timing a subexpression means EVALUATING it. Doing that to a
            # statement that assigns would change the state of the program being
            # measured -- so such statements are timed whole. This is the one
            # place where a profiler can do real damage, and the check is
            # deliberately conservative.
            decomposable = False
            reason = "assigns -- timed whole, because decomposing would re-run the assignment"

        root_trace = self.measure(expression)
        if not root_trace.ok:
            self.warnings.append(f"{expression!r}: {root_trace.error}")
            return Node(text=expression, kind="error", trace=root_trace, leaf_reason=root_trace.error)

        node = Node(text=expression, kind="statement", trace=root_trace, leaf_reason=reason)
        if decomposable:
            span = decompose(expression, max_depth=self.max_depth)
            node.children = [c for c in (self._profile_span(child) for child in span.children) if c]
            node.kind = span.kind if span.kind != "expr" else "statement"
        self._flag_over_attribution(node)
        return node

    def _profile_span(self, span: Span) -> Node | None:
        if span.text.strip() == "":
            return None
        trace = self.measure(span.text)
        if not trace.ok:
            # A fragment that does not stand alone is not an error worth
            # reporting to the user -- the decomposer guessed, and the guess did
            # not evaluate. Drop it and keep its time inside the parent's self
            # time, which is where it genuinely belongs.
            return None
        if trace.engine < self.min_seconds:
            return None
        node = Node(text=span.text, kind=span.kind, trace=trace)
        node.children = [c for c in (self._profile_span(child) for child in span.children) if c]
        self._flag_over_attribution(node)
        return node

    @staticmethod
    def _flag_over_attribution(node: Node) -> None:
        if node.children and node.child_total > node.total * 1.02:
            node.over_attributed = True

    # ---- whole runs ------------------------------------------------------

    def profile(self, expressions: list[str], *, source: str = "<expressions>") -> Report:
        started = time.perf_counter()
        report = Report(engine=self.engine.version(), backend=self.engine.name,
                        source=source, repeats=self.repeats)
        for expression in expressions:
            node = self.profile_expression(expression)
            if node:
                report.roots.append(node)
        report.wall_seconds = time.perf_counter() - started
        report.warnings = list(self.warnings)
        for node in report.roots:
            for descendant in node.walk():
                if descendant.over_attributed:
                    report.warnings.append(
                        f"{descendant.text[:60]!r}: its parts measured slower than the whole "
                        f"({descendant.child_total * 1e3:.3f} ms vs {descendant.total * 1e3:.3f} ms). "
                        f"The engine fuses or folds them inside the parent but not in isolation, "
                        f"so this node's self time is shown as zero.")
        return report

    def profile_script(self, path: str) -> Report:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        lines = [statement for _, statement in statements(text)]
        return self.profile(lines, source=path)

    def profile_setup_then(self, setup: list[str], expressions: list[str],
                           *, source: str = "<expressions>") -> Report:
        """Run `setup` once, untimed, then profile `expressions`.

        Setup is how a profile becomes reproducible: ``gentq 10000000`` has to
        have happened before ``select ... from trades`` means anything, and
        timing the generation as part of the query would swamp it.
        """
        for line in setup:
            self.engine.run(line)
        return self.profile(expressions, source=source)
