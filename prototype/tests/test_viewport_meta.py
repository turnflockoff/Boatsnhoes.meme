"""Tests for `viewport-v1`: the viewport tag read the way a phone browser reads it, and
`a11y_check` failing any page whose viewport stops people zooming in (WCAG 1.4.4)."""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, viewport_meta as vm

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RECORDED = json.loads((Path(__file__).with_name("viewport_chromium.json")).read_text("utf-8"))
GOOD = '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _zoom_fails(root: Path, page: str = "mine.html") -> list[str]:
    result = ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == "fail" and c["name"] == "zoom" and c["detail"].startswith(page + ":")]


def _chromium_blocks(top: float, bottom: float) -> bool:
    """Chromium's answer: it can't reach 2x, or can't zoom at all (top and bottom the same)."""
    return top < 2 or abs(top - bottom) < 1e-3


# ------------------------------------------------------------------ the real site

def test_real_site_viewports_pass():
    result = ac.check_site(REPO)
    assert not [c for c in result["checks"] if c["name"] == "zoom"]
    assert result["ok"]


def test_every_real_page_has_exactly_one_good_viewport():
    pages = [p for p in REPO.glob("*.html")] + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        doc = ac.parse_html(p.read_text("utf-8"))
        contents = [n.get("content") for n in doc.root.walk()
                    if n.tag == "meta" and vm.is_viewport_name(n.get("name"))]
        assert len(contents) == 1, p.name
        vp = vm.read(contents[0])
        assert not vp.blocks_zoom and not vp.semicolon, p.name
        assert vm.check_page(contents) == [], p.name


# ------------------------------------------------------------------ the breaks found on 0.5.293

BREAKS = {
    "semicolons": '<meta name="viewport" content="width=device-width; initial-scale=1; maximum-scale=1">',
    "newline": '<meta name="viewport" content="width=device-width, initial-scale=1,\nmaximum-scale=1">',
    "tab": '<meta name="viewport" content="width=device-width,\tmaximum-scale=1">',
    "typo after number": '<meta name="viewport" content="width=device-width, maximum-scale=1.0x">',
    "maximum-scale=no": '<meta name="viewport" content="width=device-width, maximum-scale=no">',
    "maximum-scale=one": '<meta name="viewport" content="width=device-width, maximum-scale=one">',
    "user-scalable=false": '<meta name="viewport" content="width=device-width, user-scalable=false">',
    "second tag": GOOD + '\n<meta name="viewport" content="maximum-scale=1">',
    "minimum-scale=5": '<meta name="viewport" content="width=device-width, minimum-scale=5">',
    "spaces around =": '<meta name="viewport" content="width=device-width, maximum-scale = 1">',
}
WHY = {
    "semicolons": "uses ';'", "newline": "maximum-scale 1,", "tab": "maximum-scale 1,",
    "typo after number": "maximum-scale 1,", "maximum-scale=no": "maximum-scale 0,",
    "maximum-scale=one": "maximum-scale 0,", "user-scalable=false": "user-scalable is off",
    "second tag": "2 viewport tags", "minimum-scale=5": "pins the zoom",
    "spaces around =": "maximum-scale 1,",
}


def test_copy_of_site_passes_before_any_break(tmp_path):
    root = _copy_site(tmp_path)
    assert GOOD in (root / "mine.html").read_text("utf-8")
    assert _zoom_fails(root) == []
    assert ac.check_site(root)["ok"]


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_each_break_fails_by_name(tmp_path, name):
    root = _copy_site(tmp_path)
    p = root / "mine.html"
    p.write_text(p.read_text("utf-8").replace(GOOD, BREAKS[name], 1), "utf-8")
    found = _zoom_fails(root)
    assert found, name
    assert any(WHY[name] in f for f in found), (name, found)
    assert not ac.check_site(root)["ok"]


def test_break_on_the_owner_page_is_a_note_not_a_failure(tmp_path):
    root = _copy_site(tmp_path)
    p = root / "index.html"
    html = p.read_text("utf-8")
    tag = next(t for t in ['<meta name="viewport" content="width=device-width,initial-scale=1">']
               if t in html)
    p.write_text(html.replace(tag, BREAKS["semicolons"], 1), "utf-8")
    result = ac.check_site(root)
    notes = [c for c in result["checks"] if c["name"] == "zoom" and c["detail"].startswith("index.html:")]
    assert notes and all(c["status"] == "note" for c in notes)


