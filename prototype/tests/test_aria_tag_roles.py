"""Tests for `aria-v22`: a `<p>` and a `<form>` are read the way Chromium reads them.

0.5.321 wrote down that `aria_check.chromium_role` read a plain `<p>` as no role where Chromium
says `paragraph`, and a `<form>` with no name as no role where Chromium 159 says `form` (axe-core's
table, which `implicit_role` ports, has no `paragraph` and wants a name for `form`). The record is
`tests/tag_roles_chromium.json`, written by `tests/make_tag_roles_chromium.py` in Chromium 159:
320 pages, 1,088 elements with an id, each with Chromium's role, name and parent. The answer key
comes from those recorded answers only, not from the checker. The other Chromium records in this
folder, made for other rules, are replayed too: data this fix wasn't tuned on. See the 0.5.323
BUILD-LOG entry."""
from __future__ import annotations

import glob
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORD = TESTS / "tag_roles_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
SAME = {"image": "img", "DisclosureTriangle": "button"}   # Chromium's own words for ARIA roles
PLAIN = ("none", "generic")   # what chromium_role reads as None
UNDONE = "doesn't hide this"
LABEL = "may not have aria-label"


def _nodes(html: str, first: str = '<p id="L">From L</p>') -> list:
    """The page as the recorder wrote it: `<p id="L">` first, then the case."""
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{first}{html}</body></html>").root.walk())[1:]


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _page(nodes: list) -> tuple[dict, dict]:
    ids = ar.index(nodes)[0]
    return ids, ar.owns_graph(nodes, ids)[0]


def _targets():
    """(case id, element, ids, taken, Chromium's role) for every recorded `<p>` or `<form>` target."""
    for case in DATA["cases"]:
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids, taken = _page(nodes)
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid.startswith("t"):
                yield case["id"], n, ids, taken, roles[eid]


def _off() -> list:
    return [(c, n.tag, role) for c, n, ids, taken, role in _targets()
            if ar.chromium_role(n, ids, taken) != _want(role)]


@pytest.fixture
def rule_0_5_322(monkeypatch):
    """The 0.5.322 reading: no `paragraph`, and a `<form>` needs a name (axe-core's table)."""
    monkeypatch.setattr(ar, "_CHROMIUM_TAG_ROLES", {})


def _one(html: str, key: str, eid: str = "t") -> list[str]:
    nodes = _nodes(html, "")
    n = next(x for x in nodes if x.attrs.get("id") == eid)
    return [m for m in ar.check_element(n, ar.index(nodes)[0]) if key in m]


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_tag_roles_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 320
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1088


def test_record_pages_are_the_generators_pages():
    sys.path.insert(0, str(TESTS))
    try:
        import make_tag_roles_chromium as gen
    finally:
        sys.path.remove(str(TESTS))
    assert [c["html"] for c in DATA["cases"]] == gen.cases()


def test_parser_builds_chromiums_page():
    for case in DATA["cases"]:
        parents = case["chromium"]["parents"]
        for n in _nodes(case["html"]):
            eid = n.attrs.get("id")
            if eid is None:
                continue
            up = next((a.attrs.get("id") for a in ar._ancestors(n) if a.tag not in ("body", "html")), None)
            assert up == parents[eid], (case["id"], eid)


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for the twenty pages written by hand."""
    got = [DATA["cases"][i]["chromium"]["roles"]["t1"] for i in range(DATA["hand"])]
    assert got == ["paragraph", "form", "paragraph", "form",            # plain, empty, unnamed
                   "paragraph", "paragraph", "form", "generic", "paragraph",   # words passed over
                   "form",                                              # a name changes nothing
                   "none", "none", "paragraph", "form", "paragraph", "form",   # none, and undone
                   "none",                                              # a none that sticks
                   "generic", "listitem", "paragraph"]


def test_record_holds_enough():
    targets = list(_targets())
    assert len(targets) == 610
    tags = [n.tag for _c, n, *_r in targets]
    assert tags.count("p") > 250 and tags.count("form") > 250
    roles = [r for *_x, r in targets]
    assert roles.count("paragraph") > 200 and roles.count("form") > 150 and roles.count("none") > 100


# ------------------------------------------------------------------ roles

def test_roles_match_chromium():
    assert _off() == []


def test_the_0_5_322_reading_got_paragraphs_and_forms_wrong(rule_0_5_322):
    off = _off()
    assert len(off) == 373
    assert {(tag, role) for _c, tag, role in off} == {("p", "paragraph"), ("form", "form")}


def test_an_unnamed_form_is_a_form_in_chromium():
    """ARIA and axe-core want a name for `form`; Chromium 159 doesn't, for the `<form>` tag."""
    unnamed = [(n, ids, taken, role) for _c, n, ids, taken, role in _targets()
               if n.tag == "form" and not ar._chromium_named(n) and role == "form"]
    assert len(unnamed) > 50
    assert all(ar.chromium_role(n, ids, taken) == "form" for n, ids, taken, _r in unnamed)


