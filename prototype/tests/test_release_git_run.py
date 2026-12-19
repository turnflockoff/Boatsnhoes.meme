"""`release-git-run-v1` (code audit hundred-and-twenty-eighth pass, 0.5.224): how
`python -m app.release make` runs git, and what it says when git fails.

Shown on 0.5.223 (the last place the project's own code started a program with plain
`subprocess.run`, noted at the end of the 0.5.223 entry):

  * a git that hung ended `make` with a `TimeoutExpired` traceback after 60 s, and only git
    itself was stopped: anything it had started kept running;
  * a committed file whose name isn't UTF-8 crashed `make` with `UnicodeDecodeError`;
  * every git failure read "is not inside a git checkout", also for a checkout with no
    commits yet and for a damaged one, so the signer was sent looking in the wrong place.

Every test builds its own PATH (a private folder holding the real git or a stand-in), as in
`test_release_git.py`. Stand-ins use full paths (`/bin/sleep`) because PATH holds only them.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from app import release
from app.release import ReleaseError

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="PATH, process groups and /proc are POSIX")

_REAL_GIT = shutil.which("git", path="/usr/bin:/bin") or shutil.which("git")
_SLEEP = shutil.which("sleep", path="/usr/bin:/bin")
_HEAD = shutil.which("head", path="/usr/bin:/bin")
_YES = shutil.which("yes", path="/usr/bin:/bin")
needs_git = pytest.mark.skipif(_REAL_GIT is None, reason="git not installed")
needs_tools = pytest.mark.skipif(None in (_SLEEP, _HEAD, _YES), reason="coreutils missing")

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent", "PATH": "/usr/bin:/bin"}


def git(repo: Path, *args: str) -> str:
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **GIT_ENV}
    return subprocess.run([_REAL_GIT, "-C", str(repo), *args], check=True,
                          capture_output=True, env=env, text=True).stdout


@pytest.fixture
def home(tmp_path: Path) -> Path:
    tmp_path.chmod(0o700)
    return tmp_path


@pytest.fixture
def safe_path(home: Path, monkeypatch) -> Path:
    """A private PATH folder holding only a link to the real git; PATH is set to it."""
    folder = home / "safebin"
    folder.mkdir()
    os.symlink(os.path.realpath(_REAL_GIT), folder / "git")
    monkeypatch.setenv("PATH", str(folder))
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    return folder


def _make_repo(root: Path) -> Path:
    (root / "app").mkdir(parents=True)
    (root / "app" / "worker.py").write_text("print('honest worker')\n")
    (root / "README.md").write_text("# worker\n")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "first")
    return root


@pytest.fixture
def repo(home: Path, safe_path: Path) -> Path:
    return _make_repo(home / "repo")


def _stand_in(home: Path, monkeypatch, body: str) -> Path:
    """A private folder whose only `git` is a shell script; PATH is set to it."""
    folder = home / "standin"
    folder.mkdir(exist_ok=True)
    script = folder / "git"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return script


def _running_with(token: str) -> list[int]:
    """Processes whose command line contains `token` (read from /proc)."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                if token.encode() in fh.read():
                    found.append(int(entry))
        except OSError:
            continue
    return found


def _sleep_token() -> str:
    """A sleep length no other process uses, so /proc finds only ours."""
    return f"{300 + uuid.uuid4().int % 1000}.{uuid.uuid4().int % 10**6:06d}"


def _make(root: Path) -> dict:
    return release.make_manifest(root, "bnh-worker", "1.0.0")


# --- plain messages for real git failures --------------------------------------------------

@needs_git
def test_a_checkout_with_no_commits_says_so(home, safe_path):
    root = home / "fresh"
    root.mkdir()
    (root / "a.txt").write_text("x")
    git(root, "init", "-q")
    with pytest.raises(ReleaseError) as info:
        _make(root)
    assert "no commits yet" in str(info.value)
    assert "not inside a git checkout" not in str(info.value)


@needs_git
def test_a_folder_outside_any_checkout_still_says_that(home, safe_path, monkeypatch):
    root = home / "plain"
    root.mkdir()
    (root / "a.txt").write_text("x")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(home))  # never find a parent repo
    with pytest.raises(ReleaseError, match="is not inside a git checkout"):
        _make(root)


@needs_git
def test_a_damaged_checkout_names_the_git_step_and_what_git_said(repo):
    tree = git(repo, "rev-parse", "HEAD^{tree}").strip()
    obj = repo / ".git" / "objects" / tree[:2] / tree[2:]
    obj.chmod(0o644)
    obj.write_bytes(b"not a zlib stream")
    with pytest.raises(ReleaseError) as info:
        _make(repo)
    msg = str(info.value)
    assert "release-git-run-v1" in msg
    assert "`git ls-tree` failed" in msg
    assert "git fsck" in msg
    assert "not inside a git checkout" not in msg


