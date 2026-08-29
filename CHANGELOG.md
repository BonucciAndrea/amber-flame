# Changelog

## 1.9.6 — first release

A visual profiler for Amber — flamegraphs, Speedscope and Chrome tracing.

Tracks Amber engine release 2.0.0, which added the `libamber.so` dynamic C API
this package is built on. Everything here lives outside the engine repository and
reaches it only through that documented seam.

- **Flamegraphs** as a standalone SVG (no JavaScript) and as a self-contained
  interactive HTML file (no network).
- **Speedscope** and **Chrome tracing** exports of the same measurements.
- Per-node timing by **decomposition and re-evaluation** using the engine's own
  `\trace` — stated in every report, along with what the method costs.
- qSQL is decomposed into source, filter and aggregation: the three places a
  slow query's time actually goes.
- Statements that **assign** are timed whole, never decomposed, because
  decomposing means re-evaluating.
- 44 tests, most of them on the decomposer — a wrong split does not fail loudly,
  it produces a plausible picture of something that never happened.

### Licence

GNU AGPLv3, matching the engine.