def test_breaks_also_fail_the_command(tmp_path):
    root = _copy_site(tmp_path)
    p = root / "mine.html"
    p.write_text(p.read_text("utf-8").replace(GOOD, BREAKS["user-scalable=false"], 1), "utf-8")
    r = subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(root)], cwd=PROTO,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 1
    assert "user-scalable is off" in r.stdout


# ------------------------------------------------------------------ Chromium's own answers

def test_recorded_answers_are_what_they_say():
    assert RECORDED["chromium"].startswith("159.")
    assert len(RECORDED["rows"]) == 2038
    assert RECORDED["viewport"] == [390, 800]


def test_never_passes_a_tag_chromium_wont_zoom():
    looser = []
    for contents, _first, top, bottom in RECORDED["rows"]:
        if not contents:
            continue
        if _chromium_blocks(top, bottom) and not vm.read(contents[-1]).blocks_zoom:
            looser.append(contents)
    assert looser == []


def test_refuses_only_what_chromium_refuses_or_a_minimum_scale_over_one():
    """Every 'stricter than Chromium' answer has the one reason the rule gives for it."""
    for contents, _first, top, bottom in RECORDED["rows"]:
        if not contents:
            continue
        vp = vm.read(contents[-1])
        if vp.blocks_zoom and not _chromium_blocks(top, bottom):
            assert vp.user_scalable and (vp.max_scale is None or vp.max_scale >= 2), contents
            assert vp.min_scale is not None and 1 < vp.min_scale < 5, contents


def test_top_zoom_read_exactly_where_nothing_else_moves_it():
    checked = 0
    for contents, _first, top, bottom in RECORDED["rows"]:
        if len(contents) != 1:
            continue
        vp = vm.read(contents[0])
        if not vp.user_scalable or vp.min_scale is not None or vp.initial_scale is not None:
            continue
        sizes = [(k, v) for k, v in vm.pairs(contents[0]) if k in ("width", "height")]
        if sizes != [("width", "device-width")]:  # other widths move Chromium's floor; not ours
            continue
        want = 5.0 if vp.max_scale is None else max(vp.max_scale, 0.25)
        assert abs(want - top) < 1e-3, (contents, vp.max_scale, top)
        checked += 1
    assert checked >= 100  # 112 in the recorded file


def test_two_tags_the_last_one_wins_in_chromium():
    rows = {tuple(r[0]): r for r in RECORDED["rows"] if len(r[0]) == 2}
    assert rows[("width=device-width", "maximum-scale=1")][2] == 1
    assert rows[("maximum-scale=1", "width=device-width")][2] == 5
    assert vm.check_page(["width=device-width", "maximum-scale=1"])[0].startswith("2 viewport tags")
    assert vm.check_page(["maximum-scale=1", "width=device-width"])[0].startswith("2 viewport tags")


def test_recorded_page_contents_are_the_cases_written():
    sys.path.insert(0, str(Path(__file__).parent))
    try:
        import make_viewport_chromium as mk
    finally:
        sys.path.pop(0)
    cases = mk.HAND + mk.tokens(294, 1000) + mk.mutations(2941, 1000)
    assert len(cases) == len(RECORDED["rows"])
    for case, row in zip(cases, RECORDED["rows"]):
        want = case if isinstance(case, list) else [case]
        # the HTML parser turns a lone CR into LF; nothing else changes on the way in
        assert row[0] == [w.replace("\r", "\n") for w in want]


# ------------------------------------------------------------------ the reader, piece by piece

@pytest.mark.parametrize("content,want", [
    ("width=device-width, initial-scale=1", [("width", "device-width"), ("initial-scale", "1")]),
    ("a=1;b=2", [("a", "1;b"), ("2", "")]),
    ("a = 1", [("a", "1")]),
    ("a=1\tb=2\nc=3\rd=4", [("a", "1"), ("b", "2"), ("c", "3"), ("d", "4")]),
    ("a,b=2", [("a", ""), ("b", "2")]),
    ("a b=2", [("a", "2")]),  # Chromium skips on to the "=", passing over " b"
    ("A=YES", [("a", "yes")]),
    ("a==1", [("a", "1")]),
    ("a=\fb", [("a", "\fb")]),
    ("", []),
    (" ,,= ", []),
    ("a=", [("a", "")]),
    ("\u0130=1", [("\u0130", "1")]),  # only ASCII letters are lowercased
])
def test_pairs(content, want):
    assert [p for p in vm.pairs(content) if p != ("", "")] == want


