"""A download can't vouch for itself (`signers-place-v1`, code audit hundred-and-thirty-second pass).

Until 0.5.234 the Stay Safe page told people to check a download with

    python -m app.release verify release.json --signers signers.json --root .

run inside the download. Two holes, shown in `test_the_old_page_command_trusts_a_fake_download`:

* `python -m app.release` there is the *download's own* checker. A fake copy can ship an
  `app/release.py` that prints "OK" for anything.
* `signers.json` was never said to come from anywhere in particular, so the one sitting in the
  download was the obvious pick. A fake copy can bring its own list naming its own two keys,
  sign itself with them, and pass even the real checker.

Now `verify` fails when the signer list sits inside the folder being checked or next to the
manifest (it came with the release), and adds a note when the checker itself runs from inside
the folder it checks. The page and the docs say to run the check from your own copy of the
GitHub repo, with the repo's `release-signers.json` (kept at the repo's top level, outside
`prototype/`, so a release never carries it).
"""
from __future__ import annotations

import json
import os
import posixpath
import subprocess
import sys
from pathlib import Path

import pytest

from app import release
from tests.test_docs_commands import doc_files, written_commands

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture
def download(tmp_path: Path) -> dict:
    """A signed release laid out like a download: <dl>/release/release.json + <dl>/prototype."""
    dl = tmp_path / "dl"
    root = dl / "prototype"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "work.py").write_text("print('work')\n")
    for args in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "first")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                       env=GIT_ENV)
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    entries = []
    for name in ("alice", "bob"):
        info = release.keygen(private / f"{name}.key", name)
        entries.append({"name": name, "public_key": info["public_key"]})
    signer_list = json.dumps({"format": release.SIGNERS_FORMAT, "threshold": 2,
                              "signers": entries})
    manifest = dl / "release" / "release.json"
    release.write_release(release.make_manifest(root, "bnh-worker", "1.0.0"), manifest)
    for name in ("alice", "bob"):
        release.sign_release(manifest, private / f"{name}.key", name)
    mine = tmp_path / "clone" / "release-signers.json"  # the copy from your own clone
    mine.parent.mkdir()
    mine.write_text(signer_list)
    return {"dl": dl, "root": root, "manifest": manifest, "list": signer_list, "mine": mine}


def came_with(report: dict) -> list[str]:
    return [p for p in report["problems"] if "came with the release" in p]


# ---- the honest case is unchanged ------------------------------------------------------

def test_your_own_signer_list_passes(download):
    report = release.verify_release(download["manifest"], download["mine"],
                                    root=download["root"])
    assert report["ok"], report["problems"]
    assert not came_with(report)


def test_your_own_signer_list_passes_without_root(download):
    report = release.verify_release(download["manifest"], download["mine"])
    assert report["ok"], report["problems"]


# ---- a signer list that came with the download -----------------------------------------

def test_a_signer_list_inside_the_folder_being_checked_fails(download):
    planted = download["root"] / "signers.json"
    planted.write_text(download["list"])
    report = release.verify_release(download["manifest"], planted, root=download["root"])
    assert not report["ok"]
    [problem] = came_with(report)
    assert "release-signers.json" in problem and "your own copy" in problem


def test_a_signer_list_deeper_inside_the_folder_fails(download):
    planted = download["root"] / "app" / "keys" / "release-signers.json"
    planted.parent.mkdir()
    planted.write_text(download["list"])
    report = release.verify_release(download["manifest"], planted, root=download["root"])
    assert came_with(report) and not report["ok"]


def test_a_signer_list_next_to_the_manifest_fails(download):
    planted = download["manifest"].with_name("signers.json")
    planted.write_text(download["list"])
    for root in (download["root"], None):
        report = release.verify_release(download["manifest"], planted, root=root)
        assert came_with(report) and not report["ok"], root


def test_a_link_in_the_download_to_a_list_elsewhere_still_counts_as_the_downloads(download):
    link = download["root"] / "signers.json"
    link.symlink_to(download["mine"])
    report = release.verify_release(download["manifest"], link, root=download["root"])
    assert came_with(report)


def test_a_link_from_outside_into_the_download_is_seen_through(download, tmp_path):
    planted = download["root"] / "data.json"
    planted.write_text(download["list"])
    link = tmp_path / "looks-like-mine.json"
    link.symlink_to(planted)
    report = release.verify_release(download["manifest"], link, root=download["root"])
    assert came_with(report)


def test_a_relative_signer_path_is_judged_where_it_really_is(download, monkeypatch):
    planted = download["root"] / "signers.json"
    planted.write_text(download["list"])
    monkeypatch.chdir(download["root"])
    report = release.verify_release(download["manifest"], Path("signers.json"),
                                    root=Path("."))
    assert came_with(report)


