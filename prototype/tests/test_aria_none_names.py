"""Tests for `aria-v20`: a label on `role="none"` is read the way Chromium reads it.

ARIA prohibits `aria-label` and `aria-labelledby` on `none` and `presentation`, and until 0.5.320
`aria_check` said so with "(screen readers ignore it there)". Chromium 159 does the opposite: any
such attribute undoes the `none`, the element keeps its own role, and a label with text becomes
its name (0.5.316 wrote this down as a limit). The record is `tests/none_names_chromium.json`,
written by `tests/make_none_names_chromium.py` in Chromium 159: 320 pages, 1,028 elements with an
id, each with Chromium's role, name and parent. The answer key comes from those recorded answers
only, not from the checker. See the 0.5.321 BUILD-LOG entry."""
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
RECORD = TESTS / "none_names_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
SAME = {"image": "img"}   # Chromium's name for the ARIA role img
OLD = "(screen readers ignore it there)"
KEPT_PLAIN = ("generic",)   # the role the checker's chromium_role reads as None (aria-v22: until
# 0.5.322 "paragraph" and an unnamed "form" were read as None too)


def _nodes(html: str) -> list:
    """The page as the recorder wrote it: `<p id="L">` first, then the case."""
    return list(ac.parse_html(f'<!DOCTYPE html><html><body><p id="L">From L</p>{html}</body></html>')
                .root.walk())[1:]


def _ids(nodes: list) -> dict:
    return ar.index(nodes)[0]


def _msgs(html: str, eid: str = "t1") -> list[str]:
    nodes = _nodes(html)
    n = next(x for x in nodes if x.attrs.get("id") == eid)
    return [m for m in ar.check_element(n, _ids(nodes)) if "may not have aria-label" in m]


def _one(html: str, eid: str = "t1") -> str:
    got = _msgs(html, eid)
    assert len(got) == 1, got
    return got[0]


def _targets():
    """(case id, element id, Chromium's role, Chromium's name, the checker's label messages) for
    every recorded element that gets one."""
    for case in DATA["cases"]:
        ch = case["chromium"]
        nodes = _nodes(case["html"])
        ids = _ids(nodes)
        for n in nodes:
            eid = n.attrs.get("id")
            if eid is None or eid == "L":
                continue
            got = [m for m in ar.check_element(n, ids) if "may not have aria-label" in m]
            if got:
                yield case["id"], eid, ch["roles"][eid], ch["names"][eid], got


def _disagrees(role: str, name: str | None, m: str) -> str | None:
    """Why message `m` contradicts Chromium's recorded role and name, or None."""
    if OLD in m:
        return None if role == "none" else "says ignored, Chromium keeps it"
    if role == "none":
        return "says kept, Chromium ignores it"
    said = re.search(r'reads this <[a-z0-9]+> as "([a-z]+)"', m)
    if said and said.group(1) != SAME.get(role, role):
        return f"says {said.group(1)}, Chromium {role}"
    if not said and role not in KEPT_PLAIN:
        return f"names no role, Chromium {role}"
    label = re.search(r'names it "([^"]*)"', m)
    if label and label.group(1) != name:
        return f"says named {label.group(1)!r}, Chromium {name!r}"
    if "names it from its aria-labelledby" in m and "From L" not in (name or ""):
        return f"says named from aria-labelledby, Chromium {name!r}"
    return None


@pytest.fixture
def rule_0_5_320(monkeypatch):
    """The 0.5.320 reading: a label on `role="none"` is said to be ignored, one message per
    attribute, with no regard for the list message."""
    def old(n, role, used, ids=None):
        used = [p for p in used if (n.attrs.get(p) or "").strip()]   # 0.5.320 stripped Unicode spaces too
        return f'role="{role}" may not have {used[0]} {OLD}' if used else None
    monkeypatch.setattr(ar, "none_name_problem", old)


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_none_names_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 320
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1028


