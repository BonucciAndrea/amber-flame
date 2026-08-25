"""The tokenizer and the decomposer -- no engine needed.

These are the tests that matter most, because the decomposition is what decides
what the flamegraph's boxes MEAN. A wrong split does not fail; it produces a
plausible picture that attributes time to the wrong subexpression.
"""
import pytest

from amber_flame.lex import assigns, decompose, is_balanced, statements, tokenize


def kinds(source):
    return [t.kind for t in tokenize(source)]


def tree(node, depth=0):
    out = [(depth, node.kind, node.text)]
    for child in node.children:
        out += tree(child, depth + 1)
    return out


def texts(node):
    return [text for _, _, text in tree(node)]


# ---- tokenizer -----------------------------------------------------------

def test_slash_after_a_value_is_an_adverb_not_a_comment():
    """`+/x` folds. `a / b` is code and a comment. The difference is decided by
    what precedes the slash, which a left-to-right pass knows for free."""
    assert "adverb" in kinds("+/1 2 3")
    assert "comment" in kinds("1+1 / this adds")
    assert "comment" not in kinds("sum/1 2 3")


def test_a_leading_slash_is_a_comment():
    assert kinds("/ a whole-line comment") == ["comment"]
    assert kinds("   / indented too") == ["comment"]


def test_symbols_numbers_and_strings():
    assert kinds("`sym`time") == ["symbol", "symbol"]
    assert kinds('"text"') == ["string"]
    assert kinds("1.5e3") == ["number"]
    assert kinds("09:30:00.000") == ["number"]


def test_assignment_tokens():
    assert "assign" in kinds("a:1")
    assert "assign" in kinds("a::1")


def test_is_balanced_checks_the_end_not_just_the_middle():
    assert is_balanced("(1;2)")
    assert not is_balanced("(1;2")
    assert not is_balanced("1;2)")
    assert not is_balanced('"unterminated')
    assert is_balanced('"a (string with brackets"')


# ---- assignment detection ------------------------------------------------

def test_assignment_is_detected():
    assert assigns("a:1")
    assert assigns("a::1")
    assert assigns("t: select from trades")


def test_qsql_column_aliases_are_not_assignments():
    """`select vwap:wavg[sz;px] ...` names a COLUMN. Treating that colon as an
    assignment would silently refuse to decompose exactly the statements this
    profiler exists for -- and would do it invisibly."""
    assert not assigns("select vwap:wavg[sz;px], n:#px by sym from trades")
    assert not assigns("exec avg:avg px from trades")
    assert not assigns("update flag:px>100 from trades")


def test_statements_skips_blanks_and_comments():
    script = "a:1\n\n/ a comment\n  \nb:2\n\\l other.k\n"
    assert [text for _, text in statements(script)] == ["a:1", "b:2"]


# ---- decomposition -------------------------------------------------------

def test_right_to_left_with_no_verb_precedence():
    """`1+2*3` is `1+(2*3)`. This is the grammar, not an approximation of it --
    and `2*3+1` is `2*(3+1)`, which is 8, not 7."""
    assert texts(decompose("1+2*3")) == ["1+2*3", "2*3"]
    assert texts(decompose("2*3+1")) == ["2*3+1", "3+1"]


def test_application_binds_the_whole_right_hand_side():
    """`avg (a)*b` is `avg((a)*b)`, NOT `(avg a)*b`. Looking for a verb before
    looking for an application gets this backwards and produces a tree that
    attributes the multiply's time to the wrong parent."""
    node = decompose("avg (trades`px)*trades`sz")
    assert node.kind == "apply"
    assert node.children[0].text == "(trades`px)*trades`sz"


def test_bracketed_arguments_become_children():
    node = decompose("wavg[trades`sz;trades`px]")
    assert node.kind == "apply"
    assert [child.text for child in node.children] == ["trades`sz", "trades`px"]


def test_indexing_is_not_treated_as_application():
    """`x[0]+1` splits at `+` with a left operand of `x[0]` -- the `[` is an
    index, not an argument list for the whole statement."""
    node = decompose("x[0]+1")
    assert node.kind != "apply"
    assert "x[0]" in texts(node)


def test_parentheses_are_not_a_step():
    """`(a+b)` is `a+b` with brackets round it, not a distinct thing to time."""
    node = decompose("(1+2)")
    assert node.children and node.children[0].text == "1+2"


def test_literals_are_not_timed():
    """A lone constant measures the parser, not the program, and a flamegraph
    full of 40-nanosecond constant boxes hides the box that matters."""
    assert texts(decompose("sum trades`px")) == ["sum trades`px", "trades`px"]


def test_qsql_decomposes_into_source_filter_and_aggregation():
    """The three places a slow query's time actually goes."""
    node = decompose("select vwap:wavg[sz;px] by sym from trades where px>0")
    assert node.kind == "qsql"
    kinds_ = [child.kind for child in node.children]
    assert kinds_ == ["from", "where"]
    assert node.children[0].text == "trades"
    assert node.children[1].text == "select from trades where px>0"


def test_qsql_without_a_where_clause():
    node = decompose("select avg px by sym from trades")
    assert node.kind == "qsql"
    assert [child.kind for child in node.children] == ["from"]


def test_depth_is_bounded():
    deep = "1+" * 40 + "1"
    node = decompose(deep, max_depth=4)
    depths = [depth for depth, _, _ in tree(node)]
    assert max(depths) <= 4


def test_unbalanced_input_does_not_explode():
    for bad in ["(1;2", '"unterminated', "}{", "", "   "]:
        decompose(bad)          # must not raise
