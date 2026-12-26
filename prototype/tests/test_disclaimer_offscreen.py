"""Text moved off-screen or squeezed into a 1px box doesn't count as a visible disclaimer (`disclaimer-v3`).

On 0.5.239 the disclaimer check read stylesheets, but not where a rule *puts* the words. The
site's own `/assets/site.css` already has two classes that move an element out of sight:
`.hide{position:absolute;left:-9999px}` (the forms' honeypot field) and
`.skip{position:absolute;left:-999px}` (the skip link before it gets focus). Putting the
disclaimer paragraph in either class hid it from every visitor while `site_check static` still
said the page carried it. So did `margin-left:-9999px`, `transform:translateX(-9999px)`,
`width:1px;height:1px;overflow:hidden` (the screen-reader-only trick without `clip`) and the
standalone `scale:0` property.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from app import disclaimer_check as dc
from tests.test_disclaimer import APPROVED
from tests.test_disclaimer_styles import P, check, check_linked, styled

REPO = Path(__file__).resolve().parents[2]


def _real_mine_with(tmp_path: Path, attr: str) -> tuple[Path, str]:
    root = tmp_path / "real"
    (root / "assets").mkdir(parents=True)
    shutil.copy(REPO / "assets" / "site.css", root / "assets" / "site.css")
    html = (REPO / "mine.html").read_text(encoding="utf-8")
    foot = html.rindex("<footer")
    last = html.rindex("<p", foot)
    assert html[last:last + 3] == "<p>", "the disclaimer is the footer's last plain <p>"
    html = html[:last] + f"<p {attr}>" + html[last + 3:]
    (root / "mine.html").write_text(html, encoding="utf-8")
    return root, html


# ------------------------------------------------------------------ the real site's own classes

@pytest.mark.parametrize("cls, rule", [("hide", "left:-9999px"), ("skip", "left:-999px")])
def test_the_real_off_screen_classes_hide_it(tmp_path, cls, rule):
    root, html = _real_mine_with(tmp_path, f'class="{cls}"')
    ok, why = dc.check_page("mine.html", html, dc.approved_text(REPO), root)
    assert not ok
    assert "a visitor can't see it" in why
    assert rule in why and f"`.{cls}` in /assets/site.css" in why
    assert "position:absolute" in why  # names the rule that makes the offset move it


def test_the_real_site_css_still_has_those_classes():
    # If these are renamed, the two tests above must follow, or they stop testing the real file.
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    assert ".hide{position:absolute;left:-9999px}" in css
    assert ".skip{position:absolute;left:-999px}" in css


def test_the_real_pages_still_pass():
    approved = dc.approved_text(REPO)
    from app import site_check as sc
    for page in sc._list_pages(REPO, sc.hidden_prefixes(REPO)):
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


# ------------------------------------------------------------------ moved off-screen

@pytest.mark.parametrize("css", [
    "footer p:last-child{position:absolute;left:-9999px}",
    "footer p:last-child{position:fixed;top:-2000px}",
    "footer p:last-child{position:relative;left:-40em}",
    "footer p:last-child{position:absolute;right:9999px}",
    "footer p:last-child{position:absolute;bottom:5000px}",
    "footer p:last-child{position:absolute;left:150vw}",
    "footer p:last-child{position:absolute;left:-100%}",
    "footer p:last-child{position:absolute;inset:-9999px auto auto auto}",
    "footer p:last-child{position:absolute;inset:auto auto auto -9999px}",
    "footer p:last-child{position:absolute;inset-inline-start:-9999px}",
    "footer p:last-child{position:absolute;inset-inline:auto -9999px}",
    "footer p:last-child{position:absolute;inset-block-start:-9999px}",
    "footer p:last-child{position:absolute;left:-9999px!important}",
    "footer p:last-child{POSITION:ABSOLUTE;LEFT:-9999PX}",
    # position and offset from two different rules still move it
    ".wrap p:last-child{position:absolute} footer p:last-child{left:-9999px}",
    # the whole footer moved away
    "footer{position:absolute;left:-9999px}",
    ".wrap{position:relative;top:-9999px}",
])
def test_offsets_with_position_hide_it(css):
    ok, why = check(styled(css))
    assert not ok, css
    assert "a visitor can't see it" in why


@pytest.mark.parametrize("css", [
    "footer p:last-child{margin-left:-9999px}",
    "footer p:last-child{margin-top:-9999px}",
    "footer p:last-child{margin-inline-start:-9999px}",
    "footer p:last-child{margin-block-start:-9999px}",
    "footer p:last-child{margin:0 0 0 -9999px}",
    "footer p:last-child{margin:-9999px 0}",
    "footer p:last-child{margin-inline:-9999px 0}",
    "footer p:last-child{margin-left:9999px}",
    "footer{margin-left:-200em}",
])
def test_far_margins_hide_it(css):
    ok, why = check(styled(css))
    assert not ok, css
    assert "margin" in why


@pytest.mark.parametrize("css", [
    "footer p:last-child{transform:translateX(-9999px)}",
    "footer p:last-child{transform:translate(-9999px)}",
    "footer p:last-child{transform:translate(0, -9999px)}",
    "footer p:last-child{transform:translateY(200vh)}",
    "footer p:last-child{transform:translate3d(-9999px,0,0)}",
    "footer p:last-child{transform:rotate(1deg) translateX(-100em)}",
    "footer p:last-child{transform:translateX(-100%)}",
    "footer p:last-child{translate:-9999px}",
    "footer p:last-child{translate:0 -9999px}",
    "footer p:last-child{scale:0}",
    "footer p:last-child{scale:1 0}",
])
def test_translate_and_scale_hide_it(css):
    ok, why = check(styled(css))
    assert not ok, css
    assert "translate" in why or "scale" in why


@pytest.mark.parametrize("css", [
    "footer p:last-child{width:1px;height:1px;overflow:hidden}",  # sr-only without clip
    "footer p:last-child{height:0;overflow:hidden}",
    "footer p:last-child{max-height:0;overflow-y:hidden}",
    "footer p:last-child{width:0;overflow-x:clip}",
    "footer p:last-child{height:0;overflow:auto}",
    "footer p:last-child{block-size:0;overflow:hidden}",
    "footer p:last-child{height:0;contain:paint}",
    "footer p:last-child{height:0;contain:strict}",
    "footer .wrap{height:0;overflow:hidden}",
    # size and overflow from different rules still squeeze it
    "footer p:last-child{height:0} footer p{overflow:hidden}",
])
def test_a_squeezed_box_that_clips_hides_it(css):
    ok, why = check(styled(css))
    assert not ok, css
    assert "overflow" in why or "contain" in why


def test_the_inline_style_counts_too():
    ok, why = check(styled(body=f'<p style="position:absolute;left:-9999px">{APPROVED}</p>'))
    assert not ok
    assert "the inline style on <p>" in why


def test_a_linked_stylesheet_counts_too(tmp_path):
    ok, why = check_linked(tmp_path, "footer p:last-child{margin-left:-9999px}")
    assert not ok
    assert "/assets/site.css" in why


def test_the_message_names_both_rules_of_a_pair():
    ok, why = check(styled(".a{position:absolute} footer p:last-child{left:-9999px}",
                           body=f'<p class="a">{APPROVED}</p>'))
    assert not ok
    assert "left:-9999px from `footer p:last-child`" in why
    assert "position:absolute from `.a`" in why


# ------------------------------------------------------------------ things that must still pass

@pytest.mark.parametrize("css", [
    # an offset does nothing without position (static), and sticky offsets don't move it away
    "footer p:last-child{left:-9999px}",
    "footer p:last-child{position:static;left:-9999px}",
    "footer p:last-child{position:sticky;top:-9999px}",
    # small offsets and margins
    "footer p:last-child{position:relative;left:-20px;top:-10px}",
    "footer p:last-child{position:absolute;left:0;right:0}",
    "footer p:last-child{margin:0 auto;margin-left:-12px}",
    "footer p:last-child{margin-top:-1em}",
    # moving down or right of a dropdown's parent is normal, not hiding
    "footer p:last-child{position:absolute;top:100%}",
    "footer p:last-child{position:absolute;top:9999px}",
    "footer p:last-child{margin-bottom:-9999px;margin-right:-9999px}",
    # the usual centring trick
    "footer p:last-child{position:absolute;left:50%;transform:translateX(-50%)}",
    "footer p:last-child{transform:translate(-50%,-50%)}",
    "footer p:last-child{translate:-50% 0}",
    "footer p:last-child{scale:1}",
    "footer p:last-child{scale:none}",
    # a small box that lets its text show
    "footer p:last-child{height:0}",
    "footer p:last-child{width:1px;height:1px}",
    "footer p:last-child{height:0;overflow:visible}",
    "footer p:last-child{max-width:70ch;overflow:hidden}",
    "footer p:last-child{width:min(1100px,calc(100% - 40px));overflow:hidden}",
    "footer p:last-child{height:auto;overflow:hidden}",
    "footer p:last-child{height:2px;overflow:hidden}",  # careful line: see the next test
    "footer p:last-child{contain:layout;height:0}",
    # the rules land somewhere else
    ".hide{position:absolute;left:-9999px}",
    "footer p:hover{position:absolute;left:-9999px}",
    "footer p::before{position:absolute;left:-9999px;content:''}",
    ".skip:focus{left:12px} .skip{position:absolute;left:-999px}",
    "@media print{footer p{position:absolute;left:-9999px}}",
])
def test_these_leave_it_visible(css):
    ok, why = check(styled(css))
    assert ok, (css, why)


def test_a_2px_clipped_box_passes_and_that_limit_is_written_down():
    # Only boxes of 1px or less count as squeezed away; a 2px box shows a sliver of the first
    # line. The module's docstring says where the line is, so nobody reads more into it.
    assert check(styled("footer p:last-child{height:2px;overflow:hidden}"))[0]
    assert "1px" in dc.__doc__


def test_a_hiding_offset_beside_a_showing_one_still_counts():
    # The check doesn't run the cascade: a later rule that moves it back doesn't save it.
    ok, why = check(styled("footer p:last-child{position:absolute;left:-9999px} "
                           "footer .wrap p:last-child{left:0}"))
    assert not ok
    assert "left:-9999px" in why


def test_calc_offsets_are_now_worked_out():
    # Left alone up to v3; disclaimer-v4 (0.5.241) works calc() out (tests/test_disclaimer_vars.py).
    assert not check(styled("footer p:last-child{position:absolute;left:calc(-9999px)}"))[0]
    assert "calc()" in dc.__doc__


# ------------------------------------------------------------------ bookkeeping

def test_the_rule_name_is_v3_and_site_check_says_so():
    # v4 (0.5.241, variables and calc()) builds on v3; site_check names every step.
    assert dc.RULE in ("disclaimer-v3", "disclaimer-v4", "disclaimer-v5", "disclaimer-v6", "disclaimer-v7", "disclaimer-v8", "disclaimer-v9")
    assert "disclaimer-v3" in (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")


def test_the_docstring_no_longer_says_offscreen_is_unchecked():
    doc = " ".join(dc.__doc__.split())
    assert not re.search(r"Not checked:[^.]*position", doc)
    assert "off-screen" in doc


def test_it_still_needs_only_the_standard_library():
    src = (REPO / "prototype" / "app" / "disclaimer_check.py").read_text(encoding="utf-8")
    imports = set(re.findall(r"^(?:from|import) ([\w.]+)", src, re.M))
    # v5 (0.5.242) adds app.css_color, itself standard library only (tests/test_disclaimer_colors.py).
    # v8 (0.5.245) adds math (standard library) for the 3D transform matrices.
    assert imports <= {"__future__", "re", "html.parser", "pathlib", "urllib.parse", "itertools", "math", "app"}
