"""Tests for `aria-v3`: numbers that must agree (a slider's value inside its range, an item
inside its set), checked against what Chromium really hands a screen reader, and `a11y_check`
failing a page whose numbers can't all be true."""
from __future__ import annotations

import json
import random
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RECORDED = json.loads(Path(__file__).with_name("aria_range_chromium.json").read_text("utf-8"))
sys.path.insert(0, str(Path(__file__).parent))
import make_aria_range_chromium as mk  # noqa: E402


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body><div>{html}</div></body></html>").root.walk())[1:]


def _el(html: str, eid: str = "x"):
    return next(n for n in _nodes(html) if n.get("id") == eid)


def _range(html: str, eid: str = "x") -> list[str]:
    return ar.range_problems(_el(html, eid))


def _aria(root: Path, page: str = "mine.html", status: str = "fail", result: dict | None = None) -> list[str]:
    result = result or ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == status and c["name"] == "aria" and c["page"] == page]


# ------------------------------------------------------------------ the real site

def test_every_real_page_has_no_number_problem():
    pages = list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        assert [x for n in nodes for x in ar.range_problems(n)] == [], p.name


def test_real_site_still_passes():
    result = ac.check_site(REPO)
    assert result["ok"]
    assert not [c for c in result["checks"] if c["name"] == "aria" and c["status"] == "fail"]


# ------------------------------------------------------------------ breaks on a copy of the site

BREAKS = {
    "slider above its max": ('<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="0" '
                             'aria-valuemax="10" aria-valuenow="50"></div>',
                             "aria-valuenow=50 is above the highest value, aria-valuemax=10; Chromium hands screen readers 10"),
    "slider below its min": ('<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="20" '
                             'aria-valuemax="80" aria-valuenow="5"></div>',
                             "aria-valuenow=5 is below the lowest value, aria-valuemin=20"),
    "progress past 100": ('<div role="progressbar" aria-label="Sync" aria-valuenow="150"></div>',
                          "above the highest value, 100 (role \"progressbar\"'s default, since there's no aria-valuemax)"),
    "negative progress": ('<div role="progressbar" aria-label="Sync" aria-valuenow="-3"></div>',
                          "below the lowest value, 0 (role \"progressbar\"'s default"),
    "max below min": ('<div role="progressbar" aria-label="Sync" aria-valuemin="10" aria-valuemax="0" '
                      'aria-valuenow="5"></div>',
                      "the highest value, aria-valuemax=0, is below the lowest, aria-valuemin=10"),
    "min above the default max": ('<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="200" '
                                  'aria-valuenow="150"></div>',
                                  "the highest value, 100 (role \"slider\"'s default, since there's no aria-valuemax)"),
    "meter over": ('<div role="meter" aria-label="Heat" aria-valuemin="0" aria-valuemax="90" aria-valuenow="95"></div>',
                   'role="meter": aria-valuenow=95 is above'),
    "spinbutton under": ('<div role="spinbutton" tabindex="0" aria-label="Cards" aria-valuemin="1" '
                         'aria-valuemax="2" aria-valuenow="0"></div>', 'role="spinbutton": aria-valuenow=0 is below'),
    "scrollbar over": ('<div id="sx"></div><div role="scrollbar" aria-controls="sx" aria-valuenow="101"></div>',
                       'role="scrollbar": aria-valuenow=101 is above'),
    "item 7 of 3": ('<div role="list"><div role="listitem" aria-posinset="7" aria-setsize="3">Rig</div></div>',
                    'aria-posinset=7 is past the end of a set of aria-setsize=3'),
    "item 1 of 0": ('<div role="list"><div role="listitem" aria-posinset="1" aria-setsize="0">Rig</div></div>',
                    'aria-posinset=1 is past the end of a set of aria-setsize=0'),
}
GOOD = [
    '<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="0" aria-valuemax="10" aria-valuenow="10"></div>',
    '<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="5" aria-valuemax="5" aria-valuenow="5"></div>',
    '<div role="progressbar" aria-label="Sync" aria-valuenow="100"></div>',
    '<div role="progressbar" aria-label="Sync" aria-valuenow="0"></div>',
    '<div role="progressbar" aria-label="Sync"></div>',  # no number: "still working"
    '<div role="meter" aria-label="Heat" aria-valuemin="-10" aria-valuemax="-1" aria-valuenow="-5"></div>',
    '<div role="spinbutton" tabindex="0" aria-label="Cards" aria-valuenow="5000"></div>',  # open range
    '<div role="spinbutton" tabindex="0" aria-label="Cards" aria-valuemax="99" aria-valuenow="-5"></div>',
    '<div role="spinbutton" tabindex="0" aria-label="Cards" aria-valuemin="1000"></div>',
    '<div role="separator" aria-valuenow="150"></div>',  # nobody can focus it: no value at all
    '<div role="slider" tabindex="0" aria-label="Fan" aria-valuemin="0.5" aria-valuemax="0.75" aria-valuenow="0.6"></div>',
    '<div role="list"><div role="listitem" aria-posinset="3" aria-setsize="3">Rig</div></div>',
    '<div role="list"><div role="listitem" aria-posinset="70" aria-setsize="-1">Rig</div></div>',
    '<div role="list"><div role="listitem" aria-posinset="2">Rig</div></div>',
]


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("range") / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    assert ac.check_site(root)["ok"]  # the untouched copy passes first
    return root


