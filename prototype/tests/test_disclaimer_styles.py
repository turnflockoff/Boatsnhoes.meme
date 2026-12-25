"""A stylesheet can't hide the approved disclaimer from visitors (`disclaimer-v2`).

On 0.5.238 the disclaimer check only read inline `style=""` attributes. One rule in the site's
own `/assets/site.css` (`footer p{display:none}`), or adding the existing `sr-only` class to the
disclaimer, hid the lawyer-approved words from every visitor while `site_check static` (CI)
still said "all 12 pages carry the approved disclaimer". Now the page's own stylesheets and
`<style>` blocks are read too.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app import disclaimer_check as dc
from app import site_check as sc
from tests.test_disclaimer import APPROVED, fails, site_with

REPO = Path(__file__).resolve().parents[2]
P = f"<p>{APPROVED}</p>"


def styled(css: str = "", body: str = P, head: str = "", outside: str = "") -> str:
    style = f"<style>{css}</style>" if css else ""
    return (f"<!doctype html><html><head><title>t</title>{style}{head}</head><body>"
            f"<header>top</header><main><p>x</p></main>{outside}"
            f"<footer><div class=\"wrap\"><p class=\"footlinks\"><a href=\"/\">Home</a></p>{body}</div></footer>"
            f"</body></html>")


def check(html: str, root: Path | None = None) -> tuple[bool, str]:
    return dc.check_page("p.html", html, APPROVED, root)


def linked_site(tmp_path: Path, css: str, html: str | None = None) -> Path:
    root = tmp_path / "site"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "site.css").write_text(css, encoding="utf-8")
    (root / "p.html").write_text(html or styled(head='<link rel="stylesheet" href="/assets/site.css">'),
                                 encoding="utf-8")
    return root


def check_linked(tmp_path: Path, css: str, html: str | None = None) -> tuple[bool, str]:
    root = linked_site(tmp_path, css, html)
    return dc.check_page("p.html", (root / "p.html").read_text(), APPROVED, root)


# ------------------------------------------------------------------ the real site

def _real_copy(tmp_path: Path) -> Path:
    root = tmp_path / "real"
    (root / "assets").mkdir(parents=True)
    shutil.copy(REPO / "assets" / "site.css", root / "assets" / "site.css")
    shutil.copy(REPO / "mine.html", root / "mine.html")
    return root


def test_the_real_pages_pass_with_the_real_stylesheet():
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def test_the_real_site_css_is_read_and_has_hiding_rules_that_miss_the_footer():
    # site.css really hides things (.menu, .links, [hidden], .sr-only); none of it is the footer.
    tree = dc._parse((REPO / "mine.html").read_text(encoding="utf-8"))
    rules, problems = dc.page_rules(tree, "mine.html", REPO)
    assert problems == []
    selectors = {text for _sels, _decls, _src, text in rules}
    assert {".menu", ".sr-only"} <= selectors
    assert all(src.endswith("site.css") for _s, _d, src, _t in rules)


def test_the_sr_only_class_on_the_real_page_hides_it(tmp_path):
    root = _real_copy(tmp_path)
    html = (root / "mine.html").read_text(encoding="utf-8")
    assert dc.check_page("mine.html", html, APPROVED, root)[0]
    html = html.replace("<p>Draft project. $BOATS", '<p class="sr-only">Draft project. $BOATS')
    ok, why = dc.check_page("mine.html", html, APPROVED, root)
    assert not ok
    assert "can't see it" in why and "clip:rect(0 0 0 0)" in why and ".sr-only" in why


def test_one_rule_added_to_the_real_site_css_fails_every_page_in_ci(tmp_path):
    root = _real_copy(tmp_path)
    css = root / "assets" / "site.css"
    css.write_text(css.read_text(encoding="utf-8") + "\nfooter p:last-child{display:none}\n", encoding="utf-8")
    ok, why = dc.check_page("mine.html", (root / "mine.html").read_text(encoding="utf-8"), APPROVED, root)
    assert not ok
    assert "display:none from `footer p:last-child` in /assets/site.css" in why


def test_site_check_static_fails_the_page_and_names_the_rule(tmp_path):
    good = styled(head='<link rel="stylesheet" href="/assets/hide.css">')
    root = site_with(tmp_path, {"casino.html": good, "assets/hide.css": "footer .wrap > p + p{opacity:0}"})
    found = fails(sc.static_check(root, origin="https://example.test"))
    assert len(found) == 1
    assert found[0].startswith("casino.html:") and "opacity:0" in found[0] and dc.RULE in found[0]


# ------------------------------------------------------------------ each way to hide text

@pytest.mark.parametrize("decl", [
    "display:none", "display: none !important", "DISPLAY:NONE", "content-visibility:hidden",
    "opacity:0", "opacity:0.0", "opacity:0%", "clip:rect(0 0 0 0)", "clip:rect(1px,1px,1px,1px)",
    "clip-path:inset(50%)", "clip-path:circle(0)", "transform:scale(0)", "transform:translateX(1px) scaleY(0)",
    "visibility:hidden", "visibility:collapse", "font-size:0", "font-size:0px", "color:transparent",
    "color:rgba(0,0,0,0)", "color:rgb(0 0 0 / 0%)", "color:#0000", "color:#11223300",
    "-webkit-text-fill-color:transparent", "text-indent:-9999px",
])
def test_each_hiding_style_fails(decl):
    ok, why = check(styled(f"footer p{{{decl}}}"))
    assert not ok and "can't see it" in why, (decl, why)


@pytest.mark.parametrize("decl", [
    "display:block", "opacity:.9", "clip:rect(0 10px 10px 0)", "clip-path:inset(10%)",
    "transform:scale(1.2)", "transform:scale3d(1,1,0)", "visibility:visible", "font-size:12px",
    "color:#e9e3db", "color:rgba(255,255,255,.8)", "text-indent:2em", "font-size:clamp(11px,1vw,13px)",
])
def test_ordinary_styles_pass(decl):
    # On the site's dark page: since v5 (0.5.242) light text on the default white page is too
    # faint to read, and fails (tests/test_disclaimer_colors.py).
    page = "body{background:#090705} " if decl.startswith("color:") else ""
    ok, why = check(styled(f"{page}footer p{{{decl}}}"))
    assert ok, (decl, why)


def test_a_hidden_footer_or_body_fails():
    for css in ("footer{display:none}", "body{opacity:0}", "html{visibility:hidden}"):
        ok, why = check(styled(css))
        assert not ok and "can't see it" in why, css


def test_a_closer_style_shows_inherited_text_again():
    assert check(styled("footer{font-size:0} footer p{font-size:12px}"))[0]
    assert check(styled("footer{visibility:hidden} footer p{visibility:visible}"))[0]
    assert check(styled("body{background:#090705} footer{color:transparent} p{color:#ccc}"))[0]


def test_a_relative_size_of_nothing_is_still_nothing():
    ok, why = check(styled("footer{font-size:0} footer p{font-size:2em}"))
    assert not ok and "font-size:0" in why


def test_display_none_on_a_parent_cant_be_undone_by_a_child():
    ok, _ = check(styled(".wrap{display:none} footer p{display:block}"))
    assert not ok


def test_a_later_rule_that_shows_it_again_still_fails_on_purpose():
    # The check doesn't work out the cascade; it leans to "hidden" so CI never misses one.
    ok, why = check(styled("footer p{display:none} footer p{display:block}"))
    assert not ok and "display:none" in why


# ------------------------------------------------------------------ where rules count

def test_a_phone_only_rule_hides_it_from_phone_visitors():
    ok, _ = check(styled("@media (max-width:760px){footer p{display:none}}"))
    assert not ok
    ok, _ = check(styled("@supports (display:grid){@layer x{footer p{display:none}}}"))
    assert not ok


@pytest.mark.parametrize("css, head", [
    ("@media print{footer p{display:none}}", ""),
    ("@media only print, print and (min-width:1px){footer{display:none}}", ""),
    ("/* footer p{display:none} */ body{background:#090705} footer p{color:#ccc}", ""),
    ("@font-face{font-family:x;src:url(x.woff2)} @keyframes k{from{opacity:0}to{opacity:1}}", ""),
    ("footer a{content:\"}\";opacity:0}", ""),
])
def test_rules_that_dont_apply_on_screen_pass(css, head):
    ok, why = check(styled(css, head=head))
    assert ok, (css, why)


def test_print_only_and_alternate_stylesheets_are_skipped(tmp_path):
    for link in ('<link rel="stylesheet" media="print" href="/assets/site.css">',
                 '<link rel="alternate stylesheet" href="/assets/site.css">',
                 '<link rel="stylesheet" disabled href="/assets/site.css">',
                 '<link rel="preload" as="style" href="/assets/site.css">'):
        ok, why = check_linked(tmp_path / str(abs(hash(link))), "footer{display:none}", styled(head=link))
        assert ok, (link, why)


def test_a_style_block_in_a_template_doesnt_count():
    html = styled(head="<template><style>footer{display:none}</style></template>")
    assert check(html)[0]


def test_a_print_only_style_block_doesnt_count_but_a_screen_one_does():
    assert check(styled(head='<style media="print">footer{display:none}</style>'))[0]
    assert not check(styled(head='<style media="screen">footer{display:none}</style>'))[0]


def test_relative_and_query_string_links_are_read(tmp_path):
    for href in ("assets/site.css", "./assets/site.css?v=2", "/assets/site.css#x", "/assets/%73ite.css"):
        ok, _ = check_linked(tmp_path / href.replace("/", "_").replace("?", "q").replace("%", "p"),
                             "footer{display:none}",
                             styled(head=f'<link rel="stylesheet" href="{href}">'))
        assert not ok, href


# ------------------------------------------------------------------ selectors

@pytest.mark.parametrize("selector", [
    "footer p", "footer>.wrap>p", "body > footer p", "main + footer p", "header ~ footer p",
    "footer p:last-child", "footer p:nth-child(2)", "footer p:nth-child(2n)", "footer p:nth-last-child(1)",
    "footer p:last-of-type", "footer p:not(.footlinks)", ":is(footer, aside) p", ":where(footer) p",
    "p:not([class])", "footer [class~=wrap] p", "footer div[class^=wr] p", "FOOTER P", ".w\\72 ap p",
    ".wrap p::first-line", "footer :not(a)", "*", "footer p:not(:hover)", "html:root footer p",
])
def test_selectors_that_reach_the_disclaimer_fail(selector):
    ok, why = check(styled(f"{selector}{{display:none}}"))
    assert not ok, (selector, why)


@pytest.mark.parametrize("selector", [
    "main p", "header + footer p", "footer > p", "footer p:first-child", "footer p:nth-child(3)",
    "footer p:only-child", "footer p.footlinks", "footer a", "footer p:hover", "footer p:focus-within",
    "footer p::before", "footer p::after", "footer p::marker", ".menu", "[hidden]", ".form [hidden]",
    "footer p:empty", "aside p", "p:not(:not(.footlinks))", "footer .wrap ~ p", "a:link", "#top",
    ".track::-webkit-scrollbar",
])
def test_selectors_that_miss_it_pass(selector):
    ok, why = check(styled(f"{selector}{{display:none}}"))
    assert ok, (selector, why)


@pytest.mark.parametrize("selector", ["footer:has(p) p", "p:lang(en)", "svg|p", "footer p:dir(ltr)", "p::"])
def test_a_selector_it_cant_read_counts_as_matching_and_says_so(selector):
    ok, why = check(styled(f"{selector}{{display:none}}"))
    assert not ok
    assert "can't fully read" in why, why


def test_a_selector_list_counts_if_any_part_matches():
    assert not check(styled(".menu, .nope, footer p{display:none}"))[0]


# ------------------------------------------------------------------ stylesheets it can't read

@pytest.mark.parametrize("href, says", [
    ("https://cdn.example/x.css", "on another site"),
    ("//cdn.example/x.css", "on another site"),
    ("/assets/missing.css", "isn't in the site folder"),
    ("../../etc/x.css", "outside the site folder"),
])
def test_a_stylesheet_it_cant_read_fails_a_page_that_has_the_words(tmp_path, href, says):
    ok, why = check_linked(tmp_path, "", styled(head=f'<link rel="stylesheet" href="{href}">'))
    assert not ok
    assert says in why and "can't tell whether a style hides it" in why


def test_import_and_nested_rules_fail_instead_of_being_skipped(tmp_path):
    ok, why = check_linked(tmp_path / "a", '@import url("/assets/more.css");')
    assert not ok and "@import" in why
    ok, why = check_linked(tmp_path / "b", "footer{color:#ccc; p{display:none}}")
    assert not ok and "nests rules" in why


def test_a_missing_disclaimer_is_reported_as_missing_even_with_an_unreadable_sheet(tmp_path):
    html = styled(body="<p>Nothing here.</p>", head='<link rel="stylesheet" href="https://cdn.example/x.css">')
    ok, why = check_linked(tmp_path, "", html)
    assert not ok and "missing or reworded" in why


def test_a_huge_stylesheet_is_refused_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "MAX_SHEET_BYTES", 100)
    ok, why = check_linked(tmp_path, "body{color:#000}" * 20)
    assert not ok and "over" in why


def test_without_a_site_folder_only_style_blocks_are_read():
    # Library use (no root): a <link> can't be resolved, so it is skipped, not failed.
    html = styled(head='<link rel="stylesheet" href="/assets/site.css">')
    assert check(html)[0]
    assert not check(styled("footer{display:none}"))[0]


def test_footer_texts_applies_the_styles():
    texts = dc.footer_texts(styled(".footlinks{display:none}"))
    assert texts == [APPROVED]


# ------------------------------------------------------------------ what didn't change

def test_html_structure_is_read_like_a_browser():
    # An unclosed <p> is closed by the next block; the disclaimer isn't nested in the links.
    html = styled("p.footlinks p{display:none}", body=P).replace("</a></p>", "</a>")
    assert check(html)[0]
    # <div/> is an open <div> in HTML, so the text after it is inside it.
    assert not check(styled(".x p{display:none}", body=f'<div class="x"/>{P}'))[0]


def test_the_rule_name_moved_to_v2_everywhere_it_is_reported():
    # v3 (0.5.240, off-screen and squeezed boxes) builds on v2; site_check names every step.
    assert dc.RULE in ("disclaimer-v2", "disclaimer-v3", "disclaimer-v4", "disclaimer-v5", "disclaimer-v6", "disclaimer-v7", "disclaimer-v8", "disclaimer-v9")
    assert "disclaimer-v2" in (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")
