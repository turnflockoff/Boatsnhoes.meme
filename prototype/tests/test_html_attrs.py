"""Tests for `attr-once-v1`: an attribute written twice on one tag is read the way a browser reads
it (first copy wins), by every HTML reader in the site checks, and `site_check static` fails it."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check, frag_links, html_attrs, netlify_forms, site_check, sitemap_check

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"
RULE = html_attrs.RULE


# The seven breaks shown on 0.5.290: (label, page, text on the real page, text with a repeat,
# the same text with only the first copy). Each passed every check with the repeat.
BREAKS = [
    ("script from another site", "mine.html", '<script src="/assets/nav.js" defer>',
     '<script src="https://cdn.example.net/nav.js" src="/assets/nav.js" defer>',
     '<script src="https://cdn.example.net/nav.js" defer>'),
    ("missing picture", "mine.html", '<img src="/assets/mark-orange.svg" alt=""',
     '<img src="/assets/gone.svg" src="/assets/mark-orange.svg" alt=""',
     '<img src="/assets/gone.svg" alt=""'),
    ("jump link to nothing", "mine.html", '<a href="#faq">FAQ</a>',
     '<a href="#gone" href="#faq">FAQ</a>', '<a href="#gone">FAQ</a>'),
    ("canonical elsewhere", "mine.html", '<link rel="canonical" href="https://boatsnhoes.meme/mine">',
     '<link rel="canonical" href="https://elsewhere.example/" href="https://boatsnhoes.meme/mine">',
     '<link rel="canonical" href="https://elsewhere.example/">'),
    ("thanks page indexable", "thanks.html", '<meta name="robots" content="noindex">',
     '<meta name="robots" content="index" content="noindex">',
     '<meta name="robots" content="index">'),
    ("page language empty", "mine.html", '<html lang="en">', '<html lang="" lang="en">',
     '<html lang="">'),
    ("form Netlify never sees", "contribute.html", '<form class="form" name="gpu-testers"',
     '<form class="form" name="gpu-tester" name="gpu-testers"', '<form class="form" name="gpu-tester"'),
]


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _edit(root: Path, page: str, old: str, new: str) -> None:
    path = root / page
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, (page, old)
    path.write_text(text.replace(old, new), encoding="utf-8")


def _fails(result: dict) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["status"] == "fail"]


def _caught(root: Path) -> bool:
    """Whether any of the three page checks fails the site (as CI would see it)."""
    if _fails(site_check.static_check(root, origin="https://boatsnhoes.meme")):
        return True
    if a11y_check.main(["--root", str(root)]) != 0:
        return True
    hidden = site_check.hidden_prefixes(root)
    lines = frag_links.check(root, "https://boatsnhoes.meme", site_check._list_pages(root, hidden),
                             site_check._page_url, site_check.resolve_local, hidden)
    return any(s == "fail" for s, _ in lines)


# ------------------------------------------------------------------ the helpers themselves

def test_first_copy_keeps_the_first() -> None:
    assert html_attrs.first_copy([("href", "a"), ("href", "b")]) == {"href": "a"}


def test_first_copy_lowercases_and_merges_case() -> None:
    assert html_attrs.first_copy([("HREF", "a"), ("href", "b"), ("Id", "x")]) == {"href": "a", "id": "x"}


def test_first_copy_bare_attribute_is_empty_string() -> None:
    assert html_attrs.first_copy([("hidden", None), ("hidden", "x")]) == {"hidden": ""}


def test_first_copy_empty() -> None:
    assert html_attrs.first_copy([]) == {}


def test_first_copy_keeps_an_empty_first_value() -> None:
    assert html_attrs.first_copy([("lang", ""), ("lang", "en")]) == {"lang": ""}


def test_repeated_none() -> None:
    assert html_attrs.repeated([("href", "a"), ("id", "b")]) == []


def test_repeated_lists_each_name_once_in_order() -> None:
    attrs = [("src", "1"), ("alt", ""), ("src", "2"), ("alt", "x"), ("src", "3")]
    assert html_attrs.repeated(attrs) == ["src", "alt"]


def test_repeated_ignores_case() -> None:
    assert html_attrs.repeated([("HREF", "1"), ("href", "2")]) == ["href"]


def test_repeated_same_value_still_counts() -> None:
    assert html_attrs.repeated([("hidden", None), ("hidden", None)]) == ["hidden"]


def test_describe_names_everything() -> None:
    line = html_attrs.describe("mine.html", 12, "a", ["href"])
    assert "mine.html line 12" in line and "<a>" in line and "`href`" in line and RULE in line
    assert "first copy" in line and "attribute " in line


def test_describe_plural() -> None:
    assert "attributes `src`, `alt`" in html_attrs.describe("p.html", 1, "img", ["src", "alt"])


def test_standard_library_only() -> None:
    import ast
    tree = ast.parse((PROTO / "app" / "html_attrs.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module in ("__future__", "typing"), node.module
        elif isinstance(node, ast.Import):
            assert all(a.name in ("typing",) for a in node.names)


# ------------------------------------------------------------------ RepeatWatch

def _watch(html: str) -> list[tuple[int, str, list[str]]]:
    parser = site_check._PageParser()
    parser.feed(html)
    parser.close()
    return parser.repeats.found


def test_watch_finds_a_repeat_with_its_line() -> None:
    assert _watch('<p>x</p>\n<p>y</p>\n<a href="#a" href="#b">z</a>') == [(3, "a", ["href"])]


def test_watch_line_is_where_the_tag_starts() -> None:
    assert _watch('<p>\n<a\n  href="1"\n  href="2">x</a>') == [(2, "a", ["href"])]


def test_watch_no_space_between_attributes() -> None:
    assert _watch('<a href="a"href="b">x</a>') == [(1, "a", ["href"])]


def test_watch_uppercase_counts() -> None:
    assert _watch("<a HREF=x href=y>z</a>") == [(1, "a", ["href"])]


def test_watch_bare_attributes() -> None:
    assert _watch("<p hidden hidden>x</p>") == [(1, "p", ["hidden"])]


def test_watch_two_names_on_one_tag() -> None:
    assert _watch('<img src="a" alt="" src="b" alt="c">') == [(1, "img", ["src", "alt"])]


def test_watch_clean_page() -> None:
    assert _watch('<html lang="en"><a href="/x" class="y" id="z">k</a><img src="a" alt=""></html>') == []


@pytest.mark.parametrize("html", [
    '<!-- <a href=1 href=2> -->',
    '<script>var s = "<a href=1 href=2>";</script>',
    '<style>/* <a href=1 href=2> */</style>',
    '<textarea><a href=1 href=2></textarea>',
    '<title><a href=1 href=2></title>',
    '<xmp><a href=1 href=2></xmp>',
    '<iframe><a href=1 href=2></iframe>',
    '<noembed><a href=1 href=2></noembed>',
    '<noframes><a href=1 href=2></noframes>',
])
def test_watch_text_is_not_a_tag(html: str) -> None:
    assert _watch(html) == []


def test_watch_text_only_feeds_the_way_python_311_does() -> None:
    # Python 3.11 hands over tags written inside <textarea>; feed the watch that way directly.
    w = html_attrs.RepeatWatch()
    w.start("textarea", [], 1)
    w.start("a", [("href", "1"), ("href", "2")], 1)
    w.end("a")
    w.end("textarea")
    w.start("b", [("id", "1"), ("id", "2")], 2)
    assert w.found == [(2, "b", ["id"])]


def test_watch_after_text_only_closes() -> None:
    assert _watch('<textarea>x</textarea><a href=1 href=2>y</a>') == [(1, "a", ["href"])]


def test_watch_self_closed_textarea_does_not_swallow_the_page() -> None:
    assert _watch('<textarea/><a href=1 href=2>y</a>') == [(1, "a", ["href"])]


def test_watch_inline_svg() -> None:
    assert _watch('<svg viewBox="0 0 1 1"><path d="M0" d="M1"/></svg>') == [(1, "path", ["d"])]


def test_watch_svg_title_is_an_element() -> None:
    html = '<svg><title>t</title><path d="1" d="2"/></svg>'
    assert _watch(html) == [(1, "path", ["d"])]


def test_watch_svg_title_repeat_counts() -> None:
    assert _watch('<svg><title id="a" id="b">t</title></svg>') == [(1, "title", ["id"])]


def test_watch_tag_inside_svg_title_is_an_element() -> None:
    # SVG's <title> is an HTML integration point: a browser reads tags inside it as elements.
    w = html_attrs.RepeatWatch()
    w.start("svg", [], 1)
    w.start("title", [], 1)
    w.start("b", [("id", "1"), ("id", "2")], 1)
    assert w.found == [(1, "b", ["id"])]
    # (Fed through `_PageParser` this depends on the Python: its HTML reader doesn't know SVG, and
    # recent releases, 3.11.18 included, read everything inside any <title> as text.)


def test_watch_after_svg_title_back_to_html() -> None:
    w = html_attrs.RepeatWatch()
    w.start("svg", [], 1)
    w.start("title", [], 1)
    w.end("title")
    w.end("svg")
    w.start("title", [], 2)
    w.start("a", [("href", "1"), ("href", "2")], 2)  # text in an HTML <title> (Python 3.11)
    w.end("title")
    assert w.found == []


def test_watch_self_closed_svg() -> None:
    assert _watch('<svg/><title><a href=1 href=2></title>') == []


def test_watch_stray_end_tags_do_not_crash() -> None:
    assert _watch('</svg></textarea></svg><a href=1 href=2>x</a>') == [(1, "a", ["href"])]


def test_watch_many_copies_quickly() -> None:
    import time
    start = time.monotonic()
    found = _watch("<a " + " ".join(f'href="{i}"' for i in range(20000)) + ">x</a>")
    assert found == [(1, "a", ["href"])]
    assert time.monotonic() - start < 5


# ------------------------------------------------------------------ each reader keeps the first copy

def test_site_check_script_src_first() -> None:
    p = site_check._PageParser()
    p.feed('<script src="https://cdn.example.net/x.js" src="/assets/nav.js"></script>')
    assert ("script-src", "https://cdn.example.net/x.js", "script") in p.refs
    assert all(r[1] != "/assets/nav.js" for r in p.refs)


def test_site_check_og_image_first() -> None:
    html = '<meta property="og:image" content="https://a.test/1.png" content="https://a.test/2.png">'
    assert site_check._og_image(html.encode()) == "https://a.test/1.png"


def test_site_check_style_attribute_first() -> None:
    p = site_check._PageParser()
    p.feed('<p style="color:red" style="color:blue">x</p>')
    assert p.style_attrs == [("p", "color:red")]


def test_sitemap_canonical_first() -> None:
    html = '<link rel="canonical" href="https://a.test/" href="https://b.test/">'
    assert sitemap_check.page_facts(html) == ("https://a.test/", False)


def test_sitemap_robots_first() -> None:
    assert sitemap_check.page_facts('<meta name="robots" content="index" content="noindex">')[1] is False
    assert sitemap_check.page_facts('<meta name="robots" content="noindex" content="index">')[1] is True


def test_netlify_form_name_first() -> None:
    html = ('<form name="one" name="two" method="POST" data-netlify="true">'
            '<input name="email" name="mail"></form>')
    forms = netlify_forms.parse_forms(html)
    assert forms[0].name == "one"
    assert [f.name for f in forms[0].fields] == ["email"]


def test_frag_links_href_first(tmp_path: Path) -> None:
    root = tmp_path / "site"
    root.mkdir()
    (root / "index.html").write_text(
        '<!doctype html><html lang="en"><head><title>t</title></head><body>'
        '<a href="#gone" href="#here">x</a><p id="here">y</p></body></html>', encoding="utf-8")
    hidden = site_check.hidden_prefixes(root)
    lines = frag_links.check(root, ORIGIN, site_check._list_pages(root, hidden), site_check._page_url,
                             site_check.resolve_local, hidden)
    assert any(s == "fail" and "#gone" in d for s, d in lines)


def test_frag_links_id_first(tmp_path: Path) -> None:
    root = tmp_path / "site"
    root.mkdir()
    (root / "index.html").write_text(
        '<!doctype html><html lang="en"><head><title>t</title></head><body>'
        '<a href="#here">x</a><p id="there" id="here">y</p></body></html>', encoding="utf-8")
    hidden = site_check.hidden_prefixes(root)
    lines = frag_links.check(root, ORIGIN, site_check._list_pages(root, hidden), site_check._page_url,
                             site_check.resolve_local, hidden)
    assert any(s == "fail" and "#here" in d for s, d in lines)


def test_a11y_attributes_first() -> None:
    doc = a11y_check.parse_html('<html lang="" lang="en"><body><img src="a" alt="x" alt=""></body></html>')
    found = []

    def walk(node):
        found.append(node)
        for kid in node.children:
            if hasattr(kid, "children"):
                walk(kid)
    walk(doc.root)
    html = next(n for n in found if n.tag == "html")
    img = next(n for n in found if n.tag == "img")
    assert html.attrs["lang"] == "" and img.attrs["alt"] == "x"


# ------------------------------------------------------------------ the real site

def test_real_site_has_no_repeated_attribute() -> None:
    result = site_check.static_check(REPO)
    assert not [d for d in _fails(result) if RULE in d]
    assert not _fails(result)


def test_every_real_page_parsed_clean() -> None:
    hidden = site_check.hidden_prefixes(REPO)
    for page in site_check._list_pages(REPO, hidden):
        assert _watch((REPO / page).read_text(encoding="utf-8")) == [], page


# ------------------------------------------------------------------ the seven breaks from 0.5.290

@pytest.mark.parametrize("label,page,old,new,first", BREAKS, ids=[b[0] for b in BREAKS])
def test_break_fails_static_check_by_name(tmp_path: Path, label, page, old, new, first) -> None:
    root = _copy_site(tmp_path)
    _edit(root, page, old, new)
    fails = _fails(site_check.static_check(root, origin="https://boatsnhoes.meme"))
    named = [d for d in fails if RULE in d]
    assert len(named) == 1, fails
    assert named[0].startswith(f"{page} line ")
    line = int(named[0].split(" line ", 1)[1].split(":", 1)[0])
    assert old.split()[0] in (root / page).read_text(encoding="utf-8").splitlines()[line - 1]


@pytest.mark.parametrize("label,page,old,new,first", BREAKS, ids=[b[0] for b in BREAKS])
def test_break_caught_by_first_copy_reading_alone(tmp_path: Path, monkeypatch, label, page, old, new,
                                                  first) -> None:
    # Switch the new failure off: the readers alone, reading the first copy like a browser, must
    # still catch each break (as they catch the page written with only the first copy).
    monkeypatch.setattr(html_attrs, "repeated", lambda attrs: [])
    root = _copy_site(tmp_path)
    _edit(root, page, old, new)
    assert _caught(root), label


@pytest.mark.parametrize("label,page,old,new,first", BREAKS, ids=[b[0] for b in BREAKS])
def test_control_first_copy_only_is_caught(tmp_path: Path, label, page, old, new, first) -> None:
    root = _copy_site(tmp_path)
    _edit(root, page, old, first)
    assert _caught(root), label


@pytest.mark.parametrize("label,page,old,new,first", BREAKS, ids=[b[0] for b in BREAKS])
def test_same_value_twice_fails_but_reads_the_same(tmp_path: Path, label, page, old, new, first) -> None:
    # Writing the real value twice changes nothing a browser sees, but is still refused.
    root = _copy_site(tmp_path)
    name = new.split(" ")[1].split("=")[0] if label != "page language empty" else "lang"
    tag_end = old.index(f'{name}="') if f'{name}="' in old else None
    if tag_end is None:
        pytest.skip("break edits an attribute the original doesn't carry")
    value = old[tag_end:].split('"', 2)
    doubled = old.replace(f'{name}="{value[1]}"', f'{name}="{value[1]}" {name}="{value[1]}"', 1)
    _edit(root, page, old, doubled)
    fails = _fails(site_check.static_check(root, origin="https://boatsnhoes.meme"))
    assert [d for d in fails if RULE in d] and all(RULE in d for d in fails), fails


# ------------------------------------------------------------------ the commands

def _run(*args: str, flags: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *flags, "-m", *args], cwd=PROTO, capture_output=True,
                          text=True, timeout=120)


@pytest.mark.parametrize("flags", [(), ("-S",)])
def test_command_fails_a_repeat(tmp_path: Path, flags) -> None:
    root = _copy_site(tmp_path)
    _edit(root, *BREAKS[2][1:4])
    p = _run("app.site_check", "static", "--root", str(root), flags=flags)
    assert p.returncode == 1, p.stdout + p.stderr
    assert RULE in p.stdout and "mine.html line" in p.stdout


@pytest.mark.parametrize("flags", [(), ("-S",)])
def test_command_passes_the_real_site(flags) -> None:
    p = _run("app.site_check", "static", "--root", str(REPO), flags=flags)
    assert p.returncode == 0, p.stdout + p.stderr
    assert RULE not in p.stdout
