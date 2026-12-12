"""`release-git-v1` (code audit ninety-first pass): which `git` a release runs, and whether a
release really matches the commit it names.

`python -m app.release make` lists the committed files, hashes them, and writes the commit id
into release.json, so signers sign "these bytes are commit X". Before 0.5.166 it asked
`git status` whether anything was uncommitted and trusted the answer, and it ran whichever
`git` came first on PATH. Shown on 0.5.165 on the cloud machine:

  * a `.` (or empty) entry in PATH ran a planted `git` from the folder `make` was started
    in, as the signer (the same hole `tool-path-v1` closed for the rig tools last hour);
  * `git update-index --skip-worktree` or `--assume-unchanged` on a file, then an edit: git
    status said "clean", so the release listed the edited bytes under the old commit;
  * a clean filter in the repo's own config (`filter.<x>.clean`): `git status` ran the
    filter program, and when it printed the committed text, an edited file passed as
    committed;
  * an fsmonitor hook in the repo's config (`core.fsmonitor`): `git status` ran it;
  * GIT_DIR / GIT_WORK_TREE / GIT_INDEX_FILE / GIT_CONFIG_* left in the environment pointed
    git at another repository or added settings.

The rule now: `git` is found the `tool-path-v1` way (absolute PATH entries only, a copy that
passes `run-files-v1`), runs with no GIT_* variables and `core.fsmonitor=false`, and is only
asked for data (`rev-parse`, `ls-tree`, `ls-files -s`), never `status`. Each committed file's
bytes are hashed the way git hashes them and compared with the commit itself, so the release
matches the commit byte for byte whatever the index says.

Every test builds its own PATH (a private folder holding a link to the real git), so the
result doesn't depend on what the machine has installed (lesson of 0.5.165).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app import release
from app.release import ReleaseError

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="PATH and permission rules are POSIX")

_REAL_GIT = shutil.which("git", path="/usr/bin:/bin") or shutil.which("git")
# The fake programs and hooks below may run with a PATH holding only git, so they use shell
# built-ins (`: > file` makes a marker) and full paths.
_CAT = shutil.which("cat", path="/usr/bin:/bin") or "cat"
needs_git = pytest.mark.skipif(_REAL_GIT is None, reason="git not installed")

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
def safe_path(home: Path, monkeypatch) -> str:
    """A private PATH folder holding only a link to the real git; PATH is set to it."""
    folder = home / "safebin"
    folder.mkdir()
    os.symlink(os.path.realpath(_REAL_GIT), folder / "git")
    monkeypatch.setenv("PATH", str(folder))
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    return str(folder)


def _make_repo(root: Path, worker: str = "print('honest worker')\n") -> Path:
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "worker.py").write_text(worker)
    (root / "README.md").write_text("# worker\n")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "first")
    return root


@pytest.fixture
def repo(home: Path, safe_path: str) -> Path:
    return _make_repo(home / "repo")


def _planted(folder: Path, marker: Path) -> Path:
    """A fake git that leaves a marker file, then behaves like the real one."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "git"
    path.write_text(f"#!/bin/sh\n: > '{marker}'\nexec '{_REAL_GIT}' \"$@\"\n")
    path.chmod(0o755)
    return path


def _make(repo: Path) -> dict:
    return release.make_manifest(repo, "bnh-worker", "1.0.0")


# --- which git runs ------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("path_value", [".:{safe}", ":{safe}", "/nowhere::{safe}", "./:{safe}"])
def test_a_git_in_the_folder_make_starts_from_never_runs(repo, home, safe_path, monkeypatch,
                                                          path_value):
    marker = home / "PLANTED-RAN"
    cwd = home / "downloads"
    _planted(cwd, marker)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", path_value.format(safe=safe_path))
    manifest = _make(repo)
    assert not marker.exists()
    assert manifest["source_commit"] == git(repo, "rev-parse", "HEAD").strip()


@needs_git
def test_a_git_in_a_folder_others_can_write_is_passed_over(repo, home, safe_path, monkeypatch):
    marker = home / "PLANTED-RAN"
    shared = home / "shared"
    _planted(shared, marker)
    shared.chmod(0o777)
    monkeypatch.setenv("PATH", f"{shared}:{safe_path}")
    _make(repo)
    assert not marker.exists()
    exe, skipped = release.find_git()
    assert exe == os.path.join(safe_path, "git")
    assert any(str(shared / "git") in s for s in skipped)


