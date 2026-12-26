"""Boxes drawn over (or under) the disclaimer can't hide it (`disclaimer-v9`, 0.5.246).

On 0.5.245 the check read the disclaimer's own styles and its parents', but never another box
on top of it. Measured in Chromium on the real `mine.html` with the real `site.css`, scrolled
to the end, at 390 and 1440 px wide (a picture of the disclaimer's box against the plain page's;
"same" is the share of pixels unchanged):
  * `footer::after{content:"";position:absolute;inset:0;background:#0a0908}`: 0 letters left
    (81% / 84% same: only the empty margin matches);
  * the same box painted with a 1px box and `box-shadow:0 0 0 9999px`, or with words as its
    `content`: 0 letters left;
  * `footer .wrap::before` with `backdrop-filter:blur(8px)`: smeared (20% / 38% same);
  * `body::before{position:fixed;inset:0;backdrop-filter:blur(6px);z-index:9}`: the whole
    screen blurred, the disclaimer with it (37% / 51% same);
  * a fixed bar at the bottom with `z-index:5`: 0 letters left;
  * a fixed consent bar (`<div class="bar">`, orange, its own words) at the bottom: the
    disclaimer's grey letters on orange with the bar's words through them (4% / 3% same);
  * a fixed bar in red under the footer (`z-index` auto): grey on red, 2.3:1 (7% / 5% same);
  * `footer::after` in orange with `z-index:-1`: grey on orange, 1.2:1 (3% / 3% same).
Still readable there (100% same), and passing here: the same bars in the page's own dark
colour *under* the footer (the real `site.css` gives `footer` `position:relative;z-index:1`, so
a fixed box with `z-index` auto is painted beneath its words), a fixed bar along the top,
`footer::after` behind the words with `z-index:-1` in the page colour, a 1px line at the top of
the footer, `content:none`, `display:none`, an empty box that paints nothing, a sticky bar,
and a fixed box marked `hidden`.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import disclaimer_check as dc
from tests.test_disclaimer_styles import check, styled
from tests.test_disclaimer_vars import _real_mine

REPO = Path(__file__).resolve().parents[2]
BAR = '<div class="bar">We use no cookies. OK</div>'


def _real(tmp_path, css="", html=""):
    root, page = _real_mine(tmp_path, css)
    page = page.replace("</body>", html + "</body>")
    (root / "mine.html").write_text(page, encoding="utf-8")
    return dc.check_page("mine.html", page, dc.approved_text(REPO), root)


# ------------------------------------------------------------------ measured on the real page

@pytest.mark.parametrize("css, html, words", [
    ('footer::after{content:"";position:absolute;inset:0;background:#0a0908}', "",
     "covered: <footer>::after is drawn over the words (background:#0a0908"),
    ('footer .wrap::before{content:"";position:absolute;inset:0;backdrop-filter:blur(8px)}', "",
     "<div class=wrap>::before is drawn over the words (backdrop-filter:blur(8px)"),
    ('body::before{content:"";position:fixed;inset:0;backdrop-filter:blur(6px);'
     'pointer-events:none;z-index:9}', "", "fixed to the screen, so it sits over the end of the page"),
    ('footer::before{content:"";position:absolute;left:0;top:0;width:1px;height:1px;'
     'box-shadow:0 0 0 9999px #0a0908}', "", "box-shadow:0 0 0 9999px #0a0908"),
    (".bar{position:fixed;left:0;right:0;bottom:0;padding:60px 20px;background:#ff593a;color:#000}",
     BAR, "<div class=bar> sits under the words with its own text or pictures"),
    ('footer::after{content:"Draft Draft Draft";position:absolute;inset:0;font-size:60px;'
     'color:#0a0908;background:#0a0908;overflow:hidden}', "", "<footer>::after is drawn over"),
    ('body::after{content:"";position:fixed;left:0;right:0;bottom:0;height:200px;background:#c00}',
     "", "too faint to read over <body>::after, which sits behind the words: text #aaa29b on #cc0000"),
    ('body::after{content:"";position:fixed;left:0;right:0;bottom:0;height:200px;'
     'background:#0a0908;z-index:5}', "", "<body>::after is drawn over the words"),
    ('footer::after{content:"";position:absolute;inset:0;background:#ff593a;z-index:-1}', "",
     "text #aaa29b on #ff593a is 1.24:1"),
])
def test_boxes_over_the_words_fail_the_real_page(tmp_path, css, html, words):
    ok, why = _real(tmp_path, css, html)
    assert not ok, why
    assert "a visitor can't see it" in why and words in why, why
    assert dc.RULE in why


@pytest.mark.parametrize("css, html", [
    ("", ""),
    # under the footer (it has position:relative;z-index:1) and in the page's own colour
    ('body::after{content:"";position:fixed;left:0;right:0;bottom:0;height:200px;background:#0a0908}', ""),
    ('body::after{content:"";position:fixed;left:0;right:0;bottom:0;border-top:150px solid #0a0908}', ""),
    ('html::after{content:"";position:fixed;inset-inline:0;inset-block-end:0;block-size:40vh;background:#111}', ""),
    ('body::after{content:"";position:fixed;left:0;right:0;top:0;height:100vh;background:#0a0908}', ""),
    ('body::after{content:"";position:fixed;inset:0;background:#0a0908}', ""),
    ('footer::after{content:"";position:absolute;inset:0;background:#0a0908;z-index:-1}', ""),
    # a bar along the top, a rule line, no box, a box that paints nothing
    ('body::after{content:"";position:fixed;left:0;right:0;top:0;height:56px;background:#000}', ""),
    (".bar{position:fixed;left:0;right:0;top:0;padding:16px;background:#ff593a}",
     '<div class="bar">header</div>'),
    ('footer::before{content:"";position:absolute;left:0;right:0;top:0;height:1px;background:#ff593a}', ""),
    ("footer::after{content:none;position:absolute;inset:0;background:#0a0908}", ""),
    ('footer::after{content:"";position:absolute;inset:0;background:#0a0908;display:none}', ""),
    ('footer::after{content:"";position:absolute;inset:0}', ""),
    # sticky (it never stays over the end of the page) and a hidden modal
    (".bar{position:sticky;bottom:0;padding:30px;background:#ff593a}", '<div class="bar">sticky</div>'),
    (".bar{position:fixed;inset:0;background:#000}", '<div class="bar" hidden>modal</div>'),
])
def test_readable_cases_still_pass_the_real_page(tmp_path, css, html):
    ok, why = _real(tmp_path, css, html)
    assert ok, why


# ------------------------------------------------------------------ which layer is on top

def test_with_no_layer_on_the_footer_a_fixed_box_is_drawn_over_it():
    # In styled() the footer isn't positioned: a positioned box (z-index auto) paints above
    # every plain line of text, as in the browser.
    ok, why = check(styled("body::after{content:'';position:fixed;bottom:0;left:0;right:0;"
                           "height:90px;background:#fff}"))
    assert not ok and "<body>::after is drawn over the words" in why, why


def test_a_negative_z_index_puts_a_box_under_plain_text():
    assert check(styled("footer::after{content:'';position:absolute;inset:0;background:#fff;"
                        "z-index:-1}"))[0]


def test_the_same_layer_as_the_text_counts_as_over_it():
    # A tie goes to whichever comes later in the page; the check leans to "covered".
    ok, why = check(styled("footer{position:relative;z-index:1}"
                           "body::after{content:'';position:fixed;inset:0;background:#fff;z-index:1}"))
    assert not ok and "drawn over" in why, why


def test_a_box_trapped_in_a_lower_layer_stays_under():
    # The fixed bar sits inside <main z-index:0>; the footer is z-index:1, so main's whole
    # layer, bar included, is painted under it.
    html = styled("main{position:relative;z-index:0} footer{position:relative;z-index:1}"
                  ".bar{position:fixed;inset:0;background:#fff;z-index:99}")
    html = html.replace("<main><p>x</p></main>", '<main><p>x</p><div class="bar"></div></main>')
    ok, why = check(html)
    assert ok, why


def test_a_z_index_this_check_cant_read_counts_as_over():
    ok, why = check(styled("footer::after{content:'';position:absolute;inset:0;background:#fff;"
                           "z-index:calc(1 - 2)}"))
    assert not ok and "drawn over" in why, why


# ------------------------------------------------------------------ what paints

@pytest.mark.parametrize("decl, words", [
    ("background:#fff", "background:#fff"),
    ("background-image:url(x.png)", "background-image:url(x.png)"),
    ("box-shadow:0 0 0 999px red", "box-shadow"),
    ("border:50px solid #fff", "border:50px solid #fff"),
    ("outline:500px solid black", "outline"),
    ("backdrop-filter:blur(4px)", "blurs or recolours"),
    ("-webkit-backdrop-filter:grayscale(1)", "blurs or recolours"),
])
def test_each_way_a_box_paints(decl, words):
    ok, why = check(styled(f"footer::after{{content:'';position:absolute;inset:0;{decl}}}"))
    assert not ok and words in why, why


@pytest.mark.parametrize("decl", ["border:none", "border:0 solid red", "box-shadow:none",
                                  "outline:0", "backdrop-filter:none", "background:transparent",
                                  "border-radius:50%"])
def test_what_paints_nothing(decl):
    ok, why = check(styled(f"footer::after{{content:'';position:absolute;inset:0;{decl}}}"))
    assert ok, why


def test_words_as_content_paint_even_without_a_background():
    ok, why = check(styled("footer::after{content:'XXXXXXXX';position:absolute;inset:0;"
                           "font-size:80px;z-index:-1}"))
    assert not ok and "its own content" in why, why


def test_an_absolute_element_inside_the_footer_counts():
    html = styled(".pic{position:absolute;inset:0;background:#fff}")
    html = html.replace("</footer>", '<div class="pic"></div></footer>')
    ok, why = check(html)
    assert not ok and "<div class=pic> is drawn over the words" in why, why


def test_the_text_holder_itself_being_absolute_is_not_a_cover():
    assert check(styled("footer p:last-child{position:absolute;background:#fff;color:#000}"))[0]


def test_an_unreadable_colour_under_the_words_counts_as_hidden():
    ok, why = check(styled("footer::after{content:'';position:absolute;inset:0;z-index:-1;"
                           "background:oklch(70% .1 50)}"))
    assert not ok and "can't tell what colour <footer>::after puts behind the words" in why, why


def test_a_variable_in_the_box_is_filled_in():
    ok, why = check(styled(":root{--c:#fff} footer::after{content:'';position:absolute;inset:0;"
                           "background:var(--c)}"))
    assert not ok and "--c:#fff from `:root`" in why, why


# ------------------------------------------------------------------ boxes that aren't there

@pytest.mark.parametrize("css", [
    "footer::after{position:absolute;inset:0;background:#fff}",                 # no content: no box
    "footer::after{content:normal;position:absolute;inset:0;background:#fff}",
    "footer::after{content:'';position:absolute;inset:0;background:#fff;opacity:0}",
    "footer::after{content:'';position:absolute;inset:0;background:#fff;visibility:hidden}",
    "footer::after{content:'';position:absolute;left:-9999px;width:100%;height:100%;background:#fff}",
    "footer::after{content:'';position:relative;background:#fff}",              # in the flow: not checked
    "main::after{content:'';position:absolute;inset:0;background:#fff}",        # absolute outside the footer: not checked
    "footer:hover::after{content:'';position:absolute;inset:0;background:#fff}",
    "footer::first-line{background:#fff}",
])
def test_boxes_that_arent_there_or_arent_checked(css):
    ok, why = check(styled(css))
    assert ok, why


def test_before_and_after_are_told_apart():
    tree = dc._parse(styled("footer::before{content:'a'}"))
    footer = next(e for e in dc._walk(tree) if e.tag == "footer")
    vis = dc._Visibility(dc.page_rules(tree, "p", None)[0])
    assert dc._pseudo_exists(vis.pseudo_decls(footer, "before"))
    assert not vis.pseudo_decls(footer, "after")


@pytest.mark.parametrize("sel", ["footer::after", "footer:after", "*::after", "body > footer::after",
                                 ":is(footer)::after", "FOOTER::AFTER"])
def test_pseudo_selectors_match(sel):
    tree = dc._parse(styled())
    footer = next(e for e in dc._walk(tree) if e.tag == "footer")
    s = dc._Selector(sel)
    assert s.match(footer, "after") is True
    assert s.match(footer) is False          # it styles the box, not the footer itself
    assert s.match(footer, "before") is False


# ------------------------------------------------------------------ bars along the top

@pytest.mark.parametrize("decls, top_bar", [
    ("top:0;height:56px", True),
    ("top:0", True),
    ("inset:0 0 auto 0;height:60px", True),
    ("top:10px;padding:16px", True),
    ("top:0;bottom:0", False),                 # the whole screen
    ("inset:0", False),
    ("bottom:0;height:56px", False),
    ("top:80vh", False),                       # starts near the bottom
    ("top:0;height:60vh", False),
    ("top:0;min-height:100%", False),
    ("top:0;padding-bottom:900px", False),
    ("top:0;transform:translateY(80vh)", False),
    ("top:0;box-shadow:0 0 0 9999px #000", False),
    ("top:0;border-bottom:600px solid #000", False),
    ("height:56px", False),                    # no top: it stays where it would have been
])
def test_what_counts_as_a_bar_along_the_top(decls, top_bar):
    d = [(p.strip(), v.strip(), "x") for p, v in (x.split(":", 1) for x in decls.split(";"))]
    assert dc._top_bar(d) is top_bar


@pytest.mark.parametrize("decls, thin", [
    ("height:1px", True), ("height:2px", True), ("width:1px;height:100%", True),
    ("height:3px", False), ("height:1px;padding:20px", False), ("height:1px;min-height:50px", False),
    ("height:100%", False), ("", False),
])
def test_what_counts_as_a_thin_line(decls, thin):
    d = [(p.strip(), v.strip(), "x") for p, v in (x.split(":", 1) for x in decls.split(";") if x)]
    assert dc._thin(d) is thin


# ------------------------------------------------------------------ the real site and the docs

def test_every_real_page_passes_v9():
    from app import site_check as sc
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def test_the_rule_and_the_docs():
    assert dc.RULE == "disclaimer-v9"
    doc = " ".join(dc.__doc__.split())
    assert "`disclaimer-v9`" in doc and "z-index" in doc
    not_checked = doc.split("Not checked:")[-1]
    assert "a pseudo-element or another box drawn over the words" not in not_checked
    assert "`relative`" in not_checked and "`sticky`" in not_checked  # honest gaps
    site = (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")
    assert "disclaimer-v9" in site
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v9`" in text


def test_an_unreadable_z_index_on_the_way_to_the_box_counts_as_over():
    # main's layer can't be worked out, so the bar inside it may be on top of the footer.
    html = styled("main{position:relative;z-index:calc(0)} footer{position:relative;z-index:1}"
                  ".bar{position:fixed;inset:0;background:#fff}")
    html = html.replace("<main><p>x</p></main>", '<main><p>x</p><div class="bar"></div></main>')
    ok, why = check(html)
    assert not ok and "<div class=bar> is drawn over the words" in why, why
