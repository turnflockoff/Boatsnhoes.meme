"""Tests for `aria-v25`: SVG drawn inside a page is read the way Chromium reads it.

0.5.324 wrote down that "an `<svg role="none" tabindex="-1">` becomes an `image` in Chromium and
no role here". The record is `tests/svg_roles_chromium.json`, written by
`tests/make_svg_roles_chromium.py` in Chromium 159: 425 pages, 938 elements with an id, each with
Chromium's role, name and parent. The answer key comes from those recorded answers only, not from
the checker. See the 0.5.326 BUILD-LOG entry."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "svg_roles_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
# what the checker reads as None: left out, `generic`, and Chromium's own word for an <svg> that
# holds something it keeps (not an ARIA role)
PLAIN = ("none", "generic", "SvgRoot")
SAME = {"image": "img"}   # Chromium's name for the ARIA role img

sys.path.insert(0, str(TESTS))
try:
    import make_svg_roles_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _nodes(html: str, first: str = '<p id="L">From L</p>') -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{first}{html}</body></html>").root.walk())[1:]


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _seen(n, ids, taken) -> str | None:
    """What the checker says Chromium shows: nothing when it's hidden, else `chromium_role`."""
    return None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)


def _targets():
    """(case id, element id, element, ids, taken, Chromium's role) for every element with an
    `id="t.."`."""
    for case in DATA["cases"]:
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids = ar.index(nodes)[0]
        taken = ar.owns_graph(nodes, ids)[0]
        for n in nodes:
            eid = n.attrs.get("id") or ""
            if eid.startswith("t"):
                yield case["id"], eid, n, ids, taken, roles[eid]


def _off() -> list:
    return [(c, e, n.tag, role) for c, e, n, ids, taken, role in _targets() if _seen(n, ids, taken) != _want(role)]


@pytest.fixture
def rule_0_5_325(monkeypatch):
    """The 0.5.325 reading: no element was read as SVG, so every SVG tag had no role of its own,
    `hidden` and `contenteditable` worked on it as on HTML, and a `<symbol>` was drawn."""
    monkeypatch.setattr(ar, "in_svg", lambda n: False)


def _find(html: str, eid: str = "t"):
    nodes = _nodes(html, "")
    return next(x for x in nodes if x.attrs.get("id") == eid), nodes


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_svg_roles_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 425
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 938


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


