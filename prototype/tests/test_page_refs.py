"""Tests for `page-refs-v1`: the site check reads every address and setting a page carries the
way a browser does: `<base>`, `srcset`, `poster`, `<object>`/`<embed>`, `formaction`, `ping`,
preload links, SVG `<image>`, `<meta http-equiv>` refresh/CSP, `<meta name="referrer">` and
`referrerpolicy` overrides, `on...=` attributes and `javascript:` addresses."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from app import page_refs as pr
from app import site_check as sc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"
REAL_HEADERS = (REPO / "_headers").read_text(encoding="utf-8")
STRICT_CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
              "img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def site(tmp_path: Path, head: str = "", body: str = "", headers: str = REAL_HEADERS) -> Path:
    root = tmp_path / "site"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (root / "assets" / "app.js").write_text("console.log(1)\n")
    (root / "_headers").write_text(headers)
    (root / "thanks.html").write_text("<!doctype html><html><head></head><body>ok</body></html>")
    (root / "index.html").write_text(
        f'<!doctype html><html lang="en"><head><title>t</title>{head}</head>'
        f"<body><main>{body}</main></body></html>")
    return root


def strict(tmp_path: Path, head: str = "", body: str = "") -> Path:
    old = next(line for line in REAL_HEADERS.splitlines() if "Content-Security-Policy" in line)
    return site(tmp_path, head, body,
                REAL_HEADERS.replace(old, f"  Content-Security-Policy: {STRICT_CSP}"))


def fails(root: Path) -> list[str]:
    result = sc.static_check(root, origin=ORIGIN)
    return [c["detail"] for c in result["checks"]
            if c["status"] == "fail" and c["name"] in ("page", "csp", "link")]


def notes(root: Path) -> list[str]:
    result = sc.static_check(root, origin=ORIGIN)
    return [c["detail"] for c in result["checks"] if c["status"] == "note" and c["name"] == "page"]


# ---------------------------------------------------------------- the real site

def test_the_real_site_passes():
    result = sc.static_check(REPO)
    bad = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert bad == []
    assert not any(pr.RULE in c["detail"] for c in result["checks"])


def test_the_real_csp_has_base_uri_and_form_action():
    # These two never fall back to default-src; without them a <base> or formaction to
    # another site would be allowed by the browser.
    csp = sc.parse_csp(sc.parse_headers_file(REAL_HEADERS)["/*"]["content-security-policy"][1])
    assert "base-uri" in csp and "form-action" in csp
    assert "base-uri" not in sc.FALLBACKS and "form-action" not in sc.FALLBACKS
    assert sc.FALLBACKS["object-src"] == ["default-src"]


def test_a_clean_site_passes(tmp_path):
    assert fails(site(tmp_path, body='<a href="/thanks">ok</a><img alt="" src="/assets/a.png">')) == []


# ---------------------------------------------------------------- <base>

@pytest.mark.parametrize("tag", [
    '<base href="https://cdn.example/">', '<base href="/assets/">', '<base href="./">',
    '<base target="_blank">', "<base>", '<BASE HREF="/x/">',
])
def test_any_base_element_fails(tmp_path, tag):
    found = fails(site(tmp_path, head=tag))
    assert len(found) == 1 and "<base>" in found[0] and pr.RULE in found[0]


# ---------------------------------------------------------------- addresses in more attributes

@pytest.mark.parametrize("body, expect", [
    ('<img alt="" srcset="https://cdn.example/a.png 2x">', "<img srcset> https://cdn.example/a.png is blocked by img-src"),
    ('<img alt="" src="/assets/a.png" srcset="/assets/a.png 1x, /assets/b.png 2x">', "<img srcset> /assets/b.png does not exist"),
    ('<picture><source srcset="https://cdn.example/a.webp"><img alt="" src="/assets/a.png"></picture>', "<source srcset> https://cdn.example/a.webp is blocked by img-src"),
    ('<video poster="https://cdn.example/p.png"></video>', "<video poster> https://cdn.example/p.png is blocked by img-src"),
    ('<video poster="/assets/nope.png"></video>', "<video poster> /assets/nope.png does not exist"),
    ('<video><track src="https://cdn.example/t.vtt"></video>', "<track> https://cdn.example/t.vtt is blocked by media-src (via default-src)"),
    ('<object data="https://cdn.example/x.swf"></object>', "<object data> https://cdn.example/x.swf is blocked by object-src (via default-src)"),
    ('<embed src="https://cdn.example/x.swf">', "<embed> https://cdn.example/x.swf is blocked by object-src (via default-src)"),
    ('<form action="/thanks"><button formaction="https://evil.example/c">go</button></form>', "<button formaction> https://evil.example/c is blocked by form-action"),
    ('<form action="/thanks"><input type="submit" formaction="https://evil.example/c"></form>', "<input formaction> https://evil.example/c is blocked by form-action"),
    ('<form action="/thanks"><button formaction="/nope">go</button></form>', "<button formaction> /nope does not exist"),
    ('<a href="/" ping="https://track.example/p">x</a>', "<a ping> https://track.example/p is blocked by connect-src (via default-src)"),
    ('<a href="/" ping="/thanks https://track.example/q">x</a>', "<a ping> https://track.example/q is blocked"),
    ('<map name="m"><area href="/nope" alt="x"></map>', "<area> /nope does not exist"),
    ('<svg><image href="https://cdn.example/i.png"/></svg>', "<image> (SVG) https://cdn.example/i.png is blocked by img-src"),
    ('<svg><image xlink:href="https://cdn.example/i.png"/></svg>', "<image> (SVG) https://cdn.example/i.png is blocked by img-src"),
])
def test_addresses_in_more_attributes_are_checked(tmp_path, body, expect):
    found = fails(site(tmp_path, body=body))
    assert any(expect in f for f in found), found


@pytest.mark.parametrize("head, expect", [
    ('<link rel="preload" as="script" href="https://cdn.example/x.js">', '<link rel=preload as="script"> https://cdn.example/x.js is blocked by script-src'),
    ('<link rel="preload" as="font" href="https://cdn.example/f.woff2" crossorigin>', "is blocked by font-src"),
    ('<link rel="preload" as="image" href="/assets/a.png" imagesrcset="https://cdn.example/a.png 2x">', "<link imagesrcset> https://cdn.example/a.png is blocked by img-src"),
    ('<link rel="preload" as="fetch" href="https://api.example/x" crossorigin>', "is blocked by connect-src (via default-src)"),
    ('<link rel="preload" href="https://cdn.example/x">', '<link rel=preload as=""> https://cdn.example/x is blocked by default-src'),
    ('<link rel="preload" as="style" href="/assets/missing.css">', "/assets/missing.css does not exist"),
    ('<link rel="modulepreload" href="https://cdn.example/m.js">', "<link rel=modulepreload> https://cdn.example/m.js is blocked by script-src"),
    ('<link rel="prefetch" href="https://cdn.example/next.html">', "<link rel=prefetch> https://cdn.example/next.html is blocked by default-src"),
])
def test_preload_links_are_checked(tmp_path, head, expect):
    found = fails(site(tmp_path, head=head))
    assert any(expect in f for f in found), found


@pytest.mark.parametrize("body", [
    '<img alt="" src="/assets/a.png" srcset="/assets/a.png 1x, data:image/png;base64,AAAA 2x">',
    '<video poster="/assets/a.png"></video>',
    '<form action="/thanks"><button formaction="/thanks">go</button></form>',
    '<form action="/thanks"><button formaction="">go</button></form>',
    '<a href="/" ping="/thanks">x</a>',
    '<object data="/assets/a.png"></object>',
    '<svg><image href="/assets/a.png"/></svg>',
    '<a href="https://github.com/" rel="noopener" target="_blank" referrerpolicy="no-referrer">x</a>',
    '<img alt="" src="/assets/a.png" referrerpolicy="strict-origin">',
    '<img alt="" src="/assets/a.png" referrerpolicy="unsafe-url, no-referrer">',  # not a token: ignored
])
def test_allowed_addresses_and_safe_settings_pass(tmp_path, body):
    assert fails(site(tmp_path, body=body)) == []


def test_preconnect_and_dns_prefetch_are_not_fetches(tmp_path):
    head = ('<link rel="preconnect" href="https://fonts.gstatic.com">'
            '<link rel="dns-prefetch" href="https://fonts.gstatic.com">')
    assert fails(site(tmp_path, head=head)) == []


# ---------------------------------------------------------------- <meta>

@pytest.mark.parametrize("tag, expect", [
    ('<meta http-equiv="refresh" content="0;url=https://evil.example/">', "reloads or leaves the page"),
    ('<meta http-equiv="Refresh" content="300">', "reloads or leaves the page"),
    ('<meta http-equiv=" REFRESH " content="5; url=/thanks">', "reloads or leaves the page"),
    ("<meta http-equiv=\"Content-Security-Policy\" content=\"script-src 'none'\">", "enforced as well as _headers"),
    ('<meta http-equiv="content-security-policy-report-only" content="default-src \'none\'">', "ignored by browsers in a page"),
    ('<meta http-equiv="set-cookie" content="a=b">', "sets no cookies"),
])
def test_meta_http_equiv_refused(tmp_path, tag, expect):
    found = fails(site(tmp_path, head=tag))
    assert len(found) == 1 and expect in found[0] and pr.RULE in found[0], found


@pytest.mark.parametrize("equiv", ["X-Frame-Options", "strict-transport-security", "Referrer-Policy"])
def test_meta_security_headers_browsers_ignore_are_notes(tmp_path, equiv):
    root = site(tmp_path, head=f'<meta http-equiv="{equiv}" content="DENY">')
    assert fails(root) == []
    assert len(notes(root)) == 1 and "ignored by browsers" in notes(root)[0]


def test_meta_charset_and_content_type_are_fine(tmp_path):
    head = '<meta charset="utf-8"><meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
    root = site(tmp_path, head=head)
    assert fails(root) == [] and notes(root) == []


@pytest.mark.parametrize("content", ["unsafe-url", "UNSAFE-URL", " unsafe-url ", "always",
                                     "no-referrer-when-downgrade"])
def test_leaky_meta_referrer_fails(tmp_path, content):
    found = fails(site(tmp_path, head=f'<meta name="referrer" content="{content}">'))
    assert len(found) == 1 and "overrides _headers' Referrer-Policy for the whole page" in found[0]


@pytest.mark.parametrize("content", ["no-referrer", "never", "default", "origin-when-crossorigin",
                                     "strict-origin-when-cross-origin", "same-origin",
                                     "unsafe-url, no-referrer", "nonsense", ""])
def test_safe_or_ignored_meta_referrer_passes(tmp_path, content):
    assert fails(site(tmp_path, head=f'<meta name="referrer" content="{content}">')) == []


@pytest.mark.parametrize("tag", ["a", "area", "img", "iframe", "link", "script"])
@pytest.mark.parametrize("value", ["unsafe-url", "No-Referrer-When-Downgrade"])
def test_leaky_referrerpolicy_attribute_fails(tmp_path, tag, value):
    reader = pr.PageReader()
    reader.start(tag, {"href": "https://x.example/", "referrerpolicy": value})
    assert len(reader.problems) == 1 and f"<{tag} referrerpolicy=" in reader.problems[0]


def test_referrerpolicy_on_other_tags_is_not_read():
    reader = pr.PageReader()
    reader.start("div", {"referrerpolicy": "unsafe-url"})
    assert reader.problems == []


# ---------------------------------------------------------------- inline script outside <script>

@pytest.mark.parametrize("body", [
    '<button onclick="go()">x</button>',
    '<img alt="" src="/assets/a.png" onerror="x()">',
    '<a href="javascript:go()">x</a>',
    '<a href=" JavaScript:go()">x</a>',
    '<a href="java&#9;script:go()">x</a>',
    '<a href="java&#10;script:go()">x</a>',
    '<form action="javascript:go()"></form>',
    '<form action="/thanks"><button formaction="javascript:go()">x</button></form>',
    '<iframe title="x" src="javascript:void(0)"></iframe>',
    '<svg><a xlink:href="javascript:go()"><text>x</text></a></svg>',
])
def test_inline_script_outside_script_tags_needs_unsafe_inline(tmp_path, body):
    found = fails(strict(tmp_path, body=body))
    assert any("event attribute or javascript: address" in f for f in found), found
    assert fails(site(tmp_path / "loose", body=body)) == []  # the real CSP allows inline script


def test_strict_csp_with_no_inline_script_passes(tmp_path):
    assert fails(strict(tmp_path, body='<a href="/thanks">ok</a><script src="/assets/app.js"></script>')) == []


@pytest.mark.parametrize("value", ["/javascript:x", "javascripts:x", "jav ascript:x", "https://x/javascript:"])
def test_not_javascript_addresses(value):
    assert pr.scheme_of(value) != "javascript"


# ---------------------------------------------------------------- small readers

@pytest.mark.parametrize("value, urls", [
    ("a.png 1x, b.png 2x", ["a.png", "b.png"]),
    ("a.png", ["a.png"]),
    ("a,b.png 1x", ["a,b.png"]),
    ("a.png, b.png", ["a.png", "b.png"]),
    ("a.png,b.png", ["a.png,b.png"]),  # no space after the comma: one address (HTML's rule)
    ("data:image/png;base64,AAAA 1x, b.png 2x", ["data:image/png;base64,AAAA", "b.png"]),
    ("a.png (x, y) 1x, b.png", ["a.png", "b.png"]),
    ("  ,,a.png,,  ", ["a.png"]),
    ("a.png 100w,\n\tb.png 200w", ["a.png", "b.png"]),
    ("", []),
    (" , , ", []),
])
def test_parse_srcset(value, urls):
    assert pr.parse_srcset(value) == urls


@pytest.mark.parametrize("value, scheme", [
    ("javascript:x", "javascript"), (" JaVaScRiPt:x", "javascript"), ("java\tscript:x", "javascript"),
    ("java\nscript:x", "javascript"), ("\x01\x1fjavascript:x", "javascript"), ("https://x", "https"),
    ("data:,x", "data"), ("/a:b", ""), ("a b:c", ""), ("", ""), (":x", ""), ("1abc:x", ""),
])
def test_scheme_of(value, scheme):
    assert pr.scheme_of(value) == scheme


@pytest.mark.parametrize("content, policy", [
    ("never", "no-referrer"), ("default", "strict-origin-when-cross-origin"), ("always", "unsafe-url"),
    ("origin-when-crossorigin", "origin-when-cross-origin"), ("Unsafe-URL", "unsafe-url"),
    ("\tsame-origin\n", "same-origin"), ("unsafe-url, no-referrer", None), ("", None), ("x", None),
])
def test_meta_referrer_policy(content, policy):
    assert pr.meta_referrer_policy(content) == policy


def test_attribute_referrer_policy_has_no_legacy_words_or_spaces():
    assert pr.attr_referrer_policy("always") is None
    assert pr.attr_referrer_policy(" unsafe-url") is None
    assert pr.attr_referrer_policy("UNSAFE-URL") == "unsafe-url"


def test_referrer_lists_match_header_once():
    from app import header_once
    assert pr.REFERRER_POLICIES == header_once.REFERRER_POLICIES
    assert pr.LEAKY_REFERRER == header_once.LEAKY_REFERRER


# ---------------------------------------------------------------- how it runs

def test_standard_library_only():
    tree = ast.parse((PROTO / "app" / "page_refs.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module in ("__future__",) or node.module.split(".")[0] in sys.stdlib_module_names


def test_site_check_command_runs_without_site_packages():
    out = subprocess.run([sys.executable, "-S", "-m", "app.site_check", "static"], cwd=PROTO,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "FAIL" not in out.stdout
