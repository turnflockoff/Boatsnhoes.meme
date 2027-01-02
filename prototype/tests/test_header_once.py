"""Tests for `header-once-v1`: the security headers in `_headers` are read the way a browser
reads them, and each is written once, under `/*` only, so what the check approves is what
every page sends whatever way Netlify merges rules."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app import header_once as ho
from app import site_check as sc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"

GOOD = """/*
  Strict-Transport-Security: max-age=31536000; includeSubDomains
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), microphone=()
  Content-Security-Policy: default-src 'self'; frame-ancestors 'none'
"""


def site(tmp_path: Path, headers: str) -> Path:
    root = tmp_path / "site"
    root.mkdir()
    (root / "_headers").write_text(headers)
    (root / "index.html").write_text("<!doctype html><html><head></head><body>x</body></html>")
    return root


def fails(tmp_path: Path, headers: str) -> list[str]:
    result = sc.static_check(site(tmp_path, headers), origin=ORIGIN)
    return [c["detail"] for c in result["checks"] if c["status"] == "fail" and c["name"] == "headers"]


# ---------------------------------------------------------------- the real site

def test_the_real_headers_file_has_no_problems():
    assert ho.problems((REPO / "_headers").read_text(encoding="utf-8")) == []


def test_a_good_file_has_no_problems_and_passes_the_site_check(tmp_path):
    assert ho.problems(GOOD) == []
    assert fails(tmp_path, GOOD) == []


def test_the_real_repo_still_passes_the_static_check():
    result = sc.static_check(REPO, origin=sc.DEFAULT_ORIGIN)
    assert [c for c in result["checks"] if c["status"] == "fail"] == []
    assert any(ho.RULE in c["detail"] and c["status"] == "pass" for c in result["checks"])


# ---------------------------------------------------------------- written once, under /* only

@pytest.mark.parametrize("name, value", [
    ("Strict-Transport-Security", "max-age=0"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "SAMEORIGIN"),
    ("Referrer-Policy", "unsafe-url"),
    ("Permissions-Policy", "camera=*"),
    ("Content-Security-Policy", "default-src *"),
])
def test_a_security_header_set_again_for_one_page_fails(tmp_path, name, value):
    # `/*` covers every page, so a second rule naming the same header gives that page two
    # values. Whether Netlify sends both or one, the check approved only the `/*` one.
    text = GOOD + f"\n/casino\n  {name}: {value}\n"
    found = ho.problems(text)
    assert len(found) == 1 and name in found[0] and "/casino" in found[0], found
    assert any(name in f and "/casino" in f for f in fails(tmp_path, text))


def test_hsts_max_age_zero_on_one_page_is_caught_even_though_slash_star_is_good(tmp_path):
    # max-age=0 on any one answer deletes the browser's HSTS entry for the whole domain.
    text = GOOD + "\n/old-page\n  Strict-Transport-Security: max-age=0\n"
    assert any("Strict-Transport-Security" in f for f in fails(tmp_path, text))


@pytest.mark.parametrize("pattern", ["/casino", "/casino/*", "/:lang/casino", "/*/x", "/*"])
def test_any_other_rule_path_counts(pattern):
    text = GOOD + f"\n{pattern}\n  X-Frame-Options: SAMEORIGIN\n"
    found = ho.problems(text)
    assert len(found) == 1 and "X-Frame-Options" in found[0], found


def test_the_same_header_twice_in_slash_star_fails_with_both_line_numbers():
    text = GOOD + "  Referrer-Policy: unsafe-url\n"
    found = ho.problems(text)
    assert len(found) == 1, found
    assert "Referrer-Policy" in found[0] and "line 5" in found[0] and "line 8" in found[0], found


def test_a_second_slash_star_block_repeating_a_header_fails():
    text = GOOD + "\n/*\n  X-Content-Type-Options: nosniff\n"
    found = ho.problems(text)
    assert len(found) == 1 and "X-Content-Type-Options" in found[0], found


def test_header_names_are_compared_without_case():
    text = GOOD + "\n/casino\n  x-frame-options: SAMEORIGIN\n"
    assert len(ho.problems(text)) == 1


def test_other_headers_may_be_set_per_page_and_repeated():
    text = GOOD + "\n/assets/*\n  Cache-Control: public, max-age=86400\n\n/*\n  Link: </a.css>; rel=preload\n  Link: </b.css>; rel=preload\n"
    assert ho.problems(text) == []


def test_comments_and_blank_lines_are_skipped():
    text = "# top\n\n" + GOOD.replace("  X-Frame-Options", "  # X-Frame-Options: ALLOWALL\n  X-Frame-Options")
    assert ho.problems(text) == []


# ---------------------------------------------------------------- HSTS read the way RFC 6797 says

@pytest.mark.parametrize("value, age", [
    ("max-age=31536000", 31536000),
    ("max-age=31536000; includeSubDomains", 31536000),
    ("includeSubDomains; max-age=31536000; preload", 31536000),
    ('max-age="31536000"', 31536000),
    ("MAX-AGE=31536000", 31536000),
    ("max-age = 31536000 ; includeSubDomains", 31536000),
    ("max-age=31536000;", 31536000),
    ("max-age=0", 0),
])
def test_hsts_values_browsers_take(value, age):
    assert ho.hsts_max_age(value) == (age, None)


@pytest.mark.parametrize("value, why", [
    ("xmax-age=31536000; max-age=0", None),  # the old regex read 31536000 inside xmax-age
    ("max-age=31536000; max-age=0", "more than once"),
    ("max-age=31536000; includeSubDomains, max-age=0", "comma"),
    ("max-age=31536000, max-age=31536000", "comma"),
    ("includeSubDomains", "no max-age"),
    ("max-age=", "not a number"),
    ("max-age=1e9", "not a number"),
    ("max-age=-1", "not a number"),
    ('max-age="31536000', "can't read"),
    ("max-age=31536000; includeSubDomains; includesubdomains", "more than once"),
])
def test_hsts_values_browsers_ignore_or_read_otherwise(value, why):
    age, problem = ho.hsts_max_age(value)
    if why is None:
        assert age == 0 and problem is None
    else:
        assert age is None and why in problem, problem


@pytest.mark.parametrize("value, why", [
    ("xmax-age=31536000; max-age=0", "max-age is below"),
    ("max-age=31536000; max-age=0", "more than once"),
    ("max-age=31536000; includeSubDomains, max-age=0", "comma"),
])
def test_the_site_check_fails_hsts_values_it_used_to_pass(tmp_path, value, why):
    text = GOOD.replace("max-age=31536000; includeSubDomains", value)
    found = fails(tmp_path, text)
    assert any(f.startswith("Strict-Transport-Security") and why in f for f in found), found


def test_a_quoted_hsts_age_now_passes(tmp_path):
    assert fails(tmp_path, GOOD.replace("max-age=31536000", 'max-age="31536000"')) == []


# ---------------------------------------------------------------- Referrer-Policy: the last policy a browser knows wins

@pytest.mark.parametrize("value, used", [
    ("strict-origin-when-cross-origin", "strict-origin-when-cross-origin"),
    ("no-referrer, strict-origin-when-cross-origin", "strict-origin-when-cross-origin"),
    ("strict-origin-when-cross-origin, unsafe-url", "unsafe-url"),
    ("unsafe-url, made-up-policy", "unsafe-url"),
    ("Strict-Origin", "strict-origin"),
    (" same-origin ,", "same-origin"),
    ("made-up-policy", None),
    ("", None),
])
def test_referrer_policy_used(value, used):
    assert ho.referrer_policy_used(value) == used


@pytest.mark.parametrize("value", [
    "strict-origin-when-cross-origin, unsafe-url",
    "no-referrer, no-referrer-when-downgrade",
    "made-up-policy",
])
def test_the_site_check_fails_referrer_policies_that_leak_or_mean_nothing(tmp_path, value):
    text = GOOD.replace("Referrer-Policy: strict-origin-when-cross-origin", f"Referrer-Policy: {value}")
    assert any("Referrer-Policy" in f for f in fails(tmp_path, text)), fails(tmp_path, text)


def test_a_fallback_list_ending_in_a_safe_policy_passes(tmp_path):
    text = GOOD.replace("Referrer-Policy: strict-origin-when-cross-origin",
                        "Referrer-Policy: no-referrer, strict-origin-when-cross-origin")
    assert fails(tmp_path, text) == []


# ---------------------------------------------------------------- CSP: a comma makes two policies

def test_a_csp_with_a_comma_fails_because_browsers_read_two_policies(tmp_path):
    text = GOOD.replace("frame-ancestors 'none'", "frame-ancestors 'none', script-src 'none'")
    found = ho.problems(text)
    assert len(found) == 1 and "Content-Security-Policy" in found[0] and "2 policies" in found[0], found
    assert any("2 policies" in f for f in fails(tmp_path, text))


def test_commas_in_permissions_policy_are_normal():
    assert ho.problems(GOOD) == []  # GOOD's Permissions-Policy has a comma


# ---------------------------------------------------------------- wiring and the command

def test_without_a_headers_file_nothing_new_is_reported(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "index.html").write_text("<!doctype html><html><head></head><body>x</body></html>")
    result = sc.static_check(root, origin=ORIGIN)
    assert not any(ho.RULE in c["detail"] for c in result["checks"])


def test_the_reference_command_passes_on_the_repo():
    out = subprocess.run([sys.executable, "-S", "-m", "app.header_once", "--root", str(REPO)],
                         cwd=PROTO, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert ho.RULE in out.stdout


def test_the_reference_command_fails_a_bad_file(tmp_path):
    root = site(tmp_path, GOOD + "\n/casino\n  X-Frame-Options: SAMEORIGIN\n")
    out = subprocess.run([sys.executable, "-S", "-m", "app.header_once", "--root", str(root)],
                         cwd=PROTO, capture_output=True, text=True, timeout=60)
    assert out.returncode == 1 and "X-Frame-Options" in out.stdout, out.stdout + out.stderr


def test_it_imports_only_the_standard_library():
    import ast
    tree = ast.parse((PROTO / "app" / "header_once.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and (node.module or "").split(".")[0] in sys.stdlib_module_names | {"__future__"}
        elif isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)


@pytest.mark.parametrize("ch", ["\u2028", "\u2029", "\x85", "\x0c", "\x0b", "\x1d", "\r"])
def test_a_line_end_other_than_a_newline_fails(ch):
    # splitlines() would read "DENY<ch>X-Frame-Options: ALLOWALL" as two header lines.
    text = GOOD.replace("X-Frame-Options: DENY", f"X-Frame-Options: DENY{ch}  X-Frame-Options: ALLOWALL")
    found = ho.problems(text)
    assert any(f"U+{ord(ch):04X}" in f and "line 4" in f for f in found), found


def test_windows_line_ends_are_fine():
    assert ho.problems(GOOD.replace("\n", "\r\n")) == []
