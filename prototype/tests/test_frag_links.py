"""Tests for `frag-links-v1`: every jump link (`#faq`, `/contribute#join`) on the site lands on an
element that's there, found the way a browser finds it."""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import frag_links as fl
from app import site_check as sc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"


def page(body: str, head: str = "") -> str:
    return (f'<!doctype html><html lang="en"><head><title>t</title>{head}</head>'
            f"<body>{body}</body></html>")


def run(root: Path) -> list[tuple[str, str]]:
    hidden = sc.hidden_prefixes(root)
    return fl.check(root, ORIGIN, sc._list_pages(root, hidden), sc._page_url, sc.resolve_local,
                    hidden)


def site(tmp_path: Path, **pages: str) -> Path:
    root = tmp_path / "site"
    root.mkdir(exist_ok=True)
    for name, html in pages.items():
        path = root / name.replace("__", "/").replace("_html", ".html")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
    return root


def fails(lines: list[tuple[str, str]]) -> list[str]:
    return [d for s, d in lines if s == "fail"]


def notes(lines: list[tuple[str, str]]) -> list[str]:
    return [d for s, d in lines if s == "note"]


def one_page(tmp_path: Path, body: str) -> list[tuple[str, str]]:
    return run(site(tmp_path, index_html=page(body)))


# ------------------------------------------------------------------ the real site

def test_real_site_every_jump_lands() -> None:
    lines = run(REPO)
    assert fails(lines) == []
    passed = [d for s, d in lines if s == "pass"]
    assert len(passed) == 1 and "jump links" in passed[0]
    count = int(passed[0].split("all ", 1)[1].split()[0])
    assert count >= 60  # menus, FAQ links and skip links on every page


def test_static_check_reports_jump_pass_on_real_site() -> None:
    result = sc.static_check(REPO)
    jumps = [c for c in result["checks"] if c["name"] == "jump"]
    assert [c["status"] for c in jumps] == ["pass"]


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    root.mkdir()
    for name in ("_headers", "_redirects", "netlify.toml"):
        if (REPO / name).is_file():
            shutil.copy(REPO / name, root / name)
    for path in REPO.glob("*.html"):
        shutil.copy(path, root / path.name)
    shutil.copytree(REPO / "reports", root / "reports")
    return root


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, (path.name, old)
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_the_four_breaks_that_passed_0_5_289(tmp_path: Path) -> None:
    # The same four edits that `site_check static` and `a11y_check` both passed on 0.5.289.
    root = _copy_site(tmp_path)
    assert fails(run(root)) == []
    _replace(root / "index.html", ' id="roadmap"', "")
    _replace(root / "mine.html", '<section id="faq">', '<section id="faqs">')
    _replace(root / "litepaper.html", '<li><a href="#roadmap">', '<li><a href="#Roadmap">')
    _replace(root / "casino.html", '<a href="#faq">FAQ</a>', '<a href="/contribute#join-testers">FAQ</a>')
    found = fails(run(root))
    assert sum("index.html" in f and "#roadmap" in f for f in found) == 2  # menu + Get Started
    assert any(f.startswith("mine.html") and "#faq" in f for f in found)
    assert any(f.startswith("litepaper.html") and 'there is id="roadmap"' in f for f in found)
    assert any(f.startswith("casino.html") and "contribute.html" in f and "join-testers" in f
               for f in found)
    assert len(found) == 5