def test_record_pages_are_the_generators_pages():
    sys.path.insert(0, str(TESTS))
    try:
        import make_none_names_chromium as gen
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
    """Chromium's own answers (not the checker's): any label undoes `role="none"`, a label with
    text is the name, a `<section>` needs that name to be a region, and a `none` reached by passing
    over an unnamed `region` sticks."""
    def got(page: int) -> tuple:
        ch = DATA["cases"][page]["chromium"]
        return ch["roles"]["t1"], ch["names"]["t1"]
    assert got(0) == ("list", "Lbl") and got(1) == ("list", "From L") and got(2)[0] == "none"
    assert [got(i) for i in range(3, 7)] == [("navigation", "Lbl"), ("navigation", ""),
                                            ("navigation", ""), ("navigation", "")]
    assert got(7) == ("generic", "Lbl") and got(8) == ("heading", "Lbl") and got(9) == ("heading", "h")
    assert got(10) == ("region", "Lbl") and got(11) == ("generic", "")
    assert got(12) == ("image", "Lbl") and got(13) == ("table", "Lbl") and got(14) == ("button", "Lbl")
    assert got(15)[0] == "none" and got(16)[0] == "none" and got(17) == ("navigation", "Lbl")
    assert got(18) == ("navigation", "\u00a0")


# ------------------------------------------------------------------ against the record

def test_every_label_message_agrees_with_chromium():
    wrong = [(c, e, why) for c, e, role, name, got in _targets() for m in got
             if (why := _disagrees(role, name, m))]
    assert wrong == []


def test_one_message_per_element():
    assert all(len(got) == 1 for *_x, got in _targets())


def test_message_counts():
    kinds = {"ignored": 0, "reads": 0, "keeps": 0}
    for *_x, got in _targets():
        m = got[0]
        kinds["ignored" if OLD in m else "reads" if "reads this" in m else "keeps"] += 1
    assert kinds == {"ignored": 4, "reads": 221, "keeps": 53}   # aria-v22: 19 <p> and <form> now named


def test_the_0_5_322_reading_named_no_role_for_paragraphs_and_forms(monkeypatch):
    """Until 0.5.322 `chromium_role` had no `paragraph` and wanted a name for `form`, so 19 label
    messages said only that Chromium "keeps" the element, though Chromium names its role."""
    monkeypatch.setattr(ar, "_CHROMIUM_TAG_ROLES", {})
    kinds = {"ignored": 0, "reads": 0, "keeps": 0}
    for *_x, got in _targets():
        kinds["ignored" if OLD in got[0] else "reads" if "reads this" in got[0] else "keeps"] += 1
    assert kinds == {"ignored": 4, "reads": 202, "keeps": 72}


def test_the_0_5_320_reading_said_ignored_where_chromium_kept(rule_0_5_320):
    wrong = {(c, e) for c, e, role, name, got in _targets() for m in got if _disagrees(role, name, m)}
    assert len(wrong) == 259


def test_lists_the_list_message_covers_say_it_once(rule_0_5_320, monkeypatch):
    """Every element that lost its label message to `dropped_items_problem` has that message."""
    old = {(c, e) for c, e, *_r in _targets()}
    monkeypatch.undo()
    new = {(c, e) for c, e, *_r in _targets()}
    gone = old - new
    assert len(gone) == 17
    by_id = {c["id"]: c for c in DATA["cases"]}
    for c, e in gone:
        nodes = _nodes(by_id[c]["html"])
        n = next(x for x in nodes if x.attrs.get("id") == e)
        assert n.tag in ar._LIST_TAGS
        assert "is undone by" in (ar.dropped_items_problem(n, _ids(nodes)) or "")


# ------------------------------------------------------------------ the message itself

