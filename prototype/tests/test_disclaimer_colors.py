"""Colours, filters and faint text can't hide the disclaimer either (`disclaimer-v5`, 0.5.242).

On 0.5.241 the disclaimer check only counted a fully transparent colour, and `a11y_check`'s
contrast check didn't know `-webkit-text-fill-color`, filters or `color-mix()`. Measured in
Chromium on the real `mine.html` with the real `site.css`, at 390 and 1440 px wide, each of
these left 0 pixels of the disclaimer standing out from the page while both CI checks passed:
`filter:brightness(0)`, `filter:opacity(0)`, `filter:blur(8px)`,
`-webkit-text-fill-color:#090705` (the page's own background colour; also when set on `footer`),
`color:#090705;-webkit-text-fill-color:currentcolor`, `opacity:.1` and
`color:color-mix(in srgb,#090705 100%,white)`. `filter:brightness(.3)` left a few faint pixels.
Still readable in Chromium, and passing here: `filter:opacity(-1)` (invalid, dropped),
`filter:contrast(0)`, `body{filter:contrast(0)}`, `filter:blur(1px)`, `mix-blend-mode:multiply`,
and a `color-mix()` the browser throws away (that one fails here: it leans to "hidden").
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import css_color as cc
from app import disclaimer_check as dc
from app import site_check as sc
from tests.test_disclaimer import APPROVED
from tests.test_disclaimer_styles import P, check, styled
from tests.test_disclaimer_vars import _real_check

REPO = Path(__file__).resolve().parents[2]
LAST = "footer p:last-child"
DARK = "body{background:#090705}"


# ------------------------------------------------------------------ css_color

@pytest.mark.parametrize("text, rgba", [
    ("black", (0, 0, 0, 1)), ("White", (255, 255, 255, 1)), ("rebeccapurple", (102, 51, 153, 1)),
    ("transparent", (0, 0, 0, 0)), ("#abc", (170, 187, 204, 1)), ("#aabbcc80", (170, 187, 204, 128 / 255)),
    ("#0000", (0, 0, 0, 0)), ("rgb(1, 2, 3)", (1, 2, 3, 1)), ("rgba(255,255,255,.8)", (255, 255, 255, .8)),
    ("rgb(100% 0% 0% / 50%)", (255, 0, 0, .5)), ("rgb(300 -5 0)", (255, 0, 0, 1)),
    ("rgb(none 0 0)", (0, 0, 0, 1)), ("hsl(0, 100%, 50%)", (255, 0, 0, 1)),
    ("hsl(120deg 100% 25% / .5)", (0, 127.5, 0, .5)), ("hsl(0.5turn 100% 50%)", (0, 255, 255, 1)),
    ("hwb(0 0% 0%)", (255, 0, 0, 1)), ("hwb(0 60% 60%)", (127.5, 127.5, 127.5, 1)),
    ("color-mix(in srgb, black, white)", (127.5, 127.5, 127.5, 1)),
    ("color-mix(in srgb, red 25%, blue)", (63.75, 0, 191.25, 1)),
    ("color-mix(in srgb, red 30%, blue 30%)", (127.5, 0, 127.5, .6)),
])
def test_colours_it_reads(text, rgba):
    got = cc.parse(text)
    assert got is not None, text
    assert all(abs(a - b) < 0.6 for a, b in zip(got[:3], rgba[:3])), (text, got)
    assert abs(got[3] - rgba[3]) < 0.01, (text, got)


@pytest.mark.parametrize("text", [
    "oklch(50% 0.1 30)", "lab(50% 20 30)", "color(display-p3 1 0 0)", "light-dark(#000, #fff)",
    "canvastext", "color-mix(in oklch, red, blue)", "color-mix(in srgb, red, blue 120%)",
    "rgb(1, 2)", "rgb(1, 2% , 3)", "rgb(1 2 3 / )", "hsl(0, 100, 50)", "#12345", "notacolour", "",
    "rgb(1, 2, 3", "hwb(0, 0%, 0%)",
])
def test_colours_it_cant_read_say_so(text):
    assert cc.parse(text) is None


def test_currentcolor_comes_from_the_caller():
    assert cc.parse("currentcolor", (1, 2, 3, 1)) == (1, 2, 3, 1)
    assert cc.parse("currentColor") is None
    mixed = cc.parse("color-mix(in srgb, currentcolor, white)", (0, 0, 0, 1))
    assert mixed[:3] == (127.5, 127.5, 127.5)


def test_contrast_matches_wcag():
    assert round(cc.contrast((0, 0, 0, 1), (255, 255, 255, 1)), 2) == 21
    assert cc.contrast((9, 7, 5, 1), (9, 7, 5, 1)) == 1
    # the real footer: --muted on --bg
    assert round(cc.contrast(cc.parse("#aaa29b"), cc.parse("#090705")), 1) == 8.0
    assert cc.hex_of((255, 0, 127.6, 1)) == "#ff0080"


@pytest.mark.parametrize("ops, start, want", [
    ([("brightness", 0)], (170, 162, 155, 1), (0, 0, 0, 1)),
    ([("brightness", 2)], (170, 162, 155, 1), (255, 255, 255, 1)),
    ([("invert", 1)], (255, 255, 255, 1), (0, 0, 0, 1)),
    ([("invert", .5)], (0, 0, 0, 1), (127.5, 127.5, 127.5, 1)),
    ([("contrast", 0)], (10, 200, 30, 1), (127.5, 127.5, 127.5, 1)),
    ([("opacity", .25)], (1, 2, 3, .8), (1, 2, 3, .2)),
    ([("grayscale", 1)], (255, 0, 0, 1), (54.2, 54.2, 54.2, 1)),
    ([("sepia", 0), ("saturate", 1), ("hue-rotate", 0), ("grayscale", 0)], (10, 200, 30, 1), (10, 200, 30, 1)),
    ([("hue-rotate", 360)], (10, 200, 30, 1), (10, 200, 30, 1)),
])
def test_filter_colour_maths(ops, start, want):
    got = cc.apply_filter(start, ops)
    assert all(abs(a - b) < 0.8 for a, b in zip(got, want)), (ops, got)


def test_css_color_needs_only_the_standard_library():
    src = (REPO / "prototype" / "app" / "css_color.py").read_text(encoding="utf-8")
    assert set(re.findall(r"^(?:from|import) ([\w.]+)", src, re.M)) <= {"__future__", "math", "re"}
    dsrc = (REPO / "prototype" / "app" / "disclaimer_check.py").read_text(encoding="utf-8")
    assert re.findall(r"^from app import (.*)$", dsrc, re.M) == ["css_color"]


# ------------------------------------------------------------------ reading `filter`

@pytest.mark.parametrize("value, want", [
    ("none", []), ("brightness(50%)", [("brightness", .5)]), ("opacity(2)", [("opacity", 1.0)]),
    ("brightness(2)", [("brightness", 2.0)]), ("blur(1em)", [("blur", 16.0)]), ("blur()", []),
    ("hue-rotate(.25turn)", [("hue-rotate", 90.0)]), ("grayscale()", [("grayscale", 1.0)]),
    ("drop-shadow(0 0 2px red) invert(1)", [("invert", 1.0)]),
    ("brightness(calc(1 - 1))", [("brightness", 0.0)]), ("hue-rotate(-90deg)", [("hue-rotate", -90.0)]),
    # dropped by the browser: hides nothing
    ("opacity(-1)", None), ("brightness(-1)", None), ("foo(0)", None), ("blur(-2px)", None),
    ("hue-rotate(1)", None), ("brightness(1px)", None), ("bright ness(0)", None),
    # valid, but beyond this check
    ("url(#x)", dc._UNREADABLE), ("url(f.svg#x) brightness(1)", dc._UNREADABLE),
])
def test_filter_values(value, want):
    assert dc._filter_ops(value) == want


# ------------------------------------------------------------------ the measured cases, real page

@pytest.mark.parametrize("extra, attr, words", [
    (f"{LAST}{{filter:brightness(0)}}", "", "text #000000 on #090705"),
    (f"{LAST}{{filter:brightness(.3)}}", "", "too faint to read"),
    (f"{LAST}{{filter:opacity(0)}}", "", "made fully see-through"),
    (f"{LAST}{{filter:blur(8px)}}", "", "too blurred to read"),
    (f"{LAST}{{-webkit-text-fill-color:#090705}}", "", "-webkit-text-fill-color:#090705"),
    ("footer{-webkit-text-fill-color:#090705}", "", "-webkit-text-fill-color:#090705 from `footer`"),
    (f"{LAST}{{color:#090705;-webkit-text-fill-color:currentcolor}}", "", "color:#090705"),
    (f"{LAST}{{opacity:.1}}", "", "opacity:.1"),
    (f"{LAST}{{color:color-mix(in srgb,#090705 100%,white)}}", "", "color-mix"),
    (f"{LAST}{{color:#090705}}", "", "1:1"),
    ("", 'style="color:var(--bg)"', "written color:var(--bg)"),
    ("", 'style="-webkit-text-fill-color:var(--bg)"', "text #090705 on #090705"),
    ("footer{background:#aaa29b}", "", "text #aaa29b on #aaa29b"),
    (f"{LAST}{{filter:url(#nope)}}", "", "a filter this check can't work out"),
    (f"{LAST}{{color:oklch(50% 0.1 30)}}", "", "a colour this check can't read"),
    ("footer{background:url(/favicon.svg)}", "", "can't tell what colour is behind the text"),
    (f"{LAST}{{filter:invert(1)}}", "", "3:1"),  # readable, but under the site's own bar
    (f"@media (min-width:1px){{{LAST}{{color:#100c09}}}}", "", "too faint to read"),
    (f"{LAST}{{filter:brightness(0.2) brightness(5) opacity(.1)}}", "", "too faint"),
])
def test_faint_or_filtered_disclaimer_fails_the_real_page(tmp_path, extra, attr, words):
    ok, why = _real_check(tmp_path, extra, attr)
    assert not ok, why
    assert "a visitor can't see it" in why and words in why, why
    assert dc.RULE in why  # v6 (0.5.243) keeps every v5 check


@pytest.mark.parametrize("extra, attr", [
    ("", ""),
    (f"{LAST}{{filter:opacity(-1)}}", ""),
    (f"{LAST}{{filter:contrast(0)}}", ""),
    ("body{filter:contrast(0)}", ""),
    (f"{LAST}{{filter:blur(1px)}}", ""),
    (f"{LAST}{{mix-blend-mode:multiply}}", ""),
    (f"{LAST}{{filter:drop-shadow(0 0 2px red)}}", ""),
    (f"{LAST}{{filter:foo(0)}}", ""),
    (f"{LAST}{{color:#fff}}", ""),
    (f"{LAST}{{color:hsl(30 20% 80%)}}", ""),
    (f"{LAST}{{-webkit-text-fill-color:white}}", ""),
    (f"{LAST}{{color:#090705;-webkit-text-fill-color:#eee}}", ""),  # the fill colour is what shows
    ("footer{background:linear-gradient(145deg,#151210,#0d0c0b)}", ""),
    ("footer{background:rgba(0,0,0,.5)}", ""),
    (f"{LAST}{{background:#fff;color:#000;filter:invert(1)}}", ""),  # the filter turns both over
    (f"{LAST}{{opacity:.9}}", ""),
    (f"{LAST}{{filter:brightness(1.5) saturate(2)}}", ""),
    ("", 'style="color:var(--text)"'),
    (".menu{color:#090705;-webkit-text-fill-color:#090705}", ""),  # a rule that misses it
    (f"{LAST}:hover{{color:#090705}}", ""),
    (f"@media print{{{LAST}{{color:#fff;background:#fff}}}}", ""),
])
def test_readable_styles_pass_on_the_real_page(tmp_path, extra, attr):
    ok, why = _real_check(tmp_path, extra, attr)
    assert ok, why


def test_the_message_names_the_disclaimer_not_the_footer_links(tmp_path):
    # Both lines of the footer are too faint on a light footer; the message is about the words.
    ok, why = _real_check(tmp_path, "footer{background:#aaa29b}")
    assert not ok
    assert "color:#aaa29b from `footer`" in why and ".footlinks" not in why


# ------------------------------------------------------------------ the real site

def test_every_real_page_passes_and_clears_the_bar():
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12 and "index.html" in pages
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


# ------------------------------------------------------------------ how colours combine

def test_light_text_on_the_default_white_page_fails():
    ok, why = check(styled("footer p{color:#e9e3db}"))
    assert not ok and "on #ffffff" in why and "the browser's default white page" in why


def test_default_black_text_on_a_dark_page_fails():
    ok, why = check(styled(DARK))
    assert not ok and "the browser's default text colour (black)" in why


def test_the_plain_page_still_passes():
    assert check(styled())[0]


def test_a_semi_transparent_background_is_laid_over_the_next_one():
    # 90% white over the dark page is light: light text on it fails; dark text passes.
    ok, why = check(styled(f"{DARK} footer{{background:rgba(255,255,255,.9);color:#ddd}}"))
    assert not ok and "over background:#090705" in why
    assert check(styled(f"{DARK} footer{{background:rgba(255,255,255,.9);color:#222}}"))[0]


def test_every_gradient_stop_counts():
    ok, why = check(styled(f"{DARK} footer{{background:linear-gradient(to right,#111 0%,#eee 100%);color:#ddd}}"))
    assert not ok and "on #eeeeee" in why
    assert check(styled(f"{DARK} footer{{background:linear-gradient(#111,#222 40%,#000);color:#ddd}}"))[0]
    ok, why = check(styled(f"{DARK} footer{{background:radial-gradient(circle at center,oklch(50% .1 3),#000)}}"))
    assert not ok and "oklch" in why


def test_a_background_shorthand_reads_only_its_colour():
    assert check(styled(f"footer{{background:#111 no-repeat center / cover;color:#eee}}"))[0]
    assert check(styled(f"footer{{background:#111 calc(50% - 2px) 0;color:#eee}}"))[0]
    ok, why = check(styled("footer{background:image-set('a.png' 1x) #111;color:#eee}"))
    assert not ok and "an image" in why


def test_a_filter_below_the_background_changes_only_the_text():
    # footer paints the background; the filter on the paragraph darkens only the words.
    ok, why = check(styled(f"footer{{background:#000;color:#eee}} {LAST}{{filter:brightness(.1)}}"))
    assert not ok and "filter:brightness(.1)" in why
    # on the element that paints the background it changes both, so it reads again
    assert check(styled("footer{background:#fff;color:#000;filter:invert(1)}"))[0]


def test_filters_on_the_way_up_add_up():
    ok, why = check(styled(f"{DARK} footer{{color:#eee;filter:brightness(.5)}} {LAST}{{filter:brightness(.5)}}"))
    assert not ok


def test_opacities_on_the_way_up_multiply():
    css = f"{DARK} footer{{color:#eee;opacity:.4}} {LAST}{{opacity:.4}}"
    ok, why = check(styled(css))
    assert not ok and "opacity:.4" in why
    assert check(styled(f"{DARK} footer{{color:#eee;opacity:.9}}"))[0]


def test_a_rule_this_check_cant_fully_read_counts():
    ok, why = check(styled(f"{DARK} footer{{color:#eee}} footer:has(a) p{{color:#111}}"))
    assert not ok and "can't fully read" in why


def test_any_matching_colour_counts_even_if_a_later_rule_wins():
    # The cascade isn't run: the later, readable colour doesn't save the faint one.
    ok, why = check(styled(f"{DARK} {LAST}{{color:#111}} {LAST}{{color:#eee}}"))
    assert not ok and "color:#111" in why


def test_a_closer_colour_takes_over_from_the_footer():
    assert check(styled(f"{DARK} footer{{color:#111}} footer p{{color:#eee}}"))[0]
    assert check(styled(f"{DARK} footer{{-webkit-text-fill-color:#111}} footer p{{-webkit-text-fill-color:#eee}}"))[0]


def test_currentcolor_and_initial_follow_the_colour():
    ok, why = check(styled(f"{DARK} footer{{color:#eee}} {LAST}{{color:currentcolor}}"))
    assert ok, why
    ok, why = check(styled(f"{DARK} {LAST}{{color:initial}}"))
    assert not ok and "color:initial" in why
    ok, why = check(styled(f"{DARK} footer{{color:#eee}} {LAST}{{background:currentcolor}}"))
    assert not ok and "background:currentcolor" in why


def test_too_many_combinations_count_as_hidden():
    rules = " ".join(f"{LAST}{{filter:brightness(1.{i:02d})}} footer{{filter:brightness(1.{i:02d})}}"
                     for i in range(70))
    ok, why = check(styled(f"{DARK} footer{{color:#eee}} {rules}"))
    assert not ok and f"more than {dc.MAX_COLOR_COMBOS} combinations" in why


def test_a_colour_variable_with_too_many_combinations_counts_as_hidden():
    # selectors it can't fully read (`:lang()`) count, so every value set there may apply
    sets = " ".join(f"footer:lang(x{i}){{--c{i % 2}:#{i:03d}}}" for i in range(1, 60))
    ok, why = check(styled(f"{DARK} {LAST}{{color:var(--c0) var(--c1) var(--c0) var(--c1)}} {sets}"))
    assert not ok and "combinations" in why


def test_text_that_is_not_the_disclaimer_doesnt_matter():
    body = f'<p style="color:#fff">faint line on white</p>{P}'
    assert check(styled(body=body))[0]


# ------------------------------------------------------------------ bookkeeping

def test_the_rule_name_is_v5_and_site_check_says_so():
    assert dc.RULE in ("disclaimer-v5", "disclaimer-v6", "disclaimer-v7", "disclaimer-v8", "disclaimer-v9")  # v6 (0.5.243): tiny text; v7 (0.5.244): spacing
    assert "disclaimer-v5" in (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")


def test_the_docs_say_what_is_and_isnt_checked():
    doc = " ".join(dc.__doc__.split())
    assert "disclaimer-v5" in doc and "MIN_CONTRAST" in doc
    not_checked = doc.split("Not checked:")[-1]
    assert "same colour as its background" not in not_checked
    # the gap 0.5.242 wrote down (tiny text) is checked since 0.5.243 (`disclaimer-v6`)
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v5`" in text and "4.5:1" in text
    assert dc.MIN_CONTRAST == 4.5 and dc.BLUR_LIMIT_PX == 2.0
    assert APPROVED in (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8").replace("\n", " ") \
        or dc.approved_text(REPO)
