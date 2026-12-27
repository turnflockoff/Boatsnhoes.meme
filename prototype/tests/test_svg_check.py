"""Tests for `svg-check-v1`: the site check reads every SVG picture the site serves the way a
browser reads a picture file (well-formed SVG, a usable viewBox, no script, nothing from
outside the file, every #id found), and refuses DOCTYPE declarations before they are read."""
from __future__ import annotations

import ast
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import site_check as sc
from app import svg_check as sv

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
NS = 'xmlns="http://www.w3.org/2000/svg"'
XL = 'xmlns:xlink="http://www.w3.org/1999/xlink"'


def svg(inner: str = "", attrs: str = 'viewBox="0 0 64 64"', head: str = "") -> bytes:
    return f"{head}<svg {NS} {attrs}>{inner}</svg>".encode()


def probs(data: bytes | str) -> list[str]:
    return sv.problems(data.encode() if isinstance(data, str) else data)


GRADIENT = '<defs><linearGradient id="g"><stop offset="0" stop-color="#f00"/></linearGradient></defs>'


# ------------------------------------------------------------------ the real site

def test_real_site_svgs_all_pass() -> None:
    hidden = sc.hidden_prefixes(REPO)
    files = sv.svg_files(REPO, hidden)
    assert "favicon.svg" in files and "assets/mark-orange.svg" in files
    assert not any(f.startswith(("docs/", "prototype/", "prompts/")) for f in files)
    for rel in files:
        assert sv.problems((REPO / rel).read_bytes()) == [], rel
    lines = sv.check(REPO, hidden)
    assert [s for s, _ in lines] == ["pass"] and sv.RULE in lines[0][1]


def test_static_check_reports_svg_pass_on_real_site() -> None:
    result = sc.static_check(REPO)
    svg_lines = [c for c in result["checks"] if c["name"] == "svg"]
    assert [c["status"] for c in svg_lines] == ["pass"]


# ------------------------------------------------------------------ clean pictures

@pytest.mark.parametrize("data", [
    svg(),
    svg(GRADIENT + '<rect width="9" height="9" fill="url(#g)"/>'),
    svg(GRADIENT + '<rect style="fill: URL( \'#g\' )"/>'),
    svg(GRADIENT + '<rect fill="u\\72l(#g)"/>'),
    svg(GRADIENT + '<style>.a{fill:url(#g)}</style><rect class="a"/>'),
    svg(GRADIENT + '<style><![CDATA[.a{fill:url(#g)}]]></style>'),
    svg('<symbol id="s"/><use href="#s"/>'),
    svg('<symbol id="s"/><use xlink:href="#s"/>', attrs=f'{XL} viewBox="0 0 1 1"'),
    svg('<a href="#"><rect/></a>'),
    svg('<image href="data:image/png;base64,iVBORw0KGgo=" width="1" height="1"/>'),
    svg('<filter id="f"><feImage href="data:image/webp;base64,AAAA"/></filter>'),
    svg(attrs='viewBox="0,0,64,64"'),
    svg(attrs='viewBox=" -10 -10 1e2 .5 "'),
    svg(attrs='viewBox="0 0 64 64" width="100%" height="2em"'),
    svg(attrs='viewBox="0 0 64 64" width="auto"'),
    svg(head='<?xml version="1.0" encoding="UTF-8"?>\n'),
    svg(head='<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
             '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'),
    svg(head="\ufeff"),
    svg('<!-- a comment with url(https://x.example) and <script> -->'),
    svg('<text>onload=alert(1) javascript:x url(https://e.example)</text>'),
    svg('<g transform="translate(20 70) scale(1.45)"><rect/></g>'),
    svg('<rect id="a" xml:id="b"/><use href="#b"/>', attrs='viewBox="0 0 1 1"'),
    svg('<animate attributeName="opacity" values="0;1" dur="1s"/>'),
    svg('<sodipodi:namedview xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/'
        'sodipodi-0.dtd" pagecolor="#fff"/>'),
])
def test_clean_pictures_pass(data: bytes) -> None:
    assert probs(data) == []


