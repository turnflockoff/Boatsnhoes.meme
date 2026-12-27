"""Tests for `aria-v5`: what a re-read of WAI-ARIA 1.2 (W3C Recommendation, 6 June 2023,
section 6.7) showed `aria-v4` had missed or had the wrong way round:

  * on a `<td>`/`<th>` browsers "MUST ignore the value of aria-colspan" (and `aria-rowspan`) and
    use the HTML attribute, so spans are read that way, and an ARIA span that disagrees is named;
  * a cell's `aria-rowindex` is its row's ("a cell ... which spans multiple rows" takes "the start
    of the span", which is the row holding it);
  * `aria-colindex` on a row, which 1.2 allows only "if there are no cells which span more than one
    row or column": not past `aria-colcount`, its cells not running past it, no cell numbered
    before it, and no spanning cell in that row.

See the 0.5.303 BUILD-LOG entry for the spec quotes and the deliberate breaks."""
from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

REPO = Path(__file__).resolve().parents[2]


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _el(html: str, eid: str = "x"):
    return next(n for n in _nodes(html) if n.get("id") == eid)


def _table(html: str, eid: str = "x") -> list[str]:
    return [why for _m, why in ar.table_problems(_el(html, eid))]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


# ------------------------------------------------------------------ native spans win

def test_aria_colspan_disagreeing_with_colspan_is_named():
    out = _table('<table id="x"><tr><td colspan="2" aria-colspan="3">a</td></tr></table>')
    assert out == ['aria-colspan=3 on a <td> is ignored (ARIA 1.2: browsers use the HTML attribute on a native '
                   'table cell), and this cell has colspan=2; a screen reader is told 2, so write colspan="3" '
                   'instead']


def test_aria_colspan_with_no_colspan_says_one():
    out = _table('<table id="x"><tr><td aria-colspan="2">a</td></tr></table>')
    assert len(out) == 1 and "this cell has no colspan, so 1; a screen reader is told 1" in out[0]


def test_aria_rowspan_disagreeing_with_rowspan_is_named_on_a_th():
    out = _table('<table id="x"><tr><th rowspan="2" aria-rowspan="4">a</th></tr><tr><td>b</td></tr></table>')
    assert len(out) == 1 and out[0].startswith("aria-rowspan=4 on a <th> is ignored")
    assert 'write rowspan="4" instead' in out[0]


@pytest.mark.parametrize("cell", [
    '<td colspan="2" aria-colspan="2">a</td>',      # saying the same thing twice is harmless
    '<td aria-colspan="1">a</td>',                  # 1 is what a missing colspan means
    '<td rowspan="0" aria-rowspan="0">a</td>',      # 0 = the rest of the row group, both ways
    '<td aria-rowspan="1">a</td>',
    '<td colspan="02" aria-colspan="2">a</td>',     # HTML reads the digits, "02" is 2
    '<td colspan="5000" aria-colspan="1000">a</td>',  # HTML stops colspan at 1000
    '<td rowspan="70000" aria-rowspan="65534">a</td>',  # and rowspan at 65534
    '<td rowspan="abc">a</td>',
])
def test_matching_spans_pass(cell):
    assert _table(f'<table id="x"><tr>{cell}</tr></table>') == []


def test_a_bad_aria_span_is_left_to_aria_v1():
    # aria-colspan="0" isn't a value aria-colspan takes; aria-v1 names it, aria-v5 doesn't repeat it
    assert _table('<table id="x"><tr><td aria-colspan="0">a</td></tr></table>') == []
    assert any("aria-colspan" in o for o in _all('<table><tr><td aria-colspan="0">a</td></tr></table>'))


def test_the_width_is_counted_the_html_way():
    # colspan=1 with aria-colspan=5 is one column to a browser: no width failure, just the span note
    out = _table('<table id="x" aria-colcount="2"><tr><td colspan="1" aria-colspan="5">a</td><td>b</td></tr></table>')
    assert len(out) == 1 and out[0].startswith("aria-colspan=5 on a <td> is ignored")


