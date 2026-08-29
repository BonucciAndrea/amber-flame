"""How amber-flame reaches an Amber engine, and how it reads its timings.

Two backends, and the choice matters for what the numbers mean:

**embedded** (default) runs the engine in this process through ``python-amber``
and drives the REPL's own ``\\trace`` command, capturing what it writes to file
descriptor 1. The numbers are the engine's own: a four-phase breakdown taken with
``clock_gettime(CLOCK_MONOTONIC)`` around the real ``pk()`` / ``cpl()`` /
``run()`` / ``out()`` pipeline, plus the scratch arena's high-water mark. No part
of it is measured from Python, so nothing here adds interpreter overhead to the
figure.

**remote** talks to an ``amberd`` over its wire protocol. Same ``\\trace``, same
numbers, on another machine -- but every measurement now includes a round trip,
which for a sub-millisecond expression is most of what you are looking at. The
tool says so in the report rather than letting you read it as engine time.

Capturing fd 1 rather than redirecting ``sys.stdout`` is not incidental: the
engine's tracer prints from C and would not notice anything done to a Python
object. Because it prints through buffered stdio, the C buffer is flushed while
the redirect is still in place (see :func:`_flush_c_stdio`) -- otherwise the
trace block stays buffered and escapes to the original fd 1 once it is restored.
"""

from __future__ import annotations

import ctypes
import os
import re
import tempfile
from dataclasses import dataclass


def _flush_c_stdio() -> None:
    """Flush libc's stdout buffer.

    The engine's ``\\trace`` table is printed with buffered ``printf`` from C,
    not ``write(1, ...)``. When fd 1 is redirected to a capture file that buffer
    is *not* flushed at the point of redirection, so the bytes would otherwise
    escape to the original fd 1 once it is restored. Flushing every C stream
    (``fflush(NULL)``) while the redirect is still in place moves them into the
    capture instead. Best-effort: if libc is not reachable this is a no-op.
    """
    try:
        ctypes.CDLL(None).fflush(None)
    except OSError:                                            # pragma: no cover
        pass

