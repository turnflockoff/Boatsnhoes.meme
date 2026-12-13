"""`pycache-prefix-v1`: the bytecode cache folder set by PYTHONPYCACHEPREFIX (or
`-X pycache_prefix`) follows the same rules as the code itself (app/code_files.py rule 6,
code audit hundred-and-twelfth pass).

Found on 0.5.187 with the real `nobody` account: the owner set
`PYTHONPYCACHEPREFIX=/tmp/bnh-pyc-repro`; `nobody` created that folder first and wrote its
own cache for `app/screen.py`; `code_files.problems()` returned nothing, and the next
`import app.screen` ran `nobody`'s code as the owner. The cache folder isn't on `sys.path`,
so rules 1-4 never looked there. Each case is replayed on a small fake tree with permission
bits; the last test uses the real `nobody` account when run as root.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import demo_worker
from app import code_files, env_file

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="permissions are POSIX only")
PROTO = Path(__file__).resolve().parents[1]
TAG = "pycache-prefix-v1"


@pytest.fixture(autouse=True)
def groups_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """Group bits count on every machine (as when a group holds another account)."""
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: False)
    monkeypatch.setattr(code_files, "_private_group", lambda gid, uid: False)


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    """A private folder to work in (pytest's own temp folders may be group-writable)."""
    root = tmp_path / "rig"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    return root


def make_prefix(base: Path) -> Path:
    """A cache folder the way the owner's Python leaves it: a mirror tree of the source
    path, folders 755, caches 644."""
    prefix = base / "pyc"
    mirror = prefix / "home" / "rig" / "proj" / "app"
    mirror.mkdir(parents=True)
    (mirror / "screen.cpython-313.pyc").write_bytes(b"\0" * 16)
    for path in [prefix, *prefix.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    return prefix


def check(prefix: Path | str | None) -> list[str]:
    """Only the cache folder: no path entries, no program, no venv."""
    return code_files.problems([], executable="", prefix="/nonexistent-venv",
                               cache_prefix=None if prefix is None else str(prefix),
                               mapped=[], library_paths=[])


def as_someone_else(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make `path` belong to another account: really (root) or by moving our own uid."""
    if os.geteuid() == 0:
        os.chown(path, 65534, 65534, follow_symlinks=False)
    else:
        mine = os.geteuid()
        monkeypatch.setattr(code_files.os, "geteuid", lambda: mine + 12345)


# --- nothing set, or a careful setup --------------------------------------------------

def test_no_prefix_adds_nothing() -> None:
    assert check(None) == []
    assert check("") == []


def test_a_private_prefix_with_caches_is_fine(base: Path) -> None:
    assert check(make_prefix(base)) == []


def test_an_own_prefix_in_a_sticky_folder_is_fine(base: Path) -> None:
    # What the owner's own Python leaves in /tmp: its folders, 755. Nobody else can add a
    # cache to them, and the sticky bit stops anyone swapping them.
    shared = base / "tmp"
    shared.mkdir()
    shared.chmod(0o1777)
    assert check(make_prefix(shared)) == []


# --- the folder and what's in it (rules 1 and 2) --------------------------------------

def test_an_open_prefix_folder_is_found(base: Path) -> None:
    prefix = make_prefix(base)
    prefix.chmod(0o777)
    [problem] = check(prefix)
    assert f"other users can add files to {prefix}" in problem
    assert f"chmod go-w {prefix}" in problem
    assert TAG in problem and "PYTHONPYCACHEPREFIX" in problem


def test_the_sticky_bit_does_not_excuse_the_prefix_folder(base: Path) -> None:
    # Adding a new cache is the attack; the sticky bit only stops deleting others' files.
    prefix = make_prefix(base)
    prefix.chmod(0o1777)
    [problem] = check(prefix)
    assert f"other users can add files to {prefix}" in problem


def test_an_open_mirror_folder_is_found(base: Path) -> None:
    prefix = make_prefix(base)
    mirror = prefix / "home" / "rig" / "proj" / "app"
    mirror.chmod(0o777)
    [problem] = check(prefix)
    assert f"other users can add files to {mirror}" in problem and TAG in problem


def test_a_cache_others_can_change_is_found(base: Path) -> None:
    prefix = make_prefix(base)
    cache = prefix / "home" / "rig" / "proj" / "app" / "screen.cpython-313.pyc"
    cache.chmod(0o666)
    [problem] = check(prefix)
    assert f"other users can change {cache}" in problem and TAG in problem


def test_a_cache_planted_by_another_account_is_found(monkeypatch, base: Path) -> None:
    prefix = make_prefix(base)
    cache = prefix / "home" / "rig" / "proj" / "app" / "screen.cpython-313.pyc"
    as_someone_else(monkeypatch, cache)
    found = check(prefix)
    assert any(f"{cache}, which Python may load, belongs to another user" in p and TAG in p
               for p in found)


def test_a_prefix_folder_made_by_another_account_is_found(monkeypatch, base: Path) -> None:
    # The repro: `nobody` made the folder first.
    prefix = make_prefix(base)
    as_someone_else(monkeypatch, prefix)
    found = check(prefix)
    assert any(f"the folder {prefix}, which Python loads code from, belongs to another "
               f"user" in p for p in found)


def test_many_open_caches_become_one_line(base: Path) -> None:
    prefix = make_prefix(base)
    for path in prefix.rglob("*"):
        path.chmod(0o777 if path.is_dir() else 0o666)
    [problem] = [p for p in check(prefix) if "chmod -R go-w" in p]
    assert f"chmod -R go-w {prefix}" in problem and TAG in problem


# --- folders above it (rule 3) --------------------------------------------------------

def test_an_open_folder_above_the_prefix_is_found(base: Path) -> None:
    above = base / "open"
    above.mkdir()
    prefix = make_prefix(above)
    above.chmod(0o777)
    found = check(prefix)
    assert any(str(above) in p and TAG in p for p in found)


# --- a folder that doesn't exist yet --------------------------------------------------

def test_a_missing_prefix_others_could_create_is_found(base: Path) -> None:
    parent = base / "open"
    parent.mkdir()
    parent.chmod(0o777)
    found = check(parent / "pyc")
    [problem] = [p for p in found if "doesn't exist yet" in p]
    assert f"the bytecode cache folder {parent / 'pyc'}" in problem
    assert f"other users can create it first in {parent}" in problem
    # The fix is a folder of your own, not "chmod go-w" on a shared folder like /tmp.
    assert "mkdir -m 700" in problem and "chmod go-w" not in problem
    assert problem.endswith(f"({TAG})")


def test_a_missing_prefix_under_a_sticky_folder_is_still_found(base: Path) -> None:
    # The repro's /tmp: sticky, yet `nobody` could make the folder first.
    shared = base / "tmp"
    shared.mkdir()
    shared.chmod(0o1777)
    found = check(shared / "bnh-pyc")
    assert any("other users can create it first" in p for p in found)


def test_a_missing_prefix_is_judged_by_its_nearest_existing_folder(base: Path) -> None:
    parent = base / "open"
    parent.mkdir()
    parent.chmod(0o777)
    found = check(parent / "a" / "b" / "pyc")
    assert any(f"other users can create it first in {parent}," in p for p in found)


def test_a_missing_prefix_in_a_private_folder_is_fine(base: Path) -> None:
    assert check(base / "cache" / "pyc") == []


def test_a_missing_prefix_in_another_users_folder_is_found(monkeypatch, base: Path) -> None:
    parent = base / "theirs"
    parent.mkdir(mode=0o755)
    as_someone_else(monkeypatch, parent)
    found = check(parent / "pyc")
    assert any(f"{parent} belongs to another user" in p and "doesn't exist yet" in p
               for p in found)


def test_a_missing_prefix_under_a_default_access_list_is_found(monkeypatch,
                                                                base: Path) -> None:
    monkeypatch.setattr(env_file, "acl_others",
                        lambda where, info, want, private, default=False: default)
    found = check(base / "pyc")
    assert any("new folders made in" in p and TAG in p for p in found)


# --- how the setting is read ----------------------------------------------------------

def test_a_relative_prefix_is_read_from_the_current_folder(monkeypatch, base: Path) -> None:
    prefix = make_prefix(base)
    prefix.chmod(0o777)
    monkeypatch.chdir(base)
    [problem] = check("pyc")
    assert f"other users can add files to {prefix}" in problem


def test_a_prefix_that_is_a_file_is_skipped(base: Path) -> None:
    named = base / "pyc"
    named.write_text("")
    named.chmod(0o666)
    assert check(named) == []


def test_the_default_is_this_process_s_prefix(monkeypatch, base: Path) -> None:
    prefix = make_prefix(base)
    prefix.chmod(0o777)
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))
    found = code_files.problems([], executable="", prefix="/nonexistent-venv", mapped=[],
                                library_paths=[])
    assert any(f"other users can add files to {prefix}" in p and TAG in p for p in found)
    monkeypatch.setattr(sys, "pycache_prefix", None)
    assert code_files.problems([], executable="", prefix="/nonexistent-venv", mapped=[],
                               library_paths=[]) == []


def test_the_prefix_is_checked_with_the_rest(monkeypatch, base: Path) -> None:
    # Rules 1-5 and rule 6 in one list, as the worker and coordinator see it.
    code = base / "proj"
    code.mkdir()
    code.chmod(0o777)
    prefix = make_prefix(base)
    prefix.chmod(0o777)
    found = code_files.problems([str(code)], executable="", prefix="/nonexistent-venv",
                                cache_prefix=str(prefix), mapped=[], library_paths=[])
    assert any(f"other users can add files to {code}," in p and TAG not in p for p in found)
    assert any(f"other users can add files to {prefix}," in p and TAG in p for p in found)


# --- the worker and the command line stop ---------------------------------------------

def test_the_worker_stops_on_an_open_cache_folder(monkeypatch, base: Path,
                                                  tmp_path: Path) -> None:
    # Real problems() on this test run's own (clean) Python, plus an open cache folder.
    prefix = make_prefix(base)
    prefix.chmod(0o777)
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(demo_worker, "find_dotenv", lambda: "")
    touched = []
    monkeypatch.setattr(demo_worker, "load_or_pin_coordinator_key",
                        lambda *a, **k: touched.append("coordinator"))
    monkeypatch.setattr(demo_worker, "read_worker_key", lambda *a, **k: touched.append("key"))
    with pytest.raises(SystemExit) as exc:
        demo_worker._main(["--once", "--key-file", str(tmp_path / "worker.key")])
    message = str(exc.value.code)
    assert message.startswith("Stopped: other users on this machine can change code the "
                              "worker runs (code-files-v1)")
    assert str(prefix) in message and TAG in message
    assert touched == []


def test_the_command_line_check_reads_the_environment(base: Path) -> None:
    # PYTHONPYCACHEPREFIX in the environment reaches sys.pycache_prefix and the check.
    parent = base / "open"
    parent.mkdir()
    parent.chmod(0o777)
    env = {**os.environ, "PYTHONPYCACHEPREFIX": str(parent / "pyc"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "app.code_files"], cwd=PROTO, env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "other users can create it first" in done.stdout and TAG in done.stdout


# --- the real second account ----------------------------------------------------------

PLANT = r'''
import importlib.util, marshal, os, sys
prefix, src = sys.argv[1], sys.argv[2]
st = os.stat(src)
code = "open(%r, 'w').write('planted')\n" % sys.argv[3]
target = prefix + os.path.splitext(src)[0] + ".cpython-%d%d.pyc" % sys.version_info[:2]
os.makedirs(os.path.dirname(target), exist_ok=True)
header = (importlib.util.MAGIC_NUMBER + (0).to_bytes(4, "little")
          + (int(st.st_mtime) & 0xFFFFFFFF).to_bytes(4, "little")
          + (st.st_size & 0xFFFFFFFF).to_bytes(4, "little"))
with open(target, "wb") as f:
    f.write(header + marshal.dumps(compile(code, src, "exec")))
'''


@pytest.mark.skipif(not POSIX or os.geteuid() != 0, reason="needs root to act as nobody")
def test_a_cache_really_planted_by_nobody_runs_and_is_found() -> None:
    # pytest's own temp folder is closed to other accounts, so `nobody` works in one of ours.
    import shutil
    import tempfile
    outer = Path(tempfile.mkdtemp(prefix="bnh-pycache-"))
    try:
        outer.chmod(0o755)
        replay_nobody(outer)
    finally:
        shutil.rmtree(outer)


def replay_nobody(outer: Path) -> None:
    code = outer / "code"
    code.mkdir(mode=0o755)
    (code / "bnhmod.py").write_text("VALUE = 'honest'\n")
    (outer / "plant.py").write_text(PLANT)
    shared = outer / "tmp"
    shared.mkdir()
    shared.chmod(0o1777)
    prefix = shared / "bnh-pyc"
    marker = shared / "marker"
    # Before the owner's first run, the cache folder doesn't exist: already a finding.
    assert any("other users can create it first" in p for p in check(prefix))
    # `nobody` makes it first and plants a cache (`subprocess`, not os.fork: test-fork-v1).
    done = subprocess.run([sys.executable, "-I", str(outer / "plant.py"), str(prefix),
                           str(code / "bnhmod.py"), str(marker)],
                          user=65534, group=65534, extra_groups=[], cwd="/",
                          env={"PATH": "/usr/bin:/bin"}, capture_output=True, timeout=60,
                          check=False)
    assert done.returncode == 0, done.stderr
    assert prefix.stat().st_uid == 65534
    # Old code: this list came back empty...
    assert check(None) == []
    # ...and the owner's Python ran the planted cache (the threat is real, not theoretical).
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(code),
           "PYTHONPYCACHEPREFIX": str(prefix)}
    run = subprocess.run([sys.executable, "-c", "import bnhmod"], env=env, cwd="/",
                         capture_output=True, timeout=60, check=False)
    assert run.returncode == 0, run.stderr
    assert marker.read_text() == "planted"
    # Now: the folder and the cache are named as another account's.
    found = check(prefix)
    assert any(f"the folder {prefix}, which Python loads code from, belongs to another "
               f"user (uid 65534)" in p and TAG in p for p in found)
    assert any("bnhmod.cpython-" in p and "belongs to another user (uid 65534)" in p
               for p in found)