def _with(site_copy: Path, snippet: str, page: str = "mine.html"):
    p = site_copy / page
    original = p.read_text("utf-8")
    assert original.count('<main id="main">') == 1
    p.write_text(original.replace('<main id="main">', '<main id="main">' + snippet, 1), "utf-8")
    return p, original


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_each_break_fails_for_its_own_reason(site_copy, name):
    snippet, expect = BREAKS[name]
    p, original = _with(site_copy, snippet)
    try:
        result = ac.check_site(site_copy)
        fails = _aria(site_copy, result=result)
        assert any(expect in f for f in fails), (name, fails)
        assert len(fails) == 1, fails  # the number, and nothing else, is what's wrong
        assert not result["ok"]
    finally:
        p.write_text(original, "utf-8")


@pytest.mark.parametrize("i", range(len(GOOD)))
def test_good_numbers_pass(site_copy, i):
    p, original = _with(site_copy, GOOD[i])
    try:
        result = ac.check_site(site_copy)
        assert _aria(site_copy, result=result) == [], GOOD[i]
        assert result["ok"]
    finally:
        p.write_text(original, "utf-8")


def test_a_break_on_the_owner_page_is_a_note(site_copy):
    p = site_copy / "index.html"
    original = p.read_text("utf-8")
    try:
        p.write_text(original.replace("<main", BREAKS["progress past 100"][0] + "<main", 1), "utf-8")
        result = ac.check_site(site_copy)
        assert result["ok"]
        assert any("aria-valuenow=150 is above" in d for d in _aria(site_copy, "index.html", "note", result))
    finally:
        p.write_text(original, "utf-8")


def test_command_exit_codes(tmp_path):
    good, bad = tmp_path / "good.html", tmp_path / "bad.html"
    good.write_text(GOOD[0], "utf-8")
    bad.write_text(BREAKS["slider above its max"][0], "utf-8")
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.aria_check", *a], cwd=PROTO,
                                    capture_output=True, text=True, timeout=60)
    assert run(str(good)).returncode == 0
    r = run(str(good), str(bad))
    assert r.returncode == 1 and "aria-valuenow=50 is above" in r.stdout
    assert "aria-v3" in run("--help").stdout


# ------------------------------------------------------------------ recorded Chromium answers

def _f32(x: float) -> float:
    return struct.unpack("f", struct.pack("f", x))[0]  # Chromium keeps these numbers as floats


def _clean(case: dict) -> bool:
    return all(v.strip() and ar.check_value(k, v) is None for k, v in case["attrs"].items())


def _changed(case: dict, el) -> bool:
    """Chromium hands a screen reader a different number from the one the page wrote."""
    now, got = ar._number(el, "aria-valuenow"), case["chromium"]["value"]
    return now is not None and got is not None and abs(got - _f32(now)) > 1e-6 * max(1.0, abs(now))


def _backwards(case: dict) -> bool:
    """Chromium's range runs backwards. A spinbutton with one bound reports 0 for the other
    but doesn't use it (its range stays open there), so that 0 isn't counted."""
    ch, a = case["chromium"], case["attrs"]
    if ch["valuemin"] is None or ch["valuemax"] is None:
        return False
    if case["role"] == "spinbutton" and not (_clean_one(a, "aria-valuemin") and _clean_one(a, "aria-valuemax")):
        return False
    return ch["valuemin"] > ch["valuemax"]


