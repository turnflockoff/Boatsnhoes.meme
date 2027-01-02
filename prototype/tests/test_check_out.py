"""Where the checkers write their `--out` result (`out-file-v2`, code audit sixty-sixth pass).

Shown on 0.5.129 with real runs (docs/BUILD-LOG.md):

  * `a11y_check --out` and `site_check --out` used a plain `write_text`: an `--out` naming
    an existing file (the ledger, say) replaced it with JSON, exit 0;
  * an `--out` that was a link wrote the result into the file it pointed at;
  * a folder that didn't exist crashed with a traceback after the whole check had run
    (for `site_check live`, after every request to the site);
  * `ledger_copy compare --out` wrote through one fixed temporary name
    (`<out>.partial`), so it replaced whatever had that name, and then renamed it over
    the `--out` name even if a file had appeared there meanwhile;
  * `deps_check`, `vuln_check` and `workflow_check` refused an existing name, but a
    dangling link passed the first check (it was only refused after the check, with a
    raw errno line) and a write error mid-way left a short, broken JSON file behind.

Now all six check the name first (before any work) with `out_file.check_new` and write
with `out_file.write_new`: whole or not at all, never over or through anything. Each
checker's real work is replaced with a stub here so the tests are about `--out` only.
"""
from __future__ import annotations

import ast
import errno
import json
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from app import (
    a11y_check,
    deps_check,
    ledger_compare,
    ledger_copy,
    out_file,
    site_check,
    vuln_check,
    workflow_check,
)

PROTOTYPE = Path(__file__).resolve().parents[1]


class CheckRan(AssertionError):
    pass


def _stub(monkeypatch: pytest.MonkeyPatch, calls: list[str], *, refuse: bool = False
          ) -> None:
    """Replace each checker's real work with a tiny fixed result (or a tripwire)."""

    def result(name: str, extra: dict | None = None) -> Callable[..., dict]:
        def run(*_a, **_k) -> dict:
            if refuse:
                raise CheckRan(f"{name} ran although --out was refused")
            calls.append(name)
            return {"format": f"stub/{name}", "ok": True, "checks": [], "counts": {},
                    "problems": [], **(extra or {})}
        return run

    monkeypatch.setattr(a11y_check, "check_site", result("a11y"))
    monkeypatch.setattr(site_check, "static_check", result("site"))
    monkeypatch.setattr(deps_check, "load_licenses", lambda _p: {})
    monkeypatch.setattr(deps_check, "check_installed", result("deps"))
    monkeypatch.setattr(vuln_check, "load_exceptions", lambda _p: {})
    monkeypatch.setattr(vuln_check, "check_vulns", result(
        "vuln", {"packages_checked": 0, "packages": 0, "checked_on": "2026-12-05",
                 "findings": []}))
    monkeypatch.setattr(workflow_check, "load_workflows", lambda _d: {})
    monkeypatch.setattr(workflow_check, "check_workflows", result("workflow"))
    copy = {"file": "c.sqlite3", "until": 1, "sha256": "0" * 64}
    monkeypatch.setattr(ledger_compare, "compare_copies", result(
        "compare", {"older": copy, "newer": copy, "problem_count": 0, "note": "stub",
                    "compared": {"jobs": 0, "results": 0, "rigs": 0, "events": 0}}))


def _run(tool: str, out: Path) -> int:
    if tool == "a11y":
        return a11y_check.main(["--out", str(out)])
    if tool == "site":
        return site_check.main(["static", "--out", str(out)])
    if tool == "deps":
        return deps_check.main(["installed", "--out", str(out)])
    if tool == "vuln":
        return vuln_check.main(["--out", str(out)], fetch=lambda *_a: None)
    if tool == "workflow":
        return workflow_check.main(["--out", str(out)])
    if tool == "compare":
        return ledger_copy.main(["compare", "old.sqlite3", "new.sqlite3", "--out", str(out)])
    raise AssertionError(tool)


TOOLS = ["a11y", "site", "deps", "vuln", "workflow", "compare"]


def _leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".partial"))


