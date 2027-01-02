"""Tests for `aria-v4`: a table's, grid's or treegrid's row and column numbers against its own
counts (`aria-rowcount`/`aria-colcount` against `aria-rowindex`/`aria-colindex` and the rows
and cells really on the page), and `a11y_check` failing a page whose numbers can't all be true.

axe-core 4.14.1 has no rule for any of these: the seven breaks below were loaded into
Chromium 159 with axe-core and none was called a violation (see the 0.5.302 BUILD-LOG entry)."""
from __future__ import annotations

import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _el(html: str, eid: str = "x"):
    return next(n for n in _nodes(html) if n.get("id") == eid)


def _table(html: str, eid: str = "x") -> list[str]:
    return [why for _m, why in ar.table_problems(_el(html, eid))]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _aria(root: Path, page: str = "mine.html", status: str = "fail", result: dict | None = None) -> list[str]:
    result = result or ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == status and c["name"] == "aria" and c["page"] == page]


# ------------------------------------------------------------------ the real site

def _pages() -> list[Path]:
    return list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]


def test_every_real_page_has_no_table_number_problem():
    pages = _pages()
    assert len(pages) >= 12
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        assert [x for n in nodes for x in ar.table_problems(n)] == [], p.name


def test_the_real_tables_are_read():
    # the site's own tables (litepaper, tokenomics, meme lab) are found, rows and cells too,
    # so the check really walks them rather than passing for want of anything to look at
    seen = 0
    for p in _pages():
        for n in list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]:
            if n.tag == "table" and ar.resolved_role(n) == "table":
                rows = ar.table_parts(n)
                assert rows and all(cells for _r, cells in rows), p.name
                seen += 1
    assert seen >= 3


def test_real_site_still_passes():
    result = ac.check_site(REPO)
    assert result["ok"]
    assert not [c for c in result["checks"] if c["name"] == "aria" and c["status"] == "fail"]


# ------------------------------------------------------------------ breaks on a copy of the site

BREAKS = {
    "row count below the rows there": (
        '<table aria-rowcount="1"><tr><th>Rig</th></tr><tr><td>RX 470</td></tr></table>',
        "<table> says aria-rowcount=1, but 2 rows are on the page"),
    "row number past the row count": (
        '<div role="grid" aria-label="Jobs" aria-rowcount="3"><div role="row" aria-rowindex="7">'
        '<div role="gridcell">x</div></div></div>',
        "aria-rowindex=7 is past the end of its role=\"grid\"'s aria-rowcount=3"),
    "row numbers going down": (
        '<div role="table" aria-label="Jobs" aria-rowcount="-1"><div role="row" aria-rowindex="4">'
        '<div role="cell">a</div></div><div role="row" aria-rowindex="2"><div role="cell">b</div></div></div>',
        "aria-rowindex=2 comes after a row with aria-rowindex=4"),
    "column number past the column count": (
        '<div role="grid" aria-label="Jobs" aria-colcount="2"><div role="row">'
        '<div role="gridcell" aria-colindex="9">x</div></div></div>',
        "aria-colindex=9 is past the end of its role=\"grid\"'s aria-colcount=2"),
    "a span running past the column count": (
        '<table aria-colcount="3"><tr><td aria-colindex="2" colspan="3">x</td></tr></table>',
        "aria-colindex=2 with a span of 3 reaches column 4, past its <table>'s aria-colcount=3"),
    "column numbers repeating": (
        '<table><tr><td aria-colindex="3">a</td><td aria-colindex="3">b</td></tr></table>',
        "aria-colindex=3 comes after a cell with aria-colindex=3 in the same row"),
    "a row wider than the column count": (
        '<table aria-colcount="2"><tr><td>a</td><td>b</td><td>c</td></tr></table>',
        "this row's cells cover 3 columns, but its <table> says aria-colcount=2"),
}
GOOD = [
    # a big table shown a window at a time: the counts are the full table's
    '<div role="grid" aria-label="Jobs" aria-rowcount="500" aria-colcount="6"><div role="rowgroup">'
    '<div role="row" aria-rowindex="1"><div role="columnheader" aria-colindex="1">A</div>'
    '<div role="columnheader" aria-colindex="6">F</div></div></div><div role="row" aria-rowindex="250">'
    '<div role="gridcell" aria-colindex="1">x</div><div role="gridcell" aria-colindex="5" aria-colspan="2">y</div>'
    '</div></div>',
    '<table aria-rowcount="2" aria-colcount="2"><tr><th>A</th><th>B</th></tr><tr><td colspan="2">x</td></tr></table>',
    '<table aria-rowcount="-1" aria-colcount="-1"><tr><td>a</td><td>b</td><td>c</td></tr><tr><td>d</td></tr></table>',
    '<table aria-rowcount="1"><tr><td>a</td></tr><tr hidden><td>filtered out</td></tr></table>',
    '<table><tr aria-rowindex="1"><td>a</td></tr><tr aria-rowindex="9"><td>b</td></tr></table>',
    '<table aria-rowcount="1"><tr><td><table aria-rowcount="2"><tr><td>a</td></tr><tr><td>b</td></tr></table>'
    '</td></tr></table>',  # a table inside a cell keeps its own rows
    '<div role="treegrid" aria-label="Files" aria-rowcount="40"><div role="row" aria-rowindex="1" aria-level="1">'
    '<div role="gridcell">src</div></div><div role="row" aria-rowindex="2" aria-level="2"><div role="gridcell">app'
    '</div></div></div>',
    '<table aria-colcount="4"><tr><td colspan="2">a</td><td aria-colindex="3" colspan="2">b</td></tr></table>',
]


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("table") / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    assert ac.check_site(root)["ok"]  # the untouched copy passes first
    return root