def test_axe_cores_reading_is_unchanged():
    """`implicit_role` stays a port of axe-core's table: this pass changes only `chromium_role`."""
    p, form, named = _nodes('<p id="a">p</p><form id="b">f</form><form id="c" aria-label="F">f</form>', "")[2:5]
    assert ar.implicit_role(p) is None and ar.implicit_role(form) is None
    assert ar.implicit_role(named) == "form"
    assert ar.resolved_role(p) is None and ar.resolved_role(form) is None


# records made after 0.5.323 with this file's own recorder machinery (0.5.324's
# `make_more_tag_roles_chromium.py` imports its wrappers and attributes, 0.5.325's
# `make_ua_hidden_chromium.py` and 0.5.326's `make_svg_roles_chromium.py` its page reader, and
# 0.5.334's `make_visibility_ax_chromium.py` too): not "other rules", so left out here; their own
# test files replay them
LATER = {"more_tag_roles_chromium.json", "ua_hidden_chromium.json", "svg_roles_chromium.json",
         "visibility_ax_chromium.json"}


def _other_records():
    """(record name, element, ids, taken, Chromium's role) for every `<p>` and `<form>` in the
    other Chromium records that note roles, parsed with whichever first line the recorder used
    (the one that builds Chromium's parents)."""
    for f in sorted(glob.glob(str(TESTS / "*_chromium.json"))):
        if f == str(RECORD) or Path(f).name in LATER:
            continue
        data = json.loads(Path(f).read_text(encoding="utf-8"))
        cases = data.get("cases") if isinstance(data, dict) else None
        if not cases or not isinstance(cases[0].get("chromium"), dict) or "roles" not in cases[0]["chromium"]:
            continue
        for case in cases:
            ch = case["chromium"]
            if ch is None:
                continue
            for first in ("", '<p id="L">From L</p>'):
                nodes = _nodes(case["html"], first)
                seen: dict = {}
                for n in nodes:
                    i = n.attrs.get("id")
                    if i and i not in seen:
                        seen[i] = n.parent.attrs.get("id") if n.parent is not None else None
                if all(seen.get(k, "?") == v for k, v in ch["parents"].items()):
                    break
            else:
                raise AssertionError(f"{f} {case['id']}: no first line builds Chromium's page")
            ids, taken = _page(nodes)
            done: set = set()
            for n in nodes:
                eid = n.attrs.get("id")
                if n.tag not in ("p", "form") or not eid or eid in done or eid not in ch["roles"]:
                    continue
                done.add(eid)
                if any(ar.screen_hidden(a) for a in (n, *ar._ancestors(n))):
                    continue
                yield Path(f).name, n, ids, taken, ch["roles"][eid]


def test_other_records_agree_too():
    """1,462 `<p>` and `<form>` recorded for six other rules, none of them made for this one."""
    got = list(_other_records())
    assert len(got) == 1462
    assert len({name for name, *_r in got}) == 6
    assert [(name, n.tag, role) for name, n, ids, taken, role in got
            if ar.chromium_role(n, ids, taken) != _want(role)] == []


