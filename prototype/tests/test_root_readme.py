"""The repository's front page (README.md at the root) stays true (`readme-pages-v1`).

The root README is the first thing a visitor to the GitHub repo reads. Before 0.5.110 it had
drifted: it listed 4 of the site's 13 pages, called the ticker "HOES" instead of $BNH, said no
deployment URL was claimed although Netlify publishes `main` to boatsnhoes.meme, and named a
next step ("before building coordinator or reward infrastructure") that was long done. These
tests keep the parts that can be checked by a program from drifting again:

* every public page of the site is linked from the README, and every page it links exists;
* every relative link and every `#anchor` into another Markdown file resolves;
* the honest-status line stays, and no hype or money claim appears;
* the ticker is $BOATS (picked 2026-12-16; it was $BNH before) and the deployment line names the domain and the branch it comes from.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
README = REPO / "README.md"
HIDDEN = ("docs/", "prototype/", "prompts/", ".github/")  # kept off the site by netlify.toml


def _load_site_pages():
    # Reuse the subpages' hype/money guard rather than keep a second list that could drift.
    spec = importlib.util.spec_from_file_location(
        "bnh_site_pages_guard", Path(__file__).with_name("test_site_pages.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SITE_PAGES = _load_site_pages()

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)


def _text(path: Path = README) -> str:
    return path.read_text(encoding="utf-8")


def _public_pages(root: Path = REPO) -> list[str]:
    """Every .html file Netlify serves from the repo root (same rules as the site checks)."""
    pages = []
    for path in sorted(root.rglob("*.html")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(HIDDEN) or "/." in "/" + rel or "node_modules" in rel:
            continue
        pages.append(rel)
    return pages


def _relative_links(text: str) -> list[str]:
    return [t for t in LINK.findall(text) if not re.match(r"[a-z][a-z0-9+.-]*:", t, re.IGNORECASE)]


def github_slug(heading: str) -> str:
    """The anchor GitHub gives a Markdown heading: lower case, punctuation dropped, spaces to -."""
    h = re.sub(r"`|\*\*|__", "", heading.strip()).lower()
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def _anchors(md: Path) -> set[str]:
    seen: dict[str, int] = {}
    out = set()
    for heading in HEADING.findall(_text(md)):
        slug = github_slug(heading)
        n = seen.get(slug, 0)
        out.add(slug if n == 0 else f"{slug}-{n}")
        seen[slug] = n + 1
    return out


def link_problems(text: str, root: Path = REPO) -> list[str]:
    problems = []
    for target in _relative_links(text):
        path_part, _, anchor = target.partition("#")
        dest = (root / path_part) if path_part else root / "README.md"
        if not dest.exists():
            problems.append(f"{target}: no such file")
            continue
        if anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
            problems.append(f"{target}: no heading with that anchor")
    return problems


def missing_pages(text: str, root: Path = REPO) -> list[str]:
    linked = {t.partition("#")[0] for t in _relative_links(text)}
    return [p for p in _public_pages(root) if p not in linked]


# --- the real README -------------------------------------------------------------------------

def test_every_public_page_is_linked_from_the_readme():
    pages = _public_pages()
    assert {"index.html", "stay-safe.html", "reports/index.html", "404.html"} <= set(pages)
    assert missing_pages(_text()) == []


def test_every_relative_link_and_anchor_in_the_readme_resolves():
    assert _relative_links(_text()), "expected the README to link to the pages and docs"
    assert link_problems(_text()) == []


def test_readme_keeps_the_honest_status_line():
    text = re.sub(r"\s+", " ", _text())
    for must in (
        (
            "No working miner, verified compute network, deployed token, audited contract, "
            "live rewards, or guaranteed payouts are claimed."
        ),
        "simulated",
        "GPU compatibility is not claimed",
        "nothing has run on the RX 470 cards yet",
    ):
        assert must in text, must


def test_readme_makes_no_hype_or_money_claims():
    # "guaranteed payouts are claimed" is the disclaimer itself; take it out before scanning.
    text = _text().replace("guaranteed payouts are claimed", "")
    assert SITE_PAGES._forbidden_hits(text) == []


def test_readme_uses_the_decided_ticker():
    text = _text()
    assert "$BOATS" in text
    assert not re.search(r"\(HOES\)|\$HOES\b|ticker[^.\n]*\bHOES\b", text)


def test_readme_says_where_the_site_is_deployed_from():
    text = re.sub(r"\s+", " ", _text())
    assert "https://boatsnhoes.meme" in text
    assert "`main` branch" in text and "not live until they are merged" in text
    assert "site-check" in text  # how to verify the live site


def test_hidden_folders_match_netlify_toml():
    toml = _text(REPO / "netlify.toml")
    for folder in ("docs", "prototype", "prompts", ".github"):
        assert f'from = "/{folder}/*"' in toml, folder


# --- the checks themselves catch drift -------------------------------------------------------

def test_a_new_page_not_in_the_readme_is_caught(tmp_path: Path):
    (tmp_path / "index.html").write_text("<p>x</p>")
    (tmp_path / "new-page.html").write_text("<p>x</p>")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "draft.html").write_text("<p>x</p>")  # hidden folder: not a public page
    assert missing_pages("[home](index.html)", tmp_path) == ["new-page.html"]
    assert missing_pages("[home](index.html) [n](new-page.html#top)", tmp_path) == []


def test_a_broken_link_or_anchor_is_caught(tmp_path: Path):
    (tmp_path / "guide.md").write_text("# Guide\n\n## Quick start (Ubuntu)\n\n## Not implemented\n")
    ok = "[a](guide.md) [b](guide.md#quick-start-ubuntu) [c](guide.md#not-implemented) [w](https://x.example)"
    assert link_problems(ok, tmp_path) == []
    bad = "[a](gone.md) [b](guide.md#quick-start) [c](guide.md#not-implemented)"
    assert link_problems(bad, tmp_path) == [
        "gone.md: no such file",
        "guide.md#quick-start: no heading with that anchor",
    ]


@pytest.mark.parametrize(
    ("heading", "slug"),
    [
        ("Quick start (Ubuntu)", "quick-start-ubuntu"),
        ("Not implemented", "not-implemented"),
        ("Implemented: per-worker keys and authenticated registration",
         "implemented-per-worker-keys-and-authenticated-registration"),
        ("Implemented (Phase 1: durable local MVP)", "implemented-phase-1-durable-local-mvp"),
        ("Implemented: a submitter tool (0.5.108, `submit-pace-v1`)",
         "implemented-a-submitter-tool-05108-submit-pace-v1"),
    ],
)
def test_github_slug_matches_githubs_rule(heading: str, slug: str):
    assert github_slug(heading) == slug


def test_repeated_headings_get_numbered_anchors(tmp_path: Path):
    md = tmp_path / "x.md"
    md.write_text("## Notes\n\n## Notes\n")
    assert _anchors(md) == {"notes", "notes-1"}


def test_the_old_readme_would_have_failed():
    old = (
        "**Boats N Hoes (HOES)** experimental. Pages: [`index.html`](index.html) (home), "
        "[`contribute.html`](contribute.html), `thanks.html`, `404.html`. "
        "A public deployment URL is not claimed until one is configured and verified."
    )
    assert "mine.html" in missing_pages(old) and "404.html" in missing_pages(old)
    assert re.search(r"\(HOES\)", old)
