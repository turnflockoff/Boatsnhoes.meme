"""Tests for `charset-v1`: every page and text file is read in the encoding a browser picks for it
(the HTML spec's prescan, the Encoding Standard's labels, strict UTF-8), and `site_check static`
fails a page or file a browser would read as something other than the UTF-8 it is."""
from __future__ import annotations

import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import netlify_rules, site_check, text_encoding as te

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RULE = te.RULE
META = b'<meta charset="utf-8">'


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _sub(path: Path, old: bytes, new: bytes) -> None:
    data = path.read_bytes()
    assert data.count(old) >= 1, (path, old)
    path.write_bytes(data.replace(old, new, 1))


def _fails(result: dict) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["status"] == "fail"]


def _charset_fails(result: dict) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["status"] == "fail" and c["name"] == "charset"]


def _page(head: bytes = META, body: bytes = b"<p>hi \xc3\xa9</p>") -> bytes:
    return b"<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n" + head + b"\n<title>t</title>\n</head>\n<body>" + \
        body + b"</body>\n</html>\n"


# ------------------------------------------------------------------ the real site

def test_real_site_passes():
    root = REPO
    rules = site_check.parse_headers_file((root / "_headers").read_text(encoding="utf-8"))
    data, _, _ = netlify_rules.load(root)
    lines = te.check(root, site_check.hidden_prefixes(root), rules, data.get("headers"))
    assert [s for s, _ in lines if s == "fail"] == []
    assert any(s == "pass" and "12 pages" in d for s, d in lines), lines


def test_real_site_in_site_check_static():
    result = site_check.static_check(REPO)
    assert result["ok"], _fails(result)
    assert any(c["name"] == "charset" and c["status"] == "pass" for c in result["checks"])


def test_every_real_page_declares_utf8_first():
    for page in site_check._list_pages(REPO, site_check.hidden_prefixes(REPO)):
        found = te.prescan((REPO / page).read_bytes())
        assert found is not None and found.encoding == te.UTF8 and found.label == "utf-8", page
        assert found.end < te.PRESCAN_BYTES, page


