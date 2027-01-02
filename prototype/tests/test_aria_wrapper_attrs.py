"""Tests for `aria-v13`: the items of a list, tab list, menu, list box or tree are counted the
way Chromium counts them, through any element with no role that Chromium calls `generic`.

axe-core's required-children rule (this checker's rule since `aria-v2`) looks through an element
with no role only when it has none of axe-core's global ARIA attributes and can't take focus;
anything else is a child "with no role", and the list gets "screen readers lose count of the
items". Chromium counts a set's items (`ui/accessibility/ax_tree.cc`,
`RecursivelyPopulateOrderedSetItemsMap`) through every node
`AXNode::IsIgnoredContainerForOrderedSet()` (`ax_node.cc`), which holds every
`kGenericContainer` whatever attributes it has, so the item inside is counted. Until 0.5.311 a
`<div aria-describedby="x">` or `<span tabindex="0">` around a list item got that false message.
`tests/wrapper_attrs_chromium.json` (written by `tests/make_wrapper_attrs_chromium.py`) records
Chromium 159's tree for 441 small pages (427 until 0.5.313); these tests prove the checker finds the same items and
stray children for every container, and name the one kind of place where it keeps axe-core's
rule on purpose (a tag Chromium gives a role of its own, like `<em>` or `<code>`, with nothing
on it). See the 0.5.311 BUILD-LOG entry; since 0.5.312 (`aria-v14`, the BUILD-LOG entry and
`tests/test_aria_label_wrappers.py`) a `<label>` is looked through as well, and since 0.5.313
(`aria-v15`, `tests/test_aria_details_wrappers.py`) a `<details>`."""
from __future__ import annotations

import collections
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar, aria_tables as T

RECORD = Path(__file__).with_name("wrapper_attrs_chromium.json")
MAKER = Path(__file__).with_name("make_wrapper_attrs_chromium.py")
PROTO = Path(__file__).resolve().parents[1]
SITE = PROTO.parent
PLAIN = ("generic", "none")
THROUGH = PLAIN + ("LabelText", "Details")   # what Chromium's count walks through, of the roles here (0.5.312, 0.5.313)


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _flagged(v) -> bool:
    return any(a in ar._GLOBAL for a in v.attrs) or ar._focusable(v)


@pytest.fixture
def old_rule(monkeypatch):
    """The 0.5.310 rule (axe-core's: a global attribute or focus stops the walk), kept here to
    show the record tells the two apart."""
    monkeypatch.setattr(ar, "_counted_through", lambda v: False)
    monkeypatch.setattr(ar, "_chromium_details", lambda v, role: False)


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def pages(record):
    return [(case, *_page(case["html"])) for case in record["cases"]]


def _containers(pages):
    """(case, container, ids, taken, the checker's children, Chromium's children) for every
    recorded container: the elements a screen reader finds directly under it."""
    for case, nodes, ids, taken in pages:
        for c in nodes:
            role = ar.explicit_role(c, dpub=True)
            required = T.REQUIRED_OWNED.get(role or "")
            cid = c.attrs.get("id", "")
            if not required or not cid.startswith("c"):
                continue
            mine = {v.attrs["id"] for v, _r in ar._owned_roles(c, ids, required, taken)}
            theirs = {e for e, (r, ctx) in case["chromium"]["elements"].items() if ctx == cid and r not in THROUGH}
            yield case, c, ids, taken, mine, theirs


def _own_role_unflagged(c, ids, taken, case) -> list:
    """Elements under `c` this checker gives no role and looks through by axe-core's rule (no
    global attribute, no focus) that Chromium gives a role its count stops at (`<em>`, `<p>`, ...;
    since 0.5.312 not a `<label>`, whose `LabelText` the count walks through)."""
    return [v for v in c.walk() if v is not c and ar._ax_role(v, ids, taken) is None and not ar._counted_through(v)
            and not _flagged(v) and case["chromium"]["elements"][v.attrs["id"]][0] not in THROUGH]