@pytest.mark.parametrize("value,want", [
    ("1", 1), ("1.0x", 1), (".5", .5), ("1.", 1), ("+1", 1), ("-1", -1), ("1e1", 10), ("1e", 1),
    ("1e+", 1), ("2e-1", .2), ("0x2", 0), ("one", 0), ("", 0), ("1,5", 1), ("1;", 1), ("e1", 0),
    ("-.5", -.5), ("1e999", float("inf")),
])
def test_number(value, want):
    assert vm.number(value) == want


@pytest.mark.parametrize("value,want", [
    ("yes", 1), ("no", 0), ("device-width", 10), ("device-height", 10), ("-1", None),
    ("-0", 0), ("20", 10), ("1.5", 1.5), ("junk", 0), ("1e999", 10),
])
def test_scale(value, want):
    assert vm.scale(value) == want


@pytest.mark.parametrize("value,want", [
    ("yes", True), ("no", False), ("device-width", True), ("device-height", True), ("1", True),
    ("2", True), ("-1", True), ("0.99", False), ("-0.5", False), ("false", False),
    ("none", False), ("", False), ("true", False), ("1x", True),
])
def test_user_zoom(value, want):
    assert vm.user_zoom(value) is want


def test_later_keys_win():
    assert vm.read("maximum-scale=1, maximum-scale=5").max_scale == 5
    assert vm.read("user-scalable=no, user-scalable=yes").user_scalable is True
    assert vm.read("user-scalable=yes, user-scalable=no").user_scalable is False


@pytest.mark.parametrize("name,want", [("viewport", True), ("Viewport", True), ("VIEWPORT", True),
                                        (" viewport", False), ("viewport ", False), ("", False),
                                        (None, False), ("view-port", False)])
def test_viewport_name(name, want):
    assert vm.is_viewport_name(name) is want


def test_check_page_messages():
    assert vm.check_page([]) == ["no viewport tag, so phones show a shrunken desktop page"]
    assert vm.check_page(["width=device-width, initial-scale=1"]) == []
    assert vm.check_page([None]) == []
    assert vm.check_page(["width=device-width, minimum-scale=1, maximum-scale=2"]) == []
    (msg,) = vm.check_page(["width=device-width,\n   maximum-scale=1"])
    assert "'width=device-width, maximum-scale=1'" in msg  # shown on one line


def test_a11y_check_reads_every_viewport_tag(tmp_path):
    head = ('<head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>T</title><link rel="stylesheet" href="/assets/site.css"></head>')
    body = ('<main id="main"><h1>T</h1><meta name="VIEWPORT" content="user-scalable=no"></main>')
    root = tmp_path / "site"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "site.css").write_text("body{background:#000;color:#fff}")
    (root / "p.html").write_text(f'<!DOCTYPE html><html lang="en">{head}<body>{body}</body></html>')
    details = [c["detail"] for c in ac.check_site(root, owner_pages=())["checks"]
               if c["status"] == "fail" and c["name"] == "zoom"]
    assert any("2 viewport tags" in d for d in details)
    assert any("user-scalable is off" in d for d in details)


# ------------------------------------------------------------------ robustness

def test_odd_strings_never_crash():
    r = random.Random(1)
    alpha = " ,;=\t\n\r\f\v\0.0123456789eE+-xnoyesmaximu-scalebdwth\u00a0\u0130\ud7ff"
    for _ in range(3000):
        s = "".join(r.choice(alpha) for _ in range(r.randint(0, 60)))
        vp = vm.read(s)
        assert isinstance(vp.blocks_zoom, bool)
        vm.check_page([s, s])


def test_fast_on_a_huge_tag():
    s = "maximum-scale=1, " * 60000 + "maximum-scale=5"
    t = time.perf_counter()
    vp = vm.read(s)
    assert time.perf_counter() - t < 5
    assert vp.max_scale == 5 and not vp.blocks_zoom


def test_standard_library_only():
    src = (PROTO / "app" / "viewport_meta.py").read_text("utf-8")
    imports = {line.split()[1].split(".")[0] for line in src.splitlines()
               if line.startswith(("import ", "from "))}
    assert imports <= {"__future__", "re", "dataclasses"}