def _with(site_copy: Path, snippet: str, page: str = "mine.html"):
    p = site_copy / page
    original = p.read_text("utf-8")
    assert original.count('<main id="main">') == 1
    p.write_text(original.replace('<main id="main">', '<main id="main">' + snippet, 1), "utf-8")
    return p, original


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_each_break_fails_for_its_own_reason(site_copy, name):
    snippet, expect = BREAKS[name]
    p, original = _with(site_copy, snippet)
    try:
        result = ac.check_site(site_copy)
        fails = _aria(site_copy, result=result)
        assert any(expect in f for f in fails), (name, fails)
        assert len(fails) == 1, fails  # the number, and nothing else, is what's wrong
        assert not result["ok"]
    finally:
        p.write_text(original, "utf-8")


@pytest.mark.parametrize("i", range(len(GOOD)))
def test_good_tables_pass(site_copy, i):
    p, original = _with(site_copy, GOOD[i])
    try:
        result = ac.check_site(site_copy)
        assert _aria(site_copy, result=result) == [], GOOD[i]
        assert result["ok"]
    finally:
        p.write_text(original, "utf-8")


def test_a_break_on_the_owner_page_is_a_note(site_copy):
    p = site_copy / "index.html"
    original = p.read_text("utf-8")
    try:
        p.write_text(original.replace("<main", BREAKS["row count below the rows there"][0] + "<main", 1), "utf-8")
        result = ac.check_site(site_copy)
        assert result["ok"]
        assert any("aria-rowcount=1, but 2 rows" in d for d in _aria(site_copy, "index.html", "note", result))
    finally:
        p.write_text(original, "utf-8")


def test_command_exit_codes(tmp_path):
    good, bad = tmp_path / "good.html", tmp_path / "bad.html"
    good.write_text(GOOD[1], "utf-8")
    bad.write_text(BREAKS["row number past the row count"][0], "utf-8")
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.aria_check", *a], cwd=PROTO,
                                    capture_output=True, text=True, timeout=60)
    assert run(str(good)).returncode == 0
    r = run(str(good), str(bad))
    assert r.returncode == 1 and "aria-rowindex=7 is past the end" in r.stdout
    assert "aria-v4" in run("--help").stdout


# ------------------------------------------------------------------ the rules one at a time

def test_the_message_names_the_row_or_cell_not_the_table():
    out = _all('<div role="grid" aria-label="g" aria-colcount="1"><div role="row">'
               '<div role="gridcell" id="c9" aria-colindex="9">x</div></div></div>')
    assert out == ["<div id='c9'>: aria-colindex=9 is past the end of its role=\"grid\"'s aria-colcount=1, "
                   "so the cell and the table can't both be right"]


@pytest.mark.parametrize("count", ["-1", None, "abc", " 3", "1e3", ""])
def test_no_known_count_no_count_rule(count):
    attr = "" if count is None else f' aria-rowcount="{count}" aria-colcount="{count}"'
    html = (f'<table id="x"{attr}><tr aria-rowindex="70"><td aria-colindex="40">a</td><td>b</td></tr>'
            '<tr><td>c</td></tr></table>')
    assert _table(html) == []


def test_count_equal_to_what_is_there_passes():
    assert _table('<table id="x" aria-rowcount="2" aria-colcount="2"><tr><td>a</td><td>b</td></tr>'
                  '<tr aria-rowindex="2"><td aria-colindex="2">c</td></tr></table>') == []


def test_zero_rows_counted_with_rows_there_fails():
    assert "aria-rowcount=0, but 1 rows" in " ".join(_table('<table id="x" aria-rowcount="0"><tr><td>a</td></tr></table>'))


