"""Tests for `css-refs-v1`: the site check reads every address CSS makes the browser fetch, the
way a browser tokenizes CSS: in linked stylesheets, in stylesheets they @import, in `<style>`
blocks and in `style="..."` attributes, each checked against the CSP directive a browser uses
for it (`font-src` inside @font-face, `style-src` for @import, `img-src` for the rest)."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from app import css_refs as cr
from app import site_check as sc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"
REAL_HEADERS = (REPO / "_headers").read_text(encoding="utf-8")
EVIL = "https://evil.example"


def site(tmp_path: Path, head: str = "", body: str = "", css: str = "",
         extra: dict[str, str] | None = None) -> Path:
    root = tmp_path / "site"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (root / "assets" / "site.css").write_text(css or "body{color:#000}\n")
    for name, text in (extra or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    (root / "_headers").write_text(REAL_HEADERS)
    (root / "index.html").write_text(
        f'<!doctype html><html lang="en"><head><title>t</title>'
        f'<link rel="stylesheet" href="/assets/site.css">{head}</head>'
        f"<body><main>{body}</main></body></html>")
    return root


def fails(root: Path) -> list[str]:
    result = sc.static_check(root, origin=ORIGIN)
    return [c["detail"] for c in result["checks"]
            if c["status"] == "fail" and c["name"] in ("page", "csp", "link")]


def refs(text: str, attribute: bool = False) -> list[tuple[str, str, str]]:
    return [(r.directive, r.url, r.how) for r in cr.read(text, attribute=attribute).refs]


def problems(text: str, attribute: bool = False) -> list[str]:
    return cr.read(text, attribute=attribute).problems


# ---------------------------------------------------------------- the real site

def test_the_real_site_passes():
    result = sc.static_check(REPO)
    bad = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert bad == []
    assert not any(cr.RULE in c["detail"] for c in result["checks"])


def test_the_real_stylesheet_reads_cleanly():
    text = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    reading = cr.read(text)
    assert reading.problems == []
    for ref in reading.refs:  # whatever it loads is on this site or a data: address
        assert not ref.url.lower().startswith(("http:", "https:", "//")), ref


def test_the_real_pages_inline_css_reads_cleanly():
    for page in sorted(REPO.glob("*.html")):
        parser = sc._PageParser()
        parser.feed(page.read_text(encoding="utf-8"))
        for block in parser.style_blocks:
            assert cr.read(block).problems == [], page.name
        for _, value in parser.style_attrs:
            assert cr.read(value, attribute=True).problems == [], page.name


def test_a_clean_site_passes(tmp_path):
    root = site(tmp_path, css=".a{background:url(a.png)}\n",
                body='<div style="background:url(/assets/a.png)">x</div>')
    assert fails(root) == []


def test_the_old_regular_expressions_are_gone():
    assert not hasattr(sc, "CSS_URL_RE") and not hasattr(sc, "CSS_IMPORT_RE")
    assert not hasattr(sc, "FONT_EXT")


# ---------------------------------------------------------------- what 0.5.287 let through

GAPS = [
    # (where, snippet, expected text in a failure)
    ("attr", f'<div style="background:url({EVIL}/x.png)">x</div>', "is blocked by img-src"),
    ("attr", '<div style="background-image:url(/assets/nope.png)">x</div>', "does not exist"),
    ("attr", f'<span style="cursor:URL({EVIL}/c.cur), auto">x</span>', "is blocked by img-src"),
    ("style", f'<style>.z{{background:url("{EVIL}/y.png")}}</style>', "is blocked by img-src"),
    ("style", "<style>.z{background:url(/assets/gone.png)}</style>", "does not exist"),
    ("style", f'<style>@import "{EVIL}/s.css";</style>', "is blocked by style-src"),
    ("style", "<style>@font-face{font-family:q;src:url(/assets/q.woff2)}</style>",
     "is blocked by font-src"),
    ("css", f".q{{background:URL({EVIL}/u.png)}}", "is blocked by img-src"),
    ("css", f".q{{background:u\\72l({EVIL}/e.png)}}", "is blocked by img-src"),
    ("css", f'.q{{background-image:image-set("{EVIL}/i.png" 1x)}}', "is blocked by img-src"),
    ("css", f'.q{{background-image:-webkit-image-set("{EVIL}/w.png" 2x)}}', "is blocked by img-src"),
    ("css", f'.q{{background:url( "{EVIL}/a b.png" )}}', "is blocked by img-src"),
    ("css", f"@import url({EVIL}/i.css);", "is blocked by style-src"),
    ("css", f"@font-face{{font-family:z;src:url({EVIL}/font?id=1)}}", "is blocked by font-src"),
    ("css", ".q{background:url(missing.png)}", "/assets/missing.png does not exist"),
]


@pytest.mark.parametrize("where,snippet,expect", GAPS)
def test_each_gap_now_fails(tmp_path, where, snippet, expect):
    if where == "css":
        root = site(tmp_path, css=snippet + "\n")
    elif where == "style":
        root = site(tmp_path, head=snippet)
    else:
        root = site(tmp_path, body=snippet)
    found = fails(root)
    assert any(expect in f for f in found), found


def test_a_google_font_address_is_judged_by_font_src_not_by_its_ending(tmp_path):
    # fonts.gstatic.com is in the real font-src, and not in img-src. Before, an address with
    # no .woff2 ending was checked against img-src (wrong), and a .woff2 used as a background
    # image against font-src (also wrong).
    font = "@font-face{font-family:g;src:url(https://fonts.gstatic.com/s/x)}\n"
    assert fails(site(tmp_path / "a", css=font)) == []
    image = ".q{background:url(https://fonts.gstatic.com/s/x.woff2)}\n"
    assert any("is blocked by img-src" in f for f in fails(site(tmp_path / "b", css=image)))


def test_an_imported_stylesheet_is_opened_and_read(tmp_path):
    root = site(tmp_path, css='@import url("two.css");\n.a{}\n',
                extra={"assets/two.css": f".w{{background:url({EVIL}/two.png)}}\n"})
    found = fails(root)
    assert any("url() in assets/two.css line 1" in f and "is blocked by img-src" in f
               for f in found), found


def test_an_imported_stylesheet_resolves_against_its_own_address(tmp_path):
    root = site(tmp_path, css='@import "sub/two.css";\n',
                extra={"assets/sub/two.css": ".w{background:url(../a.png)}\n"})
    assert fails(root) == []
    root = site(tmp_path / "b", css='@import "sub/two.css";\n',
                extra={"assets/sub/two.css": ".w{background:url(a.png)}\n"})
    assert any("/assets/sub/a.png does not exist" in f for f in fails(root))


def test_a_missing_imported_stylesheet_fails(tmp_path):
    assert any("/assets/none.css does not exist" in f
               for f in fails(site(tmp_path, css='@import "none.css";\n')))


def test_an_import_loop_ends(tmp_path):
    root = site(tmp_path, css='@import "b.css";\n',
                extra={"assets/b.css": '@import "site.css";\n.b{background:url(gone.png)}\n'})
    found = fails(root)
    assert sum("gone.png" in f for f in found) == 1, found
    # a loop that doesn't pass through the linked stylesheet: b -> c -> b
    root = site(tmp_path / "loop", css='@import "b.css";\n',
                extra={"assets/b.css": '@import "c.css";\n.b{background:url(gone.png)}\n',
                       "assets/c.css": '@import "b.css";\n'})
    found = fails(root)
    assert sum("gone.png" in f for f in found) == 1, found
    assert not any("in a chain" in f for f in found), found


def test_a_long_import_chain_stops_and_says_so(tmp_path):
    n = cr.MAX_IMPORT_DEPTH + 2
    extra = {f"assets/c{i}.css": f'@import "c{i + 1}.css";\n' for i in range(n)}
    extra[f"assets/c{n}.css"] = ".x{}\n"
    found = fails(site(tmp_path, css='@import "c0.css";\n', extra=extra))
    assert any("in a chain; this check stops there" in f for f in found), found


def test_inline_css_resolves_against_the_page(tmp_path):
    assert fails(site(tmp_path, body='<i style="background:url(assets/a.png)">x</i>')) == []
    assert fails(site(tmp_path / "b", head="<style>.a{background:url(assets/a.png)}</style>")) == []


def test_inline_css_problems_fail_with_the_rule(tmp_path):
    found = fails(site(tmp_path, head="<style>.a{background:url(a b.png)}</style>"))
    assert any("<style> 1 line 1: a url( the browser can't read" in f and cr.RULE in f
               for f in found), found


def test_a_stylesheet_used_by_many_pages_is_reported_once(tmp_path):
    root = site(tmp_path, css=f".q{{background:url({EVIL}/x.png)}}\n")
    (root / "other.html").write_text(
        '<!doctype html><html lang="en"><head><title>o</title>'
        '<link rel="stylesheet" href="/assets/site.css"></head><body>o</body></html>')
    assert sum("x.png" in f for f in fails(root)) == 1


# ---------------------------------------------------------------- the tokenizer

@pytest.mark.parametrize("css,url", [
    (".a{b:url(x.png)}", "x.png"),
    (".a{b:URL(x.png)}", "x.png"),
    (".a{b:Url( x.png )}", "x.png"),
    (".a{b:url(\n\tx.png\n)}", "x.png"),
    (".a{b:url('x.png')}", "x.png"),
    ('.a{b:url( "x y.png" )}', "x y.png"),
    (".a{b:u\\72l(x.png)}", "x.png"),
    (".a{b:\\75 rl(x.png)}", "x.png"),
    (".a{b:url(a\\)b.png)}", "a)b.png"),
    (".a{b:url(a\\20 b.png)}", "a b.png"),
    ('.a{b:url("a\\"b.png")}', 'a"b.png'),
    ('.a{b:url("long\\\nname.png")}', "longname.png"),
    (".a{b:url(x.png", "x.png"),
    (".a{b:url(data:image/png;base64,AAAA)}", "data:image/png;base64,AAAA"),
    (".a{mask:url(#m)}", "#m"),
])
def test_url_forms(css, url):
    assert refs(css) == [("img-src", url, "url()")]


@pytest.mark.parametrize("css", [
    "/* .a{b:url(x.png)} */",
    '.a{content:"url(x.png)"}',
    ".a{width:10url(x.png)}",
    ".a{b:urlx(x.png)}",
    ".a{b:my-url(x.png)}",
    '@font-face{src:local("url(x)")}',
    "@namespace svg url(http://www.w3.org/2000/svg);",
    '@namespace "http://www.w3.org/1999/xhtml";',
    '.a{font-family:"x.png"}',
    '.a{b:attr(href url)}',
])
def test_not_addresses(css):
    assert refs(css) == []


def test_image_set_takes_strings_and_urls():
    assert refs('.a{b:image-set("a.png" 1x, url(b.png) 2x, "c.avif" type("image/avif"))}') == [
        ("img-src", "a.png", "image-set()"), ("img-src", "b.png", "url()"),
        ("img-src", "c.avif", "image-set()")]
    assert refs('.a{b:-WEBKIT-image-set("a.png" 1x)}') == [("img-src", "a.png", "image-set()")]


def test_src_function():
    assert refs('.a{b:src("a.png")}') == [("img-src", "a.png", "src()")]


def test_font_face_addresses_are_fonts_and_format_is_not_an_address():
    assert refs('@font-face{font-family:z;src:url(f.woff2) format("woff2"), url("g") '
                'format("woff")}') == [("font-src", "f.woff2", "url()"), ("font-src", "g", "url()")]


def test_font_face_inside_media_and_supports():
    css = ("@media screen{@supports (display:grid){@font-face{src:url(m)}}"
           ".b{c:url(d)}}.e{f:url(g)}")
    assert refs(css) == [("font-src", "m", "url()"), ("img-src", "d", "url()"),
                         ("img-src", "g", "url()")]


def test_import_forms():
    css = ('@charset "utf-8";\n@layer base;\n@import url(a.css);\n@import "b.css" screen;\n'
           "@import url('c.css') layer(x) supports(display:grid);\n.x{}")
    assert refs(css) == [("style-src", "a.css", "@import"), ("style-src", "b.css", "@import"),
                         ("style-src", "c.css", "@import")]
    assert problems(css) == []


def test_only_the_first_address_of_an_import_is_fetched():
    assert refs('@import "a.css" url(b.png);') == [("style-src", "a.css", "@import")]


@pytest.mark.parametrize("css,where", [
    ('.x{}\n@import "late.css";', "after other rules"),
    ('@media print{}\n@import "late.css";', "after other rules"),
    ('@layer a{}\n@import "late.css";', "after other rules"),
    ('@font-face{src:url(f)}\n@import "late.css";', "after other rules"),
    ('.a{@import "nested.css"; b:url(z)}', "inside a block"),
    ('@media screen{@import "nested.css";}', "inside a block"),
])
def test_an_ignored_import_fails_and_fetches_nothing(css, where):
    found = problems(css)
    assert len(found) == 1 and where in found[0] and "ignored by browsers" in found[0]
    assert all(r[0] != "style-src" for r in refs(css))


def test_declarations_after_a_nested_at_rule_are_still_read():
    assert refs(".a{@apply x; b:url(z)}") == [("img-src", "z", "url()")]


@pytest.mark.parametrize("css", [
    ".a{b:url(a b.png)}", ".a{b:url(a\"b.png)}", ".a{b:url(a'b.png)}", ".a{b:url(a(b.png)}",
    ".a{b:url(a\x01b.png)}", ".a{b:url(a\x7fb.png)}", ".a{b:url(a\\\nb.png)}",
])
def test_a_bad_url_fails(css):
    found = problems(css)
    assert len(found) == 1 and "a url( the browser can't read" in found[0]
    assert refs(css) == []


def test_a_bad_url_swallows_up_to_its_close_bracket_only():
    css = ".a{b:url(a b.png)}\n.c{d:url(ok.png)}"
    assert refs(css) == [("img-src", "ok.png", "url()")]


def test_a_broken_string_fails():
    found = problems('.a{content:"one\ntwo"}')
    assert len(found) == 1 and "broken across lines" in found[0]


def test_an_unclosed_comment_fails_and_hides_the_rest():
    css = ".a{b:url(yes.png)}\n/* forgot to close\n.c{d:url(hidden.png)}"
    assert refs(css) == [("img-src", "yes.png", "url()")]
    found = problems(css)
    assert len(found) == 1 and found[0].startswith("line 2:") and "never closes" in found[0]


def test_line_numbers_count_every_kind_of_newline():
    reading = cr.read(".a{}\r\n.b{}\r.c{}\f.d{b:url(x)}")
    assert reading.refs[0].line == 4


def test_attribute_mode_ignores_import_and_reads_declarations():
    assert refs('background:url(x.png); @import "y.css"', attribute=True) == [
        ("img-src", "x.png", "url()")]
    assert problems('@import "y.css"; color:red', attribute=True) == []


def test_escapes_out_of_range_become_the_replacement_character():
    assert refs(".a{b:url(\\0 x)}") == [("img-src", "\ufffdx", "url()")]
    assert refs(".a{b:url(\\110000 x)}") == [("img-src", "\ufffdx", "url()")]
    assert refs(".a{b:url(\\d800 x)}") == [("img-src", "\ufffdx", "url()")]


def test_nul_is_read_as_the_replacement_character():
    assert refs(".a{b:url(a\x00b)}") == [("img-src", "a\ufffdb", "url()")]


@pytest.mark.parametrize("css", ["", "}", "}}}{", "@", "@import", "url(", "\\", '"', "/*",
                                 "a{b:url(", "@font-face{", "image-set(", ")))(((("])
def test_odd_input_never_raises(css):
    cr.read(css)
    cr.read(css, attribute=True)


# ---------------------------------------------------------------- how it runs

def test_standard_library_only():
    tree = ast.parse((PROTO / "app" / "css_refs.py").read_text())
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