def test_static_check_fails_a_broken_jump(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<main id="main"><a href="#gone">x</a></main>'))
    (root / "_headers").write_text((REPO / "_headers").read_text(encoding="utf-8"))
    result = sc.static_check(root, ORIGIN)
    bad = [c for c in result["checks"] if c["name"] == "jump" and c["status"] == "fail"]
    assert len(bad) == 1 and "#gone" in bad[0]["detail"] and result["ok"] is False


# ------------------------------------------------------------------ what lands

@pytest.mark.parametrize("body", [
    '<a href="#a">x</a><p id="a">',
    '<p id="a"></p><a href="#a">x</a>',                      # target before the link
    '<a href="#a">x</a><a name="a"></a>',                    # obsolete <a name> still works
    '<a href="#">x</a>',                                      # empty: top of the page
    '<a href="#top">x</a>', '<a href="#TOP">x</a>', '<a href="#Top">x</a>',
    '<a href="#%74op">x</a>',                                 # decoded, then "top"
    '<a href="#:~:text=hello">x</a>',                         # only a text fragment
    '<a href="#a:~:text=hi">x</a><b id="a">',                 # id, then a text fragment
    '<a href="#caf%C3%A9">x</a><b id="café">',                # percent-decoded second try
    '<a href="#café">x</a><b id="café">',
    '<a href="#a%20b">x</a><b id="a b">',
    '<a href="#50%">x</a><b id="50%">',                       # raw first, so a bad escape works
    '<a href="#a&amp;b">x</a><b id="a&b">',                   # character references decoded
    '<a href=" #a ">x</a><b id="a">',                         # spaces stripped by the URL parser
    '<a href="#a\tb">x</a><b id="ab">',                       # tabs dropped by the URL parser
    '<a href="#a\nb">x</a><b id="ab">',
    '<a href="#a">x</a><svg role="img" aria-label="c"><g id="a"></g></svg>',
    '<a href="#a">x</a><svg><title id="t">c</title><circle/></svg><b id="a">',
    '<a href="#a">x</a><details><summary>s</summary><p id="a">p</p></details>',  # browsers open it
    '<a href="#a">x</a><div hidden="until-found"><p id="a">p</p></div>',          # browsers reveal it
    '<area href="#a" alt="x"><b id="a">',
    '<svg><a xlink:href="#a"><text>x</text></a></svg><b id="a">',
    '<a href="?q=1#a">x</a><b id="a">',                       # same page, with a query
    '<a href="/#a">x</a><b id="a">',                          # this page by path
    '<a href="index.html#a">x</a><b id="a">',
    '<a href="https://example.test/#a">x</a><b id="a">',      # this page, full address
    '<a href="https://other.test/#gone">x</a>',               # other site: not ours to check
    '<a href="mailto:a@b.test#gone">x</a>',
    '<a href="javascript:void(0)#gone">x</a>',                # page_refs' job, not this one's
    '<a>no href</a><a href="">empty</a><a href="/">home</a>',
    '<a href="/missing#gone">x</a>',                          # missing page: the link check's job
    '<a href="/docs/x#gone">x</a>',
    '<textarea id="a"></textarea><a href="#a">x</a>',         # the text-only element itself counts
])
def test_lands(tmp_path: Path, body: str) -> None:
    lines = one_page(tmp_path, body)
    assert fails(lines) == []
    assert all("no jump links" in n for n in notes(lines))  # nothing hidden, either


# ------------------------------------------------------------------ what doesn't

@pytest.mark.parametrize("body,part", [
    ('<a href="#a">x</a>', "a"),
    ('<a href="#a">x</a><b id="A">', "a"),                    # case-sensitive
    ('<a href="#a">x</a><b name="a">', "a"),                  # name counts only on <a>
    ('<a href="#a">x</a><b id="a ">', "a"),                   # ids aren't trimmed
    ('<a href="#a">x</a><b class="a">', "a"),
    ('<a href="#a%20b">x</a><b id="a%2520b">', "a%20b"),      # decoded once, not twice
    ('<a href="#caf%E9">x</a><b id="café">', "caf%E9"),       # not UTF-8: no match
    ('<a href="#topp">x</a>', "topp"),
    ('<a href="#a">x</a><textarea><b id="a"></b></textarea>', "a"),   # text, not an element
    ('<a href="#a">x</a><title><b id="a"></b></title>', "a"),
    ('<a href="#a">x</a><iframe><b id="a"></b></iframe>', "a"),
    ('<a href="#a">x</a><xmp><b id="a"></b></xmp>', "a"),
    ('<a href="#a">x</a><noembed><b id="a"></b></noembed>', "a"),
    ('<a href="#a">x</a><script>document.write(\'<b id="a">\')</script>', "a"),
    ('<a href="#a">x</a><style>/* <b id="a"> */</style>', "a"),
    ('<a href="#a">x</a><!-- <b id="a"> -->', "a"),
    ('<area href="#a" alt="x">', "a"),
    ('<a href="/#a">x</a>', "a"),
    ('<a href="https://example.test/index.html#a">x</a>', "a"),
    ('<a href="#a:~:text=x">x</a>', "a"),
    ('<svg><a xlink:href="#a"><text>x</text></a></svg>', "a"),
    ('<a href="\x01#a\x1f">x</a>', "a"),                     # C0 controls stripped at the ends
])
def test_goes_nowhere(tmp_path: Path, body: str, part: str) -> None:
    found = fails(one_page(tmp_path, body))
    assert len(found) == 1 and f"#{part}" in found[0] and fl.RULE in found[0]


def test_case_hint_named(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#faq">x</a><section id="FAQ">'))
    assert 'there is id="FAQ"' in found[0]


def test_no_hint_without_a_case_match(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#faq">x</a><section id="faqs">'))
    assert "case-sensitive" not in found[0]


def test_line_number_reported(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '\n\n<a href="#gone">x</a>'))
    assert "index.html line 3:" in found[0]


def test_every_broken_link_reported(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#a">1</a><a href="#b">2</a><a href="#a">3</a>'))
    assert len(found) == 3


def test_template_only_target_fails(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#a">x</a><template><p id="a">p</p></template>'))
    assert len(found) == 1 and "<template>" in found[0]


def test_template_and_page_both_is_fine(tmp_path: Path) -> None:
    body = '<a href="#a">x</a><template><p id="a">p</p></template><p id="a">q</p>'
    assert fails(one_page(tmp_path, body)) == []


def test_noscript_only_target_fails(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#a">x</a><noscript><p id="a">p</p></noscript>'))
    assert len(found) == 1 and "#a" in found[0]  # newer Pythons read noscript as text: either way it fails


def test_noscript_target_named_when_read_as_elements() -> None:
    targets, _ = fl.read_page('<noscript><p id="a">p</p></noscript>')
    if "a" in targets.noscript_only:  # the reader saw the element: say why it doesn't count
        assert fl.resolve(targets, "a") == "noscript"
    else:
        assert fl.resolve(targets, "a") == "missing"


def test_hidden_target_is_a_note(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><div hidden><p id="a">p</p></div>')
    assert fails(lines) == [] and len(notes(lines)) == 1 and "hidden" in notes(lines)[0]


def test_hidden_target_itself_is_a_note(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><p id="a" hidden>p</p>')
    assert fails(lines) == [] and len(notes(lines)) == 1


def test_hidden_lasts_past_a_closed_sibling(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><div hidden><p>p</p><p id="a">q</p></div>')
    assert fails(lines) == [] and len(notes(lines)) == 1


def test_template_lasts_past_a_closed_sibling(tmp_path: Path) -> None:
    found = fails(one_page(tmp_path, '<a href="#a">x</a><template><p>p</p><p id="a">q</p></template>'))
    assert len(found) == 1 and "<template>" in found[0]


def test_hidden_ends_with_its_element(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><div hidden><p>p</p></div><p id="a">q</p>')
    assert fails(lines) == [] and notes(lines) == []


def test_void_elements_dont_swallow_what_follows(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><div hidden><img alt="" src="/x.png"></div>'
                               '<br><input id="a">')
    assert fails(lines) == [] and notes(lines) == []


@pytest.mark.parametrize("void", ['<img hidden alt="" src="/x.png">', "<input hidden>",
                                  "<br hidden>", '<source hidden src="/a.webm">'])
def test_a_hidden_void_element_hides_only_itself(tmp_path: Path, void: str) -> None:
    lines = one_page(tmp_path, f'<a href="#a">x</a>{void}<p id="a">q</p>')
    assert fails(lines) == [] and notes(lines) == []


def test_text_only_tags_ignored_whatever_python_reads() -> None:
    # Python 3.11 (CI) hands over tags inside <textarea>/<title>; newer releases don't.
    # Feed the reader the way 3.11 does, so the answer is checked on every version.
    for outer in ("textarea", "title", "iframe", "xmp", "noembed", "noframes"):
        reader = fl._Reader()
        reader.handle_starttag(outer, [])
        reader.handle_starttag("b", [("id", "a")])
        reader.handle_endtag("b")
        reader.handle_endtag(outer)
        reader.handle_starttag("p", [("id", "z")])
        reader.close()
        assert "a" not in reader.targets.ids and "z" in reader.targets.ids, outer


def test_inside_svg_title_is_an_element() -> None:
    # In a browser <title> inside <svg> is an SVG element whose children are elements too.
    reader = fl._Reader()
    for tag, attrs in (("svg", []), ("title", []), ("tspan", [("id", "a")])):
        reader.handle_starttag(tag, attrs)
    for tag in ("tspan", "title", "svg"):
        reader.handle_endtag(tag)
    reader.close()
    assert "a" in reader.targets.ids


def test_self_closed_svg_shape_closes(tmp_path: Path) -> None:
    lines = one_page(tmp_path, '<a href="#a">x</a><svg><g hidden/></svg><p id="a">q</p>')
    assert fails(lines) == [] and notes(lines) == []


def test_text_only_ends_at_its_own_end_tag(tmp_path: Path) -> None:
    body = '<a href="#a">x</a><textarea></div><b id="z"></b></textarea><p id="a">q</p>'
    assert fails(one_page(tmp_path, body)) == []


# ------------------------------------------------------------------ other pages

def test_link_to_another_page_checks_that_page(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<a href="/mine#faq">x</a><a href="mine.html#how">y</a>'),
                mine_html=page('<section id="faq"></section>'))
    found = fails(run(root))
    assert len(found) == 1 and "#how" in found[0] and "mine.html" in found[0]


def test_link_into_a_folder_page(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<a href="/reports/#latest">x</a>'),
                reports__index_html=page('<p id="latest"></p>'))
    assert fails(run(root)) == []
    (root / "reports" / "index.html").write_text(page("<p>none</p>"))
    found = fails(run(root))
    assert len(found) == 1 and "reports/index.html" in found[0]


def test_relative_link_from_a_folder_page(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<p id="top-news"></p>'),
                reports__index_html=page('<a href="../#top-news">x</a><a href="../#gone">y</a>'))
    found = fails(run(root))
    assert len(found) == 1 and "#gone" in found[0] and found[0].startswith("reports/index.html")


def test_link_to_a_file_that_isnt_a_page_is_skipped(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<a href="/paper.pdf#page=2">x</a>'))
    (root / "paper.pdf").write_bytes(b"%PDF-1.4")
    assert fails(run(root)) == []


def test_hidden_folder_link_skipped(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<a href="/docs/plan#gone">x</a>'),
                docs__plan_html=page("<p>p</p>"))
    (root / "netlify.toml").write_text('[[redirects]]\nfrom = "/docs/*"\nto = "/404.html"\n'
                                       "status = 404\nforce = true\n")
    assert fails(run(root)) == []


def test_each_target_page_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = site(tmp_path, index_html=page('<a href="/mine#a">1</a><a href="/mine#b">2</a>'),
                mine_html=page('<p id="a"></p><p id="b"></p>'), other_html=page('<a href="/mine#a">3</a>'))
    calls = []
    real = fl.read_page
    monkeypatch.setattr(fl, "read_page", lambda html: calls.append(1) or real(html))
    assert fails(run(root)) == []
    assert len(calls) == 3  # index, mine, other: mine read once although linked three times


def test_pass_and_note_lines(tmp_path: Path) -> None:
    ok = one_page(tmp_path, '<a href="#a">x</a><p id="a">')
    assert ok == [("pass", f"all 1 jump links (#...) on 1 pages land on an element that's there ({fl.RULE})")]
    (tmp_path / "b").mkdir()
    none = run(site(tmp_path / "b", index_html=page('<a href="/">home</a>')))
    assert none[0][0] == "note" and "no jump links" in none[0][1]


def test_oversized_page_reported_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fl, "MAX_PAGE_BYTES", 100)
    found = fails(one_page(tmp_path, '<a href="#a">x</a>' + " " * 200))
    assert len(found) == 1 and "weren't read" in found[0]


def test_oversized_target_page_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = site(tmp_path, index_html=page('<a href="/big#a">x</a>'), big_html=page("x" * 300))
    monkeypatch.setattr(fl, "MAX_PAGE_BYTES", 250)
    found = fails(fl.check(root, ORIGIN, ["index.html"], sc._page_url, sc.resolve_local, []))
    assert len(found) == 1 and "too big" in found[0]


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("fragment,expected", [
    ("", "top"), ("top", "top"), ("ToP", "top"), (":~:text=a", "top"), ("a", "found"),
    ("%61", "found"), ("b", "missing"), ("a:~:text=b", "found"), ("%2561", "missing"),
])
def test_resolve(fragment: str, expected: str) -> None:
    targets, _ = fl.read_page('<p id="a">')
    assert fl.resolve(targets, fragment) == expected


def test_id_named_top_wins_over_page_top() -> None:
    targets, _ = fl.read_page('<p id="top" hidden>')
    assert fl.resolve(targets, "top") == "hidden"


@pytest.mark.parametrize("raw,clean", [
    (" #a ", "#a"), ("\t#a\n", "#a"), ("#a\tb", "#ab"), ("\x00#a\x1f", "#a"), ("#a b", "#a b"),
])
def test_clean_href(raw: str, clean: str) -> None:
    assert fl.clean_href(raw) == clean


@pytest.mark.parametrize("html", [
    "", "<", "<a href=", '<a href="#', "<template>" * 300, "<div hidden>" * 300 + "</div>" * 400,
    "</p></p></p>", "<textarea>", "<svg><title>", "\x00\x01<a href='#\x00'>", "<a href='#\ud800'>",
    '<a id="">', '<a href="#">' * 1000,
])
def test_odd_pages_never_crash(html: str) -> None:
    targets, links = fl.read_page(html)
    assert isinstance(targets, fl.Targets) and isinstance(links, list)


def test_odd_links_never_crash(tmp_path: Path) -> None:
    body = "".join(f'<a href="{h}">x</a>' for h in (
        "#%", "#%zz", "#%C3", "http://[::1#x", "//#x", "#" * 50, "?#", "/..#x", "/%00#x", "#\u2028"))
    assert isinstance(one_page(tmp_path, body), list)


@pytest.mark.parametrize("href", ["http://[::1/x", "https://[zz]#a", "//[::1#x"])
def test_unreadable_address_reported_not_crashed(tmp_path: Path, href: str) -> None:
    # 0.5.289's site check stopped with "Error: Invalid IPv6 URL" (exit 2) on the first of these,
    # naming no page or link and checking nothing after it.
    root = site(tmp_path, index_html=page(f'<a href="{href}">x</a><a href="#gone">y</a>'))
    (root / "_headers").write_text((REPO / "_headers").read_text(encoding="utf-8"))
    result = sc.static_check(root, ORIGIN)
    bad = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert any("isn't an address a browser can read" in d and d.startswith("index.html")
               for d in bad)
    assert any("#gone" in d for d in bad)  # the check carried on to the next link


def test_null_byte_address_is_a_missing_page_not_a_crash(tmp_path: Path) -> None:
    # 0.5.289's site check stopped with "lstat: embedded null character in path" (exit 2).
    root = site(tmp_path, index_html=page('<a href="/%00">x</a><a href="/%00#a">y</a>'))
    (root / "_headers").write_text((REPO / "_headers").read_text(encoding="utf-8"))
    assert sc.resolve_local(root, "/%00") is None
    result = sc.static_check(root, ORIGIN)
    bad = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert sum("does not exist" in d for d in bad) == 2


def test_command_exit_codes(tmp_path: Path) -> None:
    root = site(tmp_path, index_html=page('<a href="#a">x</a><p id="a">'))
    cmd = [sys.executable, "-m", "app.frag_links", "--root", str(root)]
    ok = subprocess.run(cmd, cwd=PROTO, capture_output=True, text=True)
    assert ok.returncode == 0 and "PASS" in ok.stdout
    (root / "index.html").write_text(page('<a href="#b">x</a>'))
    bad = subprocess.run(cmd, cwd=PROTO, capture_output=True, text=True)
    assert bad.returncode == 1 and "FAIL" in bad.stdout and "#b" in bad.stdout


def test_command_runs_without_site_packages() -> None:
    out = subprocess.run([sys.executable, "-S", "-m", "app.frag_links", "--root", str(REPO)],
                         cwd=PROTO, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr


def test_standard_library_only() -> None:
    tree = ast.parse((PROTO / "app" / "frag_links.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app"):
            # site_check only in main(), for the page list; html_attrs (`attr-once-v1`, 0.5.291)
            # reads a tag's attributes like a browser and is standard library only itself
            assert all(a.name in ("site_check", "html_attrs") for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] in sys.stdlib_module_names | {"__future__"}
        elif isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