def test_other_records_the_0_5_322_reading(rule_0_5_322):
    off = sum(1 for _f, n, ids, taken, role in _other_records() if ar.chromium_role(n, ids, taken) != _want(role))
    assert off == 1284


# ------------------------------------------------------------------ when the tag decides

@pytest.mark.parametrize("html, decides", [
    ('<p id="t">p</p>', True),
    ('<p role="" id="t">p</p>', True),
    ('<p role="foo" id="t">p</p>', True),
    ('<p role="region" id="t">p</p>', True),          # passed over: no name
    ('<form role="form" id="t">f</form>', True),      # passed over: no name
    ('<p role="none" tabindex="-1" id="t">p</p>', True),
    ('<form role="none" aria-describedby="" id="t">f</form>', True),
    ('<p role="none" id="t">p</p>', False),
    ('<p role="generic" id="t">p</p>', False),
    ('<p role="note" id="t">p</p>', False),
    ('<p role="form none" tabindex="0" id="t">p</p>', False),   # the none sticks
    ('<p role="region" aria-label="R" id="t">p</p>', False),    # a named region is a region
])
def test_tag_decides(html, decides):
    nodes = _nodes(html, "")
    ids, taken = _page(nodes)
    n = next(x for x in nodes if x.attrs.get("id") == "t")
    assert ar._tag_decides(n, ids, taken) is decides


def test_an_item_outside_its_container_falls_back_to_its_tag():
    """`<p role="listitem">` with no list around it: Chromium drops the item role (`aria-v9`) and
    the tag decides; inside a list it stays a list item."""
    for html, want in (('<p role="listitem" id="t">p</p>', "paragraph"),
                       ('<div role="list"><p role="listitem" id="t">p</p></div>', "listitem"),
                       ('<form role="listitem" id="t">f</form>', "form")):
        nodes = _nodes(html, "")
        ids, taken = _page(nodes)
        n = next(x for x in nodes if x.attrs.get("id") == "t")
        assert ar.chromium_role(n, ids, taken) == want, html


# ------------------------------------------------------------------ the messages it changes

def test_undone_none_on_a_paragraph_is_said():
    m = _one('<p role="none" tabindex="-1" id="t">p</p>', UNDONE)
    assert len(m) == 1 and 'reads it as "paragraph"' in m[0] and "tabindex" in m[0]


def test_undone_none_on_an_unnamed_form_is_said():
    m = _one('<form role="none" aria-live="polite" id="t">f</form>', UNDONE)
    assert len(m) == 1 and 'reads it as "form"' in m[0] and "aria-live" in m[0]
    m = _one('<form role="none" aria-describedby="" id="t">f</form>', UNDONE)
    assert len(m) == 1 and "aria-describedby (even empty)" in m[0]


def test_a_label_on_a_paragraph_names_its_role():
    m = _one('<p role="none" aria-label="Lbl" id="t">p</p>', LABEL)
    assert len(m) == 1 and 'reads this <p> as "paragraph"' in m[0] and 'keep its role "paragraph"' in m[0]


@pytest.mark.parametrize("html", [
    '<p role="none" id="t">p</p>',                        # none holds: hidden as meant
    '<form role="presentation" id="t">f</form>',
    '<p role="form none" tabindex="0" id="t">p</p>',      # the none sticks (Chromium: none)
    '<p id="t">p</p>',
    '<form id="t">f</form>',
])
def test_no_message_where_chromium_hides_it_or_nothing_is_asked(html):
    assert _one(html, UNDONE) == [] and _one(html, LABEL) == []


def test_the_real_site_is_unchanged():
    """No page on the site has `role="none"` or `"presentation"` on a `<p>` or `<form>`, so
    nothing new is said there."""
    root = PROTO.parent
    for page in sorted(root.glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())
        assert not any(UNDONE in m for m in ar.check_nodes(nodes)), page.name


def test_help_names_aria_v22():
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v22" in out
