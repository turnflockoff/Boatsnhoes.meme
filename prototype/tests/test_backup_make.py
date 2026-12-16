"""`backup make` never breaks another backup and never replaces a file (`backup-make-v2`,
code audit sixty-seventh pass, 0.5.131).

Before, every `make` built its snapshot under one fixed name (`<out>.partial`), deleted
whatever was there first, and moved it into place with `os.replace`. Shown on 0.5.130
with real processes (docs/BUILD-LOG.md): two runs to the same `--out` at once deleted
each other's snapshot mid-copy (both failed, "disk I/O error", no backup at all; or one
crashed with a traceback), and a file saved at the name while a backup ran was silently
replaced (exit 0).
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app import backup, out_file
from app.ledger import Ledger

PROTOTYPE = Path(__file__).resolve().parents[1]


def ledger(tmp_path: Path, rows: int = 0) -> Path:
    live = tmp_path / "data" / "db.sqlite3"
    Ledger(live).close()
    if rows:
        with sqlite3.connect(live) as db:
            db.executemany(
                "INSERT INTO events(job_id, worker_id, event, detail, at) VALUES (?,?,?,?,?)",
                ((f"job-{i}", "wk-a", "note", "x" * 400, 1_800_000_000 + i)
                 for i in range(rows)))
    return live


def partials(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if ".partial" in p.name
                  or p.name.endswith(".staging")) if folder.exists() else []


def pause_first_vet(monkeypatch, during):
    """Run `during(path)` inside the first `vet` call (after the snapshot is written, before
    it gets its real name), then carry on as usual."""
    real = backup.vet
    calls = []

    def vet(path):
        calls.append(path)
        if len(calls) == 1:
            during(Path(path))
        return real(path)

    monkeypatch.setattr(backup, "vet", vet)
    return calls


# -- the two failures shown on 0.5.130 --------------------------------------------------------

def test_a_file_saved_at_the_name_during_a_backup_is_kept(tmp_path: Path, monkeypatch) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    pause_first_vet(monkeypatch, lambda _p: out.write_bytes(b"keep me"))
    with pytest.raises(backup.BackupError, match="appeared while the backup was being made"):
        backup.make_backup(live, out)
    assert out.read_bytes() == b"keep me"  # 0.5.130: replaced by the backup, exit 0
    assert partials(out.parent) == []


def test_a_second_backup_to_the_same_name_leaves_the_first_ones_file_alone(
        tmp_path: Path, monkeypatch) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    seen: dict = {}
    go_on = threading.Event()

    def during(path: Path) -> None:
        seen["first_partial"] = path
        seen["ready"].set()
        assert go_on.wait(30)

    seen["ready"] = threading.Event()
    pause_first_vet(monkeypatch, during)
    first: dict = {}

    def run_first() -> None:
        try:
            first["result"] = backup.make_backup(live, out)
        except backup.BackupError as exc:
            first["error"] = str(exc)

    t = threading.Thread(target=run_first, daemon=True)
    t.start()
    try:
        assert seen["ready"].wait(30)
        second = backup.make_backup(live, out)  # runs to the end while the first waits
        # 0.5.130: the second run deleted the first one's snapshot when it started.
        assert seen["first_partial"].exists()
        assert seen["first_partial"].stat().st_size > 0
    finally:
        go_on.set()
        t.join(30)
    assert "result" not in first
    assert "appeared while the backup was being made" in first["error"]
    assert backup._file_sha256(out) == second["sha256"]  # what was printed is what's there
    assert backup.vet(out)["consistency_problems"] == []
    assert partials(out.parent) == []


def test_two_real_backups_at_once_give_one_backup_and_one_plain_refusal(
        tmp_path: Path) -> None:
    live = ledger(tmp_path, rows=60_000)  # ~30 MB: each run takes long enough to overlap
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    for n in range(3):
        out = tmp_path / "backups" / f"same-{n}.sqlite3"
        cmd = [sys.executable, "-m", "app.backup", "make", "--db", str(live), "--out",
               str(out)]
        runs = [subprocess.Popen(cmd, cwd=PROTOTYPE, env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True) for _ in range(2)]
        done = [(p.wait(120), *p.communicate()) for p in runs]
        codes = sorted(code for code, _o, _e in done)
        assert codes == [0, 2], done  # 0.5.130: [2, 2] (no backup at all) or [0, 1]
        for code, stdout, stderr in done:
            assert "Traceback" not in stderr
            if code == 0:
                assert json.loads(stdout)["sha256"] == backup._file_sha256(out)
            else:
                assert "already exists" in stderr or "appeared while the backup" in stderr
        assert backup.vet(out)["consistency_problems"] == []
    assert partials(tmp_path / "backups") == []


# -- leftovers of killed runs ----------------------------------------------------------------

def test_a_killed_runs_leftovers_go_but_a_running_backups_file_and_other_names_stay(
        tmp_path: Path) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    out.parent.mkdir(mode=0o700)
    dead = out.parent / f".b.sqlite3.{'a' * 16}.partial"
    dead.write_bytes(b"half a backup")
    Path(f"{dead}-journal").write_bytes(b"j")
    busy = out.parent / f".b.sqlite3.{'b' * 16}.partial"
    busy.write_bytes(b"a backup still running")
    others = [out.parent / f".b.sqlite3.{'c' * 15}.partial",   # not our token shape
              out.parent / f".c.sqlite3.{'d' * 16}.partial",   # another backup's name
              out.parent / "b.sqlite3.partial"]                # someone else's file
    for o in others:
        o.write_bytes(b"not ours")
    holder = os.open(busy, os.O_RDONLY)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX)
        backup.make_backup(live, out)
        assert not dead.exists() and not Path(f"{dead}-journal").exists()
        assert busy.read_bytes() == b"a backup still running"
        assert all(o.read_bytes() == b"not ours" for o in others)
    finally:
        os.close(holder)


def test_a_partial_left_by_kill_9_is_removed_by_the_next_make(tmp_path: Path) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    out.parent.mkdir(mode=0o700)
    code = ("import sys, time; from pathlib import Path; from app import backup; "
            "p, fd = backup._new_partial(Path(sys.argv[1])); "
            "p.write_bytes(b'half'); print(p, flush=True); time.sleep(60)")
    proc = subprocess.Popen([sys.executable, "-c", code, str(out)], cwd=PROTOTYPE,
                            stdout=subprocess.PIPE, text=True)
    left = Path(proc.stdout.readline().strip())
    assert left.exists()
    assert backup.sweep_leftovers(out) == 0  # still running: left alone
    proc.send_signal(signal.SIGKILL)
    proc.wait(10)
    proc.stdout.close()
    assert left.exists()
    backup.make_backup(live, out)
    assert not left.exists()
    assert partials(out.parent) == []


def test_the_working_file_is_owner_only_and_locked_from_the_moment_it_has_its_name(
        tmp_path: Path) -> None:
    out = tmp_path / "b.sqlite3"
    os.umask(0o022)
    partial, fd = backup._new_partial(out)
    try:
        assert partial.name.startswith(".b.sqlite3.") and partial.name.endswith(".partial")
        assert backup._is_partial_of(out, partial.name)
        assert partial.stat().st_mode & 0o777 == 0o600
        other = os.open(partial, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(other)
        assert backup.sweep_leftovers(out) == 0 and partial.exists()
        assert not list(tmp_path.glob("*.staging"))
    finally:
        os.close(fd)
        partial.unlink()


# -- no hard links (a FAT-formatted USB stick) -------------------------------------------------

def no_links(monkeypatch) -> None:
    def link(*_a, **_k):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(os, "link", link)


def test_without_hard_links_the_backup_is_an_owner_only_copy(tmp_path: Path,
                                                             monkeypatch) -> None:
    live = ledger(tmp_path, rows=3_000)
    out = tmp_path / "usb" / "b.sqlite3"
    no_links(monkeypatch)
    os.umask(0o022)
    made = backup.make_backup(live, out)
    assert out.stat().st_mode & 0o777 == 0o600  # a backup holds every hidden-test answer
    assert made["sha256"] == backup._file_sha256(out)
    assert backup.vet(out)["consistency_problems"] == []
    assert partials(out.parent) == []


def test_without_hard_links_a_file_that_appeared_is_kept(tmp_path: Path,
                                                         monkeypatch) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "usb" / "b.sqlite3"
    no_links(monkeypatch)
    pause_first_vet(monkeypatch, lambda _p: out.write_bytes(b"keep me"))
    with pytest.raises(backup.BackupError, match="kept as it is"):
        backup.make_backup(live, out)
    assert out.read_bytes() == b"keep me"
    assert partials(out.parent) == []


def test_a_link_at_the_name_is_refused_before_anything_is_copied(tmp_path: Path) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    out.parent.mkdir(mode=0o700)
    out.symlink_to(tmp_path / "nowhere")
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.make_backup(live, out)
    assert not (tmp_path / "nowhere").exists()
    assert partials(out.parent) == []


def test_the_cli_says_appeared_in_one_line_with_exit_2(tmp_path: Path, monkeypatch,
                                                      capsys) -> None:
    live = ledger(tmp_path)
    out = tmp_path / "backups" / "b.sqlite3"
    pause_first_vet(monkeypatch, lambda _p: out.write_bytes(b"keep me"))
    assert backup.main(["make", "--db", str(live), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "appeared while the backup was being made" in err
    assert "Nothing was written" in err and "Traceback" not in err


def test_the_report_tools_keep_their_public_mode_and_wording(tmp_path: Path,
                                                            monkeypatch) -> None:
    """`place` got two keyword options for the backup; its old callers are unchanged."""
    no_links(monkeypatch)
    os.umask(0o077)
    out = tmp_path / "r.json"
    out_file.write_new(out, b"{}\n")
    assert out.stat().st_mode & 0o777 == 0o644
    with pytest.raises(out_file.OutFileError, match="while the report was being made"):
        out_file.write_new(out, b"{}\n")


@pytest.fixture(autouse=True)
def _umask():
    old = os.umask(0o022)
    yield
    os.umask(old)


def test_a_backup_that_fails_its_check_leaves_no_working_file(tmp_path: Path) -> None:
    live = ledger(tmp_path)
    with sqlite3.connect(live) as db:
        db.execute("CREATE VIEW sneaky AS SELECT 1")  # copied, then refused by `vet`
    out = tmp_path / "backups" / "b.sqlite3"
    with pytest.raises(backup.BackupError, match="can't be trusted"):
        backup.make_backup(live, out)
    assert not out.exists()
    assert partials(out.parent) == []  # the snapshot holds every secret: never left behind
