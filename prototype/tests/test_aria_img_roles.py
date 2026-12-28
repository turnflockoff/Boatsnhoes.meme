"""Tests for `aria-v19`: an `<img alt="">` is kept an image where Chromium keeps it.

Until 0.5.319 `aria_check.implicit_role` (axe-core's rule) kept an `<img alt="">` an image only for
a global ARIA attribute, focus or its own `contenteditable`, so `<img alt="" title="Logo">` and
`<img alt="" onclick="go()">` were taken to be decoration, though Chromium 159 puts both in its
accessibility tree as images (the 0.5.317 BUILD-LOG entry named the `title` case as found, not
fixed). The record is `tests/img_roles_chromium.json`, written by
`tests/make_img_roles_chromium.py` in Chromium 159: 320 pages, 1,153 elements with an id, each with
Chromium's role and its parent. The answer key comes from those recorded answers only, not from
the checker. See the 0.5.320 BUILD-LOG entry."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORD = TESTS / "img_roles_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
SAME = {"image": "img"}   # Chromium's name for the ARIA role img
GIF = "x.png"


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _role(html: str, eid: str = "a") -> str | None:
    nodes, ids, taken = _page(html)
    return ar.chromium_role(next(n for n in nodes if n.attrs.get("id") == eid), ids, taken)


def _want_role(role: str) -> str | None:
    return None if role in ("none", "generic") else SAME.get(role, role)


def _wrong() -> list:
    """Targets whose role the checker gets wrong, against Chromium's recorded answers."""
    out = []
    for case in DATA["cases"]:
        ch = case["chromium"]
        nodes, ids, taken = _page(case["html"])
        for n in nodes:
            eid = n.attrs.get("id")
            if eid is not None and eid.startswith("t") \
                    and ar.chromium_role(n, ids, taken) != _want_role(ch["roles"][eid]):
                out.append((case["id"], eid))
    return out


@pytest.fixture
def rule_0_5_319(monkeypatch):
    """The 0.5.319 reading: a title or a click handler never keeps an `<img alt="">`."""
    monkeypatch.setattr(ar, "_img_kept", lambda n: False)


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_img_roles_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 320
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1153


def test_record_pages_are_the_generators_pages():
    sys.path.insert(0, str(TESTS))
    try:
        import make_img_roles_chromium as gen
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


def test_record_holds_both_kinds_of_answer():
    roles = [v for c in DATA["cases"] for k, v in c["chromium"]["roles"].items() if k.startswith("t")]
    assert roles.count("image") > 400 and roles.count("none") > 100


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's) show the rule: a titled or clicked `<img alt="">`
    is an image, a plain one isn't, and `role="none"` beats both."""
    def answer(page: int) -> str:
        return DATA["cases"][page]["chromium"]["roles"]["t1"]
    assert [answer(i) for i in range(5)] == ["image", "none", "image", "image", "image"]
    assert [answer(i) for i in range(5, 12)] == ["image"] * 4 + ["none"] * 3
    assert [answer(12), answer(13)] == ["none", "none"]
    assert [answer(17), answer(18)] == ["image", "none"]


# ------------------------------------------------------------------ against the record

def test_roles_match_chromium_on_every_recorded_target():
    assert _wrong() == []


def test_the_0_5_319_reading_got_many_wrong(rule_0_5_319):
    assert len(_wrong()) == 124


def test_messages_change_on_33_recorded_pages(rule_0_5_319, monkeypatch):
    old = {c["id"]: _all(c["html"]) for c in DATA["cases"]}
    monkeypatch.undo()
    new = {c["id"]: _all(c["html"]) for c in DATA["cases"]}
    assert sum(old[k] != new[k] for k in old) == 33


# ------------------------------------------------------------------ the title

@pytest.mark.parametrize("title", [' title="Logo"', ' title=" "', ' title="&#9;"', ' title="&#10;"',
                                   ' TITLE="Logo"', " title=x"])
def test_a_title_with_anything_in_it_keeps_the_image(title):
    assert _role(f'<img alt="" src="{GIF}" id="a"{title}>') == "img"


@pytest.mark.parametrize("title", ["", ' title=""', " title"])
def test_an_empty_title_doesnt(title):
    assert _role(f'<img alt="" src="{GIF}" id="a"{title}>') is None


# ------------------------------------------------------------------ click handlers

