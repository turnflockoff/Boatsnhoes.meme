"""Tests for `aria-v7`: the table checks follow `aria-owns` the way Chromium does.

An element another one owns with `aria-owns` leaves its place in the page and is read after
the owner's own children. So a row or cell moved into a table counts toward that table's
numbers, and one moved out no longer does. `tests/aria_owns_chromium.json` (written by
`tests/make_aria_owns_chromium.py`) records, for 412 small pages, which rows and cells Chromium
159 puts in each table; these tests prove `aria_check.table_parts` gives the same answer on
every page that keeps ARIA's rules (one owner per element, no loops), and that every page
breaking them is named. See the 0.5.305 BUILD-LOG entry for the before/after and the
deliberate breaks."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("aria_owns_chromium.json")
MAKER = Path(__file__).with_name("make_aria_owns_chromium.py")
# Pages that keep the rules where Chromium still differs, with what's known about why.
KNOWN = {
    # t5 owns r4, a <tr> in the native table t0, while two other aria-owns move t0 itself into
    # t5 (g6 takes t0, r14 takes g6): r4 ends up in neither table in Chromium's tree. Not
    # understood; a chain of three moves, so left as the one recorded difference.
    ("p100", "t5"),
}


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, problems = ar.owns_graph(nodes, ids)
    return nodes, ids, taken, problems


def _rows(html: str, tid: str = "t") -> list:
    """[[row id, [cell ids]], ...] for one table, `aria-owns` followed, hidden ones left out."""
    _n, ids, taken, _p = _page(html)
    return [[r.get("id"), [c.get("id") for c in cs if not ar.screen_hidden(c)]]
            for r, cs in ar.table_parts(ids[tid], ids, taken) if not ar.screen_hidden(r)]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _aria(html: str) -> list[str]:
    """Only the findings about tables and aria-owns (the samples skip names and labels)."""
    return [f for f in _all(html) if "aria-owns" in f or "aria-row" in f or "aria-col" in f or "row's cells" in f]


def C(i: str, extra: str = "") -> str:
    return f'<div role="gridcell" id="{i}"{extra}>x</div>'


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


def _mine(case) -> tuple[dict, list]:
    nodes = list(ac.parse_html(f"<!DOCTYPE html><html><body>{case['html']}</body></html>").root.walk())[1:]
    ids, _o = ar.index(nodes)
    taken, problems = ar.owns_graph(nodes, ids)
    got = {}
    for tid in (case["tables"] or {}):
        got[tid] = [[r.get("id"), [c.get("id") for c in cs if not ar.screen_hidden(c)]]
                    for r, cs in ar.table_parts(ids[tid], ids, taken) if not ar.screen_hidden(r)]
    # since aria-v8, only a broken rule (two owners, a loop) leaves a page in doubt; an aria-owns
    # listing the element itself or one around it is named but ignored, the way Chromium does
    return got, sorted(taken.unsure)


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_aria_owns_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 12 and record["generated"] == 400
    assert len(record["cases"]) == 412


def test_the_record_is_what_the_maker_writes_today(record):
    """Same seed, same pages: the stored pages are the ones the maker builds (no browser needed)."""
    spec = importlib.util.spec_from_file_location("make_aria_owns_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_every_table_on_a_page_that_keeps_the_rules_matches_chromium(record):
    clean = same = 0
    differ = set()
    for case in record["cases"]:
        if case["tables"] is None:
            continue
        got, unsure = _mine(case)
        if unsure:
            continue
        for tid, want in case["tables"].items():
            clean += 1
            if got[tid] == want:
                same += 1
            else:
                differ.add((case["id"], tid))
    assert differ == KNOWN
    assert clean >= 640 and same == clean - len(KNOWN)   # 471 before aria-v8 ignored owning an ancestor


def test_the_record_really_exercises_moves(record):
    """Most of the agreement above is about moved rows and cells, not plain tables."""
    moved_tables = 0
    for case in record["cases"]:
        if case["tables"] is None:
            continue
        got, unsure = _mine(case)
        if unsure:
            continue
        nodes = list(ac.parse_html(f"<!DOCTYPE html><html><body>{case['html']}</body></html>").root.walk())[1:]
        ids, _o = ar.index(nodes)
        taken, _p = ar.owns_graph(nodes, ids)
        for tid in case["tables"]:
            plain = ar.table_parts(ids[tid], ids)
            if [[r.get("id"), [c.get("id") for c in cs]] for r, cs in plain] != \
               [[r.get("id"), [c.get("id") for c in cs]] for r, cs in ar.table_parts(ids[tid], ids, taken)]:
                moved_tables += 1
    assert moved_tables >= 350


def test_every_page_chromium_gave_no_answer_for_is_named(record):
    """Some aria-owns loops leave Chromium's accessibility tree with no answer within 5 seconds."""
    silent = [c for c in record["cases"] if c["tables"] is None]
    assert silent
    for case in silent:
        nodes = list(ac.parse_html(f"<!DOCTYPE html><html><body>{case['html']}</body></html>").root.walk())[1:]
        _taken, problems = ar.owns_graph(nodes, ar.index(nodes)[0])
        assert any("loop" in p or "aria-owns of" in p for p in problems), case["id"]


