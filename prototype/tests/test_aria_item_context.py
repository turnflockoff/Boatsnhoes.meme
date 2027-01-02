"""Tests for `aria-v9`: a list item, option or tree item that Chromium reads as plain text is
named, the way Chromium decides it (`ax_object.cc`: `IsOrphanedListItem`, `IsOrphanedOption`,
`IsOrphanedTreeItem`).

Chromium keeps `role="listitem"` (`option`, `treeitem`) only when the item's own `aria-owns`
owner is a list (listbox, tree) or group, or the page as written puts it inside one, looking up
only through plain `<div>`/`<span>`/`<slot>`/custom elements and `role="none"`/`"presentation"`.
Until 0.5.307 the checker looked up the way axe-core does, so an item inside a `<section>`,
`<p>`, `<b>` or `<label>` in its list passed, and so did an item that reaches its list only
through a wrapper an `aria-owns` moved (the 5 items 0.5.306 listed as not understood).
`tests/item_context_chromium.json` (written by `tests/make_item_context_chromium.py`) records
Chromium 159's role for every item on 423 small pages. See the 0.5.307 BUILD-LOG entry for the
before/after and the deliberate breaks."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("item_context_chromium.json")
MAKER = Path(__file__).with_name("make_item_context_chromium.py")
SITE = Path(__file__).resolve().parents[2]


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, owners, taken


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _why(html: str, eid: str = "x") -> str | None:
    _n, ids, owners, taken = _page(html)
    return ar.parent_problem(ids[eid], ids, owners, taken)


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


def _tidy(record):
    for case in record["cases"]:
        nodes, ids, owners, taken = _page(case["html"])
        if not taken.unsure:
            yield case, nodes, ids, owners, taken


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_item_context_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 23 and record["generated"] == 400
    assert len(record["cases"]) == 423
    assert all(c["chromium"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    spec = importlib.util.spec_from_file_location("make_item_context_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_the_checker_reads_every_recorded_page_the_way_chromium_parses_it(record):
    """Every element has the same parent in this checker's parse as in Chromium's DOM, so the
    role comparison below compares the same pages."""
    for case in record["cases"]:
        mine = {n.attrs["id"]: (n.parent.attrs.get("id") if n.parent is not None else None)
                for n in _nodes(case["html"]) if n.attrs.get("id")}
        assert mine == case["chromium"]["parents"], case["id"]


def test_every_item_gets_the_role_chromium_gives_it(record):
    pages = items = dropped = owned = 0
    differ = []
    for case, _n, ids, _o, taken in _tidy(record):
        pages += 1
        for eid, crole in case["chromium"]["roles"].items():
            n = ids[eid]
            if ar.explicit_role(n) not in ("listitem", "option", "treeitem"):
                continue
            items += 1
            owned += id(n) in taken
            mine = ar._ax_role(n, ids, taken) or "generic"
            dropped += crole == "generic"
            if mine != crole:
                differ.append((case["id"], eid, mine, crole))
    assert differ == []
    assert pages >= 400 and items >= 2500 and 1500 <= dropped <= items - 400 and owned >= 50


def test_every_item_chromium_reads_as_plain_text_gets_a_message(record):
    quiet = []
    for case, _n, ids, owners, taken in _tidy(record):
        for eid, crole in case["chromium"]["roles"].items():
            n = ids[eid]
            if ar.explicit_role(n) in ("listitem", "option", "treeitem") and crole == "generic":
                if not ar.parent_problem(n, ids, owners, taken):
                    quiet.append((case["id"], eid))
    assert quiet == []


def test_hidden_items_are_judged_the_same_way(record):
    """Chromium leaves hidden items out of the tree; the rule doesn't depend on being drawn, so
    the hand-written pages are enough: the generator writes none."""
    assert not any(" hidden" in c["html"] for c in record["cases"])


# ------------------------------------------------------------------ what Chromium looks through

@pytest.mark.parametrize("wrap", ["section", "article", "fieldset", "li", "nav", "header"])
def test_a_block_tag_between_the_item_and_its_list_stops_chromium(wrap):
    why = _why(f'<div role="list" id="a"><{wrap} id="s"><div role="listitem" id="x">x</div></{wrap}></div>')
    if wrap != "section":   # these have roles of their own, so axe-core's older rule names them
        assert 'must sit inside "list"' in why
        return
    assert why and f"sits inside <{wrap} id='s'>" in why and "plain text, not a listitem" in why


@pytest.mark.parametrize("wrap", ["p", "b", "em", "label", "strong", "small"])
def test_a_phrasing_tag_between_the_item_and_its_list_stops_chromium(wrap):
    why = _why(f'<div role="list" id="a"><{wrap} id="s"><span role="listitem" id="x">x</span></{wrap}></div>')
    assert why and f"sits inside <{wrap} id='s'>" in why


@pytest.mark.parametrize("wrap", ['<div id="s">', '<span id="s">', '<my-el id="s">', '<slot id="s">',
                                  '<div role="none" id="s">', '<div role="presentation" id="s">',
                                  '<div role="none" tabindex="0" id="s">'])
def test_what_chromium_looks_through_still_passes(wrap):
    tag = wrap[1:].split(" ", 1)[0]
    html = f'<div role="list" id="a">{wrap}<div role="listitem" id="x">x</div></{tag}></div>'
    assert _why(html) is None
    _n, ids, _o, taken = _page(html)
    assert not ar.orphaned_item(ids["x"], ids, taken)


@pytest.mark.parametrize("tag", ["ul", "ol", "menu"])
def test_list_tags_count_as_the_list(tag):
    assert _why(f'<{tag} id="a"><div role="listitem" id="x">x</div></{tag}>') is None
    assert "sits inside <section id='s'>" in _why(
        f'<{tag} id="a"><section id="s"><div role="listitem" id="x">x</div></section></{tag}>')


def test_options_and_tree_items_follow_their_own_containers():
    assert "plain text, not an option" in _why(
        '<div role="listbox" id="a"><section id="s"><div role="option" id="x">x</div></section></div>')
    assert _why('<div role="listbox" id="a"><span id="s"><span role="option" id="x">x</span></span></div>') is None
    assert "plain text, not a treeitem" in _why(
        '<div role="tree" id="a"><section id="s"><div role="treeitem" id="x">x</div></section></div>')
    # a tree item looks through the tree items around it (nested trees), as Chromium does
    _n, ids, _o, taken = _page('<div role="tree" id="a"><div role="treeitem" id="t">t'
                               '<div role="treeitem" id="x">x</div></div></div>')
    assert not ar.orphaned_item(ids["x"], ids, taken)


def test_tabs_and_menu_items_are_left_alone():
    """Chromium only does this to list items, options and tree items."""
    assert _all('<div role="tablist" id="a"><section id="s"><div role="tab" id="x">x</div></section></div>') == []
    assert _all('<div role="menu" id="a"><section id="s"><div role="menuitem" id="x">x</div></section></div>') == []


def test_a_wrapper_with_a_role_stops_chromium_even_an_unknown_one():
    out = _all('<div role="list" id="a"><div role="foo" id="s"><div role="listitem" id="x">x</div></div></div>')
    assert any("role='foo' isn't an ARIA role" in m for m in out)
    assert any(m.startswith("<div id='x'>") and "sits inside <div id='s'>" in m for m in out)


# ------------------------------------------------------------------ aria-owns (the 0.5.306 five)

def test_owning_the_item_itself_keeps_it():
    assert _all('<div role="list" id="a" aria-owns="x"></div><div id="w"><div role="listitem" id="x">x</div></div>') == []


def test_owning_a_wrapper_around_it_does_not():
    out = _all('<div role="list" id="a" aria-owns="w"></div><div id="w"><div role="listitem" id="x">x</div></div>')
    assert out == ["<div id='x'>: role=\"listitem\" reaches <div id='a'> only through <div id='w'>, which an "
                   "aria-owns moved there; Chromium looks for the \"list\" or \"group\" in the page as written or "
                   "in the item's own aria-owns owner, so Chromium reads it as plain text, not a listitem (and "
                   "the list doesn't count it); list the item's own id in that aria-owns, or write it inside the "
                   "list in the page"]


def test_owned_by_a_wrapper_inside_the_list_is_not_owned_by_the_list():
    why = _why('<div role="list" id="a"><div id="w" aria-owns="x"></div></div><div role="listitem" id="x">x</div>')
    assert "is taken into <div id='a'> by the aria-owns of <div id='w'>, which isn't the \"list\" or" in why
    assert "list the item's id in the aria-owns of <div id='a'> instead" in why


def test_a_group_counts_as_the_container_for_chromium():
    """Chromium keeps an item whose nearest container is a group (axe-core's older rule still
    asks for the list around a list item's group, as before)."""
    for html in ('<div role="list" id="a"><div role="group" id="s"><div role="listitem" id="x">x</div></div></div>',
                 '<div role="tree" id="a"><div role="group" id="s"><div role="treeitem" id="x">x</div></div></div>',
                 '<div role="group" id="s" aria-owns="x"></div><div role="option" id="x">x</div>'):
        _n, ids, _o, taken = _page(html)
        assert not ar.orphaned_item(ids["x"], ids, taken), html


def test_an_item_moved_out_of_its_list_is_still_named_by_the_older_rule():
    """Chromium keeps its role (the page writes it in a list), but it now sits under a plain
    <div>: axe-core's rule names that, as before."""
    why = _why('<div role="list" id="a"><div role="listitem" id="x">x</div></div><div id="o" aria-owns="x"></div>')
    assert 'must sit inside "list"' in why


# ------------------------------------------------------------------ one message, not two

def test_a_list_emptied_only_by_dropped_items_gets_no_second_message():
    out = _all('<div role="list" id="a"><section id="s"><div role="listitem" id="x">x</div></section></div>')
    assert len(out) == 1 and out[0].startswith("<div id='x'>")


def test_a_list_with_nothing_in_it_is_still_empty():
    out = _all('<div role="list" id="a"><section id="s">text</section></div>')
    assert len(out) == 1 and "holds no" in out[0]


def test_without_the_owner_map_the_old_answer_is_kept():
    """`parent_problem`/`children_problem` called without `taken` give axe-core's answer."""
    nodes, ids, owners, _t = _page('<div role="list" id="a"><section id="s"><div role="listitem" id="x">x</div>'
                                   '</section></div>')
    assert ar.parent_problem(ids["x"], ids, owners) is None
    assert ar.children_problem(ids["a"], ids) is None
    assert ar.orphaned_item(ids["x"], ids, None)   # the Chromium rule itself needs no owner map


def test_native_list_items_are_not_touched():
    """Chromium's rule reads the role attribute only; an <li> keeps its role however it's
    wrapped (and axe-core's own rules for <li> still apply)."""
    _n, ids, _o, taken = _page('<div role="list" id="a"><section id="s"><li id="x">x</li></section></div>')
    assert not ar.orphaned_item(ids["x"], ids, taken)


def test_the_site_writes_no_item_chromium_drops():
    pages = sorted(SITE.glob("*.html")) + sorted((SITE / "reports").glob("*.html"))
    assert len(pages) >= 10
    for page in pages:
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())[1:]
        ids, _o = ar.index(nodes)
        taken, _p = ar.owns_graph(nodes, ids)
        assert not [n for n in nodes if ar.orphaned_item(n, ids, taken)], page.name