@pytest.mark.parametrize("attr", [' onclick="go()"', " onclick", ' onclick=""', ' ONCLICK="go()"',
                                  ' onmousedown="go()"', ' onmouseup="go()"'])
def test_a_click_handler_keeps_the_image(attr):
    assert _role(f'<img alt="" src="{GIF}" id="a"{attr}>') == "img"


@pytest.mark.parametrize("attr", [' ondblclick="go()"', ' onkeydown="go()"', ' onmouseover="go()"',
                                  ' onpointerdown="go()"', ' onfocus="go()"'])
def test_other_handlers_dont(attr):
    assert _role(f'<img alt="" src="{GIF}" id="a"{attr}>') is None


# ------------------------------------------------------------------ what doesn't change

@pytest.mark.parametrize("role", ["none", "presentation"])
@pytest.mark.parametrize("attr", [' title="Logo"', ' onclick="go()"'])
def test_role_none_still_wins(role, attr):
    assert _role(f'<img alt="" role="{role}" src="{GIF}" id="a"{attr}>') is None


def test_the_other_reasons_still_keep_it():
    for attr in (' aria-label=""', ' tabindex="-1"', " contenteditable", ' aria-describedby="d"'):
        assert _role(f'<img alt="" src="{GIF}" id="a"{attr}><p id="d">x</p>') == "img", attr


def test_a_plain_empty_alt_is_still_decoration():
    assert _role(f'<img alt="" src="{GIF}" id="a">') is None
    assert _role(f'<div contenteditable><img alt="" src="{GIF}" id="a"></div>') is None


def test_the_title_keeps_it_inside_an_editable_parent():
    assert _role(f'<div contenteditable><img alt="" title="Logo" src="{GIF}" id="a"></div>') == "img"


def _img(html: str):
    return next(n for n in _nodes(html) if n.tag == "img")


def test_img_kept():
    assert ar._img_kept(_img('<img alt="" title=" ">'))
    assert ar._img_kept(_img('<img alt="" onmouseup>'))
    assert not ar._img_kept(_img('<img alt="" title="">'))
    assert not ar._img_kept(_img('<img alt="" onpointerdown="go()">'))


# ------------------------------------------------------------------ what it changes

def test_a_list_holding_a_titled_image_is_told_about_it():
    got = _all(f'<div role="list"><img alt="" title="Logo" src="{GIF}" id="a"></div>')
    assert len(got) == 1 and "may only hold \"listitem\" items, but holds <img id='a'> (role \"img\")" in got[0]


def test_the_0_5_319_reading_called_that_list_empty(rule_0_5_319):
    got = _all(f'<div role="list"><img alt="" title="Logo" src="{GIF}" id="a"></div>')
    assert len(got) == 1 and "holds no \"listitem\"" in got[0]


def test_a_menu_holding_a_clickable_image_is_told_about_it():
    got = _all(f'<div role="menu"><img alt="" onclick="go()" src="{GIF}" id="a">'
               '<div role="menuitem">x</div></div>')
    assert len(got) == 1 and "but holds <img id='a'> (role \"img\")" in got[0]


def test_the_0_5_319_reading_missed_it(rule_0_5_319):
    assert _all(f'<div role="menu"><img alt="" onclick="go()" src="{GIF}" id="a">'
                '<div role="menuitem">x</div></div>') == []


def test_a_list_holding_only_decoration_is_still_empty():
    got = _all(f'<div role="list"><img alt="" title="" src="{GIF}" id="a"></div>')
    assert len(got) == 1 and "holds no \"listitem\"" in got[0]


def test_attribute_check_reads_a_titled_image_as_an_image():
    """`aria-expanded` isn't global, so on decoration it means nothing; on an image the tables allow it."""
    assert _all(f'<img alt="" title="Logo" src="{GIF}" id="a" aria-expanded="true">') == []
    got = _all(f'<img alt="" src="{GIF}" id="a" aria-expanded="true">')
    assert len(got) == 1 and "(role \"presentation\")" in got[0]


def test_the_0_5_319_reading_called_the_titled_one_decoration(rule_0_5_319):
    got = _all(f'<img alt="" title="Logo" src="{GIF}" id="a" aria-expanded="true">')
    assert len(got) == 1 and "(role \"presentation\")" in got[0]


def test_help_names_aria_v19():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "aria-v19" in r.stdout
