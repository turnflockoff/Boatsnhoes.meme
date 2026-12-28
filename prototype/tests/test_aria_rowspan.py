"""Tests for `aria-v6`: two gaps `aria-v4`/`aria-v5` left in the table checks.

  * In a native `<table>`, a cell's `rowspan` takes up columns in the rows below it, within its
    row group, the way HTML's table model places cells. A row's width now counts those columns,
    so a row that only looks narrow enough because a cell from above holds part of it fails
    against `aria-colcount`. `tests/table_rows_chromium.json` (written by
    `tests/make_table_rows_chromium.py`) records how many columns Chromium lays each row of 611
    tables across; these tests prove `aria_check.row_widths` gives the same count on every row.
  * No cell's `aria-colindex` is left of where it sits. Chromium's own code
    (`ui/accessibility/ax_table_info.cc`, read 2026-12-28) takes the larger of the written number
    and the column the cells before it reach, so a smaller written number never reaches a screen
    reader. `aria-v4` only compared numbered cells with each other.

See the 0.5.304 BUILD-LOG entry for the before/after and the deliberate breaks."""
from __future__ import annotations

import json
import random
import shutil
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

REPO = Path(__file__).resolve().parents[2]
RECORD = Path(__file__).with_name("table_rows_chromium.json")


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _el(html: str, eid: str = "x"):
    return next(n for n in _nodes(html) if n.get("id") == eid)


def _table(html: str, eid: str = "x") -> list[str]:
    return [why for _m, why in ar.table_problems(_el(html, eid))]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _widths(inner: str) -> list:
    """Each row's width from `row_widths`, in page order (None: not placed / not laid out)."""
    t = _el(f'<table id="x">{inner}</table>')
    rows = ar.table_parts(t)
    w = ar.row_widths(t, rows)
    return [w.get(id(r)) for r, _c in rows]


# ------------------------------------------------------------------ the recorded Chromium layout

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


def test_the_record_is_what_the_generator_writes(record):
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_rows", Path(__file__).with_name("make_table_rows_chromium.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()
    assert record["generator"] == "tests/make_table_rows_chromium.py"
    assert record["chromium"].split(".")[0].isdigit() and int(record["chromium"].split(".")[0]) >= 150
    assert record["hand"] == len(mod.HAND) and record["generated"] == mod.GENERATED == 600


def test_row_widths_match_chromium_on_every_row(record):
    rows = laid = held = 0
    for case in record["cases"]:
        got = _widths(case["html"])
        assert len(got) == len(case["rows"]), case["id"]
        for mine, chromium in zip(got, case["rows"]):
            rows += 1
            if chromium is None:          # Chromium didn't lay the row out (hidden, display:none)
                assert mine is None, case["id"]
                continue
            laid += 1
            assert mine == chromium["shown"], (case["id"], case["html"])
    assert rows == 3636 and laid == 3357


def test_the_record_really_has_cells_from_above(record):
    # the agreement above means something only if many rows hold columns for a cell from above
    held = 0
    for case in record["cases"]:
        t = _el(f'<table id="x">{case["html"]}</table>')
        for (r, cells), chromium in zip(ar.table_parts(t), case["rows"]):
            own = sum(ar._span(c) for c in cells if not ar.screen_hidden(c))
            if chromium is not None and chromium["shown"] > own:
                held += 1
    assert held >= 1000


def test_aria_hidden_cells_take_columns_in_chromium_but_are_not_counted(record):
    differ = [c for c in record["cases"] if any(r and r["all"] != r["shown"] for r in c["rows"])]
    assert len(differ) >= 50


