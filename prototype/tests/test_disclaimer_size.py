"""Tiny text can't hide the disclaimer either (`disclaimer-v6`, 0.5.243).

On 0.5.242 the disclaimer check only caught a font size of exactly 0, and it never read the
`font` shorthand at all. Measured in Chromium on the real `mine.html` with the real `site.css`,
at 390 and 1440 px wide (the height of the disclaimer's text lines, from a Range over them):
`font-size:1px` 1px, `.05em` 1px, `font:1px a` 1px, `font:0/0 a` 0px, `transform:scale(.05)`
0.75px, `scale:.05` 0.75px, `zoom:.05` 1px, `zoom:5%` 1px, `font-size-adjust:.01` 0px,
`font-size-adjust:0` 0px, `matrix(.05,0,0,.05,0,0)` 0.75px, `footer{zoom:.5}` with `scale:.5`
3.5px, `calc(1em - 11px)` 1px, `scaleY(.05)` 0.75px, `.3vw` 1px (390) / 5px (1440),
`html{font-size:1px}` with `1rem` 1px, `.3cqw` 1px, `scale(.5) scale(.5)` 3.75px. All of them
passed `site_check static`. The plain page: 15px lines (12px text).
Still readable there, and passing here: `font:caption` (16px), `zoom:0` (Chromium treats it as
1), `xx-small` (9px), `smaller` (10px), `9px`, `-5px` (invalid, dropped: 15px lines), `scale:.8`
(12px lines), `scale(-1,1)` (mirrored, full size), `font-size-adjust:.5` (14px lines), `none`,
`1rem` (16px), `font:bold 12px/1.4 a`, and `font:700 a` (no size: the browser drops it).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import disclaimer_check as dc
from tests.test_disclaimer import APPROVED
from tests.test_disclaimer_styles import check, check_linked, styled
from tests.test_disclaimer_vars import _real_check

REPO = Path(__file__).resolve().parents[2]
LAST = "footer p:last-child"


# ------------------------------------------------------------------ measured on the real page

@pytest.mark.parametrize("extra, words", [
    (f"{LAST}{{font-size:1px}}", "about 1px on a 390px-wide screen"),
    (f"{LAST}{{font-size:.05em}}", "about 0.6px"),
    (f"{LAST}{{font:1px a}}", "the size in font:1px a"),
    (f"{LAST}{{font:0/0 a}}", "font-size:0 from"),  # zero, written the short way
    (f"{LAST}{{transform:scale(.05)}}", "transform:scale(.05)"),
    (f"{LAST}{{scale:.05}}", "scale:.05"),
    (f"{LAST}{{zoom:.05}}", "zoom:.05"),
    (f"{LAST}{{zoom:5%}}", "zoom:5%"),
    (f"{LAST}{{scale:5%}}", "scale:5%"),
    (f"{LAST}{{font-size-adjust:.01}}", "font-size-adjust:.01"),
    (f"{LAST}{{font-size-adjust:cap-height .01}}", "font-size-adjust:cap-height .01"),
    (f"{LAST}{{font-size-adjust:0}}", "font-size-adjust:0"),
    (f"{LAST}{{transform:matrix(.05,0,0,.05,0,0)}}", "matrix"),
    (f"footer{{zoom:.5}} {LAST}{{scale:.5}}", "about 3px"),
    (f"{LAST}{{font-size:calc(1em - 11px)}}", "calc(1em - 11px)"),
    (f"{LAST}{{transform:scaleY(.05)}}", "scaley(.05)"),
    (f"{LAST}{{font-size:.3vw}}", "390px-wide"),
    (f"html{{font-size:1px}} {LAST}{{font-size:1rem}}", "font-size:1rem"),
    (f"{LAST}{{font-size:.3cqw}}", "font-size:.3cqw"),
    (f"{LAST}{{transform:scale(.5) scale(.5)}}", "about 3px"),
    (f"{LAST}{{font-size:round(1px, 1px)}}", "a size this check can't work out"),
])
def test_tiny_disclaimer_fails_the_real_page(tmp_path, extra, words):
    ok, why = _real_check(tmp_path, extra)
    assert not ok, why
    assert "a visitor can't see it" in why and words in why, why
    assert dc.RULE in why


@pytest.mark.parametrize("extra", [
    "",
    f"{LAST}{{font:caption}}",
    f"{LAST}{{zoom:0}}",
    f"{LAST}{{zoom:normal}}",
    f"{LAST}{{font-size:xx-small}}",
    f"{LAST}{{font-size:smaller}}",
    f"{LAST}{{font-size:9px}}",
    f"{LAST}{{font-size:-5px}}",
    f"{LAST}{{scale:.8}}",
    f"{LAST}{{transform:scale(-1,1)}}",
    f"{LAST}{{font-size-adjust:.5}}",
    f"{LAST}{{font-size-adjust:none}}",
    f"{LAST}{{font-size:1rem}}",
    f"{LAST}{{font:bold 12px/1.4 a}}",
    f"{LAST}{{font:700 a}}",
    f"{LAST}{{transform:rotate(3deg) translateX(-50%)}}",
    f"@media print{{{LAST}{{font-size:1px}}}}",
])
def test_readable_sizes_still_pass_the_real_page(tmp_path, extra):
    ok, why = _real_check(tmp_path, extra)
    assert ok, why


def test_the_message_names_the_size_the_screen_and_every_rule(tmp_path):
    ok, why = _real_check(tmp_path, f"footer{{zoom:.5}} {LAST}{{font-size:1.2em;scale:.5}}")
    assert not ok
    assert "too small to read: the text comes out about 3.6px on a 390px-wide screen, needs 9px" in why
    assert f"font-size:1.2em from `{LAST}` in /assets/site.css" in why
    assert "font-size:12px from `footer` in /assets/site.css" in why  # what 1.2em is of
    assert f"scale:.5 from `{LAST}`" in why and "zoom:.5 from `footer`" in why


def test_a_size_that_only_fails_on_a_phone_says_so(tmp_path):
    # .7vw is 2.7px on a 390px phone and 10px on a 1440px desktop
    ok, why = _real_check(tmp_path / "a", f"{LAST}{{font-size:.7vw}}")
    assert not ok and "390px-wide" in why
    ok, why = _real_check(tmp_path / "b", f"{LAST}{{font-size:calc(2px + .5vw)}}")
    assert not ok and "about 4px on a 390px-wide" in why
    ok, why = _real_check(tmp_path / "c", f"{LAST}{{font-size:max(9px, .3vw)}}")
    assert ok, why


def test_a_variable_holding_a_tiny_size_fails(tmp_path):
    ok, why = _real_check(tmp_path, f":root{{--fine-print:1px}} {LAST}{{font-size:var(--fine-print)}}")
    assert not ok
    assert "written font-size:var(--fine-print)" in why and "--fine-print:1px from `:root`" in why


# ------------------------------------------------------------------ inheritance

def test_sizes_follow_the_parent_the_way_the_browser_works_them_out():
    assert not check(styled("footer{font-size:1px}"))[0]                       # inherited
    assert check(styled("footer{font-size:1px} footer p{font-size:12px}"))[0]  # set back
    ok, why = check(styled("footer{font-size:12px} footer p{font-size:50%}"))
    assert not ok and "about 6px" in why
    ok, why = check(styled("footer{font-size:10px} footer div{font-size:smaller} footer p{font-size:smaller}"))
    assert not ok and "about 6.9px" in why  # 10 / 1.2 / 1.2
    ok, why = check(styled("footer{font-size:10px} footer p{font-size:smaller}"))
    assert not ok and "about 8.3px" in why  # 10 / 1.2, just under the floor
    assert check(styled("footer{font-size:11px} footer p{font-size:smaller}"))[0]  # 9.2px


def test_nested_small_tags_add_up_but_a_page_rule_replaces_the_browsers_own():
    five = "<small>" * 5 + APPROVED + "</small>" * 5
    ok, why = check(styled("footer{font-size:12px}", body=f"<p>{five}</p>"))
    assert not ok and "the browser's own style for <small>" in why
    assert check(styled("footer{font-size:12px}", body=f"<p><small>{APPROVED}</small></p>"))[0]
    assert check(styled("footer{font-size:12px} footer small{font-size:12px}", body=f"<p>{five}</p>"))[0]
    # a rule this check can't fully read may not apply, so the browser's own style still counts
    assert not check(styled("footer{font-size:12px} footer small:has(b){font-size:12px}",
                            body=f"<p>{five}</p>"))[0]


def test_a_selector_it_cant_read_counts_and_a_print_rule_doesnt(tmp_path):
    ok, why = check(styled("footer p:has(a){font-size:1px}"))
    assert not ok and "can't fully read" in why
    assert check(styled("@media print{footer p{font-size:1px}}"))[0]
    ok, why = check_linked(tmp_path, "footer p{zoom:.1}")
    assert not ok and "zoom:.1 from `footer p` in /assets/site.css" in why


def test_any_matching_rule_counts_it_leans_to_hidden():
    ok, why = check(styled("footer p{font-size:14px} footer p{font-size:2px}"))
    assert not ok and "about 2px" in why


def test_footer_links_too_small_dont_hide_the_disclaimer():
    # only the disclaimer itself needs to be readable; other footer lines may be small
    assert check(styled("footer .footlinks{font-size:1px}"))[0]


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("value, size", [
    ("12px a", "12px"), ("bold 12px/1.4 a", "12px"), ("italic small-caps 700 13px a", "13px"),
    ("0/0 a", "0"), ("700 0 a", "0"), ("oblique 10deg 1px a", "1px"), ("50% a", "50%"),
    ("small a", "small"), ("smaller a", "smaller"), ("calc(1em - 11px)/2 a", "calc(1em - 11px)"),
    ("12px / 1.5 a", "12px"), ("caption", "13px"), ("inherit", "inherit"), ("initial", "initial"),
    ("700 a", None), ("'Font Name'", None), ("", None),
])
def test_the_size_in_a_font_shorthand(value, size):
    assert dc._font_shorthand_size(value) == size


@pytest.mark.parametrize("value, parent, want", [
    ("12px", 16, 12), ("1em", 12, 12), (".05em", 12, .6), ("50%", 12, 6), ("1rem", 12, 16),
    ("xx-small", 30, 9), ("larger", 10, 12), ("smaller", 12, 10), ("2ex", 10, 10), ("1ch", 10, 5),
    ("calc(1em - 11px)", 12, 1), ("calc(1px - 5px)", 12, 0), ("10vw", 12, 39), ("1pt", 12, 4 / 3),
    ("initial", 3, 16), ("math", 7, 7), ("max(1px, .5em)", 12, 6),
])
def test_font_sizes_worked_out(value, parent, want):
    assert dc._font_size_px(value, float(parent), 16.0, (390, 844)) == pytest.approx(want, abs=.01)


@pytest.mark.parametrize("value", ["-5px", "12", "huge", "-1em"])
def test_font_sizes_the_browser_drops(value):
    assert dc._font_size_px(value, 12.0, 16.0, (390, 844)) == dc._DROPPED


def test_a_font_size_it_cant_work_out_says_so():
    assert dc._font_size_px("round(1px, 1px)", 12.0, 16.0, (390, 844)) == dc._UNKNOWN
    assert dc._font_size_px("calc(1px + 1deg)", 12.0, 16.0, (390, 844)) == dc._UNKNOWN


@pytest.mark.parametrize("prop, value, want", [
    ("transform", "scale(.5)", .5), ("transform", "scale(.5, 2)", .5), ("transform", "scalex(.1)", .1),
    ("transform", "scaley(.2)", .2), ("transform", "scale3d(1, .3, 1)", .3), ("transform", "scalez(.1)", 1),
    ("transform", "scale(-1, 1)", 1), ("transform", "scale(50%)", .5), ("transform", "scale(.5) scale(.5)", .25),
    ("transform", "matrix(.05, 0, 0, .05, 0, 0)", .05), ("transform", "matrix(0, .5, -.5, 0, 0, 0)", .5),
    ("transform", "matrix3d(.1,0,0,0, 0,.1,0,0, 0,0,1,0, 0,0,0,1)", .1),
    ("transform", "translatex(-50%) rotate(3deg)", 1), ("transform", "none", 1),
    ("transform", "scale(calc(1 / 4))", .25),
    ("scale", ".05", .05), ("scale", "1 .2", .2), ("scale", "5%", .05), ("scale", "none", 1),
    ("zoom", ".05", .05), ("zoom", "5%", .05), ("zoom", "0", 1), ("zoom", "-2", 1), ("zoom", "normal", 1),
    ("zoom", "reset", 1),
])
def test_scale_factors(prop, value, want):
    assert dc._scale_factor(prop, value) == pytest.approx(want)


@pytest.mark.parametrize("prop, value", [
    ("transform", "scale(round(.1, .1))"), ("transform", "matrix(1, 0, 0)"), ("scale", "abs(.1)"),
    ("zoom", "round(.1, .1)"),
])
def test_a_scale_it_cant_work_out_says_so(prop, value):
    assert dc._scale_factor(prop, value) == dc._UNKNOWN


@pytest.mark.parametrize("value, want", [
    ("none", 1), ("from-font", 1), (".5", 1), (".25", .5), ("0", 0), ("cap-height .35", .5),
    ("ex-height from-font", 1), ("-1", 1), ("bogus .1", 1),
])
def test_font_size_adjust_factors(value, want):
    assert dc._adjust_factor(value) == pytest.approx(want)


# ------------------------------------------------------------------ the real site

def test_every_real_page_clears_the_size_floor():
    from app import site_check as sc
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def test_the_floor_and_the_docs():
    assert dc.MIN_TEXT_PX == 9.0 and dc._ABS_SIZE_PX["xx-small"] == dc.MIN_TEXT_PX
    assert dc.RULE in ("disclaimer-v6", "disclaimer-v7", "disclaimer-v8", "disclaimer-v9")  # v7 (0.5.244): spacing
    doc = " ".join(dc.__doc__.split())
    assert "`disclaimer-v6`" in doc and "MIN_TEXT_PX" in doc
    not_checked = doc.split("Not checked:")[-1]
    assert "tiny text" not in not_checked and "font-size:1px" not in not_checked
    assert "font-stretch" in not_checked  # a next gap, written down honestly (v7 spacing, v8 perspective)
    site = (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")
    assert "disclaimer-v6" in site
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v6`" in text and "9px" in text


def test_a_size_from_a_rule_that_may_not_apply_still_counts_the_default():
    # :has() may not match, so the text may keep the browser's default 16px: half of it is 8px
    ok, why = check(styled("footer p:has(a){font-size:40px} footer p{scale:.5}"))
    assert not ok and "about 8px" in why
    assert check(styled("footer p{font-size:40px;scale:.5}"))[0]
