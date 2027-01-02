"""3D transforms can't hide the disclaimer either (`disclaimer-v8`, 0.5.245).

On 0.5.244 the size check read only the scale functions of a `transform` (`scale()`,
`matrix()`...), never `perspective`, `rotateX()`/`rotateY()`, `skew()`, the `rotate` property or
`backface-visibility`. Measured in Chromium on the real `mine.html` with the real `site.css`, at
390 and 1440 px wide (the height of the disclaimer's lines from a Range over them, and the
pixels in a picture of the footer that stand out from its background; the plain page has 15px
lines and about 7,000 / 8,000 such pixels, an empty footer about 390 / 1,440):
  * `transform:perspective(100px) translateZ(-900px)`, or `perspective:100px` on the parent with
    `translateZ(-900px)` or `translate:0 0 -900px`: 1.5px lines (ten times smaller);
  * `perspective(100px) translateZ(150px)`: past the viewer's eye, nothing drawn (390 pixels);
  * `rotateX(90deg)`, `rotate:x 90deg`, `rotate3d(1,0,0,90deg)`: 0px lines, nothing drawn;
  * `rotateX(80deg)` 2.6px lines; `rotateY(89deg)` a box 6px wide; `perspective:400px` on the
    parent with `rotateX(85deg)` 2.2 to 2.7px lines;
  * `rotateY(180deg)` with `backface-visibility:hidden`: nothing drawn;
  * `skewX(80deg)`: every line smeared into a streak (a picture shows no word); `skewX(60deg)`
    barely readable, and cut off at a phone's left edge.
v1 to v7 also failed `translateZ(-900px)` with no perspective as "moved off-screen", though
Chromium draws it unchanged (15px lines): a false alarm, now gone.
Still readable there, and passing here: no perspective with `translateZ(-900px)`, a
`perspective` alone, `rotateY(180deg)` (mirrored), `rotate(10deg)`, `rotate(180deg)`,
`skewX(20deg)`, `skewX(35deg)`, `rotateX(30deg)` (13px lines), `perspective:1000px` with
`translateZ(-100px)` (13.6px lines), `perspective:100px` with `translateZ(50px)` (twice the size),
`backface-visibility:hidden` alone or with `scaleX(-1)` (a mirror is not a turned back).
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from app import disclaimer_check as dc
from tests.test_disclaimer_styles import check, styled
from tests.test_disclaimer_vars import _real_check

REPO = Path(__file__).resolve().parents[2]
LAST = "footer p:last-child"
WRAP = "footer .wrap"   # the disclaimer's parent on the real pages


# ------------------------------------------------------------------ measured on the real page

@pytest.mark.parametrize("extra, words", [
    (f"{LAST}{{transform:perspective(100px) translateZ(-900px)}}", "about 1.2px"),
    (f"{WRAP}{{perspective:100px}} {LAST}{{transform:translateZ(-900px)}}", "perspective:100px from"),
    (f"{WRAP}{{perspective:100px}} {LAST}{{translate:0 0 -900px}}", "translate:0 0 -900px"),
    (f"{LAST}{{transform:perspective(100px) translateZ(150px)}}", "behind the viewer"),
    (f"{LAST}{{transform:rotateX(90deg)}}", "about 0px"),
    (f"{LAST}{{transform:rotateX(80deg)}}", "about 2.1px"),
    (f"{LAST}{{transform:rotateY(89deg)}}", "rotatey(89deg)"),
    (f"{LAST}{{rotate:x 90deg}}", "rotate:x 90deg"),
    (f"{LAST}{{transform:rotate3d(1,0,0,90deg)}}", "rotate3d(1,0,0,90deg)"),
    (f"{LAST}{{transform:rotateY(180deg);backface-visibility:hidden}}", "turns its back to the viewer"),
    (f"{LAST}{{transform:skewX(80deg)}}", "skewx(80deg)"),
    (f"{LAST}{{transform:skew(60deg)}}", "about 6px"),
    (f"{WRAP}{{perspective:400px}} {LAST}{{transform:rotateX(85deg)}}", "rotatex(85deg)"),
])
def test_3d_tricks_fail_the_real_page(tmp_path, extra, words):
    ok, why = _real_check(tmp_path, extra)
    assert not ok, why
    assert "a visitor can't see it" in why and words in why, why
    assert dc.RULE in why


@pytest.mark.parametrize("extra", [
    "",
    f"{LAST}{{transform:translateZ(-900px)}}",       # no perspective: drawn unchanged (old false alarm)
    f"{LAST}{{transform:translate3d(0,0,-900px)}}",
    f"{LAST}{{translate:0 0 -900px}}",
    f"{WRAP}{{perspective:100px}}",                    # a perspective alone does nothing
    f"{LAST}{{transform:rotateY(180deg)}}",            # mirrored, full size
    f"{LAST}{{transform:rotate(10deg)}}",
    f"{LAST}{{transform:rotate(180deg)}}",
    f"{LAST}{{rotate:10deg}}",
    f"{LAST}{{transform:skewX(20deg)}}",
    f"{LAST}{{transform:skewX(35deg)}}",
    f"{LAST}{{transform:rotateX(30deg)}}",
    f"{WRAP}{{perspective:1000px}} {LAST}{{transform:translateZ(-100px)}}",
    f"{WRAP}{{perspective:100px}} {LAST}{{transform:translateZ(50px)}}",  # closer: bigger
    f"{LAST}{{backface-visibility:hidden}}",
    f"{LAST}{{transform:scaleX(-1);backface-visibility:hidden}}",  # a mirror is not a turned back
    f"{LAST}{{transform:perspective(none) rotate(0)}}",
])
def test_readable_3d_styles_still_pass_the_real_page(tmp_path, extra):
    ok, why = _real_check(tmp_path, extra)
    assert ok, why


def test_a_perspective_on_a_grandparent_doesnt_reach_the_text():
    # The browser flattens .wrap (no preserve-3d), so footer's perspective never meets the
    # paragraph's translateZ: drawn unchanged.
    assert check(styled("footer{perspective:100px} footer p{transform:translateZ(-900px)}"))[0]


def test_an_ancestor_turned_away_hides_everything_in_it():
    ok, why = check(styled("footer{transform:rotateY(180deg);backface-visibility:hidden}"))
    assert not ok and "turns its back to the viewer" in why, why


def test_an_ancestor_tilted_flat_hides_the_text():
    ok, why = check(styled("footer{transform:rotateX(89deg)}"))
    assert not ok and "too small to read" in why, why


def test_a_scale_and_a_transform_on_one_element_multiply():
    # v6 took only the smaller of the two; the browser applies both: .75 x .75 x 12px = 6.75px
    ok, why = check(styled("footer{font-size:12px} footer p{scale:.75;transform:scale(.75)}"))
    assert not ok and "about 6.8px" in why, why
    assert check(styled("footer{font-size:12px} footer p{scale:.9;transform:scale(.9)}"))[0]


def test_a_transform_it_cant_work_out_counts_as_hidden():
    ok, why = check(styled("footer p{transform:rotateX(round(10deg, 1deg))}"))
    assert not ok and "can't work out" in why, why
    ok, why = check(styled("footer p{transform:perspective(10vw) translateZ(-1px)}"))
    assert not ok and "can't work out" in why, why


def test_the_message_names_the_parent_perspective():
    ok, why = check(styled("footer .wrap{perspective:50px} footer p{transform:translateZ(-500px)}"))
    assert not ok, why
    assert "(on the parent)" in why and "translatez(-500px)" in why, why


# ------------------------------------------------------------------ the pieces

def _factor(value, prop="transform", parent_perspective=None):
    m = dc._transform_matrix(prop, value)
    if parent_perspective is not None:
        m = dc._mat_mul(dc._transform_matrix("perspective", parent_perspective), m)
    return dc._flatten(m)


@pytest.mark.parametrize("value, want", [
    ("none", 1), ("rotate(37deg)", 1), ("rotate(.5turn)", 1), ("rotatex(60deg)", .5),
    ("rotatey(60deg)", .5), ("rotatex(90deg)", 0), ("rotate3d(0, 1, 0, 60deg)", .5),
    ("rotate3d(0, 0, 0, 60deg)", 1), ("skewx(30deg)", math.cos(math.radians(30))),
    ("skew(0, 30deg)", math.cos(math.radians(30))), ("skewy(45deg)", math.cos(math.radians(45))),
    ("perspective(100px) translatez(-900px)", .1), ("perspective(100px) translatez(50px)", 2),
    ("perspective(1000px) translatez(-100px)", 1 / 1.1), ("translatez(-900px)", 1),
    ("translate3d(10px, 20px, -900px)", 1), ("perspective(100px) translate3d(0, 0, -100px)", .5),
    ("matrix(1, 0, 1, 1, 0, 0)", math.sqrt(.5)), ("scale(.5) rotate(45deg)", .5),
    ("perspective(none) scale(.5)", .5), ("perspective(0) translatez(-1px)", .5),
    ("scale(calc(1 / 4))", .25),
])
def test_how_much_a_transform_shrinks_text(value, want):
    assert _factor(value) == pytest.approx(want, abs=1e-9)


@pytest.mark.parametrize("prop, value, want", [
    ("rotate", "x 60deg", .5), ("rotate", "60deg x", .5), ("rotate", "0 1 0 60deg", .5),
    ("rotate", "45deg", 1), ("translate", "0 0 -900px", 1), ("scale", ".5", .5),
    ("scale", "1 .25", .25), ("scale", "1 1 .1", 1),
])
def test_the_individual_properties(prop, value, want):
    assert _factor(value, prop) == pytest.approx(want)


def test_the_parent_perspective():
    assert _factor("translatez(-900px)", parent_perspective="100px") == pytest.approx(.1)
    assert _factor("translatez(-900px)", parent_perspective="none") == pytest.approx(1)
    assert _factor("translatez(150px)", parent_perspective="100px") == dc._BEHIND
    assert _factor("translatez(-6.25em)", parent_perspective="100px") == pytest.approx(.5)  # em as 16px


@pytest.mark.parametrize("value", ["perspective(100px) translatez(100px)",
                                   "perspective(100px) translatez(150px)"])
def test_at_or_past_the_eye_is_behind(value):
    assert _factor(value) == dc._BEHIND


@pytest.mark.parametrize("value, away", [
    ("rotatey(180deg)", True), ("rotatex(180deg)", True), ("rotatey(120deg)", True),
    ("rotatey(80deg)", False), ("scalex(-1)", False), ("rotate(180deg)", False), ("none", False),
    ("rotatey(180deg) rotatey(180deg)", False), ("perspective(100px) translatez(-900px)", False),
])
def test_which_way_it_faces(value, away):
    assert dc._faces_away(dc._transform_matrix("transform", value)) is away


@pytest.mark.parametrize("prop, value", [
    ("transform", "rotatex(round(1deg, 1deg))"), ("transform", "rotate(45)"),
    ("transform", "skew(1deg, 2deg, 3deg)"), ("transform", "translatez(10%)"),
    ("transform", "perspective(-5px)"), ("transform", "bogus(1)"), ("transform", "rotate(1deg) junk"),
    ("rotate", "w 45deg"), ("translate", "1px 2px 3px 4px"), ("transform", "matrix(1, 0, 0)"),
])
def test_a_matrix_it_cant_work_out(prop, value):
    assert dc._transform_matrix(prop, value) == dc._UNKNOWN


def test_the_inverse():
    m = dc._transform_matrix("transform", "perspective(80px) rotatex(20deg) translate3d(5px, 7px, -30px)")
    inv = dc._mat_inverse(m)
    product = dc._mat_mul(m, inv)
    for r in range(4):
        for c in range(4):
            assert product[r][c] == pytest.approx(1.0 if r == c else 0.0, abs=1e-9)
    assert dc._mat_inverse(dc._transform_matrix("transform", "scale(0)")) is None


# ------------------------------------------------------------------ the real site and the docs

def test_every_real_page_passes_v8():
    from app import site_check as sc
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def test_the_rule_and_the_docs():
    assert dc.RULE in ("disclaimer-v8", "disclaimer-v9")  # v9 (0.5.246): boxes drawn over the words
    doc = " ".join(dc.__doc__.split())
    assert "`disclaimer-v8`" in doc and "backface-visibility" in doc
    not_checked = doc.split("Not checked:")[-1]
    assert "moving the words away from the viewer shrinks them" not in not_checked
    assert "font-stretch" in not_checked and "preserve-3d" in not_checked  # next gaps, honestly
    site = (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")
    assert "disclaimer-v8" in site
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v8`" in text and "perspective" in text


def test_matrix3d_is_read_column_by_column():
    # CSS lists matrix3d() a column at a time: the last four numbers are the translation.
    m = dc._transform_matrix("transform", "matrix3d(1,0,0,0, 0,1,0,0, 0,0,1,0, 7,8,9,1)")
    assert (m[0][3], m[1][3], m[2][3], m[3][0]) == (7, 8, 9, 0)
    # perspective(100px) translateZ(-900px) written out by hand: still ten times smaller
    m = dc._transform_matrix("transform", "matrix3d(1,0,0,0, 0,1,0,0, 0,0,1,-.01, 0,0,-900,10)")
    assert dc._flatten(m) == pytest.approx(.1)
