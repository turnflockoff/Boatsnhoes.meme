"""Tests for `sitemap-v1`: sitemap.xml and robots.txt list exactly the site's public pages."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app import site_check as sc
from app import sitemap_check as smc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"
ROBOTS = "User-agent: *\nAllow: /\n\nSitemap: https://example.test/sitemap.xml\n"


def page(canonical: str | None = None, noindex: bool = False) -> str:
    head = ""
    if canonical is not None:
        head += f'<link rel="canonical" href="{canonical}">'
    if noindex:
        head += '<meta name="robots" content="noindex">'
    return f"<!doctype html><html><head>{head}</head><body>x</body></html>"


def sitemap(*paths: str) -> str:
    body = "".join(f"<url><loc>{ORIGIN}{p}</loc></url>" for p in paths)
    return f'<?xml version="1.0"?><urlset xmlns="{smc.NS}">{body}</urlset>'


def make(tmp_path: Path, files: dict[str, str] | None = None, sm: str | None = None,
         robots: str | None = ROBOTS) -> Path:
    root = tmp_path / "site"
    root.mkdir()
    base = {
        "index.html": page(f"{ORIGIN}/"),
        "about.html": page(f"{ORIGIN}/about"),
        "plain.html": page(),
        "thanks.html": page(noindex=True),
        "reports/index.html": page(f"{ORIGIN}/reports/"),
    }
    base.update(files or {})
    for name, text in base.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    (root / "sitemap.xml").write_text(sm if sm is not None
                                      else sitemap("/", "/about", "/plain", "/reports/"))
    if robots is not None:
        (root / "robots.txt").write_text(robots)
    return root


def run(root: Path) -> list[tuple[str, str]]:
    return smc.check(root, ORIGIN, sc._list_pages(root, []), sc._page_url)


def fails(root: Path) -> list[str]:
    return [d for s, d in run(root) if s == "fail"]


# ---------------------------------------------------------------- the real site

def test_the_real_site_passes():
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    lines = smc.check(REPO, sc.DEFAULT_ORIGIN, pages, sc._page_url)
    assert [s for s, _ in lines] == ["pass"], lines


def test_the_real_sitemap_leaves_out_the_noindex_pages_and_lists_the_homepage():
    locs = smc.read_sitemap((REPO / "sitemap.xml").read_bytes())
    assert "https://boatsnhoes.meme/" in locs and "https://boatsnhoes.meme/reports/" in locs
    for name in ("thanks", "meme-thanks", "404"):
        assert not any(loc.endswith("/" + name) for loc in locs), name


def test_the_real_robots_txt_points_to_the_sitemap():
    text = (REPO / "robots.txt").read_text()
    assert "Sitemap: https://boatsnhoes.meme/sitemap.xml" in text.splitlines()


def test_site_check_static_runs_it_and_passes():
    result = sc.static_check(REPO)
    mine = [c for c in result["checks"] if c["name"] == "sitemap"]
    assert [c["status"] for c in mine] == ["pass"], mine
    assert result["ok"] is True


def test_live_check_asks_for_both_files():
    assert "/robots.txt" in sc.DEFAULT_LIVE_PAGES and "/sitemap.xml" in sc.DEFAULT_LIVE_PAGES


def test_reference_command_prints_and_exits_zero():
    done = subprocess.run([sys.executable, "-m", "app.sitemap_check"], cwd=PROTO,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "sitemap-v1" in done.stdout and done.stdout.startswith("pass")


# ---------------------------------------------------------------- what passes

def test_a_matching_site_passes(tmp_path):
    lines = run(make(tmp_path))
    assert [s for s, _ in lines] == ["pass"], lines
    assert "all 4 public pages" in lines[0][1] and "1 noindex" in lines[0][1]


def test_neither_file_is_only_a_note(tmp_path):
    root = make(tmp_path, robots=None)
    (root / "sitemap.xml").unlink()
    lines = run(root)
    assert [s for s, _ in lines] == ["note"]


def test_the_older_site_check_sites_without_a_sitemap_still_pass(tmp_path):
    root = make(tmp_path, robots=None)
    (root / "sitemap.xml").unlink()
    result = sc.static_check(root, origin=ORIGIN)
    assert not [c for c in result["checks"] if c["name"] == "sitemap" and c["status"] == "fail"]


def test_noindex_with_other_words_and_none_count(tmp_path):
    root = make(tmp_path, files={"a.html": page(noindex=False).replace(
        "<head>", '<head><meta name="ROBOTS" content="nofollow, NoIndex">'),
        "b.html": page().replace("<head>", '<head><meta name="robots" content="none">')})
    assert fails(root) == []


# ---------------------------------------------------------------- what fails

def test_a_new_page_left_out_fails(tmp_path):
    root = make(tmp_path, files={"new.html": page(f"{ORIGIN}/new")})
    found = fails(root)
    assert len(found) == 1 and "new.html" in found[0] and "doesn't list" in found[0], found


def test_a_removed_page_still_listed_fails(tmp_path):
    root = make(tmp_path, sm=sitemap("/", "/about", "/plain", "/reports/", "/gone"))
    found = fails(root)
    assert len(found) == 1 and "/gone" in found[0] and "no public page" in found[0], found


def test_a_noindex_page_listed_fails(tmp_path):
    root = make(tmp_path, sm=sitemap("/", "/about", "/plain", "/reports/", "/thanks"))
    found = fails(root)
    assert len(found) == 1 and "noindex" in found[0] and "thanks.html" in found[0], found


def test_a_page_listed_twice_fails(tmp_path):
    root = make(tmp_path, sm=sitemap("/", "/about", "/about", "/plain", "/reports/"))
    assert any("twice" in f for f in fails(root))


@pytest.mark.parametrize("loc, why", [
    ("http://example.test/about", "isn't an https://"),           # not https
    ("https://evil.example/about", "isn't an https://"),          # another site
    ("https://example.test.evil/about", "isn't an https://"),     # a look-alike host
    ("https://example.test:8443/about", "isn't an https://"),     # another port
    ("https://example.test/about.html", "no public page"),        # the file, not the page address
    ("https://example.test/about?x=1", "no ? or #"),
    ("https://example.test/about#top", "no ? or #"),
    ("https://example.test/reports", "no public page"),           # folder page without its slash
])
def test_wrong_addresses_fail(tmp_path, loc, why):
    body = sitemap("/", "/plain", "/reports/").replace(
        "</urlset>", f"<url><loc>{loc}</loc></url><url><loc>{ORIGIN}/about</loc></url></urlset>")
    if loc.endswith("/reports"):
        body = sitemap("/", "/about", "/plain").replace(
            "</urlset>", f"<url><loc>{loc}</loc></url></urlset>")
    found = fails(make(tmp_path, sm=body))
    assert found and any(loc in f and why in f for f in found), found


def test_a_canonical_naming_another_address_fails(tmp_path):
    root = make(tmp_path, files={"about.html": page(f"{ORIGIN}/")})
    found = fails(root)
    assert any("about.html" in f and "canonical" in f for f in found), found


@pytest.mark.parametrize("body, why", [
    ("<urlset><url><loc>https://example.test/</loc></url></urlset>", "must start with"),
    (f'<urlset xmlns="{smc.NS}"><url><loc>a</loc>', "well-formed"),
    (f'<!DOCTYPE x [<!ENTITY a "aaaa">]><urlset xmlns="{smc.NS}"></urlset>', "DOCTYPE"),
    (f'<urlset xmlns="{smc.NS}"><sitemap><loc>x</loc></sitemap></urlset>', "only <url>"),
    (f'<urlset xmlns="{smc.NS}"><url></url></urlset>', "exactly one <loc>"),
    (f'<urlset xmlns="{smc.NS}"><url><loc>a</loc><loc>b</loc></url></urlset>', "exactly one <loc>"),
])
def test_a_malformed_sitemap_fails_with_its_reason(tmp_path, body, why):
    found = fails(make(tmp_path, sm=body))
    assert len(found) == 1 and why in found[0], found


def test_an_oversized_sitemap_fails(tmp_path):
    body = sitemap("/", "/about", "/plain", "/reports/").replace(
        "</urlset>", "<!--" + "x" * smc.MAX_BYTES + "--></urlset>")
    found = fails(make(tmp_path, sm=body))
    assert len(found) == 1 and "limit" in found[0], found


def test_a_sitemap_without_robots_txt_fails(tmp_path):
    found = fails(make(tmp_path, robots=None))
    assert len(found) == 1 and "robots.txt isn't" in found[0], found


def test_robots_txt_without_a_sitemap_fails(tmp_path):
    root = make(tmp_path)
    (root / "sitemap.xml").unlink()
    found = fails(root)
    assert len(found) == 1 and "sitemap.xml isn't" in found[0], found


@pytest.mark.parametrize("robots", [
    "User-agent: *\nAllow: /\n",                                         # no Sitemap line
    "User-agent: *\nAllow: /\nSitemap: https://elsewhere.test/sitemap.xml\n",
    "User-agent: *\nAllow: /\nSitemap: http://example.test/sitemap.xml\n",
])
def test_robots_txt_must_name_this_sitemap(tmp_path, robots):
    found = fails(make(tmp_path, robots=robots))
    assert len(found) == 1 and "Sitemap:" in found[0], found


@pytest.mark.parametrize("rule, blocked", [
    ("Disallow: /", 4),
    ("Disallow: /about", 1),
    ("Disallow: /reports/", 1),
])
def test_robots_txt_blocking_a_listed_page_fails(tmp_path, rule, blocked):
    robots = f"User-agent: *\n{rule}\n\nSitemap: {ORIGIN}/sitemap.xml\n"
    found = fails(make(tmp_path, robots=robots))
    assert len(found) == 1 and f"{blocked} listed" in found[0], found


def test_site_check_static_reports_a_sitemap_failure(tmp_path):
    root = make(tmp_path, files={"new.html": page(f"{ORIGIN}/new")})
    result = sc.static_check(root, origin=ORIGIN)
    mine = [c for c in result["checks"] if c["name"] == "sitemap" and c["status"] == "fail"]
    assert mine and result["ok"] is False
