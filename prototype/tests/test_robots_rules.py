"""Tests for `robots-rfc-v1`: robots.txt read per RFC 9309, the same on every Python."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app import robots_rules as rr
from app import sitemap_check as smc

from test_sitemap import ORIGIN, REPO, fails, make, run

SITEMAP_LINE = f"\nSitemap: {ORIGIN}/sitemap.xml\n"


def robots(body: str) -> str:
    return body + SITEMAP_LINE


def allowed(body: str, path: str, crawler: str = "*") -> bool:
    return rr.parse(body).allowed(crawler, path)


# ---------------------------------------------------------------- the real site

def test_the_real_robots_txt_lets_every_search_crawler_fetch_every_listed_page():
    rules = rr.parse((REPO / "robots.txt").read_text(encoding="utf-8"))
    locs = smc.read_sitemap((REPO / "sitemap.xml").read_bytes())
    assert locs and "https://boatsnhoes.meme/sitemap.xml" in rules.sitemaps
    for crawler in ("*", *rr.SEARCH_CRAWLERS, "SomeOtherBot"):
        assert all(rules.allowed(crawler, loc) for loc in locs), crawler


def test_sitemap_check_no_longer_uses_pythons_robotparser():
    # Python 3.11/3.12 (CI) and 3.13.18 read robots.txt differently; the verdict mustn't
    # depend on which Python runs the check.
    for name in ("sitemap_check", "robots_rules"):
        tree = ast.parse((REPO / "prototype" / "app" / f"{name}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all("robotparser" not in a.name for a in node.names), name
            elif isinstance(node, ast.ImportFrom):
                assert "robotparser" not in (node.module or ""), name
                assert all(a.name != "robotparser" for a in node.names), name


# ------------------------------------------- files the old check passed on CI (Python 3.11)

@pytest.mark.parametrize("body, count", [
    ("User-agent: *\nAllow: /\nDisallow: /about\n", 1),       # first match won on 3.11
    ("User-agent: *\nDisallow: /*\n", 4),                       # '*' was a plain character
    ("User-agent: *\nDisallow: /$\n", 1),                       # '$' was a plain character
    ("User-agent: *\nDisallow: /*ports\n", 1),
    ("User-agent: *\nAllow: /\n\nUser-agent: *\nDisallow: /about\n", 1),  # groups combined
    ("User-agent: *\nDisallow: /*.html$\nDisallow: /about$\n", 1),
])
def test_rules_crawlers_read_as_blocking_fail_on_every_python(tmp_path, body, count):
    found = fails(make(tmp_path, robots=robots(body)))
    assert len(found) == 1 and f"stops crawlers fetching {count} listed" in found[0], found
    assert rr.RULE in found[0]


# ------------------------------------------------ crawlers with a group of their own

@pytest.mark.parametrize("crawler", rr.SEARCH_CRAWLERS)
def test_a_search_crawler_blocked_by_its_own_group_fails(tmp_path, crawler):
    body = f"User-agent: *\nAllow: /\n\nUser-agent: {crawler}\nDisallow: /\n"
    found = fails(make(tmp_path, robots=robots(body)))
    assert len(found) == 1 and f"stops {crawler} fetching 4 listed" in found[0], found
    assert f"'User-agent: {crawler}' group" in found[0]


@pytest.mark.parametrize("body", [
    "User-agent: *\nAllow: /\nUser-agent: Googlebot\nDisallow: /\n",   # new group after a rule
    "User-agent: GOOGLEBOT\nDisallow: /\n\nUser-agent: *\nAllow: /\n",  # names without case
    "User-agent: Googlebot/2.1\nDisallow: /\n\nUser-agent: *\nAllow: /\n",  # name before '/'
    "User-agent: googlebot # Google\nDisallow: /about\n\nUser-agent: *\nAllow: /\n",
])
def test_googlebots_own_group_is_found_however_it_is_written(tmp_path, body):
    found = fails(make(tmp_path, robots=robots(body)))
    assert len(found) == 1 and "stops Googlebot" in found[0], found


def test_a_crawler_with_an_empty_group_of_its_own_ignores_star(tmp_path):
    # Googlebot has a group (with no rules), so '*' blocking /about doesn't apply to it.
    rules = rr.parse("User-agent: Googlebot\nAllow: /x\n\nUser-agent: *\nDisallow: /about\n")
    assert rules.allowed("Googlebot", f"{ORIGIN}/about")
    assert not rules.allowed("*", f"{ORIGIN}/about")
    assert not rules.allowed("Bingbot", f"{ORIGIN}/about")  # no group: follows '*'


def test_consecutive_user_agent_lines_share_a_group_even_across_blank_lines(tmp_path):
    body = "User-agent: Googlebot\n\nUser-agent: *\nDisallow: /about\n"
    found = fails(make(tmp_path, robots=robots(body)))
    assert len(found) == 1 and "stops crawlers fetching 1 listed" in found[0], found
    assert not rr.parse(body).allowed("Googlebot", "/about")


def test_another_crawler_kept_out_is_only_a_note(tmp_path):
    body = "User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nDisallow: /\n"
    lines = run(make(tmp_path, robots=robots(body)))
    statuses = [s for s, _ in lines]
    assert "fail" not in statuses and "pass" in statuses, lines
    notes = [d for s, d in lines if s == "note"]
    assert len(notes) == 1 and "'gptbot' out of 4 listed" in notes[0], notes


def test_a_search_crawler_allowed_by_its_own_group_passes(tmp_path):
    body = "User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nAllow: /\n"
    found = fails(make(tmp_path, robots=robots(body)))
    # '*' (and Bingbot, Applebot ... which follow it) are blocked; Googlebot isn't.
    assert len(found) == 1 and "stops crawlers fetching 4 listed" in found[0], found


# ----------------------------------------------------- matching (Google's own examples)

@pytest.mark.parametrize("pattern, yes, no", [
    ("/fish", ["/fish", "/fish.html", "/fish/salmon.html", "/fishheads", "/fish.php?id=x"],
     ["/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"]),
    ("/fish*", ["/fish", "/fish.html", "/fishheads/yummy.html"], ["/Fish.asp", "/catfish"]),
    ("/fish/", ["/fish/", "/fish/?id=anything", "/fish/salmon.htm"], ["/fish", "/fish.html"]),
    ("/*.php", ["/index.php", "/folder/filename.php", "/filename.php?parameters",
                "/filename.php/", "/index.php5"], ["/", "/windows.PHP"]),
    ("/*.php$", ["/filename.php", "/folder/filename.php"],
     ["/filename.php?parameters", "/filename.php/", "/filename.php5", "/windows.PHP"]),
    ("/fish*.php", ["/fish.php", "/fishheads/catfish.php?parameters"], ["/Fish.PHP"]),
    ("/a$b", ["/a$b", "/a$bc"], ["/a", "/ab"]),   # '$' mid-pattern is an ordinary character
])
def test_pattern_matching(pattern, yes, no):
    for path in yes:
        assert rr.matches(rr.escape(pattern), rr.escape(path)), (pattern, path)
    for path in no:
        assert not rr.matches(rr.escape(pattern), rr.escape(path)), (pattern, path)


@pytest.mark.parametrize("body, path, verdict", [
    ("Allow: /p\nDisallow: /", "/page", True),
    ("Allow: /folder\nDisallow: /folder", "/folder/page", True),   # a tie: Allow wins
    ("Allow: /page\nDisallow: /*.htm", "/page.htm", False),        # the longer pattern wins
    ("Allow: /$\nDisallow: /", "/", True),
    ("Allow: /$\nDisallow: /", "/page.htm", False),
    ("Disallow: /\nAllow: /", "/x", True),                         # order doesn't matter
    ("Disallow:", "/x", True),                                     # empty Disallow: no rule
    ("Disallow: /", "/robots.txt", True),                          # always fetchable
])
def test_precedence(body, path, verdict):
    assert allowed("User-agent: *\n" + body + "\n", path) is verdict


def test_no_group_for_anyone_allows_everything():
    assert allowed("Disallow: /\n", "/x")  # a rule before any User-agent belongs to nobody
    assert allowed("", "/x")
    assert rr.parse("User-agent: Googlebot\nDisallow: /\n").group_for("*") is None


# ------------------------------------------------------------- reading the file

@pytest.mark.parametrize("body", [
    "User-agent: *\r\nDisallow: /about\r\n",          # Windows
    "User-agent: *\rDisallow: /about\r",              # old Mac
    "\ufeffUser-agent: *\nDisallow: /about\n",        # byte-order mark
    "user-AGENT : *\nDISALLOW :  /about  \n",         # field names without case, spaces
    "# comment\nUser-agent: * # everyone\nDisallow: /about # not this page\n",
])
def test_the_file_is_read_however_it_is_written(body):
    assert not allowed(body, "/about") and allowed(body, "/plain")


def test_only_cr_lf_and_crlf_end_a_line():
    # U+2028 isn't a line end (RFC 9309 2.2), so this is one odd line, not a Disallow rule.
    assert allowed("User-agent: *\nAllow: /x\u2028Disallow: /\n", "/about")


def test_paths_are_compared_percent_encoded():
    assert not allowed("User-agent: *\nDisallow: /café\n", "/caf%C3%A9")
    assert not allowed("User-agent: *\nDisallow: /caf%c3%a9\n", "/café")
    assert allowed("User-agent: *\nDisallow: /café\n", "/cafe")


def test_sitemap_lines_are_read_anywhere():
    rules = rr.parse(f"Sitemap: {ORIGIN}/a.xml\nUser-agent: *\nDisallow:\nsitemap:{ORIGIN}/b.xml\n")
    assert rules.sitemaps == [f"{ORIGIN}/a.xml", f"{ORIGIN}/b.xml"]


def test_a_robots_txt_over_500_kib_fails(tmp_path):
    body = "User-agent: *\nAllow: /\n" + ("# padding\n" * 52_000)
    found = fails(make(tmp_path, robots=robots(body)))
    assert len(found) == 1 and "500 KiB" in found[0], found


def test_a_robots_txt_just_under_500_kib_passes(tmp_path):
    body = robots("User-agent: *\nAllow: /\n")
    body += "#" * (rr.MAX_BYTES - len(body.encode()) - 1) + "\n"
    assert len(body.encode()) == rr.MAX_BYTES
    assert fails(make(tmp_path, robots=body)) == []


def test_the_reference_command_still_passes_on_the_real_site(capsys):
    assert smc.main([]) == 0
    assert "pass" in capsys.readouterr().out
