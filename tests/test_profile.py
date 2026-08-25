"""The profiler, against a real engine.

Skipped when python-amber is not installed, because the profiler's whole job is
to measure a real engine and a mock would only test the arithmetic.
"""
import pytest

amber = pytest.importorskip("amber")

from amber_flame.engine import EmbeddedEngine
from amber_flame.profile import Profiler


@pytest.fixture(scope="module")
def engine():
    eng = EmbeddedEngine()
    if amber.home() is None:
        pytest.skip("no Amber standard library found (set $AMBER_HOME)")
    eng.run("gentq 200000")
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def profiler(engine):
    return Profiler(engine, repeats=1, max_depth=4)


def test_trace_returns_the_engines_own_phases(engine):
    trace = engine.trace("sum trades`px")
    assert trace.ok
    assert trace.parse > 0
    assert trace.execute > 0
    assert trace.total >= trace.engine


def test_a_bad_expression_is_reported_not_raised(engine):
    trace = engine.trace("noSuchGlobalAtAll+1")
    assert not trace.ok
    assert trace.error


def test_profile_builds_a_tree(profiler):
    node = profiler.profile_expression("avg (trades`px)*trades`sz")
    assert node is not None
    assert node.total > 0
    assert node.children, "the expression should have decomposed"
    assert node.count() > 2


def test_self_time_never_goes_negative(profiler):
    """Children can measure slower than their parent when the engine folds or
    fuses them inside it. The arithmetic must clamp, and the report must say so
    rather than drawing impossible geometry."""
    report = profiler.profile(["avg (trades`px)*trades`sz", "sum trades`sz"])
    for root in report.roots:
        for node in root.walk():
            assert node.self_time >= 0


def test_qsql_is_broken_into_source_filter_and_aggregation(profiler):
    node = profiler.profile_expression(
        "select v:avg px, n:#px by sym from trades where px>0")
    assert node.kind == "qsql"
    kinds = {child.kind for child in node.children}
    assert "from" in kinds


def test_a_statement_that_assigns_is_timed_whole(profiler):
    """The one place a profiler can do real damage. Timing a subexpression means
    EVALUATING it, and evaluating an assignment twice changes the program being
    measured."""
    node = profiler.profile_expression("flameProbe: 1+1")
    assert node is not None
    assert node.children == []
    assert "assigns" in node.leaf_reason


def test_setup_runs_before_profiling(engine):
    profiler = Profiler(engine, repeats=1)
    report = profiler.profile_setup_then(["flameSetupProbe: 41"], ["flameSetupProbe+1"])
    assert report.roots and report.roots[0].total > 0
    assert engine.trace("flameSetupProbe+1").ok


def test_report_ranks_by_self_time(profiler):
    report = profiler.profile(["sum trades`px", "avg trades`sz"])
    hot = report.hot(5)
    assert hot
    assert all(hot[i].self_time >= hot[i + 1].self_time for i in range(len(hot) - 1))


def test_a_failing_statement_becomes_a_warning_not_a_crash(profiler):
    report = profiler.profile(["sum trades`px", "noSuchGlobalAtAll+1"])
    assert report.roots
    assert any("noSuchGlobal" in warning for warning in report.warnings)


def test_min_seconds_drops_trivial_nodes(engine):
    coarse = Profiler(engine, repeats=1, min_seconds=1.0)     # drop everything under 1s
    node = coarse.profile_expression("avg (trades`px)*trades`sz")
    assert node.children == []


def test_no_decompose_times_statements_whole(engine):
    whole = Profiler(engine, repeats=1, decompose_enabled=False)
    node = whole.profile_expression("avg (trades`px)*trades`sz")
    assert node.children == []
    assert node.total > 0
