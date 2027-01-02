"""Tests for `aria-v2`: roles that only make sense together (a `tab` in a `tablist`, items in a
`list`), read the way axe-core's `aria-required-parent` and `aria-required-children` read them,
and `a11y_check` failing a page whose structure a screen reader can't follow."""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar, aria_tables as T

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RECORDED = json.loads(Path(__file__).with_name("aria_tree_axe.json").read_text("utf-8"))
sys.path.insert(0, str(Path(__file__).parent))
import make_aria_tree_axe as mk  # noqa: E402

PARENT, CHILDREN = "aria-required-parent", "aria-required-children"


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _verdicts(html: str) -> dict:
    """element id -> set of the two rules this check fails it on."""
    nodes = _nodes(html)
    ids, owners = ar.index(nodes)
    out = {}
    for n in nodes:
        got = set()
        if ar.parent_problem(n, ids, owners):
            got.add(PARENT)
        if ar.children_problem(n, ids):
            got.add(CHILDREN)
        if n.get("id"):
            out[n.get("id")] = got
    return out


def _structure(html: str) -> list[str]:
    nodes = _nodes(html)
    ids, owners = ar.index(nodes)
    return [p for n in nodes for p in ar.check_structure(n, ids, owners)]


def _aria(root: Path, page: str = "mine.html", status: str = "fail", result: dict | None = None) -> list[str]:
    result = result or ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == status and c["name"] == "aria" and c["page"] == page]


# ------------------------------------------------------------------ the real site

def test_every_real_page_has_no_structure_problem():
    pages = list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        ids, owners = ar.index(nodes)
        assert [x for n in nodes for x in ar.check_structure(n, ids, owners)] == [], p.name


def test_real_site_still_passes():
    result = ac.check_site(REPO)
    assert result["ok"]
    assert not [c for c in result["checks"] if c["name"] == "aria" and c["status"] == "fail"]


# ------------------------------------------------------------------ breaks on a copy of the site

BREAKS = {
    "lone tab": ('<div role="tab" tabindex="0">Rigs</div>', 'role="tab" must sit inside "tablist"'),
    "empty tablist": ('<div role="tablist" aria-label="Steps"></div>', 'role="tablist" holds no "tab"'),
    "link in tablist": ('<div role="tablist" aria-label="Steps"><div role="tab" tabindex="0">One</div>'
                        '<a href="/">Two</a></div>', 'holds <a> (role "link")'),
    "listitem alone": ('<div role="listitem">Rig one</div>', 'role="listitem" must sit inside "list"'),
    "list of nothing": ('<div role="list"><div>Rig one</div></div>', 'role="list" holds no "listitem"'),
    "button in list": ('<div role="list"><div role="listitem">a</div><button type="button">b</button></div>',
                       'holds <button> (role "button")'),
    "cell in a presentation table": ('<table role="presentation"><tbody><tr><td role="cell">x</td></tr></tbody></table>',
                                     'role="cell" must sit inside "row"'),
    "option alone": ('<div role="option" aria-selected="false">x</div>', 'role="option" must sit inside "group" or "listbox"'),
    "menuitem in a bare group": ('<div role="group"><div role="menuitem">x</div></div>',
                                 'role="menuitem" must sit inside "menu" or "menubar"'),
    "treeitem in a bare group": ('<div role="group"><div role="treeitem" aria-selected="false">x</div></div>',
                                 'must sit inside "tree" or "treeitem"'),
    "row of nothing": ('<div role="table" aria-label="t"><div role="row"></div></div>',
                       'role="row" holds no "cell", "columnheader", "gridcell" or "rowheader"'),
    "only tab hidden": ('<div role="tablist" aria-label="s"><div role="tab" hidden>One</div></div>',
                        'role="tablist" holds no "tab"'),
}
GOOD = [
    '<div role="tablist" aria-label="Steps"><div role="tab" aria-selected="true" tabindex="0">One</div>'
    '<div role="tab" aria-selected="false" tabindex="-1">Two</div></div>',
    '<div role="tablist" aria-label="Steps" aria-busy="true"></div>',
    '<div role="listbox" aria-label="Pick" aria-owns="opt-a"></div><div id="opt-a" role="option" aria-selected="false">A</div>',
    '<div role="tree" aria-label="Files"><div role="group"><div role="treeitem" aria-selected="false">a</div></div></div>',
    '<div role="menu"><div role="group"><div role="menuitem">Copy</div></div><div role="separator"></div></div>',
    '<div role="grid" aria-label="g"><div role="rowgroup"><div role="row"><div role="gridcell">1</div></div></div></div>',
    '<ul role="list"><li>one</li><li><div>two</div></li></ul>',
    '<div role="list"><div><span role="listitem">nested through a plain div</span></div></div>',
]


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("tree") / "copy"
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
        assert not result["ok"]
    finally:
        p.write_text(original, "utf-8")


