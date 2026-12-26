"""Every public page carries the approved disclaimer in its footer (`disclaimer-v1`).

At 0.5.237 the compliance doc said the lawyer-approved disclaimer was "in every page footer
since 0.5.204", but `thanks.html`, `meme-thanks.html` and `404.html` had no footer, and no
check would have noticed a page losing it or a reworded copy. `site_check static` (CI) now
reads the approved words from the doc and fails any page whose footer doesn't carry them.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import disclaimer_check as dc
from app import site_check as sc
from tests.test_site_check import make_site

REPO = Path(__file__).resolve().parents[2]
APPROVED = ("$BOATS is a meme token used to pay for compute work on this network. It is not an "
            "investment, a share in any company, or a promise of profit. Its price can go to zero. "
            "Nothing on this site is financial, legal or tax advice. Check the law where you live "
            "before you use it.")
DOC = """# Compliance drafts

**Disclaimer** (approved 2026-12-18):

> $BOATS is a meme token used to pay for compute work on this network. It is not an
> investment, a share in any company, or a promise of profit. Its price can go to zero.
> Nothing on this site is financial, legal or tax advice. Check the law where you live before you use it.

**Owner questions**
"""


def page(body: str) -> str:
    return f"<!doctype html><html><head><title>t</title></head><body><main>x</main>{body}</body></html>"


def footer(inner: str) -> str:
    return page(f"<footer><div class=\"wrap\">{inner}</div></footer>")


def fails(result: dict) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["status"] == "fail" and c["name"] == "disclaimer"]


def site_with(tmp_path: Path, pages: dict[str, str], doc: str | None = DOC) -> Path:
    good = footer(f"<p>{APPROVED}</p>")
    extra = {"about.html": good, "404.html": good, **pages}
    if doc is not None:
        extra["docs/plan/COMPLIANCE-DRAFTS.md"] = doc
    root = make_site(tmp_path, extra=extra)
    index = (root / "index.html").read_text().replace("</body>", f"<footer><p>{APPROVED}</p></footer></body>")
    (root / "index.html").write_text(index)
    return root


# ------------------------------------------------------------------ the real repo

def test_approved_text_is_read_from_the_compliance_doc():
    assert dc.approved_text(REPO) == APPROVED


def test_every_public_page_of_the_real_site_carries_it():
    result = sc.static_check(REPO, origin="https://boatsnhoes.meme")
    assert fails(result) == []
    passed = [c["detail"] for c in result["checks"] if c["name"] == "disclaimer" and c["status"] == "pass"]
    assert len(passed) == 1 and passed[0].startswith("all 12 pages")


@pytest.mark.parametrize("name", ["thanks.html", "meme-thanks.html", "404.html", "index.html",
                                  "reports/index.html", "casino.html"])
def test_named_pages_carry_it_in_a_footer(name):
    html = (REPO / name).read_text(encoding="utf-8")
    ok, why = dc.check_page(name, html, APPROVED)
    assert ok, why


def test_hidden_folders_are_not_public_pages():
    # docs/ answers 404 on the site (netlify.toml), so the old draft there isn't checked.
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert "docs/plan/home-v1-draft.html" not in pages
    assert {"thanks.html", "meme-thanks.html", "404.html"} <= set(pages)


def test_the_compliance_doc_no_longer_overclaims():
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "checked in CI" in text and dc.RULE in text


# ------------------------------------------------------------------ what passes

@pytest.mark.parametrize("inner", [
    f"<p>{APPROVED}</p>",
    f"<p>Draft project. {APPROVED} No gambling is offered on this site.</p>",
    "<p>" + APPROVED.replace(" ", "\n   ") + "</p>",
    "<p>" + APPROVED.replace("$BOATS", "&#36;BOATS").replace("price can", "price&nbsp;can") + "</p>",
    "<p>" + APPROVED.replace("It is not", "<strong>It is not</strong>") + "</p>",
])
def test_spacing_markup_and_extra_words_are_fine(inner):
    ok, why = dc.check_page("p.html", footer(inner), APPROVED)
    assert ok, why


def test_one_footer_of_several_is_enough():
    html = page(f"<footer>links</footer><section>s</section><footer><p>{APPROVED}</p></footer>")
    assert dc.check_page("p.html", html, APPROVED)[0]


def test_a_site_without_the_doc_is_only_noted(tmp_path):
    root = make_site(tmp_path)
    result = sc.static_check(root, origin="https://example.test")
    assert fails(result) == []
    assert any(c["name"] == "disclaimer" and c["status"] == "note" for c in result["checks"])


def test_a_test_site_where_every_page_has_it_passes(tmp_path):
    root = site_with(tmp_path, {})
    result = sc.static_check(root, origin="https://example.test")
    assert fails(result) == []
    assert any(c["name"] == "disclaimer" and c["status"] == "pass" for c in result["checks"])


# ------------------------------------------------------------------ what fails

@pytest.mark.parametrize("html, says", [
    (page("<p>lost</p>"), "no visible <footer>"),
    (page(f"<p>{APPROVED}</p><footer>links</footer>"), "missing or reworded"),
    (footer(APPROVED.replace("can go to zero", "could go to zero")), "Its price can go to zero."),
    (footer(APPROVED.replace("financial, legal or tax", "financial or tax")), "Nothing on this site"),
    (footer(APPROVED.replace(" Its price can go to zero.", "")), "Its price can go to zero."),
    (footer(" ".join(reversed(dc._sentences(APPROVED)))), "not together and in order"),
    (footer(f"<!-- {APPROVED} -->"), "missing or reworded"),
    (footer(f"<p hidden>{APPROVED}</p>"), "missing or reworded"),
    (footer(f"<p aria-hidden=\"true\">{APPROVED}</p>"), "missing or reworded"),
    (footer(f"<p style=\"color:red; display: none\">{APPROVED}</p>"), "can't see it: display:none"),
    (footer(f"<p style=\"visibility:hidden\">{APPROVED}</p>"), "can't see it: visibility:hidden"),
    (footer(f"<template><p>{APPROVED}</p></template>"), "missing or reworded"),
    (footer(f"<noscript><p>{APPROVED}</p></noscript>"), "missing or reworded"),
    (footer(f"<script>// {APPROVED}</script>"), "missing or reworded"),
    (page(f"<footer hidden><p>{APPROVED}</p></footer>"), "no visible <footer>"),
    (footer(f"<div hidden><div><p>x</p></div><p>{APPROVED}</p></div>"), "missing or reworded"),
])
def test_a_missing_reworded_or_hidden_disclaimer_fails(html, says):
    ok, why = dc.check_page("p.html", html, APPROVED)
    assert not ok
    assert says in why and "p.html" in why and dc.RULE in why


@pytest.mark.parametrize("void", ['<img hidden src="/a.png" alt="">', "<br hidden>", "<input hidden>",
                                  '<hr aria-hidden="true">', '<img style="display:none" alt="">'])
def test_a_hidden_element_with_no_end_tag_hides_nothing_after_it(void):
    # <img>, <br>, <input> and <hr> never get an end tag; treating one as "open" would hide
    # the rest of the footer.
    html = footer(f"<p>links{void}</p><p>{APPROVED}</p>")
    ok, why = dc.check_page("p.html", html, APPROVED)
    assert ok, why


def test_text_after_a_hidden_element_still_counts():
    html = footer(f"<span hidden>secret</span><p>{APPROVED}</p>")
    assert dc.check_page("p.html", html, APPROVED)[0]


def test_site_check_names_each_page_without_it(tmp_path):
    root = site_with(tmp_path, {"thanks.html": page("<p>thanks</p>"),
                                "casino.html": footer(APPROVED.replace("zero", "nothing"))})
    result = sc.static_check(root, origin="https://example.test")
    found = fails(result)
    assert len(found) == 2
    assert any(f.startswith("thanks.html:") for f in found)
    assert any(f.startswith("casino.html:") for f in found)
    assert result["ok"] is False


def test_a_page_in_a_hidden_folder_is_not_checked(tmp_path):
    root = site_with(tmp_path, {"docs/old.html": page("<p>draft</p>")})
    assert fails(sc.static_check(root, origin="https://example.test")) == []


@pytest.mark.parametrize("doc", [
    "# Compliance drafts\n\nNo disclaimer here.\n",
    "**Disclaimer**\n\nnot quoted\n",
    "**Disclaimer**\n\n>   \n",
])
def test_a_doc_without_the_quote_fails_instead_of_skipping(tmp_path, doc):
    root = site_with(tmp_path, {}, doc=doc)
    found = fails(sc.static_check(root, origin="https://example.test"))
    assert len(found) == 1 and "no quoted text" in found[0]


def test_changing_the_approved_words_in_the_doc_fails_old_pages(tmp_path):
    root = site_with(tmp_path, {}, doc=DOC.replace("Its price can go to zero.", "Its price can fall to zero."))
    found = fails(sc.static_check(root, origin="https://example.test"))
    assert len(found) == 3  # index, about, 404
    assert all("Its price can fall to zero." in f for f in found)