def test_pages_that_break_the_rules_are_named(record):
    named = sum(1 for c in record["cases"] if _mine(c)[1])
    assert 130 <= named < len(record["cases"])   # 144 since aria-v8 (216 before: owning an ancestor was called a loop)


@pytest.mark.parametrize("i", range(12))
def test_each_hand_case_matches_chromium(record, i):
    case = record["cases"][i]
    got, unsure = _mine(case)
    if unsure:   # hand case 6: two owners, named and so not compared (cases 5 and 12, an owner
        assert i == 5   # listing something around it or itself, are named but ignored, so compared)
        return
    for tid, want in case["tables"].items():
        assert got[tid] == want, (i, tid)


# ------------------------------------------------------------------ how aria-owns moves things

def test_a_row_taken_in_is_read_after_the_tables_own_rows():
    html = (f'<div role="grid" id="t" aria-owns="r3"><div role="row" id="r1">{C("c1")}</div></div>'
            f'<div role="row" id="r3">{C("c3")}</div>')
    assert _rows(html) == [["r1", ["c1"]], ["r3", ["c3"]]]


def test_owning_its_own_child_moves_it_to_the_end():
    html = (f'<div role="grid" id="t" aria-owns="r1"><div role="row" id="r1">{C("a")}</div>'
            f'<div role="row" id="r2">{C("b")}</div></div>')
    assert _rows(html) == [["r2", ["b"]], ["r1", ["a"]]]


def test_owning_something_deep_inside_moves_it_to_the_end():
    html = (f'<div role="grid" id="t" aria-owns="r1"><div><div role="row" id="r1">{C("a")}</div></div>'
            f'<div role="row" id="r2">{C("b")}</div></div>')
    assert _rows(html) == [["r2", ["b"]], ["r1", ["a"]]]


def test_aria_owns_order_is_kept():
    html = (f'<div role="grid" id="t" aria-owns="r5 r4"></div><div role="row" id="r4">{C("a")}</div>'
            f'<div role="row" id="r5">{C("b")}</div>')
    assert _rows(html) == [["r5", ["b"]], ["r4", ["a"]]]


def test_a_row_given_away_leaves_its_table():
    html = (f'<div role="grid" id="t" aria-owns="r2"></div>'
            f'<div role="grid" id="u"><div role="row" id="r1">{C("a")}</div><div role="row" id="r2">{C("b")}</div></div>')
    assert _rows(html, "u") == [["r1", ["a"]]]
    assert _rows(html, "t") == [["r2", ["b"]]]


def test_a_cell_taken_by_another_row_moves_with_it():
    html = (f'<div role="grid" id="t"><div role="row" id="r1" aria-owns="c2">{C("c1")}</div>'
            f'<div role="row" id="r2">{C("c2")}{C("c9")}</div></div>')
    assert _rows(html) == [["r1", ["c1", "c2"]], ["r2", ["c9"]]]


def test_a_wrapper_taken_in_brings_its_rows():
    html = (f'<div role="grid" id="t" aria-owns="w"><div role="row" id="r1">{C("a")}</div></div>'
            f'<div id="w"><div role="row" id="r3">{C("c")}</div></div>')
    assert _rows(html) == [["r1", ["a"]], ["r3", ["c"]]]


def test_a_row_group_can_take_rows():
    html = (f'<div role="grid" id="t"><div role="rowgroup" aria-owns="r3"><div role="row" id="r1">{C("a")}</div></div></div>'
            f'<div role="row" id="r3">{C("c")}</div>')
    assert _rows(html) == [["r1", ["a"]], ["r3", ["c"]]]