@pytest.mark.parametrize("i", range(len(GOOD)))
def test_good_structures_pass(site_copy, i):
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
        p.write_text(original.replace("<main", '<div role="tab">x</div><main', 1), "utf-8")
        result = ac.check_site(site_copy)
        assert result["ok"]
        assert any('role="tab" must sit inside' in d for d in _aria(site_copy, "index.html", "note", result))
    finally:
        p.write_text(original, "utf-8")


def test_command_exit_codes(tmp_path):
    good, bad = tmp_path / "good.html", tmp_path / "bad.html"
    good.write_text(GOOD[0], "utf-8")
    bad.write_text('<div role="tablist"><a href="/">x</a></div>', "utf-8")
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.aria_check", *a], cwd=PROTO,
                                    capture_output=True, text=True, timeout=60)
    assert run(str(good)).returncode == 0
    r = run(str(good), str(bad))
    assert r.returncode == 1 and 'role="tablist"' in r.stdout
    assert "aria-v2" in run("--help").stdout


# ------------------------------------------------------------------ recorded axe-core answers

def test_recorded_cases_are_exactly_what_the_generator_writes():
    assert [c["html"] for c in RECORDED["cases"]] == mk.all_cases()
    assert RECORDED["axe_core"] == T.AXE_VERSION == "4.14.1"
    assert RECORDED["rules"] == mk.RULES == [PARENT, CHILDREN]
    assert RECORDED["dropped"] == 0 and len(RECORDED["cases"]) >= 2500
    assert sum(1 for c in RECORDED["cases"] if c["violations"]) > 1500


def test_generator_is_deterministic():
    assert mk.generated(mk.SEED, 50, 0) == mk.generated(mk.SEED, 50, 0)
    assert mk.generated(mk.SEED, 50, 0) != mk.generated(mk.SEED + 1, 50, 0)


def _compare():
    looser, stricter = [], []
    for c in RECORDED["cases"]:
        mine = _verdicts(c["html"])
        for eid, got in mine.items():
            axe = set(c["violations"].get(eid, []))
            inc = set(c["incomplete"].get(eid, []))
            looser += [(c["html"], eid, r) for r in axe - got]
            stricter += [(c["html"], eid, r, r in inc) for r in got - axe]
    return looser, stricter


def _axe_reads(m) -> str | None:
    """axe-core's `getExplicitRole`: the whole role attribute as one word (0.5.307's reading)."""
    r = (m.attrs.get("role") or "").strip().lower()
    return r if r in T.ROLES and T.ROLES[r][0] != "abstract" else None


def _chromium_differs(html: str, eid: str) -> bool:
    """`aria-v10`: the element, something around it or something inside it has a role attribute
    Chromium reads as another role than axe-core does (several words, or a `region` or `form`
    with no name, which Chromium passes over; `tests/test_aria_fallback_roles.py`)."""
    n = next(x for x in _nodes(html) if x.get("id") == eid)
    near = [n, *n.ancestors(), *list(n.walk())[1:]]
    return any("role" in m.attrs and ar.role_pick(m) != _axe_reads(m) for m in near)


def _li_dropped_near(html: str, eid: str) -> bool:
    """`aria-v16`: the element, something around it or something inside it is an `<li>` with no
    role attribute that Chromium drops because its list's role isn't written `list`
    (`tests/test_aria_list_item_roles.py`); axe-core keeps it a list item."""
    n = next(x for x in _nodes(html) if x.get("id") == eid)
    near = [n, *n.ancestors(), *list(n.walk())[1:]]
    return any(m.tag == "li" and "role" not in m.attrs and ar.li_dropped(m) for m in near)