@pytest.mark.parametrize("n, expect", [
    (0, [2, 3]),            # a rowspan holds a column in the row below
    (1, [2, 2]),            # and stops at the end of its row group (else 3)
    (2, [2, 2, 2]),         # rowspan="0": to the end of the group
    (3, [2, 1]),            # a run of <tr> straight in the table, then a <tbody>: two groups
    (4, [2, None, 3]),      # a hidden row is skipped; the span reaches the next laid-out row
    (5, [1, 2]),            # an aria-hidden span holds its column, but isn't counted
    (6, [2, 2]),            # a colspan running into a span from above: each column counted once
    (7, [1, 2]),            # a script between rows: still one group
    (8, [2, 2]),            # a caption first
    (9, [1, 2, 1]),         # a tfoot written first is still its own group
    (10, [2, 3]),           # a cell inside a <div> in a row is moved into the row by the parser
])
def test_the_hand_written_cases(record, n, expect):
    case = record["cases"][n]
    assert [r and r["shown"] for r in case["rows"]] == expect
    assert _widths(case["html"]) == expect


# ------------------------------------------------------------------ the width rule

ROWSPAN_BREAK = '<table id="x" aria-colcount="2"><tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>'


def test_a_row_widened_by_a_cell_from_above_fails():
    assert _table(ROWSPAN_BREAK) == [
        "this row's cells cover 3 columns (1 of them held by a cell from a row above whose rowspan reaches down "
        "into this one), but its <table> says aria-colcount=2; the count is the full table's width (write the "
        "full count, or -1 if it isn't known)"]


def test_the_failure_is_named_on_the_second_row():
    t = _el(ROWSPAN_BREAK.replace("<tr><td>c", '<tr id="r2"><td>c'))
    assert [m.get("id") for m, _w in ar.table_problems(t)] == ["r2"]


def test_a_too_wide_row_with_nothing_from_above_says_nothing_about_it():
    out = _table('<table id="x" aria-colcount="1"><tr><td>a</td><td>b</td></tr></table>')
    assert out == ["this row's cells cover 2 columns, but its <table> says aria-colcount=1; the count is the full "
                   "table's width (write the full count, or -1 if it isn't known)"]