def test_text_files_skip_hidden_and_dot_folders(tmp_path):
    root = tmp_path
    for rel in ("a.html", "assets/x.css", "docs/secret.md", ".github/w.yml.txt", "node_modules/m.js",
                "pic.png", "notes.MD"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x")
    assert te.text_files(root, ["/docs/"]) == ["a.html", "assets/x.css", "notes.MD"]


def test_real_text_files_cover_every_kind():
    files = te.text_files(REPO, site_check.hidden_prefixes(REPO))
    suffixes = {Path(f).suffix for f in files}
    assert {".html", ".css", ".js", ".svg", ".xml", ".txt", ".json"} <= suffixes, suffixes
    assert not any(f.startswith(("docs/", "prototype/", "prompts/", ".github/")) for f in files)


# ------------------------------------------------------------------ the 15 breaks shown on 0.5.292

BREAKS = {
    "no meta charset": ("index.html", lambda r: _sub(r / "index.html", META + b"\n", b""),
                        "has no <meta charset"),
    "windows-1252 meta": ("mine.html", lambda r: _sub(r / "mine.html", META, b'<meta charset="windows-1252">'),
                          "declares 'windows-1252'"),
    "past 1024 bytes": ("tokenomics.html", lambda r: _sub(r / "tokenomics.html", META,
                                                          b"<!-- " + b"x" * 1100 + b" -->\n" + META),
                        "past the first 1024 bytes"),
    "only in a comment": ("casino.html", lambda r: _sub(r / "casino.html", META, b"<!-- " + META + b" -->"),
                          "has no <meta charset"),
    "http-equiv first": ("stay-safe.html", lambda r: _sub(
        r / "stay-safe.html", META,
        b'<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">\n' + META),
        "declares 'iso-8859-1'"),
    "curly quote 0x92": ("litepaper.html", lambda r: _sub(r / "litepaper.html", b"</h1>", b"\x92s</h1>"),
                         "isn't UTF-8"),
    "UTF-16 page": ("thanks.html", lambda r: (r / "thanks.html").write_bytes(
        (r / "thanks.html").read_text("utf-8").encode("utf-16")), "saved as UTF-16"),
    "css @charset latin-1": ("assets/site.css", lambda r: (r / "assets/site.css").write_bytes(
        b'@charset "iso-8859-1";\n' + (r / "assets/site.css").read_bytes()), 'starts @charset "iso-8859-1"'),
    "css saved in 1252": ("assets/site.css", lambda r: _sub(r / "assets/site.css", "\u2014".encode(), b"\x97"),
                          "isn't UTF-8"),
    "js latin-1 byte": ("assets/nav.js", lambda r: (r / "assets/nav.js").write_bytes(
        b"// caf\xe9\n" + (r / "assets/nav.js").read_bytes()), "isn't UTF-8"),
    "script charset": ("mine.html", lambda r: _sub(r / "mine.html", b'<script src="/assets/nav.js" defer>',
                                                   b'<script src="/assets/nav.js" charset="iso-8859-1" defer>'),
                       '<script charset="iso-8859-1">'),
    "_headers charset": ("_headers", lambda r: _sub(
        r / "_headers", b"  X-Content-Type-Options: nosniff\n",
        b"  X-Content-Type-Options: nosniff\n  Content-Type: text/html; charset=iso-8859-1\n"),
        "the server's charset beats"),
    "svg encoding": ("favicon.svg", lambda r: (r / "favicon.svg").write_bytes(
        b'<?xml version="1.0" encoding="ISO-8859-1"?>\n' + (r / "favicon.svg").read_bytes()),
        'encoding="ISO-8859-1"'),
    "sitemap encoding": ("sitemap.xml", lambda r: _sub(r / "sitemap.xml", b'encoding="UTF-8"',
                                                       b'encoding="windows-1252"'), 'encoding="windows-1252"'),
    "replacement char": ("meme-lab.html", lambda r: _sub(r / "meme-lab.html", b"</h1>", "\ufffd</h1>".encode()),
                         "U+FFFD"),
}


@pytest.fixture(scope="module")
def clean_copy(tmp_path_factory):
    root = _copy_site(tmp_path_factory.mktemp("clean"))
    result = site_check.static_check(root)
    assert result["ok"], _fails(result)  # the copy itself is fine
    return root


@pytest.mark.parametrize("name", list(BREAKS))
def test_break_fails_by_name(name, clean_copy, tmp_path):
    rel, edit, words = BREAKS[name]
    root = tmp_path / "copy"
    shutil.copytree(clean_copy, root)
    edit(root)
    result = site_check.static_check(root)
    found = _charset_fails(result)
    assert any(d.startswith(rel) or rel in d for d in found if words in d), (name, found)
    assert all(d.endswith(f"({RULE})") for d in found)


def test_netlify_toml_content_type_fails(clean_copy, tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(clean_copy, root)
    with (root / "netlify.toml").open("a", encoding="utf-8") as f:
        f.write('\n[[headers]]\n  for = "/*.css"\n  [headers.values]\n'
                '    Content-Type = "text/css; charset=windows-1252"\n')
    found = _charset_fails(site_check.static_check(root))
    assert any("netlify.toml [[headers]]" in d and "'/*.css'" in d for d in found), found


def test_netlify_toml_utf8_content_type_passes(clean_copy, tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(clean_copy, root)
    with (root / "netlify.toml").open("a", encoding="utf-8") as f:
        f.write('\n[[headers]]\n  for = "/*.css"\n  [headers.values]\n'
                '    Content-Type = "text/css; charset=utf-8"\n')
    assert _charset_fails(site_check.static_check(root)) == []


def test_command_exit_codes(clean_copy, tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(clean_copy, root)
    cmd = [sys.executable, "-m", "app.text_encoding", "--root", str(root)]
    ok = subprocess.run(cmd, cwd=PROTO, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "PASS" in ok.stdout
    BREAKS["js latin-1 byte"][1](root)
    bad = subprocess.run(cmd, cwd=PROTO, capture_output=True, text=True)
    assert bad.returncode == 1 and "assets/nav.js" in bad.stdout


def test_command_without_site_packages(clean_copy):
    out = subprocess.run([sys.executable, "-S", "-m", "app.text_encoding", "--root", str(clean_copy)],
                         cwd=PROTO, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr


# ------------------------------------------------------------------ labels

@pytest.mark.parametrize("label,expected", [
    ("utf-8", "UTF-8"), ("UTF-8", "UTF-8"), (" utf8\t", "UTF-8"), ("unicode-1-1-utf-8", "UTF-8"),
    ("x-unicode20utf8", "UTF-8"), ("latin1", "windows-1252"), ("ISO-8859-1", "windows-1252"),
    ("us-ascii", "windows-1252"), ("ascii", "windows-1252"), ("utf-16", "UTF-16LE"), ("utf-16be", "UTF-16BE"),
    ("sjis", "Shift_JIS"), ("koi8-r", "KOI8-R"), ("iso-8859-9", "windows-1254"), ("hz-gb-2312", "replacement"),
    (b"Utf-8", "UTF-8"), ("x-user-defined", "x-user-defined"),
])
def test_get_encoding(label, expected):
    assert te.get_encoding(label) == expected


@pytest.mark.parametrize("label", ["utf-9", "", "utf 8", "utf-8;", "\u00a0utf-8", "utf_8", "unicode-2-0-utf-8"])
def test_unknown_labels(label):
    assert te.get_encoding(label) is None


def test_label_table_has_no_label_twice():
    labels = [label for labels in te._TABLE.values() for label in labels.split()]
    assert len(labels) == len(set(labels))
    assert all(label == label.lower() for label in labels)


# ------------------------------------------------------------------ the prescan

def _scan(data: bytes, limit=te.PRESCAN_BYTES):
    found = te.prescan(data, limit)
    return None if found is None else found.encoding


@pytest.mark.parametrize("data,expected", [
    (b'<meta charset="utf-8">', "UTF-8"),
    (b"<meta charset=utf-8>", "UTF-8"),
    (b"<meta charset='utf-8'>", "UTF-8"),
    (b'<META CHARSET="UTF-8">', "UTF-8"),
    (b'<meta/charset="koi8-r">', "KOI8-R"),
    (b'<meta\ncharset = "koi8-r" >', "KOI8-R"),
    (b'<meta charset="windows-1252">', "windows-1252"),
    (b'<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">', "windows-1252"),
    (b'<meta content="text/html; charset=koi8-r" http-equiv="content-type">', "KOI8-R"),
    (b'<meta http-equiv=content-type content="text/html;charset=\'shift_jis\'">', "Shift_JIS"),
    (b'<meta content="text/html; charset=koi8-r">', None),  # no http-equiv: not a pragma
    (b'<meta http-equiv="refresh" content="0; charset=koi8-r">', None),
    (b'<!-- <meta charset="koi8-r"> --><meta charset="utf-8">', "UTF-8"),
    (b'<!--><meta charset="koi8-r">', "KOI8-R"),  # `<!-->` is a whole comment
    (b'<!---><meta charset="koi8-r">', "KOI8-R"),
    (b'<!-- never closed <meta charset="koi8-r">', None),
    (b'<metal charset="koi8-r"><meta charset="utf-8">', "UTF-8"),
    (b'<metacharset="koi8-r">', None),
    (b'<meta charset="utf-9"><meta charset="koi8-r">', "KOI8-R"),  # unknown label: carry on
    (b'<meta charset="utf-16"><meta charset="koi8-r">', "UTF-8"),  # utf-16 counts as utf-8
    (b'<meta charset="x-user-defined">', "windows-1252"),
    (b'<meta charset="koi8-r" charset="utf-8">', "KOI8-R"),  # first copy wins
    (b'<html data-x="<meta charset=koi8-r>"><meta charset="utf-8">', "UTF-8"),  # inside another tag
    (b'</p title="<meta charset=koi8-r>"><meta charset="utf-8">', "UTF-8"),
    (b'<!DOCTYPE html><?php x ?><meta charset="utf-8">', "UTF-8"),
    (b'<! <meta charset=koi8-r> ><meta charset="utf-8">', "UTF-8"),
    (b'<script>var s="<meta charset=koi8-r>"</script><meta charset=utf-8>', "KOI8-R"),  # bytes, not script
    (b'<meta http-equiv="content-type" charset="koi8-r">', "KOI8-R"),
    (b'<meta charset="koi8-r" content="text/html; charset=utf-8" http-equiv="content-type">', "KOI8-R"),
    (b'<meta content="text/html; charset=koi8-r" charset="utf-8">', "UTF-8"),  # charset attr beats content
    (b'<meta charset="bogus" content="text/html; charset=koi8-r" http-equiv="content-type">', None),
    (b'<meta charset="utf-8"', None),  # never closed
    (b"", None),
    (b"no tags at all", None),
    (b"<", None),
    (b"<meta", None),
    (b'<p>a</p><meta charset="utf-8">', "UTF-8"),
])
def test_prescan_cases(data, expected):
    assert _scan(data) == expected


def test_prescan_records_where_and_how():
    data = b'<!DOCTYPE html>\n<head><meta charset="UTF-8">'
    found = te.prescan(data)
    assert (found.start, data[found.end:found.end + 1], found.label, found.form) == (
        data.index(b"<meta"), b">", "utf-8", "charset")
    found = te.prescan(b'<meta http-equiv="content-type" content="text/html; charset=UTF8">')
    assert (found.encoding, found.label, found.form) == ("UTF-8", "utf8", "content")


def test_prescan_stops_at_1024_bytes():
    pad = b"<!--" + b"x" * 1000 + b"-->"
    assert _scan(pad + META) is None
    assert _scan(pad + META, None) == "UTF-8"
    straddle = b"x" * (1024 - 10) + META
    assert _scan(straddle) is None
    assert te.prescan(straddle, None).start < 1024


@pytest.mark.parametrize("value,expected", [
    ("text/html; charset=utf-8", "UTF-8"), ("charset = utf-8", "UTF-8"), ("x;charset=koi8-r;y", "KOI8-R"),
    ('charset="koi8-r"', "KOI8-R"), ("charset='koi8-r' x", "KOI8-R"), ('charset="koi8-r', None),
    ("charset=", None), ("charset", None), ("charsetcharset=koi8-r", "KOI8-R"), ("CHARSET=KOI8-R", "KOI8-R"),
    ("charset x=koi8-r", None), ("charset=utf-9", None), ("", None),
])
def test_extract_from_content(value, expected):
    assert te.extract_from_content(value)[0] == expected


def test_prescan_odd_bytes_never_crash():
    rng = random.Random(293)
    pieces = [b"<", b">", b"<!--", b"-->", b"<meta", b" ", b"/", b"=", b'"', b"'", b"charset", b"http-equiv",
              b"content-type", b"content", b"utf-8", b"koi8-r", b"\x00", b"\xff", b"a", b"<!", b"<?", b"</"]
    start = time.monotonic()
    for _ in range(3000):
        data = b"".join(rng.choice(pieces) for _ in range(rng.randrange(0, 60)))
        te.prescan(data)
        te.prescan(data, None)
        te.page_problems(data)
    assert time.monotonic() - start < 20


def test_prescan_is_fast_on_a_big_file():
    data = b"<p a=b>" * 300_000
    start = time.monotonic()
    assert te.prescan(data, None) is None
    assert time.monotonic() - start < 10


# ------------------------------------------------------------------ pages

def test_good_page_has_no_problems():
    assert te.page_problems(_page()) == ([], [])


def test_http_equiv_form_alone_is_fine():
    head = b'<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
    assert te.page_problems(_page(head))[0] == []


@pytest.mark.parametrize("head,words", [
    (b'<meta charset="utf8">', "one plain"),
    (b'<meta charset=" utf-8 ">', "one plain"),
    (b'<meta charset="UTF-8">', None),  # case doesn't matter
    (b'<meta charset="latin1">', "declares 'latin1'"),
    (b'<meta charset="utf-9">', "has no <meta charset"),
    (b"", "has no <meta charset"),
    (b'<meta http-equiv="Content-Type" content="text/html; charset=utf8">', "the one form allowed"),
    (b'<meta http-equiv="Content-Type" content="text/html">' + META, "the one form allowed"),
    (b'<meta http-equiv="Content-Type" content="text/html; charset=utf-8; x=y">', "the one form allowed"),
    (b'<meta http-equiv="Content-Type" content="text/html; charset=utf-8;">', "the one form allowed"),
    (META + META, "2 times"),
    (META + b'<meta http-equiv="Content-Type" content="text/html; charset=utf-8">', "2 times"),
])
def test_page_declarations(head, words):
    problems, _ = te.page_problems(_page(head))
    if words is None:
        assert problems == []
    else:
        assert any(words in p for p in problems), problems


def test_meta_inside_text_only_elements_isnt_a_second_declaration():
    body = b'<textarea><meta charset="utf-8"></textarea><title><meta charset="utf-8"></title>' \
           b'<script>"<meta charset=utf-8>"</script><!-- <meta charset="utf-8"> -->'
    assert te.page_problems(_page(body=body))[0] == []


def test_declarations_reader_skips_text_only_contents_itself():
    """Python 3.11.18 and 3.13 already read these elements' contents as text, but older 3.11
    releases handed the tags inside over; the reader skips them itself, whichever Python runs."""
    for tag in ("textarea", "title", "xmp", "iframe", "noembed", "noframes", "script", "style"):
        p = te._Declarations()
        p.handle_starttag(tag, [])
        p.handle_starttag("meta", [("charset", "koi8-r")])
        p.handle_starttag("script", [("charset", "koi8-r")])
        p.handle_endtag(tag)
        p.handle_starttag("meta", [("charset", "utf-8")])
        assert [a for _, a in p.metas] == [{"charset": "utf-8"}] and p.script_charsets == [], tag
    p = te._Declarations()
    p.handle_starttag("svg", [])
    p.handle_starttag("title", [])
    p.handle_starttag("meta", [("charset", "utf-8")])
    assert len(p.metas) == 1  # inside <svg>, <title> is an ordinary element


def test_meta_after_inline_svg_title_is_counted():
    body = b'<svg><title>x</title></svg><meta charset="utf-8">'
    problems, _ = te.page_problems(_page(body=body))
    assert any("2 times" in p for p in problems), problems


def test_meta_past_1024_named_with_its_byte():
    head = b"<style>" + b"p{}" * 400 + b"</style>" + META
    problems, _ = te.page_problems(_page(head))
    assert any("starts at byte" in p and "past the first 1024 bytes a browser looks in" in p
               for p in problems), problems


def test_meta_straddling_1024_named():
    lead = b"<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n"
    head = b"<!--" + b"x" * (1024 - len(lead) - 4 - 3 - 10) + b"-->" + META
    problems, _ = te.page_problems(_page(head))
    assert any("but ends at byte" in p for p in problems), problems


def test_utf8_bom_page_is_a_note():
    problems, notes = te.page_problems(te.BOM_UTF8 + _page())
    assert problems == [] and any("byte-order mark" in n for n in notes)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_utf16_page_fails(encoding):
    data = _page().decode("utf-8").encode(encoding)
    if encoding == "utf-16-be":
        data = b"\xfe\xff" + data
    problems, _ = te.page_problems(data)
    assert len(problems) == 1 and "UTF-16" in problems[0]


@pytest.mark.parametrize("value,fails", [("iso-8859-1", True), ("windows-1252", True), ("bogus", True),
                                         ("utf-8", False), ("UTF8", False)])
def test_script_charset(value, fails):
    body = f'<script src="/a.js" charset="{value}"></script>'.encode()
    problems, notes = te.page_problems(_page(body=body))
    if fails:
        assert any("<script charset" in p for p in problems), problems
    else:
        assert problems == [] and any("obsolete" in n for n in notes)


def test_script_charset_inside_textarea_ignored():
    body = b'<textarea><script charset="koi8-r"></script></textarea>'
    assert te.page_problems(_page(body=body))[0] == []


# ------------------------------------------------------------------ UTF-8 itself

@pytest.mark.parametrize("bad,label", [
    (b"\x92", "Windows-1252 curly quote"), (b"\xe9", "Latin-1 e acute"), (b"\xc0\xaf", "overlong slash"),
    (b"\xed\xa0\x80", "surrogate"), (b"\x80", "lone continuation"), (b"\xf8\x88\x80\x80\x80", "5-byte form"),
    (b"\xf4\x90\x80\x80", "past U+10FFFF"), (b"\xe2\x82", "cut off"), (b"\xff", "never valid"),
])
def test_bad_utf8_found(bad, label):
    count, spots = te.bad_utf8(b"ok\nab" + bad + b"cd")
    assert count >= 1 and spots[0].startswith("line 2 column 3: byte"), (label, spots)


def test_bad_utf8_names_windows_1252_guess():
    _count, spots = te.bad_utf8(b"it\x92s")
    assert "'\u2019' in Windows-1252" in spots[0]


def test_bad_utf8_counts_all_but_names_three():
    count, spots = te.bad_utf8(b"\xff a \xff b \xff c \xff d \xff")
    assert count == 5 and len(spots) == te.MAX_SPOTS
    problems, _ = te.page_problems(_page(body=b"\xff a \xff b \xff c \xff d \xff"))
    assert any("and 2 more" in p for p in problems), problems


def test_bad_utf8_at_end_of_file():
    count, spots = te.bad_utf8(b"abc\xe2\x82")
    assert count == 1 and "E2 82" in spots[0]


def test_good_utf8_everywhere():
    text = "plain, caf\u00e9, \u2014, \u2019, \U0001f6a4, \u4e2d\u6587"
    assert te.bad_utf8(text.encode()) == (0, [])


def test_bad_utf8_is_one_pass():
    data = b"\xff" * 2_000_000
    start = time.monotonic()
    count, spots = te.bad_utf8(data)
    assert count == 2_000_000 and len(spots) == 3
    assert time.monotonic() - start < 10


def test_bad_utf8_leaves_no_state_behind():
    te.bad_utf8(b"\xff\xff")
    assert te.bad_utf8(b"fine") == (0, [])


def test_replacement_character_counted():
    problems, _ = te.page_problems(_page(body="a\ufffd b\ufffd".encode()))
    assert any("U+FFFD" in p and "and 1 more places" in p for p in problems), problems


# ------------------------------------------------------------------ other text files

@pytest.mark.parametrize("css,words", [
    (b'@charset "utf-8";\np{}', None),
    (b"p{content:'\xe2\x80\x94'}", None),
    (b'/* no @charset here */ p{}', None),
    (b'@charset "UTF-8";\np{}', "one plain way"),
    (b'@charset "iso-8859-1";\np{}', 'starts @charset "iso-8859-1"'),
    (b'@charset "bogus";\np{}', 'starts @charset "bogus"'),
    (b"@charset 'utf-8';\np{}", "isn't the exact"),
    (b'@CHARSET "utf-8";\np{}', "isn't the exact"),
    (b'@charset  "utf-8";\np{}', "isn't the exact"),
    (b'\n@charset "utf-8";\np{}', "isn't the exact"),
    (b'p{}\n@charset "utf-8";', "isn't the exact"),
    (b'@charset "utf-8";\n@charset "utf-8";', "isn't the exact"),
])
def test_css_charset(css, words):
    problems, _ = te.text_problems("assets/x.css", css)
    if words is None:
        assert problems == []
    else:
        assert any(words in p for p in problems), problems


@pytest.mark.parametrize("xml,fails", [
    (b'<?xml version="1.0" encoding="UTF-8"?><svg/>', False),
    (b"<?xml version='1.0' encoding='utf-8'?><svg/>", False),
    (b'<?xml version="1.0"?><svg/>', False),
    (b"<svg/>", False),
    (b'<?xml version="1.0" encoding="ISO-8859-1"?><svg/>', True),
    (b"<?xml version='1.0' encoding='windows-1252' standalone='yes'?><svg/>", True),
    (b'<?xml version="1.0" encoding="UTF8"?><svg/>', True),
    (b'<?xml version="1.0" encoding="UTF-16"?><svg/>', True),
])
def test_xml_encoding(xml, fails):
    for rel in ("assets/x.svg", "sitemap.xml"):
        problems, _ = te.text_problems(rel, xml)
        assert bool(problems) is fails, (rel, problems)


@pytest.mark.parametrize("rel", ["reports/index.json", "site.webmanifest", "kaggle/n.ipynb", "a.js.map"])
def test_json_bom_fails(rel):
    problems, _ = te.text_problems(rel, te.BOM_UTF8 + b'{"a": 1}')
    assert any("RFC 8259" in p for p in problems), problems


@pytest.mark.parametrize("rel", ["assets/nav.js", "robots.txt", "README.md", "assets/site.css"])
def test_other_bom_is_a_note(rel):
    problems, notes = te.text_problems(rel, te.BOM_UTF8 + b"x")
    assert problems == [] and notes


@pytest.mark.parametrize("rel", ["assets/nav.js", "robots.txt", "favicon.svg", "reports/index.json"])
def test_utf16_text_file_fails(rel):
    problems, _ = te.text_problems(rel, "x".encode("utf-16"))
    assert len(problems) == 1 and "UTF-16" in problems[0]


def test_bad_bytes_in_each_kind():
    for rel in ("a.js", "a.css", "a.json", "a.svg", "a.xml", "a.txt", "a.md", "a.mjs", "a.webmanifest"):
        problems, _ = te.text_problems(rel, b"ok \xe9")
        assert any("isn't UTF-8" in p for p in problems), rel


# ------------------------------------------------------------------ Content-Type headers

@pytest.mark.parametrize("value,fails", [
    ("text/html; charset=utf-8", False), ("text/html; charset=UTF-8", False), ('text/html; charset="utf-8"', False),
    ("text/html", False), ("text/css;charset=utf8", False), ("text/html; q=1; charset=iso-8859-1", True),
    ("text/html; charset=iso-8859-1", True), ("text/html; CHARSET=windows-1252", True),
    ("text/html; charset=bogus", True),
])
def test_content_type(value, fails):
    assert bool(te.content_type_problems("_headers for /*", value)) is fails


def test_check_reads_headers_and_toml(tmp_path):
    (tmp_path / "a.html").write_bytes(_page())
    rules = {"/*": {"content-type": ("Content-Type", "text/html; charset=latin1")}}
    toml = [{"for": "/x", "values": {"content-type": ["text/plain; charset=koi8-r", "text/plain"]}},
            "junk", {"for": "/y", "values": "junk"}]
    lines = te.check(tmp_path, [], rules, toml)
    fails = [d for s, d in lines if s == "fail"]
    assert len(fails) == 2 and any("_headers for /*" in d for d in fails) and \
        any("netlify.toml [[headers]] #1 (for '/x')" in d for d in fails), fails
    assert not any(s == "pass" for s, _ in lines)


def test_check_skips_too_big_files(tmp_path, monkeypatch):
    (tmp_path / "a.html").write_bytes(_page())
    monkeypatch.setattr(te, "MAX_BYTES", 10)
    lines = te.check(tmp_path, [])
    assert any(s == "fail" and "not read" in d for s, d in lines), lines


def test_check_names_notes_without_failing(tmp_path):
    (tmp_path / "a.html").write_bytes(te.BOM_UTF8 + _page())
    lines = te.check(tmp_path, [])
    assert any(s == "note" for s, _ in lines) and any(s == "pass" for s, _ in lines)


def test_standard_library_only():
    import ast
    tree = ast.parse((PROTO / "app" / "text_encoding.py").read_text())
    tops = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            tops.add((node.module or "").split(".")[0])
    assert tops <= {"__future__", "app", "argparse", "codecs", "re", "threading", "dataclasses", "html",
                    "pathlib", "typing"}, tops