def test_nothing_passed_that_axe_core_refuses():
    looser, _ = _compare()
    differs = [x for x in looser if _chromium_differs(x[0], x[1])]
    dropped = [x for x in looser if x not in differs and _li_dropped_near(x[0], x[1])]
    assert [x for x in looser if x not in differs and x not in dropped] == []
    # aria-v10: two lists written as role="region" with no name, which Chromium reads as lists
    assert sorted(e for _h, e, _r in differs) == ["t1202-7", "t2391-3"]
    # aria-v16: a <ul role="menu"> whose <li> Chromium drops, so the menu item in it counts
    assert sorted((e, r) for _h, e, r in dropped) == [("t2038-1", CHILDREN), ("t2038-4", PARENT)]


def test_stricter_than_axe_core_only_on_empty_containers_and_hidden_elements():
    _, stricter = _compare()
    assert 300 < len(stricter) < 3000
    chromium = []
    for html, eid, rule, asked in stricter:
        n = next(x for x in _nodes(html) if x.get("id") == eid)
        if asked:  # axe-core asks a person to look at an empty list; this fails it
            ids, _o = ar.index(_nodes(html))
            if rule == CHILDREN and "holds no" in (ar.children_problem(n, ids) or ""):
                continue
        elif ar.screen_hidden(n):  # axe-core skips elements nobody can hear
            continue
        # aria-v10: otherwise only where Chromium reads a role there that axe-core doesn't
        assert _chromium_differs(html, eid), (html, eid, rule, asked)
        chromium.append((html, eid, rule))
    assert [e for _h, e, _r in chromium] == ["t38-1"]   # role="tab button": Chromium reads a tab


def test_every_empty_container_axe_core_asks_about_is_failed():
    asked = [(c["html"], eid) for c in RECORDED["cases"] for eid, rules in c["incomplete"].items()
             if CHILDREN in rules]
    assert len(asked) > 100
    for html, eid in asked:
        assert CHILDREN in _verdicts(html)[eid], html


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("html,role", [
    ('<div id="x">a</div>', None), ('<ul id="x"></ul>', "list"), ('<div id="x" role="none">a</div>', None),
    ('<div id="x" role="none" aria-label="a">a</div>', None),
    ('<ul id="x" role="none" aria-label="a"></ul>', "list"),  # a global attribute undoes "none"
    ('<ul id="x" role="presentation" tabindex="0"></ul>', "list"),  # so does focus
    ('<x-y id="x" role="none" tabindex="0">a</x-y>', None),
    ('<div id="x" role="doc-endnotes">a</div>', None),  # DPUB roles aren't read going up
    ('<div id="x" role="Tab">a</div>', "tab"), ('<div id="x" role=" tab ">a</div>', "tab"),
    ('<div id="x" role="tab button">a</div>', "tab"),   # aria-v10: the first word Chromium knows
    ('<div id="x" role="widget tab">a</div>', "tab"), ('<div id="x" role="widget">a</div>', None),
    ('<div id="x" role="region">a</div>', None), ('<div id="x" role="region" title="r">a</div>', "region"),
    ('<ul role="none"><li id="x">a</li></ul>', None),  # an <li> in a "none" list is no item
    # aria-v16: the list is back, but Chromium still drops its <li> (until 0.5.313 "listitem",
    # axe-core's answer; recorded in tests/list_item_roles_chromium.json)
    ('<ul role="none" aria-label="a"><li id="x">a</li></ul>', None),
    ('<table role="none"><tbody><tr id="x"><td>a</td></tr></tbody></table>', None),
    ('<table role="grid"><tbody><tr><td id="x">a</td></tr></tbody></table>', "gridcell"),
    ('<dl role="none"><div><dt id="x">a</dt></div></dl>', None),
    ('<img id="x" alt="">', None), ('<a id="x" href="/">a</a>', "link"),
])
def test_resolved_role(html, role):
    nodes = _nodes(html)
    ids, _o = ar.index(nodes)
    assert ar.resolved_role(ids["x"], ids) == role