# Duration suffixes as src/trace.c prints them.
_SCALE = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0}
_BYTES = {"B": 1, "KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "KiB": 1 << 10, "MiB": 1 << 20}

_PHASE = re.compile(r"\|\s*(Parse|Arena|Execute|Format)\s+([0-9.]+)\s*(ns|us|µs|ms|s)\s")
_TOTAL = re.compile(r"Total:\s*([0-9.]+)\s*(ns|us|µs|ms|s)\s+Arena peak:\s*([0-9.]+)\s*(\w+)")


@dataclass
class Trace:
    """One ``\\trace`` measurement, in seconds and bytes."""
    parse: float = 0.0
    arena: float = 0.0
    execute: float = 0.0
    format: float = 0.0
    total: float = 0.0
    arena_peak: int = 0
    ok: bool = True
    error: str = ""

    @property
    def engine(self) -> float:
        """Parse + compile + run: the work, without result rendering.

        ``Format`` is excluded on purpose. It is the cost of turning the answer
        into text for a terminal, which no program that calls Amber from a
        binding ever pays, and including it would make every cheap expression
        look dominated by printing.
        """
        return self.parse + self.arena + self.execute


def parse_trace(text: str) -> Trace:
    """Parse the block ``\\trace`` prints. Tolerant: a partial block still yields
    whatever phases it did contain, because a truncated capture is more useful
    than an exception."""
    trace = Trace()
    for name, value, unit in _PHASE.findall(text):
        seconds = float(value) * _SCALE[unit]
        setattr(trace, name.lower(), seconds)
    total = _TOTAL.search(text)
    if total:
        trace.total = float(total.group(1)) * _SCALE[total.group(2)]
        trace.arena_peak = int(float(total.group(3)) * _BYTES.get(total.group(4), 1))
    else:
        trace.total = trace.parse + trace.arena + trace.execute + trace.format
    trace.ok = bool(_PHASE.search(text))
    return trace


class Engine:
    """Base class: what the profiler needs from an engine."""

    name = "engine"

    def version(self) -> str:                     # pragma: no cover - overridden
        raise NotImplementedError

    def trace(self, expression: str) -> Trace:    # pragma: no cover - overridden
        raise NotImplementedError

    def run(self, expression: str) -> None:       # pragma: no cover - overridden
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class EmbeddedEngine(Engine):
    """The engine in this process, via python-amber."""

    name = "embedded"

    def __init__(self, home: str | None = None):
        import amber  # noqa: PLC0415

        self.am = amber
        amber.init(home)
        amber.diagnostics(False)

    def version(self) -> str:
        return f"{self.am.version()} (embedded, stdlib: {self.am.home() or 'not loaded'})"

    def run(self, expression: str) -> None:
        self.am.q(expression)

    def trace(self, expression: str) -> Trace:
        # Evaluate once, plainly, BEFORE tracing. Two reasons, and the first is
        # correctness rather than tidiness: `\trace` prints its phase table even
        # when the expression RAISED -- the parse succeeded, the execute failed
        # in 2.7 microseconds, and the block looks exactly like a fast success.
        # Nothing in the captured text distinguishes the two, so the only honest
        # way to know is to run it and see. The second reason is that this warms
        # whatever the expression touches, so the measurement that follows is of
        # steady-state work rather than of the first-touch page faults.
        try:
            self.am.q(expression)
        except Exception as exc:                           # noqa: BLE001
            return Trace(ok=False, error=str(exc).splitlines()[0].strip())

        text, error = self._repl(f"\\trace {expression}")
        if error:
            return Trace(ok=False, error=error)
        trace = parse_trace(text)
        if not trace.ok:
            trace.error = "the engine produced no trace block"
        return trace

    def _repl(self, command: str) -> tuple[str, str]:
        """Run a REPL backslash command with fd 1 captured.

        `\\trace` prints from C and returns nothing, so the only way to read it
        is to redirect the descriptor itself -- contextlib.redirect_stdout
        rebinds a Python object the C side never looks at. The C side prints
        through buffered stdio, so the buffer is flushed (see _flush_c_stdio)
        while the redirect is still in place; otherwise the trace block escapes
        to the real fd 1 once it is restored.
        """
        escaped = command.replace("\\", "\\\\").replace('"', '\\"')
        with tempfile.TemporaryFile() as sink:
            saved = os.dup(1)
            try:
                os.dup2(sink.fileno(), 1)
                try:
                    self.am.eval(f'. "{escaped}"')
                except Exception as exc:                       # noqa: BLE001
                    return "", str(exc)
                finally:
                    _flush_c_stdio()
            finally:
                os.dup2(saved, 1)
                os.close(saved)
            sink.seek(0)
            return sink.read().decode("utf-8", "replace"), ""


class RemoteEngine(Engine):
    """An engine behind an ``amberd``.

    Every measurement includes a network round trip. For an expression that runs
    in microseconds that is most of the number, so the profiler labels remote
    results rather than letting them be read as engine time.
    """

    name = "remote"

    def __init__(self, address: str):
        from amber_arrow.client import AmberClient  # noqa: PLC0415

        host, _, port = address.partition(":")
        self.client = AmberClient(host or "127.0.0.1", int(port or 5010), timeout=120).connect()

    def version(self) -> str:
        return f"{self.client.version()} (remote {self.client.host}:{self.client.port})"

    def run(self, expression: str) -> None:
        self.client.text(expression)

    def trace(self, expression: str) -> Trace:
        # amberd captures nothing from `\trace` (it writes to the daemon's own
        # stdout), so the remote path measures with the engine's `\t:` timer
        # instead and reports one phase rather than four. Stated in the output,
        # not silently approximated.
        try:
            reply = self.client.text(f'."\\\\trace {expression}"')
        except Exception as exc:                               # noqa: BLE001
            return Trace(ok=False, error=str(exc))
        trace = parse_trace(reply)
        if not trace.ok:
            trace = self._time_remotely(expression)
        return trace

    def _time_remotely(self, expression: str) -> Trace:
        import time  # noqa: PLC0415

        try:
            self.client.text(expression)                       # warm
            started = time.perf_counter()
            self.client.text(expression)
            elapsed = time.perf_counter() - started
        except Exception as exc:                               # noqa: BLE001
            return Trace(ok=False, error=str(exc))
        return Trace(execute=elapsed, total=elapsed, ok=True,
                     error="wall-clock including the network round trip")

    def close(self) -> None:
        self.client.close()


def open_engine(home: str | None = None, remote: str | None = None) -> Engine:
    """Open the engine the caller asked for."""
    return RemoteEngine(remote) if remote else EmbeddedEngine(home)