def test_a_span_past_the_count_is_read_from_colspan():
    out = _table('<table id="x" aria-colcount="3"><tr><td aria-colindex="2" colspan="3" aria-colspan="1">a</td>'
                 '</tr></table>')
    assert any("with a span of 3 reaches column 4" in o for o in out)


def test_aria_spans_still_count_on_aria_cells():
    out = _table('<div role="grid" id="x" aria-label="g" aria-colcount="2"><div role="row">'
                 '<div role="gridcell" aria-colspan="3">a</div></div></div>')
    assert out and "cover 3 columns" in out[0]
    assert _table('<div role="grid" id="x" aria-label="g"><div role="row"><div role="gridcell" aria-colspan="3">a'
                  '</div></div></div>') == []  # no <td>, so nothing is ignored


def test_a_td_given_a_gridcell_role_is_still_a_native_cell():
    out = _table('<table id="x" role="grid" aria-label="g"><tr><td role="gridcell" aria-colspan="2">a</td></tr>'
                 '</table>')
    assert len(out) == 1 and "on a <td> is ignored" in out[0]


# ------------------------------------------------------------------ a cell's row number is its row's

def test_a_cell_numbered_in_another_row_fails():
    out = _table('<table id="x"><tr aria-rowindex="5"><td aria-rowindex="6">a</td></tr></table>')
    assert out == ["aria-rowindex=6 on a cell in a row with aria-rowindex=5; a cell starts in the row that holds "
                   "it (ARIA 1.2: a cell spanning rows takes the number where its span starts), so the two must "
                   "be the same"]


@pytest.mark.parametrize("html", [
    '<table id="x"><tr aria-rowindex="5"><td aria-rowindex="5">a</td><td>b</td></tr></table>',
    '<table id="x"><tr><td aria-rowindex="5">a</td></tr></table>',  # the row has none: nothing to compare
    '<table id="x"><tr aria-rowindex="5"><td aria-rowindex="five">a</td></tr></table>',  # aria-v1's to name
])
def test_cell_and_row_numbers_that_agree_pass(html):
    assert _table(html) == []


def test_a_cell_numbered_above_its_row_fails_too():
    # added after a deliberate break (comparing with > instead of !=) slipped through
    out = _table('<table id="x"><tr aria-rowindex="5"><td aria-rowindex="4">a</td></tr></table>')
    assert len(out) == 1 and out[0].startswith("aria-rowindex=4 on a cell in a row with aria-rowindex=5")


def test_a_cell_past_the_count_is_named_once():
    out = _table('<table id="x" aria-rowcount="3"><tr aria-rowindex="2"><td aria-rowindex="9">a</td></tr></table>')
    assert len(out) == 1 and "past the end" in out[0]


# ------------------------------------------------------------------ aria-colindex on a row

def test_a_row_numbered_from_a_column_passes():
    assert _table('<div role="grid" id="x" aria-label="g" aria-colcount="10"><div role="row" aria-colindex="4">'
                  '<div role="gridcell">a</div><div role="gridcell">b</div></div></div>') == []


def test_a_row_number_past_the_column_count_fails():
    out = _table('<table id="x" aria-colcount="3"><tr aria-colindex="5"><td>a</td></tr></table>')
    assert out == ["aria-colindex=5 on this row is past the end of its <table>'s aria-colcount=3, so the row and "
                   "the table can't both be right"]


def test_a_row_whose_cells_run_past_the_count_fails():
    out = _table('<table id="x" aria-colcount="4"><tr aria-colindex="3"><td>a</td><td>b</td><td>c</td></tr></table>')
    assert out == ["this row's aria-colindex=3 puts its cells in columns 3 to 5, past its <table>'s aria-colcount=4"]


def test_a_too_wide_row_is_named_once():
    out = _table('<table id="x" aria-colcount="2"><tr aria-colindex="1"><td>a</td><td>b</td><td>c</td></tr></table>')
    assert len(out) == 1 and "cover 3 columns" in out[0]


def test_cells_numbered_themselves_are_judged_on_their_own():
    # when the cells carry aria-colindex, the row's start doesn't add up their widths
    assert _table('<table id="x" aria-colcount="4"><tr aria-colindex="3"><td aria-colindex="3">a</td>'
                  '<td aria-colindex="4">b</td></tr></table>') == []