def _differences(pages) -> tuple[int, list]:
    n, out = 0, []
    for case, c, ids, taken, mine, theirs in _containers(pages):
        n += 1
        if mine != theirs:
            out.append((case, c, ids, taken, mine, theirs))
    return n, out


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_wrapper_attrs_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 41 and record["generated"] == 400
    assert len(record["cases"]) == 441
    assert all(c["chromium"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    spec = importlib.util.spec_from_file_location("make_wrapper_attrs_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_the_checker_builds_every_recorded_page_the_way_chromium_does(pages):
    for case, nodes, _ids, _t in pages:
        mine = {n.attrs["id"]: (n.parent.attrs.get("id") if n.parent is not None else None)
                for n in nodes if "id" in n.attrs}
        assert mine == case["chromium"]["parents"], case["html"]


def test_every_element_with_no_role_is_generic_exactly_when_the_checker_says_so(pages):
    n = 0
    for case, nodes, ids, taken in pages:
        for v in nodes:
            if "id" not in v.attrs or ar._ax_role(v, ids, taken) is not None:
                continue
            n += 1
            assert ar._chromium_generic(v) == (case["chromium"]["elements"][v.attrs["id"]][0] in PLAIN), \
                (case["html"], v.attrs["id"])
    assert n > 1500


def test_every_container_holds_what_chromium_counts_but_axe_core_s_own_role_tags(pages):
    n, wrong = _differences(pages)
    assert n == 864   # 850 until 0.5.313's 14 <details> pages
    explained = [d for d in wrong if _own_role_unflagged(d[1], d[2], d[3], d[0])]
    assert explained == wrong   # every difference left is the axe-core rule kept on purpose
    assert len(wrong) == 27   # 38 until 0.5.312, when the record still stopped at a <label>
    tags = collections.Counter(v.tag for d in wrong for v in _own_role_unflagged(d[1], d[2], d[3], d[0]))
    assert set(tags) == {"em", "code", "strong", "p"}


def test_the_0_5_310_rule_gets_512_containers_wrong(pages, old_rule):
    """The record isn't easy to pass: with axe-core's rule, 477 more containers hold a wrapper
    as a child "with no role" where Chromium counts the items inside it (490 of 844 when the
    record was made, 0.5.311; the 0.5.312 record also counts through a `<label>`, the 0.5.313
    one through a `<details>` too: 504 of 850 until then)."""
    n, wrong = _differences(pages)
    assert n == 864
    assert len(wrong) == 512


def test_the_record_holds_the_cases_that_matter(pages):
    """Every one of the 29 attributes the maker draws, on a wrapper Chromium calls generic, and
    focus, are in the record with items inside them."""
    seen = set()
    for case, nodes, ids, taken in pages:
        for v in nodes:
            if ar._chromium_generic(v) and any(c.attrs.get("role") in ("listitem", "tab", "menuitem", "option", "treeitem")
                                               for c in ar._elements(v)):
                seen.update(v.attrs)
    spec = importlib.util.spec_from_file_location("make_wrapper_attrs_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    wanted = {a.split("=")[0].strip() for a in mod.ATTRS}
    assert wanted <= seen
    assert len(mod.ATTRS) == 29


# ------------------------------------------------------------------ what a page now gets

ATTRS = ['aria-label="n"', 'aria-hidden="false"', 'aria-invalid="false"', 'aria-disabled="false"',
         'aria-haspopup="false"', 'aria-describedby="lbl"', 'aria-busy="false"', 'aria-live="off"',
         'aria-atomic="false"', 'aria-current="false"', 'aria-roledescription="x"', 'aria-keyshortcuts="a"',
         'aria-errormessage="lbl"', 'aria-dropeffect="none"', 'aria-grabbed="false"', 'aria-controls="lbl"',
         'aria-details="lbl"', 'aria-flowto="lbl"', 'aria-relevant="all"', 'tabindex="0"', 'tabindex="-1"']
LOSE = "screen readers lose count of the items"


def _list(wrapper: str) -> str:
    return (f'<span id="lbl">L</span><div role="list" id="c"><div role="listitem">a</div>'
            f'{wrapper}<div role="listitem">c</div></div>')


@pytest.mark.parametrize("attr", ATTRS)
def test_a_flagged_div_around_an_item_no_longer_breaks_the_count(attr):
    assert not [m for m in _all(_list(f'<div id="w" {attr}><div role="listitem">b</div></div>')) if LOSE in m]


@pytest.mark.parametrize("attr", ['aria-hidden="false"', 'tabindex="0"', 'aria-describedby="lbl"'])
def test_the_same_wrapper_was_a_stray_child_under_0_5_310(attr, old_rule):
    got = _all(_list(f'<div id="w" {attr}><div role="listitem">b</div></div>'))
    assert any(LOSE in m and "<div id='w'> (no role)" in m for m in got)


@pytest.mark.parametrize("tag", ["div", "span", "x-wrap", "b", "i", "u", "small", "kbd", "strike", "pre", "section", "a"])
def test_every_generic_tag_is_looked_through_with_focus(tag):
    assert not [m for m in _all(_list(f'<{tag} id="w" tabindex="0"><span role="listitem">b</span></{tag}>')) if LOSE in m]


@pytest.mark.parametrize("tag", ["em", "strong", "code", "p", "mark", "time"])
def test_a_tag_with_its_own_role_in_chromium_keeps_axe_core_s_rule(tag):
    flagged = _all(_list(f'<{tag} id="w" tabindex="0"><span role="listitem">b</span></{tag}>'))
    assert any(LOSE in m and f"<{tag} id='w'> (no role)" in m for m in flagged)
    plain = _all(_list(f'<{tag} id="w"><span role="listitem">b</span></{tag}>'))
    assert not [m for m in plain if LOSE in m]


def test_a_named_section_or_a_real_link_still_stops_the_walk():
    for wrapper in ('<section id="w" aria-label="n"><span role="listitem">b</span></section>',
                    '<a id="w" href="#c"><span role="listitem">b</span></a>'):
        assert any(LOSE in m for m in _all(_list(wrapper))), wrapper


def test_a_kept_role_none_is_looked_through_with_axe_core_s_global_attribute():
    """`aria-hidden` is global to axe-core but doesn't undo role="none" in Chromium, so a
    `<strong role="none" aria-hidden="false">` is left out of Chromium's tree, items and all
    counted."""
    assert not [m for m in _all(_list('<strong id="w" role="none" aria-hidden="false"><span role="listitem">b</span></strong>'))
                if LOSE in m]
    # aria-describedby does undo it: the tag's own role (Chromium's strong) is back, a stray child
    assert any(LOSE in m for m in _all(_list('<strong id="w" role="none" aria-describedby="lbl"><span role="listitem">b</span></strong>')))


def test_a_wrapper_holding_only_text_leaves_the_list_empty():
    got = _all('<div role="list" id="c"><div id="w" aria-hidden="false">text</div></div>')
    assert any('holds no "listitem"' in m for m in got)
    assert not [m for m in got if LOSE in m]


def test_a_wrapper_holding_a_button_names_the_button():
    got = _all(_list('<div id="w" tabindex="0"><button id="b1">b</button></div>'))
    assert any(LOSE in m and "<button id='b1'>" in m and "<div id='w'>" not in m for m in got)


def test_nested_flagged_wrappers_in_a_tree_are_both_looked_through():
    html = ('<div role="tree" id="c"><div id="w1" aria-current="false"><span id="w2" title="t">'
            '<div role="treeitem" id="i1">a</div></span></div></div>')
    assert not [m for m in _all(html) if "tree" in m and LOSE in m]


def test_a_focusable_span_holding_the_only_tab_counts_it():
    got = _all('<div role="tablist" id="c"><span id="w" tabindex="0"><span role="tab" id="i1">a</span></span></div>')
    assert not [m for m in got if 'role="tablist"' in m]


def test_axe_core_s_walk_is_unchanged_without_chromium_s_tree():
    """Callers that pass no `taken` still get axe-core's walk, flagged wrapper and all."""
    nodes, ids, _taken = _page(_list('<div id="w" aria-hidden="false"><div role="listitem">b</div></div>'))
    c = ids["c"]
    got = [v.attrs.get("id") for v, _r in ar._owned_roles(c, ids, T.REQUIRED_OWNED["list"])]
    assert "w" in got


def test_the_prohibited_label_message_stays():
    """Looking through the wrapper doesn't hide its own problem: a <div> can't be named."""
    got = _all(_list('<div id="w" aria-label="n"><div role="listitem">b</div></div>'))
    assert any("<div id='w'>" in m and "can't be named" in m for m in got)


def test_help_names_the_rule():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert "aria-v13" in r.stdout


# ------------------------------------------------------------------ the real site

def test_the_real_site_reads_the_same_under_both_rules(monkeypatch):
    """No page on the site puts a flagged wrapper inside a role that needs items, so the
    checker gives the same answer as 0.5.310."""
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) > 10
    new = {p.name: ar.check_nodes(list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]) for p in pages}
    monkeypatch.setattr(ar, "_counted_through", lambda v: False)
    old = {p.name: ar.check_nodes(list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]) for p in pages}
    assert new == old