def _clean_one(attrs: dict, name: str) -> bool:
    v = attrs.get(name)
    return v is not None and bool(v.strip()) and ar.check_value(name, v) is None


def test_recorded_cases_are_exactly_what_the_generator_writes():
    assert [c["html"] for c in RECORDED["cases"]] == [mk.html(c) for c in mk.cases()]
    assert RECORDED["seed"] == mk.SEED and RECORDED["hand"] == len(mk.HAND)
    assert RECORDED["chromium"].startswith("159.") and RECORDED["axe_core"] == "4.14.1"
    assert len(RECORDED["cases"]) == len(mk.HAND) + mk.GENERATED >= 2400
    assert all(c["chromium"]["role"] == c["role"] for c in RECORDED["cases"])


def test_generator_is_deterministic():
    assert mk.generated() == mk.generated()
    assert len({mk.html(c) for c in mk.cases()}) > 1500


def test_fails_exactly_what_chromium_changes_or_runs_backwards():
    both = {"changed": 0, "backwards": 0, "passed": 0}
    for c in RECORDED["cases"]:
        if not _clean(c):
            continue
        el = _el(c["html"], c["id"])
        mine = bool(ar.range_problems(el))
        truth = _changed(c, el) or _backwards(c)
        assert mine == truth, (c["html"], c["chromium"], ar.range_problems(el))
        both["changed" if _changed(c, el) else "backwards" if truth else "passed"] += 1
    assert both["changed"] > 500 and both["backwards"] > 150 and both["passed"] > 800, both


def test_every_number_chromium_changes_fails_somewhere():
    """Values that aren't clean numbers (`" 5"`, `1e3`) Chromium may still read; `aria-v1`
    already fails every one of those, so nothing Chromium changes gets through."""
    changed = 0
    for c in RECORDED["cases"]:
        el = _el(c["html"], c["id"])
        if _changed(c, el) or (c["chromium"]["value"] is not None and not _clean(c)):
            changed += 1
            assert ar.range_problems(el) or ar.check_element(el), c["html"]
    assert changed > 600


def test_axe_core_misses_every_one():
    """axe-core has no rule for this: a page can pass axe-core and still say 50 of 10."""
    missed = 0
    for c in RECORDED["cases"]:
        el = _el(c["html"], c["id"])
        if _clean(c) and ar.range_problems(el) and not ar.check_element(el):
            missed += 1
            assert c["axe"] == [], (c["html"], c["axe"])
    assert missed > 600


def test_defaults_are_the_ones_chromium_uses():
    seen = set()
    for c in RECORDED["cases"]:
        a, ch = c["attrs"], c["chromium"]
        if "aria-valuemin" in a or "aria-valuemax" in a or ch["value"] is None:
            continue
        lo, hi = ar.RANGE_DEFAULTS[c["role"]]
        if lo is None:  # spinbutton: open range, the number is never changed
            assert c["role"] == "spinbutton"
            if _clean(c) and "aria-valuenow" in a:
                assert not _changed(c, _el(c["html"], c["id"])), c["html"]
        else:
            assert (ch["valuemin"], ch["valuemax"]) == (lo, hi), c["html"]
        seen.add(c["role"])
    assert seen == set(ar.RANGE_DEFAULTS)