# ------------------------------------------------------------------ not a picture

@pytest.mark.parametrize("data,words", [
    (b"<svg viewBox='0 0 1 1'></svg>", "no namespace"),
    (b"<svg xmlns='http://www.w3.org/1999/xhtml' viewBox='0 0 1 1'/>", "namespace"),
    (b"<html xmlns='http://www.w3.org/2000/svg'/>", "top element is <html>"),
    (svg("<rect>"), "not well-formed"),
    (b"", "not well-formed"),
    (b"   ", "not well-formed"),
    (b"hello", "not well-formed"),
    (svg("<text>&nbsp;</text>"), "not well-formed"),
    (svg('<use xlink:href="#a"/>'), "not well-formed"),  # xlink prefix never declared
    (svg() + svg(), "not well-formed"),
    (svg('<rect a="1" a="2"/>'), "not well-formed"),
])
def test_unreadable_files_fail(data: bytes, words: str) -> None:
    out = probs(data)
    assert out and any(words in p for p in out), out


def test_xml_error_names_line_and_column() -> None:
    out = probs(f"<svg {NS} viewBox='0 0 1 1'>\n<g>\n</svg>")
    assert any("line 3" in p and "column" in p for p in out), out


@pytest.mark.parametrize("attrs,words", [
    ("", "no viewBox"),
    ('width="64" height="64"', "no viewBox"),
    ('viewBox="0 0 0 64"', "zero or less"),
    ('viewBox="0 0 64 -1"', "zero or less"),
    ('viewBox="0 0 64"', "isn't four numbers"),
    ('viewBox="a b c d"', "isn't four numbers"),
    ('viewBox="0 0 64 64 64"', "isn't four numbers"),
    ('viewBox="0 0 64 64" width="0"', "zero or less"),
    ('viewBox="0 0 64 64" height="-5px"', "zero or less"),
    ('viewBox="0 0 64 64" width="big"', "isn't a length"),
])
def test_bad_sizes_fail(attrs: str, words: str) -> None:
    out = probs(svg(attrs=attrs))
    assert any(words in p for p in out), out


def test_parse_view_box() -> None:
    assert sv.parse_view_box("0 0 64 64") == (0, 0, 64, 64)
    assert sv.parse_view_box(" 1,2 , 3 4 ") == (1, 2, 3, 4)
    assert sv.parse_view_box("1 2 3") is None
    assert sv.parse_view_box("1 2 3 x") is None


# ------------------------------------------------------------------ script

@pytest.mark.parametrize("data,words", [
    (svg("<script>alert(1)</script>"), "<script>"),
    (svg("<script href='/x.js'/>"), "<script>"),
    (svg(attrs='viewBox="0 0 1 1" onload="alert(1)"'), 'onload="..."'),
    (svg('<rect ONCLICK="x()"/>'), 'ONCLICK="..."'),
    (svg('<rect onmouseover=""/>'), "is script"),
    (svg('<a href="javascript:alert(1)"><rect/></a>'), "javascript:"),
    (svg('<a href=" JaVa&#9;ScRiPt:alert(1)"><rect/></a>'), "javascript:"),  # XML keeps &#9;
    (svg('<a xlink:href="javascript:x"/>', attrs=f'{XL} viewBox="0 0 1 1"'), "javascript:"),
    (svg('<a href="#"><set attributeName="href" to="javascript:alert(1)"/></a>'),
     'attributeName="href"'),
    (svg('<a href="#"><animate attributeName="xlink:href" values="#a;#b"/></a>'),
     "changes an address"),
    (svg('<rect><set attributeName="onclick" to="x()"/></rect>'), "on... attribute"),
    (svg('<rect><animate attributeName="fill" values="red;javascript:x"/></rect>'),
     "javascript: address"),
    (svg('<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">hi</div></foreignObject>'),
     "<foreignObject>"),
    (svg('<p xmlns="http://www.w3.org/1999/xhtml"/>'), "HTML"),
    (svg('<x:script xmlns:x="urn:x"/>'), "<script>"),
])
def test_script_fails(data: bytes, words: str) -> None:
    out = probs(data)
    assert any(words in p for p in out), out


