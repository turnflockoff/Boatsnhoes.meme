"""Tests for `aria-v23`: fourteen more tags are read the way Chromium reads them.

0.5.323 wrote down that other tags Chromium gives a role axe-core's table doesn't (`<blockquote>`,
`<code>`, `<strong>`, `<em>`, `<time>`, `<del>`, `<ins>`, `<sub>`, `<sup>`, `<caption>`, ...) were
still read as no role by `aria_check.chromium_role`. The record is
`tests/more_tag_roles_chromium.json`, written by `tests/make_more_tag_roles_chromium.py` in
Chromium 159: 333 pages, 1,158 elements with an id, each with Chromium's role, name and parent.
The answer key comes from those recorded answers only, not from the checker. See the 0.5.324
BUILD-LOG entry."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORD = TESTS / "more_tag_roles_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
PLAIN = ("none", "generic")   # what chromium_role reads as None
UNDONE = "doesn't hide this"
LABEL = "doesn't ignore it there"
BEFORE = {"p": "paragraph", "form": "form"}   # aria-v22's table, the 0.5.323 reading

sys.path.insert(0, str(TESTS))
try:
    import make_more_tag_roles_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _nodes(html: str, first: str = '<p id="L">From L</p>') -> list:
    """The page as the recorder wrote it: `<p id="L">` first, then the case."""
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{first}{html}</body></html>").root.walk())[1:]


def _want(role: str) -> str | None:
    return None if role in PLAIN else role


def _targets():
    """(case id, element, ids, taken, Chromium's role) for every recorded target (`id="t.."`)."""
    for case in DATA["cases"]:
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids = ar.index(nodes)[0]
        taken = ar.owns_graph(nodes, ids)[0]
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid.startswith("t"):
                yield case["id"], n, ids, taken, roles[eid]


def _off() -> list:
    return [(c, n.tag, role) for c, n, ids, taken, role in _targets()
            if ar.chromium_role(n, ids, taken) != _want(role)]


@pytest.fixture
def rule_0_5_323(monkeypatch):
    """The 0.5.323 reading: only `<p>` and `<form>` get a role from the tag."""
    monkeypatch.setattr(ar, "_CHROMIUM_TAG_ROLES", dict(BEFORE))


def _said(html: str, key: str, eid: str = "t") -> list[str]:
    nodes = _nodes(html, "")
    n = next(x for x in nodes if x.attrs.get("id") == eid)
    return [m for m in ar.check_element(n, ar.index(nodes)[0]) if key in m]


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_more_tag_roles_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 333
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1158


def test_record_pages_are_the_generators_pages():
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
    """Chromium's own answers (not the checker's), for the pages written by hand."""
    got = [DATA["cases"][i]["chromium"]["roles"]["t1"] for i in range(DATA["hand"])]
    assert got[:14] == list(gen.PROBED.values())                      # each tag, plain
    assert got[14:] == ["strong", "time",                              # empty still counts
                        "code", "blockquote", "emphasis", "mark",      # words passed over
                        "none", "none",                                # none hides them
                        "strong", "superscript", "emphasis", "group",  # undone
                        "none",                                        # a none that sticks
                        "generic", "note", "paragraph",                # a role that wins
                        "code", "strong", "caption"]                   # in a list, a button, a hidden table


def test_record_holds_enough():
    targets = list(_targets())
    assert len(targets) == 647
    tags = {n.tag for _c, n, *_r in targets}
    assert tags == set(gen.PROBED)


def test_the_generator_and_the_checker_list_the_same_tags():
    """One list of fourteen: what the recorder probed is what `aria-v23` added."""
    added = {t: r for t, r in ar._CHROMIUM_TAG_ROLES.items() if t not in BEFORE}
    assert added == gen.PROBED


# ------------------------------------------------------------------ the roles

def test_roles_match_chromium():
    assert _off() == []


def test_the_0_5_323_reading_was_wrong_here(rule_0_5_323):
    off = _off()
    assert len(off) == 436
    assert {tag for _c, tag, _r in off} == set(gen.PROBED)
    assert all(role not in PLAIN for _c, _t, role in off)   # each one a role Chromium announces


@pytest.mark.parametrize("tag", sorted(gen.PROBED))
def test_axe_cores_reading_is_unchanged(tag):
    """`implicit_role` (the port of axe-core's table) still gives these tags no role."""
    nodes = _nodes(gen.target(tag, ' id="t"'), "")
    n = next(x for x in nodes if x.attrs.get("id") == "t")
    assert ar.implicit_role(n) is None and ar.resolved_role(n) is None


@pytest.mark.parametrize("html, role", [
    ('<strong id="t">x</strong>', "strong"),
    ('<s id="t">x</s>', "deletion"),
    ('<hgroup id="t">x</hgroup>', "group"),
    ('<code role="foo" id="t">x</code>', "code"),
    ('<strong role="none" id="t">x</strong>', None),
    ('<code role="region none" tabindex="0" id="t">x</code>', None),   # the none sticks
    ('<strong role="generic" id="t">x</strong>', None),
    ('<blockquote role="note" id="t">x</blockquote>', "note"),
])
def test_chromium_role_by_hand(html, role):
    nodes = _nodes(html, "")
    ids = ar.index(nodes)[0]
    n = next(x for x in nodes if x.attrs.get("id") == "t")
    assert ar.chromium_role(n, ids, ar.owns_graph(nodes, ids)[0]) == role


# ------------------------------------------------------------------ the messages

def _none_targets():
    for cid, n, ids, taken, role in _targets():
        if ar.explicit_role(n) in ar._PRESENTATIONAL:
            yield cid, n, ids, role


def test_a_message_appears_exactly_where_chromium_announces_the_tag():
    """Every `role="none"`/`"presentation"` target Chromium still announces gets `aria-v21`'s or
    `aria-v20`'s message, and none Chromium hides or reads as generic does."""
    right = 0
    for cid, n, ids, role in _none_targets():
        said = [m for m in ar.check_element(n, ids) if UNDONE in m or LABEL in m]
        assert bool(said) == (_want(role) is not None), (cid, n.tag, role, said)
        right += bool(said)
    assert right == 67


def test_the_0_5_323_reading_said_nothing_there(rule_0_5_323):
    said = sum(1 for _c, n, ids, role in _none_targets()
               if _want(role) is not None and any(UNDONE in m for m in ar.check_element(n, ids)))
    assert said == 0


def test_each_message_names_chromiums_role():
    seen = 0
    for _cid, n, ids, role in _none_targets():
        for m in ar.check_element(n, ids):
            if UNDONE in m or LABEL in m:
                seen += 1
                got = re.search(r'reads (?:it|this <[a-z]+>) as "([A-Za-z]+)"', m)
                assert got and got.group(1) == _want(role), m
    assert seen == 67


@pytest.mark.parametrize("html, role", [
    ('<strong role="none" tabindex="-1" id="t">x</strong>', "strong"),
    ('<del role="none" tabindex="0" id="t">x</del>', "deletion"),
    ('<sup role="none" aria-live="polite" id="t">x</sup>', "superscript"),
    ('<address role="presentation" aria-describedby="" id="t">x</address>', "group"),
])
def test_undone_none_names_the_role(html, role):
    got = _said(html, UNDONE)
    assert len(got) == 1 and f'reads it as "{role}"' in got[0]


def test_a_label_names_the_role():
    got = _said('<em role="none" aria-label="Lbl" id="t">x</em>', LABEL)
    assert len(got) == 1 and 'reads this <em> as "emphasis"' in got[0] and 'names it "Lbl"' in got[0]


@pytest.mark.parametrize("html", [
    '<strong role="none" id="t">x</strong>',
    '<time role="presentation" id="t">x</time>',
    '<code role="region none" tabindex="0" id="t">x</code>',
    '<strong role="none" aria-hidden="false" id="t">x</strong>',
])
def test_no_message_where_none_holds(html):
    assert _said(html, UNDONE) == [] and _said(html, LABEL) == []


def test_the_real_site_is_unchanged():
    """No page on the site puts `role="none"` or `"presentation"` on any of the fourteen tags, so
    nothing new is said there."""
    root = PROTO.parent
    for page in sorted(root.glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())
        assert not any(UNDONE in m for m in ar.check_nodes(nodes)), page.name


def test_help_names_aria_v23():
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v23" in out