@needs_git
def test_a_file_name_that_is_not_utf8_is_refused_by_name_not_a_crash(repo):
    raw = os.path.join(os.fsencode(repo), b"caf\xe9.txt")
    with open(raw, "wb") as fh:
        fh.write(b"menu\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "latin-1 name")
    with pytest.raises(ReleaseError) as info:
        _make(repo)
    msg = str(info.value)
    assert "caf\\xe9.txt" in msg
    assert "isn't UTF-8" in msg and "git mv" in msg


@needs_git
def test_the_cli_prints_one_line_for_a_bad_file_name_not_a_traceback(repo, home, capsys):
    raw = os.path.join(os.fsencode(repo), b"\xff.txt")
    with open(raw, "wb") as fh:
        fh.write(b"x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "odd name")
    code = release.main(["make", "--root", str(repo), "--version", "1.0.0",
                         "--out", str(home / "out")])
    err = capsys.readouterr().err
    assert code != 0
    assert "isn't UTF-8" in err
    assert "Traceback" not in err
    assert not (home / "out").exists()


# --- git that misbehaves -------------------------------------------------------------------

@needs_git
@needs_tools
def test_a_hung_git_is_stopped_on_time_with_everything_it_started(home, monkeypatch, repo):
    token = _sleep_token()
    _stand_in(home, monkeypatch, f"{_SLEEP} {token} &\n{_SLEEP} {token}\n")
    monkeypatch.setattr(release, "GIT_TIMEOUT", 1.0)
    start = time.monotonic()
    with pytest.raises(ReleaseError) as info:
        _make(repo)
    took = time.monotonic() - start
    msg = str(info.value)
    assert "release-git-run-v1" in msg and "didn't finish" in msg
    assert "stopped after 1 s" in msg
    assert took < 8
    deadline = time.monotonic() + 3
    while _running_with(token) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _running_with(token) == []


@needs_git
@needs_tools
def test_a_git_that_floods_its_output_is_stopped_not_held_in_memory(home, monkeypatch, repo):
    _stand_in(home, monkeypatch, f"exec {_YES} 0123456789abcdef0123456789abcdef01234567\n")
    monkeypatch.setattr(release, "GIT_MAX_READ", 256 * 1024)
    with pytest.raises(ReleaseError) as info:
        _make(repo)
    assert "printed more than 256 KiB" in str(info.value)


@needs_git
def test_what_git_said_is_one_short_line_without_terminal_escapes(home, monkeypatch, repo):
    _stand_in(home, monkeypatch,
              "printf 'hint: something\\n' >&2\n"
              "printf 'fatal: bad \\033]0;owned\\007 name %s\\n' "
              f"'{'x' * 500}' >&2\nexit 128\n")
    with pytest.raises(ReleaseError) as info:
        _make(repo)
    msg = str(info.value)
    assert "\x1b" not in msg and "\x07" not in msg
    assert "fatal: bad ?]0;owned? name" in msg
    said = msg.split("(exit 128): ", 1)[1].split(". The checkout", 1)[0]
    assert len(said) <= 200 and said.endswith("...")
    assert "hint:" not in msg


@needs_git
def test_git_that_says_nothing_is_reported_as_that(home, monkeypatch, repo):
    _stand_in(home, monkeypatch, "exit 3\n")
    with pytest.raises(ReleaseError, match=r"`git rev-parse` failed .*\(exit 3\): git said "
                                           "nothing"):
        _make(repo)


@needs_git
def test_a_commit_id_that_is_not_hex_is_never_passed_on_to_git(home, monkeypatch, repo):
    marker = home / "LS-TREE-RAN"
    fake = "--output=" + "a" * 31  # 40 characters, the length the old check looked at
    _stand_in(home, monkeypatch,
              'case "$*" in *rev-parse*) printf \'%s\\n\' \'' + fake + "'; exit 0;; esac\n"
              f": > '{marker}'\nexec '{_REAL_GIT}' \"$@\"\n")
    with pytest.raises(ReleaseError, match="commit id this tool can't read"):
        _make(repo)
    assert not marker.exists()


@needs_git
def test_a_sha256_commit_id_still_gets_the_sha1_only_message(home, monkeypatch, repo):
    _stand_in(home, monkeypatch,
              'case "$*" in *rev-parse*) printf \'%s\\n\' \'' + "b" * 64 + "'; exit 0;; esac\n"
              f"exec '{_REAL_GIT}' \"$@\"\n")
    with pytest.raises(ReleaseError, match="only SHA-1 git repositories are supported"):
        _make(repo)


@needs_git
def test_a_tree_line_with_non_ascii_fields_is_refused_not_a_crash(home, monkeypatch, repo):
    _stand_in(home, monkeypatch,
              'case "$*" in *ls-tree*) printf \'100644 blob \\303\\251\\tREADME.md\\000\'; '
              "exit 0;; esac\n"
              f"exec '{_REAL_GIT}' \"$@\"\n")
    with pytest.raises(ReleaseError, match="git printed an entry this tool can't read"):
        _make(repo)


@needs_git
def test_git_gets_no_terminal_to_read_from(home, monkeypatch, repo):
    marker = home / "read.txt"
    _stand_in(home, monkeypatch,
              f"IFS= read -r line; printf '%s' \"$line\" > '{marker}'\nexit 3\n")
    # Stand in for a terminal with something typed in it (pytest's own stdin is empty, so
    # without this the test would pass even with stdin left open; lesson of 0.5.223).
    read_end, write_end = os.pipe()
    os.write(write_end, b"typed-secret\n")
    os.close(write_end)
    saved = os.dup(0)
    os.dup2(read_end, 0)
    os.close(read_end)
    try:
        with pytest.raises(ReleaseError):
            _make(repo)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    assert marker.read_text() == ""


# --- what must stay the same ---------------------------------------------------------------

@needs_git
def test_an_honest_checkout_still_makes_a_release_of_its_commit(repo):
    manifest = _make(repo)
    assert manifest["source_commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert sorted(f["path"] for f in manifest["files"]) == ["README.md", "app/worker.py"]


@needs_git
def test_utf8_file_names_are_still_fine(repo):
    (repo / "café.txt").write_text("menu\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "utf-8 name")
    paths = [f["path"] for f in _make(repo)["files"]]
    assert "café.txt" in paths


def test_the_rig_tools_keep_their_own_output_limit(monkeypatch):
    """Giving `_run_capped` a per-call limit for git must not change the rig tools' 1 MiB."""
    from app import hw_inventory

    assert hw_inventory.MAX_READ == 1 << 20
    assert release.GIT_MAX_READ > hw_inventory.MAX_READ