@needs_git
def test_no_safe_git_means_no_release_and_nothing_ran(repo, home, monkeypatch):
    marker = home / "PLANTED-RAN"
    shared = home / "shared"
    _planted(shared, marker)
    shared.chmod(0o777)
    monkeypatch.setenv("PATH", str(shared))
    with pytest.raises(ReleaseError, match="release-git-v1.*no safe git") as info:
        _make(repo)
    assert str(shared / "git") in str(info.value)
    assert not marker.exists()


@needs_git
def test_git_only_sees_absolute_path_entries(repo, home, safe_path, monkeypatch):
    """git starts helpers through PATH too; it is handed only the absolute entries."""
    seen = home / "seen-path"
    folder = home / "spy"
    folder.mkdir()
    (folder / "git").write_text(f"#!/bin/sh\necho \"$PATH\" > '{seen}'\n"
                                f"exec '{_REAL_GIT}' \"$@\"\n")
    (folder / "git").chmod(0o755)
    monkeypatch.chdir(home)
    monkeypatch.setenv("PATH", f".:{folder}::{safe_path}:relative/bin")
    _make(repo)
    assert seen.read_text().strip() == f"{folder}:{safe_path}"


# --- the environment can't point git somewhere else ----------------------------------------

@needs_git
def test_git_variables_cannot_swap_in_another_repository(repo, home, monkeypatch):
    other = _make_repo(home / "other", worker="print('other worker')\n")
    assert git(other, "rev-parse", "HEAD") != git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    manifest = _make(repo)
    assert manifest["source_commit"] == git(repo, "rev-parse", "HEAD").strip()
    worker = next(f for f in manifest["files"] if f["path"] == "app/worker.py")
    assert worker["sha256"] == release.sha256_file(repo / "app" / "worker.py")


@needs_git
def test_settings_from_the_environment_cannot_start_a_program(repo, home, monkeypatch):
    marker = home / "HOOK-RAN"
    hook = home / "hook.sh"
    hook.write_text(f"#!/bin/sh\n: > '{marker}'\n")
    hook.chmod(0o755)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(hook))
    (repo / "app" / "worker.py").touch()  # a changed timestamp makes git look at it
    _make(repo)
    assert not marker.exists()


# --- edits git was told to ignore are still caught -----------------------------------------

@needs_git
@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_an_edit_hidden_from_git_status_is_refused(repo, flag):
    git(repo, "update-index", flag, "app/worker.py")
    (repo / "app" / "worker.py").write_text("print('EVIL worker')\n")
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == ""  # git is blind
    with pytest.raises(ReleaseError, match="not the committed one") as info:
        _make(repo)
    assert "app/worker.py" in str(info.value)


@needs_git
def test_a_clean_filter_can_neither_hide_an_edit_nor_run(repo, home):
    marker = home / "FILTER-RAN"
    honest = home / "honest.py"
    honest.write_text("print('honest worker')\n")
    (repo / ".gitattributes").write_text("app/worker.py filter=hide\n")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "-m", "attrs")
    git(repo, "config", "filter.hide.clean", f": > '{marker}'; {_CAT} '{honest}'")
    (repo / "app" / "worker.py").write_text("print('EVIL worker')\n")
    # `git add` runs the filter: the index keeps the honest text with the edited file's
    # timestamps, so `git status` now calls the edited file clean.
    git(repo, "add", "app/worker.py")
    assert marker.exists()
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == ""
    marker.unlink()
    with pytest.raises(ReleaseError, match="not the committed one") as info:
        _make(repo)
    assert "app/worker.py" in str(info.value)
    assert not marker.exists()