@pytest.mark.parametrize("html,hidden", [
    ('<div id="x">a</div>', False), ('<div id="x" hidden>a</div>', True),
    ('<div id="x" aria-hidden="TRUE">a</div>', True), ('<div id="x" aria-hidden="false">a</div>', False),
    ('<div aria-hidden="true"><span id="x">a</span></div>', True),
    ('<div id="x" inert>a</div>', True), ('<div style="DISPLAY : none"><b id="x">a</b></div>', True),
    ('<div id="x" style="visibility:hidden">a</div>', True),
    # aria-v26 (0.5.334): `visibility` is inherited, so the child is hidden too unless it says
    # `visible` itself (Chromium 159, `tests/visibility_ax_chromium.json`); until 0.5.333 this
    # case said False, reading "can be made visible again" as "is visible"
    ('<div style="visibility:hidden"><b id="x">a</b></div>', True),
    ('<div style="visibility:hidden"><b id="x" style="visibility:visible">a</b></div>', False),
    ('<details><summary id="x">s</summary>a</details>', False),
    ('<details><summary>s</summary><div id="x">a</div></details>', True),
    ('<details open><summary>s</summary><div id="x">a</div></details>', False),
    ('<template><div id="x">a</div></template>', True),
])
def test_screen_hidden(html, hidden):
    ids, _o = ar.index(_nodes(html))
    assert ar.screen_hidden(ids["x"]) is hidden


def test_aria_owns_from_around_the_element_counts():
    # the listbox owns the wrapper; the option inside it is then in the listbox
    assert _structure('<div role="listbox" aria-owns="w"></div><div id="w"><div role="option">a</div></div>') == []
    # the first owner in the page is the one that counts
    assert _structure('<div role="list" aria-owns="o"><div role="listitem">a</div></div>'
                      '<div role="listbox" aria-owns="o"></div><div id="o" role="option">a</div>') \
        and not any("option" in p and "must sit" in p for p in _structure(
            '<div role="listbox" aria-owns="o"></div><div role="list" aria-owns="o"><div role="listitem">a</div></div>'
            '<div id="o" role="option">a</div>'))


def test_owns_cycles_and_duplicates_end():
    t = time.monotonic()
    _structure('<div id="a" role="list" aria-owns="a b b a"><div id="b" aria-owns="a">x</div></div>')
    _structure('<div id="a" role="tablist" aria-owns="c"><div id="c"><div aria-owns="a"></div></div></div>')
    assert time.monotonic() - t < 2


def test_a_big_list_is_quick():
    items = "".join(f'<li>{i}</li>' for i in range(20_000))
    owns = " ".join(f"i{i}" for i in range(5_000))
    extra = "".join(f'<div id="i{i}" role="listitem">{i}</div>' for i in range(5_000))
    t = time.monotonic()
    assert _structure(f'<ul role="list">{items}</ul>') == []
    assert _structure(f'<div role="list" aria-owns="{owns}"></div>{extra}') == []
    deep = '<div role="tree">' + '<div role="group">' * 300 + '<div role="treeitem">x</div>' + "</div>" * 301
    assert _structure(deep) == []
    assert time.monotonic() - t < 10


def test_odd_strings_never_crash():
    r = random.Random(11)
    alphabet = ["role", "=", '"', " ", "<", ">", "</div>", "list", "listitem", "tab", "tablist", "none",
                "aria-owns", "id", "x", "hidden", "group", "row", "cell", "/", "\0", "é", "-"]
    for _ in range(2000):
        s = "".join(r.choice(alphabet) for _ in range(r.randint(0, 40)))
        _structure(f'<div role="{s}" aria-owns="{s}" id="{s}"><span {s}>{s}</span></div>')


def test_messages_name_the_element_and_the_roles():
    [p] = _structure('<div id="steps" role="tablist"><a class="x" href="/">x</a><span aria-label="a">a</span>'
                     '<b tabindex="0">b</b><i aria-live="off">c</i></div>')
    assert p.startswith("<div id='steps'>: role=\"tablist\" may only hold \"tab\" items")
    assert "<a class='x'> (role \"link\")" in p and "<span> (no role)" in p and "and 1 more" in p


# ------------------------------------------------------------------ the tables

def test_required_tables_match_aria_1_2():
    assert len(T.REQUIRED_CONTEXT) == 14 and len(T.REQUIRED_OWNED) == 13
    for table in (T.REQUIRED_CONTEXT, T.REQUIRED_OWNED):
        for role, others in table.items():
            assert role in T.ROLES and others and all(o in T.ROLES for o in others), role
    assert T.REQUIRED_CONTEXT["tab"] == ("tablist",) and T.REQUIRED_OWNED["tablist"] == ("tab",)
    assert "group" in T.REQUIRED_CONTEXT["treeitem"] and "listitem" in T.REQUIRED_OWNED["list"]