def test_partly_numbered_cells_still_run_past_the_count():
    # added after a deliberate break: a row numbered from column 3 whose first cell says 3 and
    # whose next two have no number of their own reaches column 5 of 4
    out = _table('<table id="x" aria-colcount="4"><tr aria-colindex="3"><td aria-colindex="3">a</td><td>b</td>'
                 '<td>c</td></tr></table>')
    assert out == ["this row's aria-colindex=3 puts its cells in columns 3 to 5, past its <table>'s aria-colcount=4"]


def test_a_cell_numbered_before_its_row_fails():
    out = _table('<table id="x"><tr aria-colindex="4"><td aria-colindex="2">a</td></tr></table>')
    assert out == ["aria-colindex=2 is before its row's aria-colindex=4; the row's number is the column its first "
                   "cell sits in"]


@pytest.mark.parametrize("cell,kind", [('<td colspan="2">a</td>', "column"), ('<td rowspan="2">a</td>', "row"),
                                       ('<td rowspan="0">a</td>', "row"),
                                       ('<div role="cell" aria-colspan="2">a</div>', "column"),
                                       ('<div role="cell" aria-rowspan="3">a</div>', "row")])
def test_a_row_number_with_a_spanning_cell_fails(cell, kind):
    tag = "table" if cell.startswith("<td") else 'div role="table" aria-label="t"'
    row = ("tr", "tr") if cell.startswith("<td") else ('div role="row"', "div")
    end = tag.split()[0]
    out = _table(f'<{tag} id="x"><{row[0]} aria-colindex="2">{cell}</{row[1]}></{end}>')
    assert len(out) == 1 and "aria-colindex is on this row, but its" in out[0]
    assert f"spans more than one {kind}" in out[0]


def test_unknown_column_count_still_checks_the_span_rule():
    out = _table('<table id="x" aria-colcount="-1"><tr aria-colindex="9"><td colspan="2">a</td></tr></table>')
    assert len(out) == 1 and "spans more than one column" in out[0]


def test_hidden_rows_and_cells_are_left_alone():
    assert _table('<table id="x" aria-colcount="2"><tr><td>a</td></tr><tr hidden aria-colindex="9"><td colspan="3">'
                  'b</td></tr></table>') == []
    assert _table('<table id="x" aria-colcount="2"><tr aria-colindex="2"><td>a</td><td hidden colspan="4">b</td>'
                  '</tr></table>') == []


def test_the_message_names_the_row():
    out = _all('<table><tr id="r" aria-colindex="7"><td>a</td></tr></table>'.replace("<table>",
                                                                                      '<table aria-colcount="2">'))
    assert out and out[0].startswith("<tr id='r'>: aria-colindex=7 on this row")


# ------------------------------------------------------------------ the real site, and a11y_check

def test_every_real_page_still_has_no_table_problem():
    pages = list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        assert [x for n in nodes for x in ar.table_problems(n)] == [], p.name


BREAKS = {
    "aria-colspan disagreeing on a td": ('<table><tr><td colspan="2" aria-colspan="3">a</td></tr></table>',
                                         "aria-colspan=3 on a <td> is ignored"),
    "a cell in another row": ('<table><tr aria-rowindex="2"><td aria-rowindex="3">a</td></tr></table>',
                              "aria-rowindex=3 on a cell in a row with aria-rowindex=2"),
    "row aria-colindex with a span": ('<table><tr aria-colindex="2"><td colspan="2">a</td></tr></table>',
                                      "aria-colindex is on this row, but its <td> spans more than one column"),
}


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("span") / "copy"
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
    pieces = ['<table', '<tr', '<td', '<th', ' role="grid"', ' role="row"', ' role="gridcell"', ' role="cell"',
              ' aria-colcount="', ' aria-rowindex="', ' aria-colindex="', ' colspan="', ' rowspan="',
              ' aria-colspan="', ' aria-rowspan="', '-1', '0', '1', '3', '9' * 30, 'x', '"', '>', '</table>',
              '</tr>', '</td>', 'a', ' hidden']
    for _ in range(2000):
        html = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 40)))
        for line in ar.check_nodes(_nodes(html)):
            assert isinstance(line, str)