# ------------------------------------------------------------------ outside the file

@pytest.mark.parametrize("data,words", [
    (svg('<image href="https://evil.example/t.png"/>'), "outside this file"),
    (svg('<image href="/assets/a.png"/>'), "outside this file"),
    (svg('<image xlink:href="t.png"/>', attrs=f'{XL} viewBox="0 0 1 1"'), "outside this file"),
    (svg('<image href="data:image/svg+xml,&lt;svg/&gt;"/>'), "outside this file"),
    (svg('<use href="data:image/png;base64,AA"/>'), "outside this file"),
    (svg('<use href="other.svg#s"/>'), "outside this file"),
    (svg('<a href="https://example.com/"><rect/></a>'), "leaves the picture"),
    (svg('<rect fill="url(https://evil.example/p.svg#g)"/>'), "outside this file"),
    (svg('<rect fill="url(/p.svg#g)"/>'), "outside this file"),
    (svg('<rect style="fill:url(other.svg#g)"/>'), "outside this file"),
    (svg('<rect filter="URL(&quot;f.svg#x&quot;)"/>'), "outside this file"),
    (svg("<style>@import url(https://evil.example/x.css);</style>"), "@import"),
    (svg("<style>@import 'x.css';</style>"), "@import"),
    (svg("<style>.a{background:image-set('x.png' 1x)}</style>"), "image-set()"),
    (svg("<style>@font-face{src:url(f.woff2)}</style>"), "outside this file"),
    (svg(head='<?xml-stylesheet href="https://evil.example/x.css"?>'), "xml-stylesheet"),
    (svg('<g xml:base="https://evil.example/"><use href="#a"/></g><rect id="a"/>'), "xml:base"),
])
def test_outside_references_fail(data: bytes, words: str) -> None:
    out = probs(data)
    assert any(words in p for p in out), out


# ------------------------------------------------------------------ ids

@pytest.mark.parametrize("data,words", [
    (svg('<rect fill="url(#gone)"/>'), "#gone"),
    (svg('<use href="#nope"/>'), "#nope"),
    (svg('<style>.a{fill:url(#none)}</style>'), "#none"),
    (svg('<rect style="clip-path:url(#c)"/>'), "#c"),
    (svg('<rect marker-end="url(#m)"/>'), "#m"),
    (svg('<g id="a"/><g id="a"/>'), 'id="a" is used again'),
    (svg('<g id="a"/><g xml:id="a"/>'), "used again"),
])
def test_id_problems_fail(data: bytes, words: str) -> None:
    out = probs(data)
    assert any(words in p for p in out), out


def test_percent_encoded_fragment_finds_its_id() -> None:
    assert probs(svg('<g id="a b"/><use href="#a%20b"/>')) == []


def test_duplicate_id_names_first_line() -> None:
    out = probs(f'<svg {NS} viewBox="0 0 1 1">\n<g id="x"/>\n\n<g id="x"/></svg>')
    assert any("line 4" in p and "first on line 2" in p for p in out), out


# ------------------------------------------------------------------ DOCTYPE declarations