@pytest.mark.parametrize("html, role", [
    ('<nav role="none" aria-label="Lbl" id="t1">n</nav>', "navigation"),
    ('<h2 role="none" aria-label="Lbl" id="t1">h</h2>', "heading"),
    ('<section role="none" aria-label="Lbl" id="t1">s</section>', "region"),
    ('<table role="none" aria-label="Lbl" id="t1"><tr><td>c</td></tr></table>', "table"),
    ('<img alt="pic" role="presentation" aria-label="Lbl" src="x.png" id="t1">', "img"),
    ('<button role="none" aria-label="Lbl" id="t1">b</button>', "button"),
    ('<nav role="foo none" aria-label="Lbl" id="t1">n</nav>', "navigation"),
    ('<form role="none" aria-label="Lbl" id="t1">f</form>', "form"),
    ('<p role="none" aria-label="Lbl" id="t1">p</p>', "paragraph"),   # aria-v22: until 0.5.322 "keeps"
])
def test_names_the_role_chromium_keeps(html, role):
    m = _one(html)
    assert f'as "{role}"' in m and OLD not in m and "Chromium doesn't ignore it there" in m
    assert 'names it "Lbl"' in m and f'keep its role "{role}"' in m


@pytest.mark.parametrize("tag", ["div", "span"])   # aria-v22: a <p> names its role now
def test_a_tag_with_no_role_to_go_back_to_is_kept_in_the_tree(tag):
    m = _one(f'<{tag} role="none" aria-label="Lbl" id="t1">x</{tag}>')
    assert f"keeps this <{tag}> in its accessibility tree" in m and 'names it "Lbl"' in m


def test_the_old_wording_and_the_attribute_stay_named():
    m = _one('<div role="none" aria-label="x" id="t1">x</div>')
    assert m.startswith("<div id='t1'>: role=\"none\" may not have aria-label, ")
    assert "remove aria-label so role=\"none\" hides it as meant" in m


def test_presentation_is_named_as_written():
    m = _one('<nav role="presentation" aria-label="Lbl" id="t1">n</nav>')
    assert 'role="presentation" may not have aria-label' in m and 'drop role="presentation"' in m


def test_both_attributes_make_one_message_named_from_labelledby():
    m = _one('<nav role="none" aria-label="Lbl" aria-labelledby="L" id="t1">n</nav>')
    assert "may not have aria-label and aria-labelledby" in m
    assert "names it from its aria-labelledby" in m and '"Lbl"' not in m


def test_labelledby_to_a_missing_id_names_nothing():
    m = _one('<nav role="none" aria-labelledby="zz" id="t1">n</nav>')
    assert 'as "navigation"' in m and "names it" not in m


def test_labelledby_with_one_missing_id_still_names():
    assert "names it from its aria-labelledby" in _one('<nav role="none" aria-labelledby="zz L" id="t1">n</nav>')


def test_a_section_with_no_real_name_is_kept_not_a_region():
    m = _one('<section role="none" aria-labelledby="zz" id="t1">s</section>')
    assert "keeps this <section> in its accessibility tree" in m and "region" not in m


def test_a_unicode_space_label_is_a_name():
    m = _one('<nav role="none" aria-label="&#160;" id="t1">n</nav>')
    assert 'names it "\u00a0" (only Unicode spaces, which Chromium counts as a name)' in m


@pytest.mark.parametrize("html", [
    '<nav role="region none" aria-labelledby="zz" id="t1">n</nav>',
])
def test_a_none_that_sticks_keeps_the_old_message(html):
    assert OLD in _one(html)


def test_an_empty_or_blank_label_gets_no_label_message():
    """Unchanged: ARIA's prohibition is about a label with text (a blank one undoes the `none`
    in Chromium too; since 0.5.322 `aria-v21` says so, in its own message)."""
    for v in ('""', '" "'):
        assert _msgs(f'<nav role="none" aria-label={v} id="t1">n</nav>') == []


def test_the_0_5_316_list_gets_only_the_list_message():
    nodes = _nodes('<ul role="none" aria-label="Lbl" id="t1"><li>x</li></ul>')
    got = ar.check_nodes(nodes)
    assert not any("may not have" in m for m in got)
    assert any('role="none" is undone by aria-label, so Chromium reads this <ul> as a list again' in m
               for m in got)


def test_other_roles_keep_their_prohibited_message():
    m = _one('<span role="code" aria-label="x" id="t1">x</span>')
    assert m.endswith(f'role="code" may not have aria-label {OLD}')


def test_help_names_aria_v20():
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v20" in out