def test_rows_through_plain_elements_rowgroups_and_groups():
    html = ('<div role="table" id="x" aria-label="t" aria-rowcount="2"><div><div role="rowgroup">'
            '<div role="group"><div role="row"><div role="cell">a</div></div></div>'
            '<div role="row"><div role="cell">b</div></div><div role="row"><div role="cell">c</div></div>'
            '</div></div></div>')
    assert len(ar.table_parts(_el(html))) == 3
    assert "but 3 rows are on the page" in _table(html)[0]


def test_native_thead_tbody_tfoot_rows():
    html = ('<table id="x" aria-rowcount="2"><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr>'
            '</tbody><tfoot><tr><td>2</td></tr></tfoot></table>')
    assert "but 3 rows are on the page" in _table(html)[0]


def test_rows_under_another_role_are_not_this_tables():
    html = ('<div role="grid" id="x" aria-label="g" aria-rowcount="1"><div role="row"><div role="gridcell">a'
            '</div></div><div role="region" aria-label="r"><div role="row"><div role="gridcell">b</div></div></div>'
            '</div>')
    assert len(ar.table_parts(_el(html))) == 1


def test_a_presentational_table_has_no_rows_to_check():
    html = '<table id="x" role="none"><tr aria-rowindex="5"><td>a</td></tr><tr aria-rowindex="1"><td>b</td></tr></table>'
    assert ar.table_problems(_el(html)) == []


def test_hidden_rows_and_cells_not_counted_but_their_numbers_are():
    html = ('<table id="x" aria-rowcount="1" aria-colcount="1"><tr><td>a</td><td style="display:none">b</td></tr>'
            '<tr aria-hidden="true"><td>c</td><td>d</td></tr><tr hidden aria-rowindex="9"><td>e</td></tr></table>')
    out = _table(html)
    assert out == ["aria-rowindex=9 is past the end of its <table>'s aria-rowcount=1, so the row and the table "
                   "can't both be right"]


def test_cell_row_number_past_the_row_count():
    out = _table('<div role="grid" id="x" aria-label="g" aria-rowcount="2"><div role="row">'
                 '<div role="gridcell" aria-rowindex="3">a</div></div></div>')
    assert out == ["aria-rowindex=3 is past the end of its role=\"grid\"'s aria-rowcount=2"]


def test_each_row_out_of_order_is_named_against_the_highest_so_far():
    html = ('<table id="x"><tr aria-rowindex="5"><td>a</td></tr><tr aria-rowindex="3"><td>b</td></tr>'
            '<tr aria-rowindex="4"><td>c</td></tr><tr><td>no number</td></tr><tr aria-rowindex="6"><td>d</td></tr></table>')
    out = _table(html)
    assert out == ["aria-rowindex=3 comes after a row with aria-rowindex=5; row numbers must go up down the "
                   "table (a screen reader reads them in page order)",
                   "aria-rowindex=4 comes after a row with aria-rowindex=5; row numbers must go up down the "
                   "table (a screen reader reads them in page order)"]


def test_column_order_restarts_on_each_row():
    html = ('<table id="x"><tr><td aria-colindex="1">a</td><td aria-colindex="2">b</td></tr>'
            '<tr><td aria-colindex="1">c</td><td aria-colindex="2">d</td></tr></table>')
    assert _table(html) == []


@pytest.mark.parametrize("colspan,width", [("2", 3), ("0", 2), ("abc", 2), (" +2", 3), ("2.9", 3),
                                           ("5000", 1001), ("-3", 2)])
def test_native_colspan_read_the_way_html_does(colspan, width):
    html = f'<table id="x" aria-colcount="1"><tr><td colspan="{colspan}">a</td><td>b</td></tr></table>'
    assert f"cover {width} columns" in _table(html)[0]


def test_colspan_wins_over_aria_colspan_on_a_td():
    # aria-v5: ARIA 1.2 says browsers MUST ignore aria-colspan on a native table cell (this was
    # the other way round in aria-v4); the width counted is the HTML one, and the mismatch is named
    html = '<table id="x" aria-colcount="3"><tr><td colspan="9" aria-colspan="2">a</td><td>b</td></tr></table>'
    out = _table(html)
    assert any("cover 10 columns" in o for o in out)
    assert any(o.startswith("aria-colspan=2 on a <td> is ignored") for o in out)


def test_a_nested_table_is_checked_once_on_its_own():
    html = ('<table aria-rowcount="1"><tr><td><table id="in" aria-rowcount="1"><tr><td>a</td></tr><tr><td>b</td>'
            '</tr></table></td></tr></table>')
    out = _all(html)
    assert out == ["<table id='in'>: <table> says aria-rowcount=1, but 2 rows are on the page; the count is the full "
                   "table's, so it can't be smaller than the rows already there (write the full count, or -1 if "
                   "it isn't known)"]