def _hand(html: str, eid: str = "t1") -> str:
    at = {c["html"]: c for c in DATA["cases"][:DATA["hand"]]}
    return at[html]["chromium"]["roles"][eid]


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for the pages written by hand."""
    # the limit 0.5.324 wrote down
    assert _hand('<svg role="none" tabindex="-1" id="t1"></svg>') == "image"
    # an empty <svg> is left out; one holding any element, or named or focusable, is an image
    assert _hand('<svg id="t1"></svg>') == "none"
    assert _hand('<svg id="t1"> </svg>') == "none"
    assert _hand('<svg id="t1"><g id="t2"></g></svg>') == "image"
    assert _hand('<svg id="t1"><title>T</title></svg>') == "image"
    assert _hand('<svg aria-label="A" id="t1"></svg>') == "image"
    assert _hand('<svg tabindex="-1" id="t1"></svg>') == "image"
    # something kept inside makes it Chromium's own SvgRoot
    assert _hand('<svg id="t1"><text>hi</text></svg>') == "SvgRoot"
    assert _hand('<svg id="t1"><text> </text></svg>') == "image"
    assert _hand('<svg id="t1"><g aria-label="x" id="t2"></g></svg>') == "SvgRoot"
    assert _hand('<svg id="t1"><foreignObject id="t2">text</foreignObject></svg>') == "SvgRoot"
    assert _hand('<svg id="t1"><symbol aria-label="x" id="t2"></symbol></svg>') == "image"
    # role="none" on it: undone by tabindex and global attributes, not focusable or contenteditable
    assert _hand('<svg role="none" id="t1"><circle r="5"/></svg>') == "none"
    assert _hand('<svg role="none" aria-live="" id="t1"></svg>') == "image"
    assert _hand('<svg role="none" focusable="true" id="t1"></svg>') == "none"
    assert _hand('<svg role="none" contenteditable id="t1"></svg>') == "none"
    assert _hand('<svg role="none" aria-hidden="false" id="t1"></svg>') == "none"
    assert _hand('<svg role="region none" tabindex="-1" id="t1"></svg>') == "none"
    # inside it: roles only when named, focusable, holding a <title> or a global attribute
    assert _hand('<svg id="t1"><g id="t2"><circle r="3"/></g></svg>', "t2") == "none"
    assert _hand('<svg id="t1"><g tabindex="-1" id="t2"></g></svg>', "t2") == "group"
    assert _hand('<svg id="t1"><svg id="t2" aria-label="in"></svg></svg>', "t2") == "group"
    assert _hand('<svg id="t1"><circle id="t2"><title></title></circle></svg>', "t2") == "graphics-symbol"
    assert _hand('<svg id="t1"><use aria-label="u" id="t2"/></svg>', "t2") == "graphics-object"
    assert _hand('<svg id="t1"><image aria-label="u" id="t2"/></svg>', "t2") == "image"
    assert _hand('<svg id="t1"><g aria-labelledby="nope" id="t2"></g></svg>', "t2") == "group"
    # hidden is HTML's: it does nothing on SVG; display:none and aria-hidden do
    assert _hand('<svg hidden id="t1"><circle r="5"/></svg>') == "image"
    assert _hand('<svg id="t1"><circle hidden aria-label="c" id="t2"/></svg>', "t2") == "graphics-symbol"
    assert _hand('<svg style="display:none" id="t1"><circle/></svg>') == "none"
    assert _hand('<svg hidden="until-found" style="display:block" id="t1"><text id="t2">hi</text></svg>', "t2") == "generic"
    assert _hand('<svg aria-hidden="true" id="t1"></svg>') == "none"


def test_record_holds_enough():
    targets = list(_targets())
    assert len(targets) == 513
    tags = {n.tag for _c, _e, n, *_r in targets}
    assert {"svg", "g", "circle", "rect", "path", "use", "image", "text", "a", "defs", "symbol",
            "foreignobject", "p", "div", "button"} <= tags
    roles = [r for *_x, r in targets]
    for word in ("image", "SvgRoot", "group", "graphics-symbol", "graphics-object", "link", "none"):
        assert roles.count(word) >= 5, word


# ------------------------------------------------------------------ the checker against it

def test_checker_matches_chromium():
    assert _off() == []


def test_the_0_5_325_reading_was_wrong(rule_0_5_325):
    off = _off()
    assert len(off) == 127   # the same 127 the real 0.5.325 file gets wrong
    tags = {t for _c, _e, t, _r in off}
    assert {"svg", "g", "circle", "use", "image", "foreignobject"} <= tags


# ------------------------------------------------------------------ the rules one by one

@pytest.mark.parametrize("html, eid, svg", [
    ('<svg id="t"></svg>', "t", True),
    ('<svg><g id="t"></g></svg>', "t", True),
    ('<svg><foreignObject id="t"></foreignObject></svg>', "t", True),
    ('<svg><foreignObject><div id="t"></div></foreignObject></svg>', "t", False),
    ('<svg><foreignObject><div><svg><g id="t"></g></svg></div></foreignObject></svg>', "t", True),
    ('<div id="t"></div>', "t", False),
    ('<a href="#" id="t"></a>', "t", False),
    ('<svg><a href="#" id="t"></a></svg>', "t", True),
])
def test_in_svg(html, eid, svg):
    n, _nodes_ = _find(html, eid)
    assert ar.in_svg(n) is svg


@pytest.mark.parametrize("html, role", [
    ('<svg id="t"></svg>', None),
    ('<svg id="t"><!-- c --></svg>', None),
    ('<svg id="t"><circle r="5"/></svg>', "img"),
    ('<svg id="t"><title>T</title></svg>', "img"),
    ('<svg aria-label="A" id="t"></svg>', "img"),
    ('<svg aria-hidden="false" id="t"></svg>', "img"),
    ('<svg tabindex="x" id="t"></svg>', None),
    ('<svg id="t"><text>hi</text></svg>', None),
    ('<svg id="t"><text> </text></svg>', "img"),
    ('<svg id="t"><tspan>hi</tspan></svg>', "img"),
    ('<svg id="t"><a href="#"></a></svg>', None),
    ('<svg id="t"><a><text>x</text></a></svg>', None),
    ('<svg id="t"><g role="img"></g></svg>', None),
    ('<svg id="t"><g role="foo"></g></svg>', "img"),
    ('<svg id="t"><circle role="presentation"><title>T</title></circle></svg>', "img"),
    ('<svg id="t"><circle role="presentation" tabindex="-1"></circle></svg>', None),
    ('<svg id="t"><circle role="region none" tabindex="-1"></circle></svg>', "img"),
    ('<svg id="t"><circle aria-hidden="true" tabindex="-1"></circle></svg>', "img"),
    ('<svg id="t"><symbol aria-label="x"></symbol></svg>', "img"),
    ('<svg id="t"><defs><g aria-label="x"></g></defs></svg>', None),
    ('<svg id="t"><foreignObject> </foreignObject></svg>', "img"),
    ('<svg id="t"><foreignObject>text</foreignObject></svg>', None),
    ('<svg id="t"><foreignObject><div></div></foreignObject></svg>', None),
    ('<svg id="t"><foreignObject><div hidden>x</div></foreignObject></svg>', "img"),
    ('<svg id="t"><defs><foreignObject><p>x</p></foreignObject></defs></svg>', "img"),
    ('<svg role="img" id="t"><text>x</text></svg>', "img"),
    ('<svg role="group" id="t"></svg>', "group"),
    ('<svg role="none" id="t"><circle r="5"/></svg>', None),
    ('<svg role="none" tabindex="-1" id="t"></svg>', "img"),
    ('<svg role="none" tabindex="-1" id="t"><text>hi</text></svg>', None),
    ('<svg role="none" focusable="true" id="t"></svg>', None),
    ('<svg role="none" contenteditable id="t"></svg>', None),
    ('<div contenteditable><svg role="none" id="t"></svg></div>', None),
    ('<svg role="none" aria-hidden="false" id="t"></svg>', None),
    ('<svg role="foo none" tabindex="-1" id="t"></svg>', "img"),
    ('<svg role="region none" tabindex="-1" id="t"></svg>', None),
])
def test_the_outermost_svg(html, role):
    n, nodes = _find(html)
    ids = ar.index(nodes)[0]
    assert _seen(n, ids, ar.owns_graph(nodes, ids)[0]) == role


@pytest.mark.parametrize("html, role", [
    ('<svg><g id="t"></g></svg>', None),
    ('<svg><g tabindex="-1" id="t"></g></svg>', "group"),
    ('<svg><g aria-label=" " id="t"></g></svg>', "group"),
    ('<svg><g aria-describedby="L" id="t"></g></svg>', "group"),
    ('<svg><g aria-hidden="false" id="t"></g></svg>', "group"),
    ('<svg><g role="none" aria-live="polite" id="t"></g></svg>', "group"),
    ('<svg><g role="none" contenteditable id="t"><text>x</text></g></svg>', None),
    ('<svg><g role="img" id="t"></g></svg>', "img"),
    ('<svg><svg id="t"></svg></svg>', None),
    ('<svg><svg role="none" tabindex="-1" id="t"></svg></svg>', "group"),
    ('<svg><circle id="t"/></svg>', None),
    ('<svg><circle id="t"><title>C</title></circle></svg>', "graphics-symbol"),
    ('<svg><rect tabindex="0" id="t"/></svg>', "graphics-symbol"),
    ('<svg><path aria-label="p" id="t"/></svg>', "graphics-symbol"),
    ('<svg><use aria-label="u" id="t"/></svg>', "graphics-object"),
    ('<svg><image aria-label="u" id="t"/></svg>', "img"),
    ('<svg><text aria-label="p" id="t"></text></svg>', None),
    ('<svg><a href="#" id="t"></a></svg>', "link"),
    ('<svg><a href="#" role="none" id="t"><text>x</text></a></svg>', "link"),
    ('<svg><a id="t"><text>x</text></a></svg>', None),
    ('<svg><a role="foo none" tabindex="-1" id="t"><text>x</text></a></svg>', "group"),
    ('<svg><foreignObject aria-label="A" id="t"></foreignObject></svg>', "group"),
    ('<svg><defs><foreignObject aria-label="A" tabindex="0" id="t"></foreignObject></defs></svg>', None),
    ('<svg><symbol><g aria-label="x" id="t"></g></symbol></svg>', None),
    ('<svg><symbol aria-label="x" tabindex="0" id="t"></symbol></svg>', None),
    ('<svg><circle hidden aria-label="c" id="t"/></svg>', "graphics-symbol"),
    ('<svg><circle style="display:none" aria-label="c" id="t"/></svg>', None),
    ('<svg><foreignObject><p id="t">x</p></foreignObject></svg>', "paragraph"),
    ('<svg><symbol><foreignObject><p id="t">x</p></foreignObject></symbol></svg>', None),
])
def test_inside_the_svg(html, role):
    n, nodes = _find(html)
    ids = ar.index(nodes)[0]
    assert _seen(n, ids, ar.owns_graph(nodes, ids)[0]) == role


@pytest.mark.parametrize("html, hidden", [
    ('<svg hidden id="t"><circle r="5"/></svg>', False),
    ('<svg hidden="until-found"><text id="t">hi</text></svg>', False),
    ('<svg hidden="until-found" style="display:block"><text id="t">hi</text></svg>', False),
    ('<svg><g hidden="until-found" style="display:block"><text id="t">hi</text></g></svg>', False),
    ('<div hidden="until-found" style="display:block"><p id="t">x</p></div>', True),
    ('<svg><g hidden><text id="t">hi</text></g></svg>', False),
    ('<svg hidden style="display:none" id="t"></svg>', True),
    ('<svg><foreignObject><div hidden id="t">x</div></foreignObject></svg>', True),
    ('<svg><foreignObject hidden><div id="t">x</div></foreignObject></svg>', False),
    ('<div hidden><svg id="t"></svg></div>', True),
    ('<svg><symbol id="t"></symbol></svg>', True),
    ('<symbol id="t"></symbol>', False),
    ('<svg><defs><foreignObject id="t"></foreignObject></defs></svg>', True),
    ('<svg><defs><g id="t"></g></defs></svg>', False),
])
def test_what_svg_hides(html, hidden):
    n, _nodes_ = _find(html)
    assert ar.screen_hidden(n) is hidden


def test_contenteditable_never_makes_svg_focusable():
    for html in ('<svg contenteditable id="t"></svg>', '<svg><g contenteditable id="t"></g></svg>',
                 '<svg><foreignObject contenteditable id="t"></foreignObject></svg>'):
        n, _nodes_ = _find(html)
        assert not ar._editing_host(n) and not ar._focusable(n), html
    n, _nodes_ = _find('<svg><foreignObject><div contenteditable id="t"></div></foreignObject></svg>')
    assert ar._editing_host(n) and ar._focusable(n)


# ------------------------------------------------------------------ what a page's author hears

def _said(html: str, key: str = "doesn't hide") -> list[str]:
    n, nodes = _find(html)
    return [m for m in ar.check_element(n, ar.index(nodes)[0]) if key in m]


def test_the_limit_0_5_324_wrote_down_now_has_a_message():
    said = _said('<svg role="none" tabindex="-1" id="t"></svg>')
    assert len(said) == 1 and "tabindex" in said[0] and '"img"' in said[0] and "<svg>" in said[0]
    said = _said('<svg role="none" aria-live="polite" id="t"><circle r="3"/></svg>')
    assert len(said) == 1 and "aria-live" in said[0]
    said = _said('<svg><svg role="none" tabindex="-1" id="t"></svg></svg>')
    assert len(said) == 1 and '"group"' in said[0]
    said = _said('<svg><circle role="presentation" tabindex="0" id="t"/></svg>')
    assert len(said) == 1 and '"graphics-symbol"' in said[0]


def test_no_message_where_role_none_holds():
    for html in ('<svg role="none" id="t"><circle r="5"/></svg>',
                 '<svg role="none" focusable="true" id="t"></svg>',
                 '<svg role="none" contenteditable id="t"></svg>',
                 '<svg role="none" aria-hidden="false" id="t"></svg>',
                 '<svg role="none" tabindex="x" id="t"></svg>',
                 '<svg><g role="none" contenteditable id="t"><text>x</text></g></svg>'):
        assert _said(html) == [], html


def test_the_real_site_is_unchanged():
    """The site's one inline `<svg>` (tokenomics.html) says `role="img"` with a name, so the checker
    says what 0.5.325 said on every page: no message about any `<svg>`."""
    import subprocess
    root = TESTS.parent.parent
    for page in sorted(root.glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())
        said = ar.check_nodes(nodes)
        assert not any("<svg" in m for m in said), page.name
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=TESTS.parent,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v25" in out