def test_a_separator_nobody_can_focus_has_no_value():
    cases = [c for c in RECORDED["cases"] if c["role"] == "separator" and not c["focusable"]]
    assert len(cases) > 50
    assert all(c["chromium"]["value"] is None for c in cases)
    assert all(ar.range_problems(_el(c["html"], c["id"])) == [] for c in cases)


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("html,bad", [
    ('<div id="x" role="SLIDER" tabindex="0" aria-valuenow="150"></div>', True),  # role in capitals
    ('<div id="x" role=" slider " tabindex="0" aria-valuenow="150"></div>', True),
    # aria-v10: Chromium 159 reads "slider" (the first word it knows) and hands screen readers 100
    ('<div id="x" role="slider button" tabindex="0" aria-valuenow="150"></div>', True),
    ('<div id="x" role="button slider" tabindex="0" aria-valuenow="150"></div>', False),
    ('<div id="x" role="sliderr" tabindex="0" aria-valuenow="150"></div>', False),
    ('<input id="x" type="range" role="slider" aria-valuenow="150">', False),  # native range
    ('<progress id="x" role="progressbar" aria-valuenow="150"></progress>', False),
    ('<meter id="x" role="meter" aria-valuenow="150"></meter>', False),
    ('<span id="x" role="progressbar" aria-valuenow="150"></span>', True),
    ('<div id="x" role="separator" tabindex="-1" aria-valuenow="150"></div>', True),  # focusable
    ('<div id="x" role="button" aria-valuenow="150"></div>', False),  # aria-v1's job: unsupported
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="abc"></div>', False),  # aria-v1's job
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="1e3"></div>', False),
    ('<div id="x" role="slider" tabindex="0" aria-valuenow=""></div>', False),
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="100.0"></div>', False),
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="100.0001"></div>', True),
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="-0"></div>', False),
    ('<div id="x" role="slider" tabindex="0" aria-valuenow="+.5"></div>', False),
    ('<div id="x" role="slider" tabindex="0" aria-valuemin="abc" aria-valuenow="-1"></div>', True),  # default min
    ('<div id="x" role="slider" tabindex="0" aria-valuemax="abc" aria-valuemin="200"></div>', True),
    ('<div id="x" role="spinbutton" tabindex="0" aria-valuemin="5" aria-valuemax="1"></div>', True),
    ('<div id="x" role="spinbutton" tabindex="0" aria-valuemax="-5"></div>', False),
    ('<div id="x" aria-posinset="4" aria-setsize="3"></div>', True),  # whatever the role
    ('<div id="x" aria-posinset="3" aria-setsize="-1"></div>', False),
    ('<div id="x" aria-posinset="0" aria-setsize="3"></div>', False),  # aria-v1's job: below 1
    ('<div id="x" aria-posinset="4" aria-setsize="x"></div>', False),
    ('<div id="x" aria-setsize="3"></div>', False),
])
def test_one_element(html, bad):
    assert bool(_range(html)) is bad, (html, _range(html))


def test_backwards_range_is_said_once():
    got = _range('<div id="x" role="slider" tabindex="0" aria-valuemin="10" aria-valuemax="0" aria-valuenow="50"></div>')
    assert len(got) == 1 and "no value can fit" in got[0]


def test_both_problems_on_one_element():
    got = _range('<div id="x" role="slider" tabindex="0" aria-valuenow="150" aria-posinset="9" aria-setsize="2"></div>')
    assert len(got) == 2


def test_numbers_are_written_plainly():
    assert ar._shown(5.0) == "5" and ar._shown(-0.0) == "0" and ar._shown(0.25) == "0.25"
    assert ar._shown(float("inf")) == "inf" and ar._shown(1e20) == "1e+20"


def test_huge_numbers_dont_crash():
    nine = "9" * 400  # float() makes this infinity
    got = _range(f'<div id="x" role="slider" tabindex="0" aria-valuenow="{nine}"></div>')
    assert got and "inf" in got[0]
    assert _range(f'<div id="x" role="slider" tabindex="0" aria-valuemax="{nine}" aria-valuenow="{nine}"></div>') == []
    assert _range(f'<div id="x" aria-posinset="{nine}" aria-setsize="3"></div>')


def test_odd_strings_never_crash():
    rng = random.Random(7)
    chars = "0123456789+-.eE ,x\t"
    names = ["aria-valuemin", "aria-valuemax", "aria-valuenow", "aria-posinset", "aria-setsize"]
    for _ in range(2000):
        attrs = " ".join(f'{n}="{"".join(rng.choice(chars) for _ in range(rng.randint(0, 6)))}"'
                         for n in names if rng.random() < 0.7)
        role = rng.choice(list(ar.RANGE_DEFAULTS) + ["listitem", "none"])
        ar.range_problems(_el(f'<div id="x" role="{role}" tabindex="0" {attrs}></div>'))


def test_fast_on_many_elements():
    html = "".join(f'<div role="progressbar" aria-label="p{i}" aria-valuenow="{i % 150}"></div>' for i in range(20000))
    nodes = _nodes(html)
    t = time.monotonic()
    got = [p for n in nodes for p in ar.range_problems(n)]
    assert time.monotonic() - t < 10
    assert len(got) == sum(1 for i in range(20000) if i % 150 > 100)


def test_checked_with_the_rest_of_aria():
    nodes = _nodes('<div role="slider" tabindex="0" aria-label="Fan" aria-valuenow="150"></div>')
    got = ar.check_nodes(nodes)
    assert len(got) == 1 and got[0].startswith("<div>: role=\"slider\": aria-valuenow=150")