def test_only_tables_are_read():
    for role in ("list", "listbox", "rowgroup", "row", "region"):
        assert ar.table_problems(_el(f'<div id="x" role="{role}" aria-rowcount="0"><div role="row">'
                                     '<div role="cell">a</div></div></div>')) == []


def test_role_written_in_capitals_still_a_grid():
    out = _table('<div id="x" role="GRID" aria-label="g" aria-rowcount="0"><div role="row"><div role="gridcell">a'
                 '</div></div></div>')
    assert out and "aria-rowcount=0" in out[0]


def test_aria_owns_rows_are_not_followed_yet():
    # written down as a limit: a row moved into a grid by aria-owns isn't counted
    html = ('<div role="grid" id="x" aria-label="g" aria-rowcount="1" aria-owns="r2"><div role="row">'
            '<div role="gridcell">a</div></div></div><div role="row" id="r2"><div role="gridcell">b</div></div>')
    assert len(ar.table_parts(_el(html))) == 1


# ------------------------------------------------------------------ robustness

def test_a_twenty_thousand_row_table_is_quick():
    rows = "".join(f'<tr aria-rowindex="{i + 1}"><td aria-colindex="1">{i}</td><td>x</td></tr>' for i in range(20000))
    nodes = _nodes(f'<table aria-rowcount="20000" aria-colcount="2">{rows}</table>')
    t = time.monotonic()
    assert ar.check_nodes(nodes) == []
    assert time.monotonic() - t < 10


def test_huge_numbers_do_not_crash():
    nine = "9" * 400
    out = _table(f'<table id="x" aria-rowcount="{nine}" aria-colcount="1"><tr aria-rowindex="{nine}">'
                 f'<td aria-colindex="{nine}">a</td></tr></table>')
    assert all(isinstance(x, str) for x in out)


def test_odd_strings_do_not_crash():
    rnd = random.Random(20261227)
    pieces = ['<table', '<tr', '<td', '<th', ' role="grid"', ' role="row"', ' role="gridcell"', ' role="none"',
              ' aria-rowcount="', ' aria-colcount="', ' aria-rowindex="', ' aria-colindex="', ' colspan="',
              ' aria-colspan="', '-1', '0', '3', '9', 'x', '"', '>', '</table>', '</tr>', '</td>', 'a', ' hidden']
    for _ in range(2000):
        html = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 40)))
        for line in ar.check_nodes(_nodes(html)):
            assert isinstance(line, str)


def test_standard_library_only():
    src = (PROTO / "app" / "aria_check.py").read_text("utf-8")
    imports = {l.split()[1].split(".")[0] for l in src.splitlines() if l.startswith(("import ", "from "))}
    assert imports <= {"__future__", "argparse", "collections", "difflib", "re", "sys", "pathlib", "app"}


# ------------------------------------------------------------------ added after deliberate breaks slipped through

def test_two_rows_with_the_same_number_fail():
    out = _table('<table id="x"><tr aria-rowindex="3"><td>a</td></tr><tr aria-rowindex="3"><td>b</td></tr></table>')
    assert out == ["aria-rowindex=3 comes after a row with aria-rowindex=3; row numbers must go up down the "
                   "table (a screen reader reads them in page order)"]


def test_each_cell_out_of_order_is_named_against_the_highest_so_far():
    out = _table('<table id="x"><tr><td aria-colindex="5">a</td><td aria-colindex="3">b</td>'
                 '<td aria-colindex="4">c</td><td aria-colindex="6">d</td></tr></table>')
    assert [o.split(";")[0] for o in out] == [
        "aria-colindex=3 comes after a cell with aria-colindex=5 in the same row",
        "aria-colindex=4 comes after a cell with aria-colindex=5 in the same row"]


def test_a_grid_straight_inside_a_grid_keeps_its_own_rows():
    html = ('<div role="grid" id="x" aria-label="g" aria-rowcount="1"><div role="row"><div role="gridcell">a</div>'
            '</div><div role="grid" aria-label="inner"><div role="row"><div role="gridcell">b</div></div>'
            '<div role="row"><div role="gridcell">c</div></div></div></div>')
    assert len(ar.table_parts(_el(html))) == 1
    assert _table(html) == []


def test_cells_inside_a_group_in_a_row_are_read():
    html = ('<div role="grid" id="x" aria-label="g" aria-colcount="1"><div role="row"><div role="group">'
            '<div role="gridcell">a</div><div role="gridcell">b</div></div></div></div>')
    (_row, cells), = ar.table_parts(_el(html))
    assert len(cells) == 2
    assert "cover 2 columns" in _table(html)[0]