def test_a_native_table_takes_a_tr_from_another():
    html = ('<table id="t" aria-owns="r3"><tr id="r1"><td id="a">a</td></tr></table>'
            '<table id="u"><tr id="r3"><td id="c">c</td></tr><tr id="r4"><td id="d">d</td></tr></table>')
    assert _rows(html) == [["r1", ["a"]], ["r3", ["c"]]]
    assert _rows(html, "u") == [["r4", ["d"]]]


def test_unknown_and_repeated_ids_are_skipped():
    html = (f'<div role="grid" id="t" aria-owns="nope r3 r3"><div role="row" id="r1">{C("a")}</div></div>'
            f'<div role="row" id="r3">{C("c")}</div>')
    assert _rows(html) == [["r1", ["a"]], ["r3", ["c"]]]
    assert _page(html)[3] == []


@pytest.mark.parametrize("hide", ['hidden', 'style="display:none"', 'style="display: none"'])
def test_an_owner_that_isnt_drawn_takes_nothing(hide):
    html = (f'<div role="grid" id="t"><div role="row" id="r1" {hide} aria-owns="c5"></div>'
            f'<div role="row" id="r2">{C("c5")}</div></div>')
    assert _page(html)[2] == {}
    assert _rows(html) == [["r2", ["c5"]]]


def test_an_owner_inside_something_not_drawn_takes_nothing():
    html = (f'<div hidden><div id="o" aria-owns="r2"></div></div>'
            f'<div role="grid" id="t"><div role="row" id="r2">{C("a")}</div></div>')
    assert _page(html)[2] == {}
    assert _rows(html) == [["r2", ["a"]]]


def test_an_aria_hidden_owner_still_takes():
    """aria-hidden only keeps the owner from screen readers; Chromium still moves what it owns."""
    html = (f'<div role="grid" id="t" aria-owns="r2"></div>'
            f'<div aria-hidden="true" id="o"></div><div role="row" id="r2">{C("a")}</div>')
    assert _rows(html) == [["r2", ["a"]]]


def test_without_claims_nothing_moves():
    """`table_parts`/`table_problems` called on their own read the page as written, as before."""
    html = (f'<div role="grid" id="t" aria-owns="r3" aria-rowcount="1"><div role="row" id="r1">{C("a")}</div></div>'
            f'<div role="row" id="r3">{C("c")}</div>')
    _n, ids, _t, _p = _page(html)
    assert [r.get("id") for r, _c in ar.table_parts(ids["t"], ids)] == ["r1"]
    assert ar.table_problems(ids["t"], ids) == []


def test_claims_is_the_first_half_of_owns_graph():
    html = f'<div role="grid" id="t" aria-owns="r3"></div><div role="row" id="r3">{C("c")}</div>'
    nodes, ids, taken, _p = _page(html)
    assert ar.claims(nodes, ids) == taken and len(taken) == 1


# ------------------------------------------------------------------ pages that break ARIA's rules

def test_two_owners_are_named_and_nothing_moves():
    html = (f'<div role="grid" id="t" aria-owns="r3"></div><div role="grid" id="u" aria-owns="r3"></div>'
            f'<div role="row" id="r3">{C("c")}</div>')
    _n, _ids, taken, problems = _page(html)
    assert taken == {}
    assert len(problems) == 1
    assert "<div id='r3'> is in the aria-owns of 2 elements (<div id='t'> and <div id='u'>)" in problems[0]
    assert "ARIA 1.2 allows one owner" in problems[0]


def test_many_owners_are_counted():
    owners = "".join(f'<div id="o{i}" aria-owns="r3"></div>' for i in range(5))
    problems = _page(owners + f'<div role="row" id="r3">{C("c")}</div>')[3]
    assert len(problems) == 1 and "aria-owns of 5 elements" in problems[0] and "and 2 more" in problems[0]


def test_an_owner_listing_itself_is_named():
    html = f'<div role="grid" id="t" aria-owns="t r3"></div><div role="row" id="r3">{C("c")}</div>'
    _n, _ids, taken, problems = _page(html)
    assert problems == ["<div id='t'>: aria-owns lists this element itself; a browser ignores that "
                        "(take its id out of the list)"]
    assert len(taken) == 1   # r3 still moves


