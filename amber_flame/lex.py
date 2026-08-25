"""An Amber tokenizer, and the expression decomposition built on it.

This is the part of the profiler that decides *what the boxes in the flamegraph
are*, so it is worth being explicit about the method, because the method is also
the limitation.

Amber has no per-node instrumentation and this tool deliberately does not add
any: putting a hook inside the evaluator's inner loop would slow down every user
who never profiles anything, and the engine's own guardrails put ``src/b.c`` --
the compiler and the VM -- off limits for exactly that reason.

So per-node timing is obtained by **decomposition and re-evaluation**: an
expression is split into the nested subexpressions the language's own grammar
implies, each is timed on its own, and a node's *self* time is its total minus
its children's. That is a real measurement, not a model, and it is what a
flamegraph shows.

What it costs, stated plainly:

* **Subexpressions are evaluated more than once.** For pure code that is only
  time. For code with side effects it is wrong, so assignment is detected and
  such statements are timed whole rather than decomposed.
* **Shared work is counted twice.** ``(sum x)+(sum x)`` times ``sum x`` once per
  occurrence; the engine computes it twice too, so the total is right, but a
  profiler with real instrumentation would attribute it differently.
* **The split follows the grammar, not the optimiser.** Amber constant-folds and
  fuses; a subexpression timed alone may be compiled differently from the same
  text inside its parent. The report says so rather than pretending otherwise.

The one thing this file must get right is Amber's evaluation order, which is
**right to left with no verb precedence**: ``1+2*3`` is ``1+(2*3)``, and
``2*3+1`` is ``2*(3+1)`` -- not 7. Splitting on the first top-level verb and
treating everything to its right as one child is therefore not an approximation;
it is the grammar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

VERB_CHARS = "+-*%!&|<>=~,^#_$?@."
ADVERB_CHARS = "'/\\"
OPEN, CLOSE = "([{", ")]}"
MATCHING = {")": "(", "]": "[", "}": "{"}

QSQL_HEADS = ("select", "exec", "update", "delete")


@dataclass(frozen=True)
class Token:
    kind: str      # name number string symbol verb adverb open close semi assign comment
    text: str
    start: int
    end: int


def tokenize(source: str) -> list[Token]:
    """Tokenise one line of Amber.

    The two context-sensitive rules, both decided by what precedes:

    * ``/`` is the **over** adverb after a value and a **comment** at the start of
      a line or between spaces -- ``a/b`` folds, ``a / b`` does not.
    * ``\\`` is the **scan** adverb mid-expression and a REPL command at the start
      of a line.
    """
    tokens: list[Token] = []
    i = 0
    n = len(source)

    stripped = source.lstrip()
    if stripped.startswith("/") or stripped.startswith("\\"):
        offset = len(source) - len(stripped)
        return [Token("comment", stripped, offset, n)]

    def adverb_position() -> bool:
        """True where a `/` or `\\` is an ADVERB rather than a comment.

        An adverb decorates a verb or follows a value: `+/x` (over), `x f/y`,
        `1 2 3/:y`. The comment cases -- start of line, and a slash surrounded by
        whitespace -- are already taken above, so anything reached here that
        follows a verb, a value, a closing bracket or another adverb is an
        adverb. Missing the verb case is the difference between `+/1 2 3` lexing
        as a fold and lexing as a syntax error.
        """
        for token in reversed(tokens):
            if token.kind == "comment":
                continue
            return token.kind in ("name", "number", "symbol", "string",
                                  "close", "verb", "adverb")
        return False

    while i < n:
        ch = source[i]
        if ch in " \t":
            i += 1
            continue

        if ch == "/" and i > 0 and source[i - 1].isspace() and (i + 1 >= n or source[i + 1].isspace()):
            tokens.append(Token("comment", source[i:], i, n))
            break

        if ch == '"':
            start = i
            i += 1
            while i < n:
                if source[i] == "\\":
                    i += 2
                    continue
                if source[i] == '"':
                    i += 1
                    break
                i += 1
            tokens.append(Token("string", source[start:i], start, i))
            continue

        if ch == "`":
            start = i
            i += 1
            if i < n and source[i] == "$":
                i += 1
            else:
                while i < n and (source[i].isalnum() or source[i] in "._"):
                    i += 1
            tokens.append(Token("symbol", source[start:i], start, i))
            continue

        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start = i
            while i < n and (source[i].isdigit() or source[i] in ".eEbxX:" or
                             (source[i] in "abcdefABCDEF" and "x" in source[start:i])):
                if source[i] == ":" and not (i + 1 < n and source[i + 1].isdigit()):
                    break
                if source[i] in "eE" and not (i + 1 < n and (source[i + 1].isdigit() or source[i + 1] in "+-")):
                    break
                i += 1
            tokens.append(Token("number", source[start:i], start, i))
            continue

        if ch.isalpha():
            start = i
            while i < n and (source[i].isalnum() or source[i] == "."):
                i += 1
            tokens.append(Token("name", source[start:i], start, i))
            continue

        if ch == ":":
            start = i
            i += 2 if i + 1 < n and source[i + 1] == ":" else 1
            tokens.append(Token("assign", source[start:i], start, i))
            continue

        if ch == "'" or (ch in "/\\" and adverb_position()):
            start = i
            i += 1
            if i < n and source[i] == ":":
                i += 1
            tokens.append(Token("adverb", source[start:i], start, i))
            continue

        if ch in OPEN:
            tokens.append(Token("open", ch, i, i + 1)); i += 1; continue
        if ch in CLOSE:
            tokens.append(Token("close", ch, i, i + 1)); i += 1; continue
        if ch == ";":
            tokens.append(Token("semi", ch, i, i + 1)); i += 1; continue
        if ch in VERB_CHARS:
            tokens.append(Token("verb", ch, i, i + 1)); i += 1; continue

        tokens.append(Token("unknown", ch, i, i + 1))
        i += 1
    return tokens


def is_balanced(source: str) -> bool:
    """True when every bracket and string in `source` closes."""
    stack: list[str] = []
    for token in tokenize(source):
        if token.kind == "string" and not (len(token.text) >= 2 and token.text.endswith('"')):
            return False
        if token.kind == "open":
            stack.append(token.text)
        elif token.kind == "close":
            if not stack or MATCHING[token.text] != stack.pop():
                return False
    return not stack


def assigns(source: str) -> bool:
    """True when `source` binds a name.

    A statement that assigns cannot be safely decomposed: the profiler times a
    subexpression by evaluating it, and evaluating an assignment more than once
    changes the state of the very program being measured. Such statements are
    timed whole.

    The subtlety is qSQL. In

        select vwap:wavg[sz;px], n:#px by sym from trades

    the two colons are COLUMN NAMES, not assignments -- nothing is bound and the
    statement is perfectly safe to decompose. Treating them as assignments (the
    naive "is there a colon anywhere" test) would silently refuse to break down
    the exact statements this profiler exists for, and would do it invisibly:
    you would get one undifferentiated box and no indication that a finer answer
    was available.

    So inside a query, only a colon BEFORE the query head counts -- which is
    `t: select ... from ...`, a genuine binding of the result.
    """
    tokens = [t for t in tokenize(source) if t.kind != "comment"]
    if not tokens:
        return False

    head_at = None
    for index, token in enumerate(tokens):
        if token.kind == "name" and token.text.lower() in QSQL_HEADS:
            head_at = index
            break

    for index, token in enumerate(tokens):
        if token.kind != "assign":
            continue
        if head_at is not None and index > head_at:
            continue          # a column alias inside the query
        return True
    return False


def statements(source: str) -> Iterator[tuple[int, str]]:
    """Split a script into (line number, statement) pairs.

    In Amber a statement is a LINE -- that is the rule the REPL, script execution
    and the compiler all use -- so this is a line split that skips blanks and
    comments and joins nothing.
    """
    for lineno, line in enumerate(source.splitlines(), start=1):
        text = line.strip()
        if not text or text.startswith("/") or text.startswith("\\"):
            continue
        yield lineno, text


# ---------------------------------------------------------------------------
# decomposition
# ---------------------------------------------------------------------------

@dataclass
class Span:
    """One subexpression, and the subexpressions inside it."""
    text: str
    start: int
    end: int
    kind: str = "expr"
    children: list["Span"] = field(default_factory=list)

    def walk(self) -> Iterator["Span"]:
        yield self
        for child in self.children:
            yield from child.walk()


def _top_level(tokens: list[Token]) -> Iterator[tuple[int, Token]]:
    """Yield (index, token) for tokens at bracket depth zero."""
    depth = 0
    for index, token in enumerate(tokens):
        if token.kind == "open":
            depth += 1
            continue
        if token.kind == "close":
            depth -= 1
            continue
        if depth == 0:
            yield index, token


def decompose(source: str, depth: int = 0, max_depth: int = 6) -> Span:
    """Build the nested-subexpression tree of one statement.

    Three rules, in order:

    1. A **qSQL** statement decomposes into its ``from`` source and, when it has
       one, the filtered source. That is where a slow query's time actually is:
       materialising the table, then the ``where``, then the aggregation.
    2. A statement that is entirely one **bracketed group** decomposes into its
       contents -- ``(a+b)`` is ``a+b`` with parentheses, not a distinct step.
    3. Otherwise, split at the **first top-level verb**. Amber evaluates right to
       left with no verb precedence, so everything to the right of that verb is
       one subexpression: ``1+2*3`` is ``1+(2*3)``. This is the grammar, not an
       approximation of it.
    """
    text = source.strip()
    span = Span(text=text, start=0, end=len(text))
    if depth >= max_depth or not text:
        return span

    tokens = [t for t in tokenize(text) if t.kind != "comment"]
    if not tokens:
        return span

    qsql = _decompose_qsql(text, tokens, depth, max_depth)
    if qsql is not None:
        span.kind = "qsql"
        span.children = qsql
        return span

    # Rule 2: the whole statement wrapped in one bracket pair.
    if tokens[0].kind == "open" and tokens[-1].kind == "close":
        inner_depth = 0
        wraps_all = True
        for token in tokens[:-1]:
            if token.kind == "open":
                inner_depth += 1
            elif token.kind == "close":
                inner_depth -= 1
                if inner_depth == 0:
                    wraps_all = False
                    break
        if wraps_all and tokens[0].text == "(":
            inner = text[tokens[0].end:tokens[-1].start].strip()
            if inner and inner != text:
                child = decompose(inner, depth + 1, max_depth)
                span.children = [child]
                return span

    # ---- application, BEFORE the verb split -----------------------------
    #
    # This ordering is the difference between a correct tree and a plausible
    # wrong one. `avg (trades`px)*trades`sz` splits at `*` if you look for a verb
    # first, giving a left operand of `avg (trades`px)` -- which is not what the
    # engine evaluates. Amber applies `avg` to the WHOLE expression to its right,
    # because that is what right-to-left evaluation means. So a leading name
    # followed by a noun is an application over everything after it, and only
    # what is left after that is split at a verb.

    # `f[a;b;c]` -- the arguments are the subexpressions worth timing; the
    # bracket group as a whole cannot be evaluated on its own.
    if tokens[0].kind == "name" and len(tokens) > 1 and tokens[1].kind == "open" and tokens[1].text == "[":
        closing = _matching(tokens, 1)
        if closing is not None and closing == len(tokens) - 1:
            inner = text[tokens[1].end: tokens[closing].start]
            for part in _split_semis(inner):
                part = part.strip()
                if part and is_balanced(part) and _is_evaluable(part):
                    span.children.append(decompose(part, depth + 1, max_depth))
            if span.children:
                span.kind = "apply"
                return span

    # `f x` -- a name applied to the whole of the rest.
    #
    # The follower must be a NOUN. A name followed by a verb (`a+b`) is an
    # operand, not a function; a name followed by `[` (`x[0]+1`) is an index and
    # belongs to the verb split, where its left operand is `x[0]`.
    if len(tokens) >= 2 and tokens[0].kind == "name":
        nxt = tokens[1]
        opens_group = nxt.kind == "open" and nxt.text == "("
        if nxt.kind in ("name", "number", "symbol", "string") or opens_group:
            right = text[nxt.start:].strip()
            if right and right != text and is_balanced(right):
                span.kind = "apply"
                if _is_evaluable(right):
                    span.children = [decompose(right, depth + 1, max_depth)]
                return span

    # ---- Rule 3: split at the first top-level verb or adverb -------------
    #
    # Everything to the right of it is one subexpression -- `1+2*3` is
    # `1+(2*3)`, and `2*3+1` is `2*(3+1)`, not 7. Because the application cases
    # above have already been taken, whatever sits to the LEFT here is a single
    # noun, which is exactly the verb's left operand.
    for index, token in _top_level(tokens):
        if token.kind not in ("verb", "adverb"):
            continue
        right = text[token.end:].strip()
        if not right or right == text or not is_balanced(right):
            continue
        if _is_evaluable(right):
            span.children = [decompose(right, depth + 1, max_depth)]
        left = text[: token.start].strip()
        if left and is_balanced(left) and _is_evaluable(left):
            span.children.insert(0, decompose(left, depth + 1, max_depth))
        if span.children:
            return span

    return span


def _matching(tokens: list[Token], open_index: int) -> int | None:
    depth = 0
    for index in range(open_index, len(tokens)):
        if tokens[index].kind == "open":
            depth += 1
        elif tokens[index].kind == "close":
            depth -= 1
            if depth == 0:
                return index
    return None


def _split_semis(text: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for index, ch in enumerate(text):
        if ch in OPEN:
            depth += 1
        elif ch in CLOSE:
            depth -= 1
        elif ch == ";" and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def _is_evaluable(text: str) -> bool:
    """Reject fragments that cannot stand alone as an expression.

    A bare verb (``+``), a bare adverb, an assignment, or a fragment that is only
    punctuation is not something to time -- and evaluating it would raise, which
    the profiler would then have to explain.
    """
    text = text.strip()
    if not text:
        return False
    tokens = [t for t in tokenize(text) if t.kind != "comment"]
    if not tokens:
        return False
    if any(t.kind == "assign" for t in tokens):
        return False
    if all(t.kind in ("verb", "adverb", "semi", "open", "close", "unknown") for t in tokens):
        return False
    # A lone literal is a constant. Timing `` `px `` or `3` measures the parser,
    # not the program, and a flamegraph full of 40-nanosecond constant boxes
    # hides the one box that matters.
    if len(tokens) == 1 and tokens[0].kind in ("number", "string", "symbol"):
        return False
    return True


def _decompose_qsql(text: str, tokens: list[Token], depth: int, max_depth: int) -> list[Span] | None:
    """Decompose a qSQL statement into the stages its time actually goes to.

    A slow query is slow in one of three places: materialising the source table,
    filtering it, or aggregating. Timing ``T``, then ``select from T where P``,
    then the whole query separates those three, which is the decomposition
    somebody debugging a dashboard panel actually needs -- and it is not
    something the generic right-to-left split would ever find, because qSQL is a
    surface syntax that the engine rewrites before the grammar above ever sees
    it.
    """
    names = [t for t in tokens if t.kind == "name"]
    if not names or names[0].text.lower() not in QSQL_HEADS:
        return None

    lowered = text.lower()
    from_at = lowered.find(" from ")
    if from_at < 0:
        return None
    where_at = lowered.find(" where ", from_at)

    source_end = where_at if where_at >= 0 else len(text)
    source = text[from_at + 6: source_end].strip()
    if not source or not is_balanced(source) or not _is_evaluable(source):
        return None

    children = [Span(text=source, start=from_at + 6, end=source_end, kind="from")]
    if where_at >= 0:
        predicate = text[where_at + 7:].strip()
        filtered = f"select from {source} where {predicate}"
        children.append(Span(text=filtered, start=from_at, end=len(text), kind="where"))
    # The source itself may be another query or an expression worth splitting.
    children[0].children = decompose(source, depth + 1, max_depth).children
    return children