def test_billion_laughs_stops_before_expanding() -> None:
    entities = '<!ENTITY a "aaaaaaaaaa">' + "".join(
        f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">' for i in range(9))
    data = svg("<text>&j;</text>", head=f"<!DOCTYPE svg [{entities}]>")
    started = time.monotonic()
    out = probs(data)
    assert time.monotonic() - started < 2
    assert len(out) == 1 and "DOCTYPE with its own declarations" in out[0]


@pytest.mark.parametrize("subset", [
    '<!ENTITY x SYSTEM "file:///etc/passwd">',
    '<!ENTITY % p SYSTEM "https://evil.example/x.dtd"> %p;',
    '<!ATTLIST svg onload CDATA "alert(1)">',
    "",
])
def test_any_internal_subset_fails(subset: str) -> None:
    out = probs(svg("", head=f"<!DOCTYPE svg [{subset}]>"))
    assert out and "DOCTYPE" in out[0]


# ------------------------------------------------------------------ CSS a browser drops

@pytest.mark.parametrize("css,words", [
    ("<style>.a{fill:url(a b)}</style>", "can't read"),
    ("<style>.a{content:'x\n'}</style>", "broken across lines"),
    ("<style>.a{fill:red} /* never closed</style>", "comment"),
])
def test_dropped_css_fails(css: str, words: str) -> None:
    out = probs(svg(css))
    assert any(words in p for p in out), out


# ------------------------------------------------------------------ files and the report

def test_svg_files_skips_hidden_and_dot_folders(tmp_path: Path) -> None:
    for rel in ("a.svg", "assets/b.SVG", "docs/c.svg", ".git/d.svg", "node_modules/e.svg",
                "assets/f.png", "x/dir.svg/inner.txt"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    assert sv.svg_files(tmp_path, ["/docs/"]) == ["a.svg", "assets/b.SVG"]


def test_check_lines(tmp_path: Path) -> None:
    assert sv.check(tmp_path, [])[0][0] == "note"
    (tmp_path / "ok.svg").write_bytes(svg())
    assert [s for s, _ in sv.check(tmp_path, [])] == ["pass"]
    (tmp_path / "bad.svg").write_bytes(svg("<script/>"))
    lines = sv.check(tmp_path, [])
    assert [s for s, _ in lines] == ["fail"]
    assert lines[0][1].startswith("bad.svg: ") and lines[0][1].endswith(f"({sv.RULE})")


def test_oversized_file_is_reported_not_read() -> None:
    out = sv.problems(b" " * (sv.MAX_BYTES + 1))
    assert len(out) == 1 and "not read" in out[0]


def test_static_check_fails_a_bad_svg(tmp_path: Path) -> None:
    root = tmp_path / "site"
    (root / "assets").mkdir(parents=True)
    (root / "_headers").write_text((REPO / "_headers").read_text(encoding="utf-8"))
    (root / "index.html").write_text('<!doctype html><html lang="en"><head><title>t</title>'
                                     '</head><body><img src="/assets/m.svg" alt="m"></body></html>')
    (root / "assets" / "m.svg").write_bytes(svg('<rect fill="url(#gone)"/>'))
    result = sc.static_check(root, "https://example.test")
    fails = [c for c in result["checks"] if c["name"] == "svg" and c["status"] == "fail"]
    assert len(fails) == 1 and "#gone" in fails[0]["detail"]
    assert result["ok"] is False


@pytest.mark.parametrize("data", [
    b"\x00\x01\x02", b"<", b"<svg", b"\xff\xfe<\x00s\x00", "<svg>\u2028</svg>".encode(),
    svg("<style></style>"), svg("<style>" + "{" * 500 + "</style>"),
    svg("<g>" * 200 + "</g>" * 200), svg('<use href="#"/>'), svg('<rect fill="url()"/>'),
    svg('<rect fill="url(#)"/>'), svg('<a href=""/>'),
    svg(head='<?xml version="1.0" encoding="latin-1"?>') + b"",
])
def test_odd_inputs_never_crash(data: bytes) -> None:
    assert isinstance(sv.problems(data), list)


def test_command_exit_codes(tmp_path: Path) -> None:
    (tmp_path / "a.svg").write_bytes(svg())
    run = [sys.executable, "-m", "app.svg_check", "--root", str(tmp_path)]
    ok = subprocess.run(run, cwd=PROTO, capture_output=True, text=True)
    assert ok.returncode == 0 and "PASS" in ok.stdout
    (tmp_path / "b.svg").write_bytes(b"<svg>")
    bad = subprocess.run(run, cwd=PROTO, capture_output=True, text=True)
    assert bad.returncode == 1 and "FAIL" in bad.stdout and "b.svg" in bad.stdout


def test_standard_library_only() -> None:
    tree = ast.parse((PROTO / "app" / "svg_check.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app"):
            assert all(a.name in ("css_refs", "page_refs", "netlify_rules") for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] in sys.stdlib_module_names | {"__future__"}
        elif isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
