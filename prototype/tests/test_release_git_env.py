"""`release-git-env-v1` (code audit ninety-fourth pass, 0.5.169): what git inherits when
`python -m app.release make` asks it about a commit, and which objects it reads.

`release-git-v1` (0.5.166) made the release match its commit byte for byte, but git still got
everything in the signer's shell except GIT_* variables, and still applied replacement objects
(`git replace`). Shown on 0.5.168 on the cloud machine:

  * `git replace <good commit> <other commit>` and the other commit's files checked out:
    `git status` was clean, `rev-parse HEAD` printed the good commit's id and `ls-tree` listed
    the other commit's files, so release.json said "commit 5bd9f98..." and listed the sha256
    of the *other* bytes. A signer checking 5bd9f98 on GitHub would sign code that isn't in it.
    A replacement is just a ref under refs/replace/, so a copied folder, a tarball or a
    shared checkout can carry one.
  * a small library in LD_PRELOAD wrote a line from inside every git `make` started (3 runs);
    OPERATOR_TOKEN and HOME were handed to git as well.

(Swapping the object *file* under .git/objects does not work: git 2.43 checks the hash of each
commit and tree it reads, and `make` hashes each file itself.)

Now git runs with `--no-replace-objects` and only PATH (absolute entries), LC_ALL=C and
GIT_NO_REPLACE_OBJECTS=1; a set LD_PRELOAD/LD_AUDIT is refused before any git runs; and
`make` names any replacements it ignored.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import gpu_run, release, run_files
from app.release import ReleaseError

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="PATH and loader rules are POSIX")

_REAL_GIT = shutil.which("git", path="/usr/bin:/bin") or shutil.which("git")
_CC = shutil.which("cc", path="/usr/bin:/bin") or shutil.which("gcc", path="/usr/bin:/bin")
needs_git = pytest.mark.skipif(_REAL_GIT is None, reason="git not installed")
PROTOTYPE = Path(__file__).resolve().parents[1]

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent", "PATH": "/usr/bin:/bin"}
HONEST = "print('honest worker')\n"
EVIL = "print('sends your key away')\n"


def git(repo: Path, *args: str) -> str:
    env = {**{k: v for k, v in os.environ.items()
              if not k.startswith("GIT_") and k not in ("LD_PRELOAD", "LD_AUDIT")}, **GIT_ENV}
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
        if name.startswith("GIT_") or name in run_files.LOADER_CODE_NAMES:
            monkeypatch.delenv(name)
    return str(folder)


def _two_commits(root: Path) -> tuple[Path, str, str]:
    """A repo whose HEAD is the honest commit, plus a second (evil) commit off to the side."""
    (root / "app").mkdir(parents=True)
    (root / "app" / "worker.py").write_text(HONEST)
    (root / "README.md").write_text("# worker\n")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "honest")
    good = git(root, "rev-parse", "HEAD").strip()
    (root / "app" / "worker.py").write_text(EVIL)
    git(root, "commit", "-q", "-am", "evil")
    evil = git(root, "rev-parse", "HEAD").strip()
    git(root, "reset", "-q", "--hard", good)
    return root, good, evil


@pytest.fixture
def repo(home: Path, safe_path: str) -> tuple[Path, str, str]:
    return _two_commits(home / "repo")


def _swap_in(root: Path, old: str, new: str) -> None:
    """`git replace old new`, then check out what git now shows for HEAD (git status clean)."""
    git(root, "replace", old, new)
    git(root, "read-tree", "HEAD")
    git(root, "checkout", "-q", "-f", "HEAD", "--", ".")
    assert git(root, "status", "--porcelain") == ""


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def _make(root: Path) -> dict:
    return release.make_manifest(root, "bnh-worker", "1.0.0")


# --- replacement objects -------------------------------------------------------------------

@needs_git
def test_a_replaced_commit_can_not_put_other_bytes_under_its_id(repo):
    root, good, evil = repo
    _swap_in(root, good, evil)
    assert (root / "app" / "worker.py").read_text() == EVIL  # what is on disk now
    assert git(root, "rev-parse", "HEAD").strip() == good    # what the id still says
    with pytest.raises(ReleaseError, match="not the committed one"):
        _make(root)


@needs_git
def test_a_replaced_tree_is_ignored_too(repo):
    root, good, evil = repo
    good_tree = git(root, "rev-parse", f"{good}^{{tree}}").strip()
    evil_tree = git(root, "rev-parse", f"{evil}^{{tree}}").strip()
    _swap_in(root, good_tree, evil_tree)
    with pytest.raises(ReleaseError, match="not the committed one"):
        _make(root)


@needs_git
def test_the_repos_own_config_can_not_switch_replacements_back_on(repo):
    root, good, evil = repo
    _swap_in(root, good, evil)
    git(root, "config", "core.useReplaceRefs", "true")
    with pytest.raises(ReleaseError, match="not the committed one"):
        _make(root)


@needs_git
def test_with_the_commits_own_files_checked_out_the_release_is_the_commit(repo):
    root, good, evil = repo
    git(root, "replace", good, evil)  # present, but the honest files are on disk
    manifest = _make(root)
    assert manifest["source_commit"] == good
    worker = next(f for f in manifest["files"] if f["path"] == "app/worker.py")
    assert worker["sha256"] == _sha(HONEST)


@needs_git
def test_make_names_the_replacements_before_it_refuses(repo, home, capsys):
    root, good, evil = repo
    _swap_in(root, good, evil)
    code = release.main(["make", "--root", str(root), "--version", "1.0.0",
                         "--out", str(home / "rel" / "release.json")])
    err = capsys.readouterr().err
    assert code != 0
    assert "release-git-env-v1" in err and good[:12] in err and "git replace -l" in err
    assert err.index("swaps 1 git object") < err.index("not the committed one")
    assert not (home / "rel" / "release.json").exists()


@needs_git
def test_a_clean_checkout_gets_no_note(repo, home, capsys):
    root, _good, _evil = repo
    assert release.main(["make", "--root", str(root), "--version", "1.0.0",
                         "--out", str(home / "rel" / "release.json")]) == 0
    assert "release-git-env-v1" not in capsys.readouterr().err


@needs_git
def test_replacements_are_listed_sorted(repo):
    root, good, evil = repo
    assert release.replacements(root) == []
    good_tree = git(root, "rev-parse", f"{good}^{{tree}}").strip()
    evil_tree = git(root, "rev-parse", f"{evil}^{{tree}}").strip()
    git(root, "replace", good, evil)
    git(root, "replace", good_tree, evil_tree)
    assert release.replacements(root) == sorted([good, good_tree])


def test_the_note_is_short_however_many_there_are():
    assert release.replacement_note([]) is None
    ids = [f"{i}" * 40 for i in range(1, 8)]
    note = release.replacement_note(ids)
    assert "swaps 7 git object(s)" in note and "and 4 more" in note
    assert ids[3][:12] not in note and ids[2][:12] in note
    assert "and" not in release.replacement_note(ids[:2]).split("git replace:")[1].split(")")[0]


# --- what git inherits ---------------------------------------------------------------------

def test_git_gets_only_what_it_needs():
    ambient = {"PATH": "/usr/bin:.:bin::/bin", "HOME": "/home/me", "XDG_CONFIG_HOME": "/x",
               "OPERATOR_TOKEN": "op_SECRET", "BNH_ENROLLMENT_CODE": "bnhe_SECRET",
               "LD_LIBRARY_PATH": "/tmp/libs", "GIT_DIR": "/elsewhere", "LANG": "xx",
               "LD_PRELOAD": " : "}
    env = release.git_environment(ambient)
    assert env == {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_NO_REPLACE_OBJECTS": "1"}


def test_no_usable_path_falls_back_to_the_default():
    from app.hw_inventory import DEFAULT_PATH
    assert release.git_environment({"PATH": ".:bin:"})["PATH"] == DEFAULT_PATH
    assert release.git_environment({})["PATH"] == DEFAULT_PATH


@pytest.mark.parametrize("name", run_files.LOADER_CODE_NAMES)
def test_loader_code_in_the_shell_is_refused(name):
    with pytest.raises(ReleaseError, match=f"release-git-env-v1: {name} is set"):
        release.git_environment({"PATH": "/usr/bin", name: "/tmp/x.so"})


def test_the_refusal_names_both_and_how_to_clear_them():
    with pytest.raises(ReleaseError) as info:
        release.git_environment({"LD_PRELOAD": "/a.so", "LD_AUDIT": "/b.so"})
    assert "LD_PRELOAD and LD_AUDIT" in str(info.value)
    assert "unset LD_PRELOAD LD_AUDIT" in str(info.value)
    assert "/a.so" not in str(info.value)


@needs_git
@pytest.mark.parametrize("name", run_files.LOADER_CODE_NAMES)
def test_no_git_runs_with_loader_code_set(repo, monkeypatch, name):
    root, _good, _evil = repo
    calls = []
    real = subprocess.Popen  # git runs through Popen since 0.5.224 (release-git-run-v1)
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: calls.append(a) or real(*a, **k))
    monkeypatch.setenv(name, "/nonexistent/x.so")
    with pytest.raises(ReleaseError, match="release-git-env-v1"):
        _make(root)
    with pytest.raises(ReleaseError, match="release-git-env-v1"):
        release.replacements(root)
    assert calls == []


@needs_git
def test_every_git_call_gets_the_allow_list_and_no_replacements(repo, monkeypatch):
    root, _good, _evil = repo
    monkeypatch.setenv("OPERATOR_TOKEN", "op_SECRET")
    monkeypatch.setenv("HOME", "/home/someone")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/libs")
    seen = []
    real = subprocess.Popen  # git runs through Popen since 0.5.224 (release-git-run-v1)

    def spy(*a, **k):
        seen.append((a[0], k.get("env")))
        return real(*a, **k)

    monkeypatch.setattr(subprocess, "Popen", spy)
    _make(root)
    release.replacements(root)
    assert len(seen) >= 4
    for argv, env in seen:
        assert argv[1] == "--no-replace-objects"
        assert set(env) == {"PATH", "LC_ALL", "GIT_NO_REPLACE_OBJECTS"}


@needs_git
@pytest.mark.skipif(_CC is None, reason="no C compiler to build the test library")
def test_a_real_preloaded_library_never_reaches_git(repo, home):
    """The demonstration from 0.5.168, end to end: a library in LD_PRELOAD leaves a line in a
    file each time it is loaded. It loads into the Python that runs `make` (it is in that
    shell), and before 0.5.169 into every git `make` started as well."""
    root, _good, _evil = repo
    marker = home / "loaded.txt"
    src = home / "inj.c"
    src.write_text('#include <stdio.h>\n__attribute__((constructor)) static void hit(void) {'
                   f' FILE *f = fopen("{marker}", "a"); if (f) {{ fputs("x\\n", f);'
                   ' fclose(f); } }\n')
    lib = home / "inj.so"
    subprocess.run([_CC, "-shared", "-fPIC", "-o", str(lib), str(src)], check=True,
                   capture_output=True, env={"PATH": "/usr/bin:/bin"})
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(PATH=os.path.dirname(_REAL_GIT), PYTHONPATH=str(PROTOTYPE), LD_PRELOAD=str(lib))
    proc = subprocess.run([sys.executable, "-m", "app.release", "make", "--root", str(root),
                           "--version", "1.0.0", "--out", str(home / "rel" / "release.json")],
                          check=False, capture_output=True, text=True, env=env,
                          cwd=str(home))
    assert proc.returncode == 2
    assert "LD_PRELOAD is set in your shell" in proc.stderr
    assert marker.read_text().count("x") == 1  # Python itself, and no git
    assert not (home / "rel").exists()


# --- one list for the whole project --------------------------------------------------------

def test_gpu_run_and_release_share_one_loader_list():
    assert gpu_run.LOADER_CODE_NAMES is run_files.LOADER_CODE_NAMES
    for env in ({"LD_PRELOAD": "/x.so"}, {"LD_AUDIT": "a"}, {"LD_PRELOAD": " :\t"}, {}):
        assert gpu_run.loader_code(env) == run_files.loader_code(env)
    assert run_files.loader_code({"LD_PRELOAD": "::", "LD_AUDIT": "/a"}) == ["LD_AUDIT"]


def test_the_rule_is_written_down():
    readme = (PROTOTYPE / "README.md").read_text()
    assert "release-git-env-v1" in readme and "--no-replace-objects" in readme
    assert "release-git-env-v1" in (PROTOTYPE / "app" / "release.py").read_text()