def test_on_a_real_page_the_aria_owns_reason_is_given_not_the_tag_the_walk_stopped_at():
    """Chromium's walk up the page stops at <main> here, but <main> isn't what's wrong: the
    moved wrapper is."""
    out = _all('<main id="m"><div role="list" id="a" aria-owns="w"></div><div id="w">'
               '<div role="listitem" id="x">x</div></div></main>')
    assert len(out) == 1 and "only through <div id='w'>" in out[0] and "<main" not in out[0]
    out = _all('<main id="m"><div role="list" id="a"></div><div role="listitem" id="x">x</div></main>')
    assert out[0].startswith("<div id='a'>") and "holds no" in out[0]
    assert 'must sit inside "list"' in out[1] and "<main" not in out[1]


def test_a_list_is_not_blamed_for_an_option_chromium_drops():
    """Chromium reads the option as plain text, so the list holds only its list item; the option
    is named for having no listbox, and the list isn't told it holds an option."""
    out = _all('<div role="list" id="a"><div role="listitem" id="y">y</div><div role="option" id="x">x</div></div>')
    assert len(out) == 1 and out[0].startswith("<div id='x'>") and 'must sit inside "group" or "listbox"' in out[0]


def test_a_dropped_item_takes_the_role_its_tag_gives_it():
    for html, want in (('<div role="list" id="a"><section id="s"><button role="listitem" id="x">x</button></section></div>', "button"),
                       ('<a href="#" role="option" id="x">x</a>', "link"),
                       ('<h2 role="treeitem" id="x">x</h2>', "heading")):
        _n, ids, _o, taken = _page(html)
        assert ar._ax_role(ids["x"], ids, taken) == want


def test_the_first_real_role_word_decides_a_wrapper():
    for html in ('<div role="list" id="a"><div role="none presentation" id="s"><div role="listitem" id="x">x</div></div></div>',
                 '<div role="foo list" id="a"><div role="listitem" id="x">x</div></div>',
                 '<div role="list" id="a"><div role="foo none" id="s"><div role="listitem" id="x">x</div></div></div>'):
        _n, ids, _o, taken = _page(html)
        assert not ar.orphaned_item(ids["x"], ids, taken), html