@pytest.mark.parametrize("tool", TOOLS)
def test_writes_the_whole_result_readable_with_nothing_left_over(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    _stub(monkeypatch, calls)
    out = tmp_path / "result.json"
    # The result is a report to read or publish, whatever the umask. Before 0.5.142 this
    # test "restored" the umask with `monkeypatch.setattr(os, "umask", os.umask)`, which
    # puts back the *function*, not the value, so every later test in the same process
    # ran with 077 (`test-leaks-v1`, tests/conftest.py).
    old = os.umask(0o077)
    try:
        assert _run(tool, out) == 0
    finally:
        os.umask(old)
    assert calls == [tool]
    assert json.loads(out.read_text())["format"] == f"stub/{tool}"
    assert stat.S_IMODE(out.stat().st_mode) == 0o644
    assert _leftovers(tmp_path) == []


@pytest.mark.parametrize("tool", TOOLS)
def test_an_existing_file_is_refused_before_the_check_and_kept(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    _stub(monkeypatch, [], refuse=True)
    ledger = tmp_path / "prototype.sqlite3"
    ledger.write_bytes(b"SQLite format 3\x00 every rig, job and hidden-test answer")
    before = ledger.read_bytes()
    assert _run(tool, ledger) == 2
    assert ledger.read_bytes() == before
    err = capsys.readouterr().err
    assert "already exists (a file)" in err and "Nothing was checked or written." in err
    assert _leftovers(tmp_path) == []


@pytest.mark.parametrize("tool", TOOLS)
def test_a_link_is_refused_and_the_file_it_points_at_kept(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    _stub(monkeypatch, [], refuse=True)
    notes = tmp_path / "notes.txt"
    notes.write_text("my notes\n")
    (tmp_path / "link.json").symlink_to(notes)
    assert _run(tool, tmp_path / "link.json") == 2
    assert notes.read_text() == "my notes\n"
    assert "already exists (a link)" in capsys.readouterr().err


@pytest.mark.parametrize("tool", TOOLS)
def test_a_dangling_link_is_refused_before_the_check_and_nothing_created(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    _stub(monkeypatch, [], refuse=True)
    (tmp_path / "dangle.json").symlink_to(tmp_path / "elsewhere.json")
    assert _run(tool, tmp_path / "dangle.json") == 2
    assert not (tmp_path / "elsewhere.json").exists()
    assert "already exists (a link)" in capsys.readouterr().err


@pytest.mark.parametrize("tool", TOOLS)
def test_a_missing_folder_is_one_plain_line_before_the_check(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    _stub(monkeypatch, [], refuse=True)
    assert _run(tool, tmp_path / "typo" / "result.json") == 2
    err = capsys.readouterr().err
    assert "does not exist" in err and "Traceback" not in err
    assert len(err.strip().splitlines()) == 1


@pytest.mark.parametrize("tool", TOOLS)
def test_a_full_disk_leaves_no_file_and_says_so(
        tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[str] = []
    _stub(monkeypatch, calls)
    real_write = os.write
    real_open = Path.open

    def full_after_a_few_bytes(fd: int, data) -> int:  # what a full disk does mid-file
        if bytes(data[:1]) == b"{":
            real_write(fd, bytes(data[:5]))
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(fd, data)

    class Full:  # the old checkers wrote through Path.open("x")
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.fh.close()
            return False

        def write(self, text: str) -> int:
            self.fh.write(text[:5])
            self.fh.flush()
            raise OSError(errno.ENOSPC, "No space left on device")

    def opener(self, mode="r", *a, **k):
        fh = real_open(self, mode, *a, **k)
        return Full(fh) if "x" in mode or "w" in mode else fh

    monkeypatch.setattr(out_file.os, "write", full_after_a_few_bytes)
    monkeypatch.setattr(Path, "open", opener)
    monkeypatch.setattr(Path, "write_text", lambda self, text, *a, **k: Full(
        real_open(self, "w")).write(text))
    out = tmp_path / "result.json"
    assert _run(tool, out) == 2
    assert calls == [tool]
    assert not os.path.lexists(out)
    assert _leftovers(tmp_path) == []
    err = capsys.readouterr().err
    assert "No space left on device" in err and "Traceback" not in err


def test_compare_leaves_another_runs_temporary_file_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Before: every `compare --out x.json` wrote through `x.json.partial` and renamed it,
    # so a second run (or anything with that name) was overwritten and moved away.
    _stub(monkeypatch, [])
    theirs = tmp_path / "compare.json.partial"
    theirs.write_text("another run, half written\n")
    out = tmp_path / "compare.json"
    assert _run("compare", out) == 0
    assert theirs.read_text() == "another run, half written\n"
    assert json.loads(out.read_text())["format"] == "stub/compare"


def test_a_file_that_appears_during_the_check_is_kept(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    # The name is free when checked; an editor saves there while the (slow) check runs.
    out = tmp_path / "compare.json"

    def slow_compare(*_a, **_k) -> dict:
        out.write_text("saved by someone else\n")
        copy = {"file": "c", "until": 1, "sha256": "0" * 64}
        return {"ok": True, "older": copy, "newer": copy, "problem_count": 0, "note": "n",
                "problems": [], "compared": {"jobs": 0, "results": 0, "rigs": 0,
                                             "events": 0}}

    monkeypatch.setattr(ledger_compare, "compare_copies", slow_compare)
    assert ledger_copy.main(["compare", "a", "b", "--out", str(out)]) == 2
    assert out.read_text() == "saved by someone else\n"
    assert "appeared" in capsys.readouterr().err
    assert _leftovers(tmp_path) == []


def test_printing_without_out_is_unchanged(monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    _stub(monkeypatch, [])
    assert workflow_check.main([]) == 0
    assert site_check.main(["static"]) == 0
    assert capsys.readouterr().err == ""


def test_out_file_imports_no_packages() -> None:
    # The live site check runs on GitHub with nothing installed (site-check.yml has no
    # `pip install`), and site_check writes --out through out_file: it may import only
    # the standard library, app.screen and app.durable (`durable-v1`). app.disclaimer_check
    # (`disclaimer-v1`, 0.5.238) is standard library only too, and checked here, as is
    # app.css_color, which it reads colours with since `disclaimer-v5` (0.5.242), and
    # app.sitemap_check (`sitemap-v1`, 0.5.281), whose own command reads site_check's page list,
    # and app.header_once (`header-once-v1`, 0.5.284), which reads `_headers` for it, and
    # app.robots_rules (`robots-rfc-v1`, 0.5.285), which reads robots.txt for sitemap_check, and
    # app.netlify_rules (`netlify-config-v1`, 0.5.286), which reads netlify.toml and _redirects,
    # and app.page_refs (`page-refs-v1`, 0.5.287), which reads the attributes of each page,
    # and app.css_refs (`css-refs-v1`, 0.5.288), which reads the addresses in its CSS,
    # and app.svg_check (`svg-check-v1`, 0.5.289), which reads the site's SVG pictures,
    # and app.frag_links (`frag-links-v1`, 0.5.290), which follows every #jump link,
    # and app.html_attrs (`attr-once-v1`, 0.5.291), which reads a tag's attributes like a browser,
    # and app.share_image (`share-image-v1`, 0.5.292), which reads share pictures whole,
    # and app.text_encoding (`charset-v1`, 0.5.293), which reads files in a browser's encoding.
    for name in ("out_file", "screen", "durable", "site_check", "netlify_forms", "disclaimer_check",
                 "css_color", "sitemap_check", "header_once", "robots_rules", "netlify_rules",
                 "page_refs", "css_refs", "svg_check", "frag_links", "html_attrs", "share_image",
                 "text_encoding"):
        tree = ast.parse((PROTOTYPE / "app" / f"{name}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                assert node.module in ("screen", "durable"), (name, node.module)
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                assert top in ("__future__", "app") or top in _stdlib(), (name, top)
                if top == "app":
                    assert all(a.name in ("netlify_forms", "out_file", "screen", "disclaimer_check",
                                          "css_color", "sitemap_check", "site_check", "header_once",
                                          "robots_rules", "netlify_rules", "page_refs",
                                          "css_refs", "svg_check", "frag_links", "html_attrs",
                                          "share_image", "text_encoding")
                               or node.module in ("app.screen", "app.netlify_forms",
                                                  "app.out_file", "app.disclaimer_check",
                                                  "app.css_color", "app.sitemap_check")
                               for a in node.names), (name, node.module)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split(".")[0] in _stdlib(), (name, a.name)


def _stdlib() -> frozenset[str]:
    import sys
    return frozenset(sys.stdlib_module_names)