@pytest.mark.parametrize("inner, cc", [
    ('<tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 3),
    ('<thead><tr><td rowspan="2">a</td><td>b</td></tr></thead><tbody><tr><td>c</td><td>d</td></tr></tbody>', 2),
    ('<tr><td rowspan="2">a</td><td>b</td></tr><tbody><tr><td>c</td><td>d</td></tr></tbody>', 2),
    ('<tr hidden><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td rowspan="2" hidden>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td rowspan="2" style="display: none">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td rowspan="2" aria-hidden="true">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td>a</td><td rowspan="2">b</td></tr><tr><td colspan="2">c</td></tr>', 2),
    ('<tr><td rowspan="abc">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td rowspan="1">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 2),
    ('<tr><td rowspan="2">a</td></tr><tr><td>c</td></tr>', 2),
    ('<tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', -1),
])
def test_tables_that_are_right_pass(inner, cc):
    assert _table(f'<table id="x" aria-colcount="{cc}">{inner}</table>') == []


@pytest.mark.parametrize("inner, width, held", [
    ('<tbody><tr><th rowspan="0">a</th><td>b</td></tr><tr><td>c</td></tr><tr><td>d</td><td>e</td></tr></tbody>', 3, 1),
    ('<tr><th rowspan="3" colspan="2">a</th><td>b</td></tr><tr><td>c</td></tr><tr><td>d</td><td>e</td></tr>', 4, 2),
    ('<tr><td rowspan="02">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 3, 1),
    ('<tr><td rowspan="70000">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>', 3, 1),
    ('<tr><td rowspan="3">a</td><td>b</td></tr><tr hidden><td>x</td></tr><tr><td>c</td><td>d</td></tr>', 3, 1),
    ('<tr><td rowspan="2">a</td><td rowspan="2">b</td></tr><tr><td>c</td></tr>', 3, 2),
    ('<tr><td rowspan="2">a</td></tr><script type="text/plain">x</script><tr><td>c</td><td>d</td></tr>', 3, 1),
])
def test_breaks_fail_with_the_held_columns_named(inner, width, held):
    cc = width - 1
    out = _table(f'<table id="x" aria-colcount="{cc}">{inner}</table>')
    assert len(out) == 1, out
    assert out[0].startswith(f"this row's cells cover {width} columns ({held} of them held by a cell from a row above")


def test_a_grid_of_divs_is_left_to_the_old_rule():
    # HTML's table model places <td>/<th> in a <table>; an ARIA grid's aria-rowspan isn't laid out
    html = ('<div role="grid" id="x" aria-colcount="2"><div role="row"><div role="gridcell" aria-rowspan="2">a</div>'
            '<div role="gridcell">b</div></div><div role="row"><div role="gridcell">c</div>'
            '<div role="gridcell">d</div></div></div>')
    assert _table(html) == []
    assert ar.row_widths(_el(html), ar.table_parts(_el(html))) == {}


def test_rows_not_placed_by_the_table_model_are_skipped():
    # a <tr> inside a plain <div> in the table isn't where HTML would put it
    assert _widths('<div><tr><td rowspan="2">a</td></tr></div><tr><td>b</td></tr>') == [None, 1]


def test_a_cell_with_another_role_still_takes_its_columns():
    # a browser lays a <td role="none"> out like any other; it just isn't counted as a cell
    assert _widths('<tr><td role="none" rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>') == [1, 2]


def test_a_cell_with_another_role_still_pushes_the_others_along():
    # Chromium lays this out with s in the 3rd column (checked once by hand with the recorder's
    # measuring script), so c's colspan doesn't run into s and row 2 covers 3 columns
    inner = '<tr><td role="none">n</td><td>a</td><td rowspan="2">s</td></tr><tr><td colspan="2">c</td></tr>'
    assert _widths(inner) == [2, 3]
    assert len(_table(f'<table id="x" aria-colcount="2">{inner}</table>')) == 1


def test_a_hidden_cell_inside_a_row_holds_nothing():
    assert _widths('<tr><td rowspan="2" hidden>a</td><td>b</td></tr><tr><td>c</td></tr>') == [1, 1]


def test_a_table_inside_a_cell_keeps_its_own_rows():
    html = ('<table id="x" aria-colcount="2"><tr><td rowspan="2">a</td><td><table aria-colcount="1"><tr><td>i</td>'
            '</tr></table></td></tr><tr><td>c</td></tr></table>')
    assert _table(html) == []


def test_a_row_widened_by_a_span_and_a_row_number_is_named_once():
    html = ('<table id="x" aria-colcount="2"><tr><td rowspan="2">a</td><td>b</td></tr>'
            '<tr aria-colindex="2"><td>c</td><td>d</td></tr></table>')
    out = _table(html)
    assert sum("columns" in o and "aria-colcount=2" in o for o in out) == 1, out


# ------------------------------------------------------------------ the column-number rule

@pytest.mark.parametrize("inner, said, reach", [
    ('<td>a</td><td aria-colindex="1">b</td>', 1, 1),
    ('<td aria-colindex="1" colspan="2">a</td><td aria-colindex="2">b</td>', 2, 2),
    ('<td colspan="3">a</td><td aria-colindex="3">b</td>', 3, 3),
    ('<td aria-colindex="5" colspan="2">a</td><td aria-colindex="6">b</td>', 6, 6),
    ('<td>a</td><td>b</td><td aria-colindex="2">c</td>', 2, 2),
])
def test_a_number_left_of_where_the_cell_sits_fails(inner, said, reach):
    out = _table(f'<table id="x"><tr>{inner}</tr></table>')
    assert out == [f"aria-colindex={said} is left of where this cell sits: the cells before it in this row, with "
                   f"their spans, already reach column {reach}, so Chromium hands screen readers {reach + 1} "
                   "instead (renumber the cells, or leave this number out)"]


def test_one_wrong_number_is_named_once():
    # Chromium moves c to column 3 because b was moved to 2, but fixing b fixes both
    out = _table('<table id="x"><tr><td>a</td><td aria-colindex="1">b</td><td aria-colindex="2">c</td></tr></table>')
    assert len(out) == 1 and out[0].startswith("aria-colindex=1 is left of where this cell sits")


def test_the_number_chromium_hands_on_counts_cells_already_named():
    # d is named against a and c (column 2 reached); Chromium, having moved b, hands on 4
    out = _table('<table id="x"><tr><td>a</td><td aria-colindex="1">b</td><td>c</td><td aria-colindex="2">d</td>'
                 '</tr></table>')
    assert len(out) == 2
    assert out[1] == ("aria-colindex=2 is left of where this cell sits: the cells before it in this row, with their "
                      "spans, already reach column 2, so Chromium hands screen readers 4 instead (renumber the cells, "
                      "or leave this number out)")


def test_the_row_number_counts_for_its_first_cell():
    # Chromium gives a row's first cell the row's aria-colindex when the cell has none
    assert len(_table('<table id="x"><tr aria-colindex="4"><td>a</td><td aria-colindex="4">b</td></tr></table>')) == 1
    assert _table('<table id="x"><tr aria-colindex="4"><td>a</td><td aria-colindex="5">b</td></tr></table>') == []


def test_an_aria_grid_is_checked_too():
    html = ('<div role="grid" id="x"><div role="row"><div role="gridcell" aria-colindex="2" aria-colspan="2">a</div>'
            '<div role="gridcell" aria-colindex="3">b</div></div></div>')
    out = _table(html)
    assert len(out) == 1 and out[0].startswith("aria-colindex=3 is left of where this cell sits")


@pytest.mark.parametrize("inner", [
    '<td aria-colindex="1">a</td><td aria-colindex="2">b</td>',
    '<td aria-colindex="1" colspan="2">a</td><td aria-colindex="3">b</td>',
    '<td>a</td><td aria-colindex="2">b</td>',
    '<td>a</td><td aria-colindex="9">b</td>',              # columns left out in between: fine
    '<td aria-colindex="3">a</td><td>b</td><td aria-colindex="5">c</td>',
    '<td aria-hidden="true">a</td><td aria-colindex="1">b</td>',   # a hidden cell isn't counted
    '<td hidden>a</td><td aria-colindex="1">b</td>',
    '<td aria-colindex="1">a</td>',
])
def test_numbers_that_fit_pass(inner):
    assert _table(f'<table id="x"><tr>{inner}</tr></table>') == []


@pytest.mark.parametrize("inner, starts", [
    ('<td aria-colindex="3">a</td><td aria-colindex="2">b</td>', "aria-colindex=2 comes after a cell"),
    ('<td aria-colindex="3">a</td><td aria-colindex="3">b</td>', "aria-colindex=3 comes after a cell"),
])
def test_the_going_up_rule_is_not_repeated(inner, starts):
    out = _table(f'<table id="x"><tr>{inner}</tr></table>')
    assert len(out) == 1 and out[0].startswith(starts)


def test_the_before_the_row_rule_is_not_repeated():
    out = _table('<table id="x"><tr aria-colindex="3"><td>a</td><td aria-colindex="2">b</td></tr></table>')
    assert len(out) == 1 and "is before its row's aria-colindex=3" in out[0]


def test_a_number_past_the_count_is_not_repeated():
    out = _table('<table id="x" aria-colcount="2"><tr><td colspan="5">a</td><td aria-colindex="3">b</td></tr></table>')
    assert not any("left of where this cell sits" in o for o in out), out


def test_a_hidden_numbered_cell_is_not_judged_by_where_it_sits():
    assert _table('<table id="x"><tr><td>a</td><td aria-colindex="1" aria-hidden="true">b</td></tr></table>') == []


# ------------------------------------------------------------------ the real site, and a11y_check

def test_every_real_page_still_has_no_table_problem():
    pages = list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        assert [x for n in nodes for x in ar.table_problems(n)] == [], p.name


BREAKS = {
    "rowspan holds a column": (ROWSPAN_BREAK.replace(' id="x"', ""), "1 of them held by a cell from a row above"),
    "rowspan=0 to the group's end": ('<table aria-colcount="2"><tbody><tr><th rowspan="0">a</th><td>b</td></tr><tr><td>c'
                                     '</td></tr><tr><td>d</td><td>e</td></tr></tbody></table>', "cover 3 columns"),
    "a wide rowspan above": ('<table aria-colcount="3"><tr><th rowspan="3" colspan="2">a</th><td>b</td></tr><tr><td>c'
                             '</td></tr><tr><td>d</td><td>e</td></tr></table>', "2 of them held"),
    "a number left of an unnumbered cell": ('<table><tr><td>a</td><td aria-colindex="1">b</td></tr></table>',
                                            "aria-colindex=1 is left of where this cell sits"),
    "a number inside a colspan": ('<table><tr><td aria-colindex="1" colspan="2">a</td><td aria-colindex="2">b</td>'
                                  '</tr></table>', "Chromium hands screen readers 3 instead"),
    "the row's number repeated": ('<table><tr aria-colindex="4"><td>a</td><td aria-colindex="4">b</td></tr></table>',
                                  "already reach column 4"),
    "a grid's aria-colspan": ('<div role="grid"><div role="row"><div role="gridcell" aria-colindex="2" aria-colspan="2">'
                              'a</div><div role="gridcell" aria-colindex="3">b</div></div></div>',
                              "aria-colindex=3 is left of where this cell sits"),
}


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("rowspan") / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    assert ac.check_site(root)["ok"]
    return root


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_a11y_check_fails_each_break(site_copy, name):
    snippet, expect = BREAKS[name]
    p = site_copy / "mine.html"
    original = p.read_text("utf-8")
    assert original.count('<main id="main">') == 1
    p.write_text(original.replace('<main id="main">', '<main id="main">' + snippet, 1), "utf-8")
    try:
        result = ac.check_site(site_copy)
        fails = [c["detail"] for c in result["checks"]
                 if c["status"] == "fail" and c["name"] == "aria" and c["page"] == "mine.html"]
        assert len(fails) == 1 and expect in fails[0], fails
        assert not result["ok"]
    finally:
        p.write_text(original, "utf-8")


# ------------------------------------------------------------------ robustness

def test_odd_strings_do_not_crash():
    rnd = random.Random(20261228)
    pieces = ['<table', '<tr', '<td', '<th', '<tbody', '<thead', '<tfoot', ' role="grid"', ' role="row"',
              ' role="gridcell"', ' aria-colcount="', ' aria-colindex="', ' colspan="', ' rowspan="', ' hidden',
              ' aria-hidden="true"', '-1', '0', '1', '3', '9' * 30, 'x', '"', '>', '</table>', '</tr>', '</td>',
              '</tbody>', 'a']
    for _ in range(2000):
        html = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 40)))
        for line in ar.check_nodes(_nodes(html)):
            assert isinstance(line, str)


def test_huge_spans_do_not_crash_or_take_long():
    nines = "9" * 400
    html = (f'<table id="x" aria-colcount="{nines}"><tr><td rowspan="{nines}" colspan="{nines}" aria-colindex="{nines}">'
            f'a</td><td aria-colindex="1">b</td></tr><tr><td>c</td></tr></table>')
    assert all(isinstance(o, str) for o in _table(html))
    rows = "".join(f'<tr><td rowspan="0" colspan="1000">a</td><td>b</td></tr>' for _ in range(300))
    start = time.monotonic()
    out = _table(f'<table id="x" aria-colcount="5">{rows}</table>')
    assert time.monotonic() - start < 10
    assert len(out) == 300


def test_many_rows_are_quick():
    rows = "".join('<tr><td rowspan="3">a</td><td>b</td><td aria-colindex="3">c</td></tr>' for _ in range(3000))
    start = time.monotonic()
    _table(f'<table id="x" aria-colcount="9">{rows}</table>')
    assert time.monotonic() - start < 10