@needs_git
def test_an_fsmonitor_hook_in_the_repo_config_never_runs(repo, home):
    marker = home / "FSMONITOR-RAN"
    hook = home / "fsmonitor.sh"
    hook.write_text(f"#!/bin/sh\n: > '{marker}'\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    (repo / "app" / "worker.py").touch()
    manifest = _make(repo)
    assert not marker.exists()
    assert manifest["source_commit"] == git(repo, "rev-parse", "HEAD").strip()


@needs_git
def test_staged_but_uncommitted_changes_are_still_refused(repo):
    (repo / "app" / "extra.py").write_text("print('staged')\n")
    git(repo, "add", "app/extra.py")
    with pytest.raises(ReleaseError, match="staged but not committed"):
        _make(repo)


@needs_git
def test_a_staged_edit_put_back_on_disk_is_still_refused(repo):
    worker = repo / "app" / "worker.py"
    worker.write_text("print('staged edit')\n")
    git(repo, "add", "app/worker.py")
    worker.write_text("print('honest worker')\n")
    with pytest.raises(ReleaseError, match="staged but not committed"):
        _make(repo)


@needs_git
def test_an_unfinished_merge_is_refused_even_when_the_file_looks_committed(repo):
    """A modify/delete conflict leaves the file exactly as HEAD has it on disk, with the
    index holding merge stages 1 and 2 instead of a normal entry."""
    git(repo, "checkout", "-q", "-b", "other")
    git(repo, "rm", "-q", "app/worker.py")
    git(repo, "commit", "-q", "-m", "delete")
    git(repo, "checkout", "-q", "-")
    (repo / "app" / "worker.py").write_text("print('changed worker')\n")
    git(repo, "commit", "-q", "-am", "change")
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, "merge", "-q", "other")
    assert git(repo, "show", "HEAD:app/worker.py") == (repo / "app" / "worker.py").read_text()
    with pytest.raises(ReleaseError, match="app/worker.py: staged but not committed"):
        _make(repo)


@needs_git
def test_a_deleted_file_is_refused(repo):
    (repo / "README.md").unlink()
    with pytest.raises(ReleaseError, match="README.md: committed but missing on disk"):
        _make(repo)


@needs_git
def test_a_folder_swapped_for_a_link_to_a_copy_is_refused(repo, home):
    copy = home / "copy-of-app"
    shutil.copytree(repo / "app", copy)
    shutil.rmtree(repo / "app")
    os.symlink(copy, repo / "app")
    with pytest.raises(ReleaseError, match="reached through a link"):
        _make(repo)


@needs_git
def test_a_submodule_entry_is_refused(repo):
    commit = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},vendor")
    git(repo, "commit", "-q", "-m", "submodule")
    with pytest.raises(ReleaseError, match="vendor: is a submodule"):
        _make(repo)


# --- the honest case -----------------------------------------------------------------------

@needs_git
def test_an_honest_release_matches_its_commit_byte_for_byte(repo):
    (repo / "run.sh").write_text("#!/bin/sh\necho hi\n")
    (repo / "run.sh").chmod(0o755)
    git(repo, "add", "run.sh")
    git(repo, "commit", "-q", "-m", "script")
    manifest = _make(repo)
    assert manifest["source_commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert [f["path"] for f in manifest["files"]] == ["README.md", "app/__init__.py",
                                                      "app/worker.py", "run.sh"]
    for entry in manifest["files"]:
        committed = subprocess.run([_REAL_GIT, "-C", str(repo), "show",
                                    f"HEAD:{entry['path']}"], capture_output=True,
                                   check=True).stdout
        assert entry["size"] == len(committed)
        assert entry["sha256"] == release.hashlib.sha256(committed).hexdigest()


@needs_git
def test_only_the_folder_given_is_listed(repo):
    manifest = release.make_manifest(repo / "app", "bnh-worker", "1.0.0")
    assert [f["path"] for f in manifest["files"]] == ["__init__.py", "worker.py"]


@needs_git
def test_a_sha256_repository_is_refused_plainly(home, safe_path):
    root = home / "sha256repo"
    root.mkdir()
    try:
        git(root, "init", "-q", "--object-format=sha256")
    except subprocess.CalledProcessError:
        pytest.skip("this git can't make SHA-256 repositories")
    (root / "a.py").write_text("x = 1\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "first")
    with pytest.raises(ReleaseError, match="SHA-1"):
        _make(root)


@needs_git
def test_cli_names_the_copies_it_passed_over(repo, home, safe_path, monkeypatch, capsys):
    shared = home / "shared"
    _planted(shared, home / "PLANTED-RAN")
    shared.chmod(0o777)
    monkeypatch.setenv("PATH", f"{shared}:{safe_path}")
    (home / "rel").mkdir()
    out = home / "rel" / "release.json"
    assert release.main(["make", "--root", str(repo), "--version", "1.0.0",
                         "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert "release-git-v1" in err and str(shared / "git") in err
    assert not (home / "PLANTED-RAN").exists()