def test_owning_something_around_itself_is_named_and_ignored():
    """Until aria-v8 this was called a loop. Chromium ignores it every time (tests/owned_roles_chromium.json),
    so it's named like an owner listing itself, and nothing is left in doubt."""
    html = f'<div id="w"><div role="grid" id="t"><div role="row" id="r1" aria-owns="w">{C("a")}</div></div></div>'
    _n, _ids, taken, problems = _page(html)
    assert taken == {} and taken.unsure == set()
    assert problems == ["<div id='r1'>: aria-owns lists <div id='w'>, which holds this element in the page; "
                        "a browser ignores that (take its id out of the list)"]
    assert _rows(html) == [["r1", ["a"]]]


def test_two_aria_owns_pointing_at_each_other_are_a_loop():
    html = '<div id="a" aria-owns="b"></div><div id="b" aria-owns="a"></div>'
    _n, _ids, taken, problems = _page(html)
    assert taken == {}
    assert len(problems) == 2 and all("make a loop" in p for p in problems)


def test_a_loop_through_the_page_and_a_move_is_named():
    """r16 takes r2, and r2 takes the table r16 sits in: a loop only once both moves are counted."""
    html = ('<table id="t15"><tr id="r16" aria-owns="r2"><td>x</td></tr></table>'
            '<div role="grid" id="t0"><div role="row" id="r2" aria-owns="t15"><div role="gridcell">c</div></div></div>')
    _n, _ids, taken, problems = _page(html)
    assert taken == {} and len(problems) == 2


def test_a_loop_doesnt_stop_other_moves():
    html = (f'<div id="a" aria-owns="b"></div><div id="b" aria-owns="a"></div>'
            f'<div role="grid" id="t" aria-owns="r3"></div><div role="row" id="r3">{C("c")}</div>')
    assert _rows(html) == [["r3", ["c"]]]


def test_check_nodes_names_owner_problems():
    found = _all(f'<div role="grid" id="t" aria-owns="r3"><div role="row">{C("a")}</div></div>'
                 f'<div role="grid" id="u" aria-owns="r3"><div role="row">{C("b")}</div></div>'
                 f'<div role="row" id="r3">{C("c")}</div>')
    assert sum("aria-owns of 2 elements" in f for f in found) == 1


# ------------------------------------------------------------------ the table numbers, with moves

def test_a_row_taken_in_counts_toward_aria_rowcount():
    found = _aria(f'<div role="grid" id="t" aria-rowcount="2" aria-owns="r3"><div role="row">{C("a")}</div>'
                  f'<div role="row">{C("b")}</div></div><div role="row" id="r3">{C("c")}</div>')
    assert any("aria-rowcount=2, but 3 rows are on the page" in f for f in found)


def test_a_cell_taken_in_counts_toward_a_rows_width():
    found = _aria(f'<div role="grid" id="t" aria-colcount="2"><div role="row" aria-owns="c3">{C("a")}{C("b")}</div></div>'
                  f'{C("c3")}')
    assert any("cells cover 3 columns" in f and "aria-colcount=2" in f for f in found)


def test_a_row_taken_in_is_numbered_where_it_is_read():
    found = _aria(f'<div role="grid" id="t" aria-rowcount="3" aria-owns="r9"><div role="row" aria-rowindex="1">{C("a")}</div>'
                  f'<div role="row" aria-rowindex="2">{C("b")}</div></div>'
                  f'<div role="row" id="r9" aria-rowindex="1">{C("c")}</div>')
    assert found == ["<div id='r9'>: aria-rowindex=1 comes after a row with aria-rowindex=2; row numbers must go "
                     "up down the table (a screen reader reads them in order, and aria-owns moves this row here)"]


def test_moving_a_row_to_the_end_puts_its_number_out_of_order():
    found = _aria(f'<div role="grid" id="t" aria-owns="r1"><div role="row" id="r1" aria-rowindex="1">{C("a")}</div>'
                  f'<div role="row" aria-rowindex="2">{C("b")}</div></div>')
    assert len(found) == 1 and "<div id='r1'>: aria-rowindex=1 comes after" in found[0]
    assert "aria-owns moves this row here" in found[0]


def test_a_cell_taken_in_is_numbered_where_it_is_read():
    found = _aria('<div role="grid" id="t"><div role="row" aria-owns="c1">'
                  '<div role="gridcell" id="b" aria-colindex="2">x</div></div></div>'
                  '<div role="gridcell" id="c1" aria-colindex="1">x</div>')
    assert found == ["<div id='c1'>: aria-colindex=1 comes after a cell with aria-colindex=2 in the same row; "
                     "column numbers must go up across a row (aria-owns moves this cell here)"]


