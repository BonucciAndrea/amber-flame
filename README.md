# amber-flame

**A visual profiler for the [Amber](https://github.com/BonucciAndrea/amber) columnar time-series engine.** Flamegraphs, Speedscope, Chrome tracing — and an honest account of where the numbers come from.

```bash
amber-flame expr "select vwap:wavg[sz;px] by sym from trades" \
            --setup "gentq 10000000" --open
```

```
  select vwap:wavg[sz;px], n:#px by sym from trades where px>0   851.7 ms  93.5% ###################  self 841.3 ms
    trades                                                           5.1 us   0.0%                      self   5.1 us
    select from trades where px>0                                   10.4 ms   1.1%                      self  10.4 ms
  aj[`sym`time;trades;quotes]                                       59.3 ms   6.5% #                    self  59.3 ms
```

The filter costs 10 ms. Materialising the source costs 5 µs. **The aggregation is
841 of the 852 milliseconds** — and now you know that without guessing.

![flamegraph](examples/tick_profile.svg)

---

## How the numbers are made — read this first

Amber has **no per-node instrumentation**, and this tool deliberately does not add
any. A hook inside the evaluator's inner loop would slow down every user who never
profiles anything, and the engine's own guardrails keep `src/b.c` — the compiler
and the VM — off limits for exactly that reason.

So per-node timing comes from **decomposition and re-evaluation**:

1. Split a statement into the nested subexpressions its **grammar** implies.
2. Time each one with the engine's own `\trace`, best of N.
3. Self time = total − children's total.

That is a real measurement, not a model. Here is what it costs, stated plainly,
because a flamegraph that does not say this is a flamegraph someone will
over-trust:

| | |
|---|---|
| **Subexpressions are evaluated more than once.** | For pure code that is only time. For code with side effects it is wrong — so **assignment is detected and such statements are timed whole**, never decomposed. |
| **Shared work is counted twice.** | `(sum x)+(sum x)` times `sum x` once per occurrence. The engine computes it twice too, so the total is right; a profiler with real instrumentation would attribute it differently. |
| **The split follows the grammar, not the optimiser.** | Amber constant-folds and fuses. A subexpression timed alone may compile differently from the same text inside its parent. Where the parts measure slower than the whole, the report **says so** rather than drawing impossible geometry. |
| **Best of N, not the mean.** | A profiler wants the cost of the work. Every sample above the minimum is the work *plus* something else — a scheduler slice, a page fault, a cache another process evicted. The mean measures the machine's mood. |

Every report — terminal, HTML, and the Chrome trace's metadata — repeats this.

### Splitting correctly is the hard part

Amber evaluates **right to left with no verb precedence**. `1+2*3` is `1+(2*3)`;
`2*3+1` is `2*(3+1)`, which is 8, not 7. And `avg (a)*b` is `avg((a)*b)`, *not*
`(avg a)*b` — so a splitter that looks for a verb before it looks for an
application produces a tree that attributes the multiply's time to the wrong
parent. There are tests for each of those, because a wrong split does not fail
loudly; it produces a plausible picture of something that never happened.

qSQL gets its own rule, because a slow query is slow in one of three places and
the generic split would never find them:

```
select vwap:wavg[sz;px] by sym from trades where px>0
├── from    trades                          ← materialising the source
└── where   select from trades where px>0   ← the filter
                                            ← the remainder is the aggregation
```

And `vwap:` in that query is a **column name**, not an assignment. Treating it as
one would silently refuse to decompose exactly the statements this tool exists
for.

---

## Install

```bash
pip install amber-flame     # the tool
pip install amber           # python-amber, for the embedded backend
```

**No dependencies.** The exporters write JSON, SVG and HTML by hand; the engine
backends are imported lazily. `amber-flame parse` — which turns captured `\trace`
output into the same four reports — runs with nothing installed but Python.

To profile, `amber-flame` needs an engine and its `.k` standard library. The
`amber` wheel bundles both, so the two `pip install`s above are enough. If you
point it at a **checkout** of the engine instead, set `AMBER_HOME` (or pass
`--home DIR`) to the directory holding the `.k` files:

```bash
export AMBER_HOME=/path/to/amber
```

### From source

```bash
git clone https://github.com/BonucciAndrea/amber-flame
cd amber-flame
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"     # the tool, plus pytest and python-amber
```

---

## Use

```bash
# one or more expressions
amber-flame expr "select v:avg px by sym from trades" --setup "gentq 5000000"

# every statement in a script
amber-flame run bench.k --setup "gentq 5000000" -o bench --open

# a remote engine (measurements then include a network round trip, and say so)
amber-flame expr "avg trades\`px" --remote localhost:5010

# no engine at all: convert captured \trace output
amber-flame parse captured.log -o fromlog
```

| | |
|---|---|
| `--setup EXPR` | run before profiling, untimed. Repeatable. This is what makes a profile reproducible: `gentq 10000000` has to have happened, and timing it would swamp everything else. |
| `-n, --repeats N` | measurements per node; the **best** is kept (default 3) |
| `--depth N` | maximum decomposition depth (default 6) |
| `--min-us N` | drop nodes faster than N microseconds |
| `--no-decompose` | time each statement whole — for code with side effects, or when you only want the shape of a script |
| `-f, --format` | `html,svg,speedscope,chrome` (default: all four) |
| `--home DIR` | where the `.k` standard library lives |
| `--open` | open the HTML report when done |

---

## Four formats, because they answer different questions

**`.html`** — one self-contained file: flamegraph with hover and click-to-zoom, a
table of where the self time went, and the method note above. No network, no
build step, nothing fetched. A profile gets attached to an issue and opened six
months later; one that pulls a charting library from a CDN stops working exactly
then.

**`.svg`** — a standalone flamegraph with no JavaScript at all. Renders in a
browser, a Markdown preview, a pull request and most image viewers. This is the
one to paste into an issue.

Width is time and only time. Colour is the **kind** of node — `from`, `where`,
`apply`, `expr` — not a hash of its name. The usual convention hashes names
because in a native profile the categories are unknowable; here they are known,
so "the purple is all `where`" is something you see rather than something you
work out. Boxes under half a pixel are dropped **and counted in the footer** —
drawing them smears the picture, dropping them silently makes it a lie.

**`.speedscope.json`** — the interchange format the flamegraph ecosystem reads.
Open it at [speedscope.app](https://speedscope.app) (it runs locally; nothing is
uploaded). Produce this one if you are going to look at the data in something
else.

**`.chrome.json`** — Trace Event Format, for `about://tracing` and
[Perfetto](https://ui.perfetto.dev). Two lanes: the expression tree, and each
statement's parse/arena/execute breakdown, plus counter events carrying the
scratch arena's high-water mark — the fastest way to see which statement is the
one allocating. Useful when the Amber profile is one lane in a bigger timeline
that also has your application's spans in it.

---

## From Python

```python
import amber_flame as af

with af.open_engine() as engine:
    profiler = af.Profiler(engine, repeats=3)
    report = profiler.profile_setup_then(
        setup=["gentq 2000000"],
        expressions=["select vwap:wavg[sz;px] by sym from trades",
                     "wavg[trades`sz;trades`px]"],
    )

for node in report.hot(5):
    print(f"{node.self_time*1e3:8.3f} ms  [{node.kind}] {node.text}")

af.export.write_html(report, "vwap.html")
```

Useful when the thing you want to profile is generated — one variant per
parameter, or a regression check that fails the build when a query gets slower.
`examples/profile_from_python.py` is a worked version.

---

## What `\trace` actually measures

The four phases come from the engine, not from Python:
`clock_gettime(CLOCK_MONOTONIC)` around the real `pk()` / `cpl()` / `run()` /
`out()` pipeline, plus the scratch arena's high-water mark.

`Format` is **excluded** from a node's time. It is the cost of turning an answer
into text for a terminal, which no program calling Amber from a binding ever
pays, and including it would make every cheap expression look dominated by
printing.

Capturing file descriptor 1 rather than redirecting `sys.stdout` is not
incidental: the engine's tracer prints from C and would not notice anything done
to a Python object. It prints through buffered stdio, so the buffer is flushed
while fd 1 is still redirected — otherwise the block stays buffered and escapes
to the real fd 1 the moment it is restored.

And one thing the trace block cannot tell you: **`\trace` prints its phase table
even when the expression raised** — the parse succeeded, the execute failed in
2.7 µs, and the block looks exactly like a fast success. So every expression is
evaluated once plainly before it is traced, which both catches that and warms
whatever it touches.

---

## Tests

```bash
pip install -e ".[dev]"
python -m pytest tests -q
```

44 tests. The tokenizer and decomposer are tested with **no engine at all** — they
are what decides what the boxes mean, so right-to-left evaluation, the
application-binds-right rule, qSQL clause splitting, and column-aliases-are-not-
assignments each have a case. The exporters are validated **structurally**:
Speedscope events must be balanced and monotonic, Chrome events must be properly
nested and carry positive durations, the SVG must parse as XML, and the HTML must
contain no external reference. The profiler runs against a real engine.

---

## Licence

GNU AGPLv3, matching the engine. See `LICENSE` and `NOTICE`.