def test_a_list_beside_a_linked_manifest_still_came_with_it(download, tmp_path):
    # release.json in the download is a link to a file elsewhere; the list beside the link
    # is still the download's (judged by the manifest's folder as given, not only its target)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real = elsewhere / "real.json"
    real.write_text(download["manifest"].read_text())
    folder = download["dl"] / "linked"
    folder.mkdir()
    (folder / "release.json").symlink_to(real)
    planted = folder / "signers.json"
    planted.write_text(download["list"])
    problems, _ = release.place_findings(folder / "release.json", planted)
    assert problems and "came with the release" in problems[0]


def test_a_folder_whose_name_starts_the_same_is_not_inside(download, tmp_path):
    # /x/prototype-keys is not inside /x/prototype: compare folders, not text
    beside = download["dl"] / "prototype-keys" / "release-signers.json"
    beside.parent.mkdir()
    beside.write_text(download["list"])
    report = release.verify_release(download["manifest"], beside, root=download["root"])
    assert not came_with(report) and report["ok"], report["problems"]


def test_the_cli_says_where_to_get_the_list(download, capsys):
    planted = download["root"] / "signers.json"
    planted.write_text(download["list"])
    code = release.main(["verify", str(download["manifest"]), "--signers", str(planted),
                         "--root", str(download["root"])])
    out = capsys.readouterr().out
    assert code == 1
    assert "came with the release" in out and "release-signers.json" in out
    assert out.rstrip().endswith("NOT OK: don't run this release")


# ---- the checker running from inside what it checks ------------------------------------

def test_a_checker_inside_the_folder_it_checks_gets_a_note(download):
    problems, notes = release.place_findings(download["manifest"], download["mine"],
                                             root=PROTO)
    assert not problems
    [note] = notes
    assert "running from inside the folder it checks" in note
    assert "your own copy" in note


def test_a_checker_outside_the_folder_gets_no_note(download):
    problems, notes = release.place_findings(download["manifest"], download["mine"],
                                             root=download["root"])
    assert problems == [] and notes == []


def test_the_old_page_command_trusts_a_fake_download(download):
    """Shown, not argued: a fake download's own checker says OK, so the check must come
    from your copy. The fake here is two lines long."""
    fake = download["root"] / "app" / "release.py"
    fake.write_text("print('OK: enough different signers signed exactly these files')\n")
    run = subprocess.run([sys.executable, "-I", "-c",
                          "import runpy, sys; sys.path.insert(0, '.'); "
                          "runpy.run_module('app.release', run_name='__main__')"],
                         cwd=download["root"], capture_output=True, text=True, timeout=60)
    assert run.stdout.startswith("OK")  # the download vouched for itself
    # ...while the real checker, run from outside with your own list, refuses it
    report = release.verify_release(download["manifest"], download["mine"],
                                    root=download["root"])
    assert not report["ok"]
    assert any("release.py" in p for p in report["problems"])


# ---- the page and the docs ---------------------------------------------------------------

def _verify_commands() -> list[tuple[str, list[str], str]]:
    found = []
    for path in doc_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for tool, tokens, written in written_commands(text, path.suffix == ".html"):
            if tool == "release" and tokens[:1] == ["verify"]:
                found.append((path.relative_to(REPO).as_posix(), tokens, written))
    return found


def _value(tokens: list[str], flag: str) -> str | None:
    for i, tok in enumerate(tokens):
        if tok == flag and i + 1 < len(tokens):
            return tokens[i + 1]
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1]
    return None


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def test_no_command_in_the_docs_takes_the_signer_list_from_the_release():
    commands = _verify_commands()
    assert any(p == "stay-safe.html" for p, _, _ in commands)
    assert any(p == "prototype/README.md" for p, _, _ in commands)
    cwd = "/you/clone/prototype"  # every command runs from prototype/ in your own clone
    for page, tokens, written in commands:
        signers, root = _value(tokens, "--signers"), _value(tokens, "--root")
        manifest = next(t for t in tokens[1:] if not t.startswith("-"))
        assert signers, (page, written)
        where = posixpath.normpath(posixpath.join(cwd, signers.replace("~", "/you")))
        assert posixpath.basename(where) == "release-signers.json", (page, written)
        if root:
            root_at = posixpath.normpath(posixpath.join(cwd, root.replace("~", "/you")))
            assert not _inside(where, root_at), (page, written)
        man_dir = posixpath.dirname(posixpath.normpath(
            posixpath.join(cwd, manifest.replace("~", "/you"))))
        assert posixpath.dirname(where) != man_dir, (page, written)


def test_the_stay_safe_page_says_to_use_your_own_copy():
    from tests.test_site_facts import text_of
    text = text_of(REPO / "stay-safe.html").lower()
    assert "your own copy" in text
    assert "never" in text and "came with the download" in text
    assert "release-signers.json" in text
    assert "--root ." not in text