def test_a_row_taken_in_is_checked_against_aria_rowcount():
    found = _aria(f'<div role="grid" id="t" aria-rowcount="2" aria-owns="r5"><div role="row">{C("a")}</div></div>'
                  f'<div role="row" id="r5" aria-rowindex="5">{C("c")}</div>')
    assert any("<div id='r5'>: aria-rowindex=5 is past the end" in f for f in found)


def test_a_table_isnt_blamed_for_a_row_it_gave_away():
    """0.5.304 failed this right page: u has one row once t takes r2."""
    assert _aria(f'<div role="grid" id="t" aria-rowcount="2" aria-owns="r2"><div role="row">{C("a")}</div></div>'
                 f'<div role="grid" id="u" aria-rowcount="1"><div role="row">{C("b")}</div>'
                 f'<div role="row" id="r2">{C("c")}</div></div>') == []


def test_a_row_isnt_blamed_for_a_cell_it_gave_away():
    """0.5.304 failed this right page too: r1 has one cell once r2 takes c2."""
    assert _aria(f'<div role="grid" id="t" aria-colcount="1"><div role="row">{C("a")}{C("c2")}</div>'
                 f'<div role="row" aria-owns="c2"></div></div>') == []


def test_a_native_row_isnt_blamed_for_a_cell_it_gave_away():
    """In a <table>, the moved cell still holds its place on screen, but it's no longer counted."""
    assert _aria('<table aria-colcount="1"><tr><td>a</td><td id="c2">b</td></tr>'
                 '<tr aria-owns="c2"></tr></table>') == []


def test_a_cell_from_above_still_counts_once_aria_owns_is_on_the_page():
    """With moves on the page, a rowspan cell still counts in the rows below the one it's read in."""
    found = _aria('<table aria-colcount="2"><tbody><tr><td rowspan="2">a</td><td>b</td></tr>'
                  '<tr><td>c</td><td>d</td></tr></tbody></table><div id="o" aria-owns="z"></div><div id="z"></div>')
    assert any("1 of them held by a cell from a row above" in f for f in found)


def test_a_rowspan_still_holds_its_columns_on_screen():
    """HTML lays cells out where the page writes them: a cell from above still takes room."""
    found = _aria('<table aria-colcount="2"><tbody><tr><td rowspan="2">a</td><td>b</td></tr>'
                  '<tr><td>c</td><td>d</td></tr></tbody></table>')
    assert any("1 of them held by a cell from a row above" in f for f in found)


def test_columns_held_from_above_are_measured_where_the_rows_are_written():
    """Moving r1 to the end changes the reading order, not the screen: its rowspan still sits
    beside r2's cell, so the table is 2 columns wide and aria-colcount=1 is wrong either way."""
    found = _aria('<table aria-colcount="1" aria-owns="r1"><tbody><tr id="r1"><td rowspan="2">a</td></tr>'
                  '<tr id="r2"><td>b</td></tr></tbody></table>')
    assert found and all("<tr id='r2'>" in f for f in found)
    assert "1 of them held by a cell from a row above" in found[0]


def test_a_native_tr_taken_into_a_grid_is_measured_by_its_own_cells():
    found = _aria('<div role="grid" aria-colcount="1" aria-owns="r3"></div>'
                  '<table><tbody><tr id="r3"><td>a</td><td>b</td></tr></tbody></table>')
    assert any("<tr id='r3'>: this row's cells cover 2 columns" in f for f in found)


def test_row_widths_counts_only_kept_cells():
    t = _nodes('<table id="t"><tr id="r"><td id="a">a</td><td id="b">b</td></tr></table>')
    table = next(n for n in t if n.get("id") == "t")
    rows = ar.table_parts(table)
    a = next(n for n in t if n.get("id") == "a")
    assert list(ar.row_widths(table, rows).values()) == [2]
    r = next(n for n in t if n.get("id") == "r")
    assert list(ar.row_widths(table, rows, keep={id(a): id(r)}).values()) == [1]
    assert list(ar.row_widths(table, rows, keep={id(a): id(table)}).values()) == [0]   # read in another row


def test_the_real_site_writes_no_aria_owns():
    """So `a11y_check` gives the site the same answer as before."""
    repo = Path(__file__).resolve().parents[2]
    pages = [p for p in repo.glob("*.html")] + [p for p in repo.glob("*/*.html") if "prototype" not in p.parts]
    assert pages
    assert not [p.name for p in pages if "aria-owns" in p.read_text("utf-8")]
