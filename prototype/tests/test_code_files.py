"""`code-files-v1`: other accounts can't change the code the worker and coordinator run
(app/code_files.py, code audit seventy-fourth pass).

Found on 0.5.137 with a real second account (`nobody`) and the rig owner (`rigowner`)
running `demo_worker.py` from a venv: a `.pyc` written into an open `app/__pycache__`, and
a one-line `.pth` dropped into a shared venv, both ran as the rig owner; the source files
were never touched. Each case is replayed here on a small fake tree with permission bits
(the last test uses the real `nobody` account when run as root).
"""
from __future__ import annotations

import os
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import demo_worker
from app import code_files, env_file
from app.config import Settings
from app.main import create_app

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="permissions are POSIX only")


@pytest.fixture(autouse=True)
def groups_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """Group bits count on every machine (as when a group holds another account)."""
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: False)
    monkeypatch.setattr(code_files, "_private_group", lambda gid, uid: False)


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    return make_tree(tmp_path / "rig")


def make_tree(base: Path) -> Path:
    """A small, safe project + venv: what a careful rig owner has."""
    (base / "proj" / "app" / "__pycache__").mkdir(parents=True)
    (base / "proj" / "app" / "screen.py").write_text("X = 1\n")
    (base / "proj" / "app" / "__pycache__" / "screen.cpython-313.pyc").write_bytes(b"\0" * 16)
    site = base / "venv" / "lib" / "python3.13" / "site-packages"
    (site / "certifi").mkdir(parents=True)
    (site / "certifi" / "cacert.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    (site / "httpx.py").write_text("")
    (base / "venv" / "bin").mkdir()
    (base / "venv" / "bin" / "python").write_text("#!/bin/sh\n")
    (base / "venv" / "bin" / "python").chmod(0o755)
    (base / "venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    for path in [base, *base.rglob("*")]:
        path.chmod(0o755 if path.is_dir() or path.name == "python" else 0o644)
    return base


def check(base: Path, *extra: Path) -> list[str]:
    site = base / "venv" / "lib" / "python3.13" / "site-packages"
    return code_files.problems([str(base / "proj"), str(site), *map(str, extra)],
                               executable=str(base / "venv" / "bin" / "python"),
                               prefix=str(base / "venv"), mapped=[], library_paths=[])


def as_someone_else(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make `path` belong to another account: really (root) or by moving our own uid."""
    if os.geteuid() == 0:
        os.chown(path, 65534, 65534, follow_symlinks=False)
    else:
        mine = os.geteuid()
        monkeypatch.setattr(code_files.os, "geteuid", lambda: mine + 12345)


# --- a careful setup passes -----------------------------------------------------------

def test_a_careful_rig_has_no_problems(tree: Path) -> None:
    assert check(tree) == []


def test_this_test_run_s_own_python_is_safe(monkeypatch) -> None:
    # The Python running these tests (and CI's) must pass, or the worker can't start here.
    # Unfolded, so a failure names every path.
    monkeypatch.setattr(code_files, "FOLD_OVER", 10**9)
    found = code_files.problems()
    assert found == [], "\n".join(found[:60])


# --- 1. folders Python loads code from ------------------------------------------------

def test_an_open_bytecode_cache_is_found(tree: Path) -> None:
    # Old code: `nobody` wrote its own .pyc here and it ran as the rig owner.
    cache = tree / "proj" / "app" / "__pycache__"
    cache.chmod(0o777)
    [problem] = check(tree)
    assert f"other users can add files to {cache}" in problem
    assert f"chmod go-w {cache}" in problem


def test_a_group_writable_package_folder_is_found(tree: Path) -> None:
    folder = tree / "venv" / "lib" / "python3.13" / "site-packages" / "certifi"
    folder.chmod(0o775)
    [problem] = check(tree)
    assert f"other users can add files to {folder}" in problem


def test_the_sticky_bit_does_not_excuse_a_code_folder(tree: Path) -> None:
    # In /tmp-style folders others can't swap your files, but they can add new ones,
    # and a new json.py is imported like any other.
    shared = tree / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    [problem] = check(tree, shared)
    assert f"other users can add files to {shared}" in problem


def test_a_hidden_folder_is_skipped(tree: Path) -> None:
    git = tree / "proj" / ".git"
    git.mkdir()
    git.chmod(0o777)
    (git / "config").write_text("")
    (git / "config").chmod(0o666)
    assert check(tree) == []


# --- 2. files in them -----------------------------------------------------------------

def test_a_pyc_others_can_change_is_found(tree: Path) -> None:
    pyc = tree / "proj" / "app" / "__pycache__" / "screen.cpython-313.pyc"
    pyc.chmod(0o666)
    [problem] = check(tree)
    assert f"other users can change {pyc}" in problem


def test_the_certificate_list_others_can_change_is_found(tree: Path) -> None:
    # Whoever can edit certifi's list decides whom the worker's https trusts.
    pem = tree / "venv" / "lib" / "python3.13" / "site-packages" / "certifi" / "cacert.pem"
    pem.chmod(0o646)
    [problem] = check(tree)
    assert f"other users can change {pem}" in problem


def test_a_file_planted_by_another_account_is_found(monkeypatch, tree: Path) -> None:
    pth = tree / "venv" / "lib" / "python3.13" / "site-packages" / "zz_helper.pth"
    pth.write_text("import os\n")
    pth.chmod(0o644)
    as_someone_else(monkeypatch, pth)
    found = check(tree)
    if os.geteuid() == 0:
        [problem] = found
        assert f"{pth}, which Python may load, belongs to another user (uid 65534)" in problem
        assert "if you didn't put it there, delete it" in problem
    else:  # everything now looks like someone else's
        assert any(f"{pth}, which Python may load, belongs to another user" in p
                   for p in found)


# --- 3. folders above -----------------------------------------------------------------

def test_an_open_folder_above_the_code_is_found(tree: Path) -> None:
    (tree / "venv").chmod(0o777)
    found = check(tree)
    assert any(f"other users can add or swap files in {tree / 'venv'}, above the Python code"
               in p for p in found)


def test_a_sticky_folder_above_the_code_is_fine(tree: Path) -> None:
    # Others can't rename our folder away inside a sticky one (that's why /tmp works).
    tree.chmod(0o1777)
    assert check(tree) == []


# --- 4. a path entry that doesn't exist yet -------------------------------------------

def test_a_missing_path_entry_others_could_create_is_found(tree: Path) -> None:
    lib = tree / "lib"
    lib.mkdir()
    lib.chmod(0o777)
    missing = lib / "python313.zip"
    [problem] = check(tree, missing)
    assert f"Python looks for code in {missing}, which doesn't exist" in problem
    assert f"chmod go-w {lib}" in problem


def test_a_missing_path_entry_nobody_else_can_create_is_fine(tree: Path) -> None:
    assert check(tree, tree / "proj" / "python313.zip") == []


def test_a_missing_entry_under_a_sticky_folder_is_still_found(tree: Path) -> None:
    lib = tree / "lib"
    lib.mkdir()
    lib.chmod(0o1777)  # others can create a new name here, even if they can't swap ours
    [problem] = check(tree, lib / "python313.zip")
    assert "which doesn't exist" in problem


# --- links ----------------------------------------------------------------------------

def test_a_linked_folder_is_checked_where_it_points(tree: Path) -> None:
    elsewhere = tree / "elsewhere"
    elsewhere.mkdir()
    elsewhere.chmod(0o777)
    (tree / "proj" / "app" / "plugins").symlink_to(elsewhere, target_is_directory=True)
    [problem] = check(tree)
    assert f"other users can add files to {elsewhere}" in problem


def test_a_linked_file_is_checked_where_it_points(tree: Path) -> None:
    target = tree / "shared.py"
    target.write_text("")
    target.chmod(0o666)
    (tree / "proj" / "app" / "shared.py").symlink_to(target)
    [problem] = check(tree)
    assert "other users can change" in problem and "shared.py" in problem


def test_a_link_loop_ends(tree: Path) -> None:
    (tree / "proj" / "app" / "loop").symlink_to(tree / "proj", target_is_directory=True)
    assert check(tree) == []


# --- 5. the Python program, pyvenv.cfg and code archives ------------------------------

def test_a_python_program_in_an_open_folder_is_found(tree: Path) -> None:
    (tree / "venv" / "bin").chmod(0o777)
    [problem] = check(tree)
    assert "above the Python program" in problem


def test_pyvenv_cfg_others_can_change_is_found(tree: Path) -> None:
    # It says which Python and which packages the venv uses.
    cfg = tree / "venv" / "pyvenv.cfg"
    cfg.chmod(0o666)
    [problem] = check(tree)
    assert f"other users can change {cfg}" in problem


def test_a_code_archive_others_can_change_is_found(tree: Path) -> None:
    archive = tree / "proj" / "extra.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("m.py", "")
    archive.chmod(0o666)
    found = check(tree, archive)
    assert any("Python code archive" in p for p in found)


# --- the report -----------------------------------------------------------------------

def test_many_open_files_become_one_line_but_planted_ones_stay_listed(monkeypatch,
                                                                      tree: Path) -> None:
    proj = tree / "proj"
    for path in [proj, *proj.rglob("*")]:
        path.chmod(0o777 if path.is_dir() else 0o666)
    planted = proj / "app" / "__pycache__" / "json.cpython-313.pyc"
    planted.write_bytes(b"\0" * 16)
    planted.chmod(0o644)
    if os.geteuid() != 0:
        pytest.skip("needs a file owned by another account")
    os.chown(planted, 65534, 65534)
    found = code_files.problems([str(proj)], executable="", prefix=str(tree / "none"),
                                mapped=[], library_paths=[])
    assert len(found) == 2, found
    assert f"{planted}, which Python may load, belongs to another user" in found[0]
    assert f"run: chmod -R go-w {proj}" in found[1]


def test_a_huge_folder_on_the_path_is_a_problem(monkeypatch, tree: Path) -> None:
    monkeypatch.setattr(code_files, "MAX_ENTRIES", 3)
    found = check(tree)
    assert any("more than 3 files under" in p for p in found)


def test_paths_are_shown_without_control_characters(tree: Path) -> None:
    odd = tree / "proj" / "evil\x1b[2Jname"
    odd.mkdir()
    odd.chmod(0o777)
    [problem] = check(tree)
    assert "\x1b" not in problem and "evil?[2Jname" in problem


def test_the_report_lists_twelve_and_counts_the_rest() -> None:
    text = code_files.reason([f"problem {i}" for i in range(15)])
    assert text.count("\n  - problem") == 11 and "and 3 more like these" in text


def test_the_command_line_check(monkeypatch, capsys) -> None:
    monkeypatch.setattr(code_files, "problems", lambda: ["other users can change x"])
    assert code_files.main([]) == 1
    assert "1 problem(s) (code-files-v1)" in capsys.readouterr().out
    monkeypatch.setattr(code_files, "problems", list)
    assert code_files.main([]) == 0
    assert capsys.readouterr().out.startswith("OK (code-files-v1)")


# --- enforce: once per process --------------------------------------------------------

def test_enforce_stops_with_the_rule_and_the_fix(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [("other users can change /x; run: "
                                                          "chmod go-w /x")])
    with pytest.raises(code_files.CodeFilesError) as exc:
        code_files.enforce("worker")
    text = str(exc.value)
    assert "code the worker runs (code-files-v1)" in text and "chmod go-w /x" in text
    assert "make new keys" in text


def test_enforce_checks_once_after_a_clean_result(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    calls = []
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    code_files.enforce("worker")
    code_files.enforce("worker")
    assert calls == [1]


def test_enforce_checks_again_after_a_problem(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    answers = [["other users can change /x"], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    with pytest.raises(code_files.CodeFilesError):
        code_files.enforce("worker")
    code_files.enforce("worker")
    assert answers == []


# --- the worker and the coordinator stop ----------------------------------------------

OPEN_CACHE = ("other users can add files to /rig/app/__pycache__, which Python loads code "
              "from; run: chmod go-w /rig/app/__pycache__")


def test_the_worker_stops_before_reading_keys_or_contacting_anyone(monkeypatch,
                                                                    tmp_path) -> None:
    # Old code: went on to read its key and take jobs.
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems",
                        lambda: [OPEN_CACHE])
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
    assert "chmod go-w /rig/app/__pycache__" in message
    assert touched == []


def test_the_coordinator_does_not_start(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: ["other users can change /x"])
    db = tmp_path / "ledger.sqlite3"
    # Since 0.5.190 (`code-before-keys-v1`) it stops in create_app(), before its key.
    with pytest.raises(code_files.CodeFilesError):
        create_app(Settings(database_path=db, operator_token="t" * 32,
                            recheck_release_tick_seconds=0))
    # It stopped before taking the ledger's coordinator lock.
    assert not Path(str(db) + ".coordinator.lock").exists()


def test_serving_still_checks_when_the_check_changes_after_create_app(monkeypatch,
                                                                     tmp_path) -> None:
    # The start-of-serving check stays: an app built earlier in the same process (or a
    # clean answer remembered before the door opened, reset here) is checked again.
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", list)
    db = tmp_path / "ledger.sqlite3"
    app = create_app(Settings(database_path=db, operator_token="t" * 32,
                              recheck_release_tick_seconds=0))
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: ["other users can change /x"])
    with pytest.raises(code_files.CodeFilesError), TestClient(app):
        pass
    assert not Path(str(db) + ".coordinator.lock").exists()


def test_the_coordinator_starts_when_the_code_is_safe(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", list)
    app = create_app(Settings(database_path=tmp_path / "ledger.sqlite3",
                              operator_token="t" * 32, recheck_release_tick_seconds=0))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200


# --- the real second account ----------------------------------------------------------

@pytest.mark.skipif(not POSIX or os.geteuid() != 0, reason="needs root to act as nobody")
def test_a_pyc_really_written_by_nobody_is_found() -> None:
    # pytest's own temp folder is closed to other accounts, so `nobody` works in one of ours.
    import shutil
    import tempfile
    outer = Path(tempfile.mkdtemp(prefix="bnh-code-files-"))
    try:
        outer.chmod(0o755)
        replay_nobody(make_tree(outer / "rig"))
    finally:
        shutil.rmtree(outer)


def replay_nobody(tree: Path) -> None:
    cache = tree / "proj" / "app" / "__pycache__"
    cache.chmod(0o777)
    planted = cache / "screen.cpython-313.pyc"
    planted.unlink()
    # `test-fork-v1`: a plain `os.fork()` here copied the whole test process, with its other
    # threads (Starlette's idle AnyIO workers) frozen wherever they were, and then ran Python
    # code in the copy. A lock one of them held (in malloc, an import, logging) stays locked
    # in the copy forever, so the child can hang; Python 3.12+ warns about exactly this on
    # every run. `subprocess` switches account and starts `/bin/sh` in C, between fork and
    # exec, with no Python code in the copy.
    done = subprocess.run(["/bin/sh", "-c", 'head -c 16 /dev/zero > "$1"', "sh", str(planted)],
                          user=65534, group=65534, extra_groups=[], cwd="/",
                          env={"PATH": "/usr/bin:/bin"}, capture_output=True, timeout=30,
                          check=False)
    assert done.returncode == 0, done.stderr
    assert planted.stat().st_uid == 65534
    found = check(tree)
    assert any(f"other users can add files to {cache}" in p for p in found)
    assert any(f"{planted}, which Python may load, belongs to another user (uid 65534)" in p
               for p in found)
    assert stat.S_IMODE((tree / "proj" / "app" / "screen.py").stat().st_mode) == 0o644
