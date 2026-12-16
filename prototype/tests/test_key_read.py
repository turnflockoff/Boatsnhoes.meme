"""`key-read-v1`: tools that read the coordinator's signing key hold its shared lock while
they do (app/key_lock.py `reading()`), and a rotation's time is read once its lock is held.

Shown on 0.5.123 with real processes: `rewards report --sign` run while `key_rotation rotate`
was between writing its handover and swapping the key in printed "wrote ... signed_by=<old
key>" and exit 0, recorded the period as signed in the ledger, and `publish_report` would
later refuse that report ("a retired key can't have signed it (old key stolen or kept?)");
`key_rotation show` at the same moment said "a rotation was interrupted; run rotate to
finish it" while the rotation was still running.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from app import key_lock, key_rotation, rewards
from app.key_lock import KeyBusy
from app.key_rotation import history_path, load_history, rotate
from app.ledger import REPORT_SIGNED_EVENT, Ledger
from app.publish_report import _key_problem
from app.signing import ManifestSigner, SigningKeyError
from tests.test_key_lock import PROTOTYPE, hold_in_child, new_key, snapshot, started, stop

needs_posix = pytest.mark.skipif(os.name != "posix", reason="advisory locks are POSIX only")


def ledger_in(folder: Path) -> Path:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = folder / "db.sqlite3"
    Ledger(db)
    return db


def signed_events(db: Path) -> list[tuple]:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT at, detail FROM events WHERE event=?",
                            (REPORT_SIGNED_EVENT,)).fetchall()


def slow_rotation(key: Path) -> subprocess.Popen[str]:
    """A real `key_rotation rotate` paused right after it wrote the handover history and
    before it swapped the new key in (the moment shown on 0.5.123)."""
    code = ("import sys, time\nfrom app import key_rotation as kr\norig = kr._write_history\n"
            "def slow(path, rotations):\n    orig(path, rotations)\n"
            "    print('history written', flush=True)\n    time.sleep(120)\n"
            "kr._write_history = slow\n"
            f"sys.exit(kr.main(['rotate', '--key-file', {str(key)!r}]))\n")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=PROTOTYPE, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stdout is not None
    line = child.stdout.readline().strip()
    assert line == "history written", child.stderr.read() if child.stderr else line
    return child


def hold_reader_in_child(key: Path, role: str) -> subprocess.Popen[str]:
    code = ("import time\nfrom app import key_lock\n"
            f"cm = key_lock.reading({str(key)!r}, {role!r}); cm.__enter__()\n"
            "print('held', flush=True)\ntime.sleep(120)\n")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=PROTOTYPE, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "held", child.stderr.read() if child.stderr else ""
    return child


def sign_cli(db: Path, key: Path, out: Path, *extra: str) -> int:
    return rewards.main(["report", "--db", str(db), "--sign", "--since", "0",
                         "--key-file", str(key), "--out", str(out), *extra])


# -- signing during a rotation -------------------------------------------------------------
@needs_posix
def test_sign_refuses_in_the_middle_of_a_real_rotation_and_records_nothing(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    key, db = new_key(folder), ledger_in(folder)
    old = ManifestSigner.load(key).public_key_hex
    child = slow_rotation(key)
    out = tmp_path / "report.json"
    try:
        assert sign_cli(db, key, out) == 2
        err = capsys.readouterr().err
        assert err.startswith(f"a key rotation is running on this signing key (process "
                              f"{child.pid}, started ")
        assert "Nothing was signed or recorded." in err
        assert "Traceback" not in err and len(err.strip().splitlines()) == 1
        assert not out.exists()
        assert signed_events(db) == []  # the period is not marked signed
        assert ManifestSigner.load(key).public_key_hex == old  # still mid-rotation
    finally:
        stop(child)


@needs_posix
def test_sign_after_the_rotation_uses_the_new_key_and_publishes_cleanly(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    key, db = new_key(folder), ledger_in(folder)
    assert key_rotation.main(["rotate", "--key-file", str(key)]) == 0
    new = ManifestSigner.load(key).public_key_hex
    out = tmp_path / "report.json"
    assert sign_cli(db, key, out) == 0
    report = json.loads(out.read_text())
    assert report["signature"]["public_key"] == new
    assert _key_problem(new, report["period"]["until"], load_history(history_path(key))) is None
    assert len(signed_events(db)) == 1


@needs_posix
def test_a_report_signed_just_before_a_rotation_never_ends_after_it(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    key, db = new_key(folder), ledger_in(folder)
    old = ManifestSigner.load(key).public_key_hex
    out = tmp_path / "report.json"
    assert sign_cli(db, key, out) == 0
    assert key_rotation.main(["rotate", "--key-file", str(key)]) == 0
    report = json.loads(out.read_text())
    assert report["signature"]["public_key"] == old
    assert _key_problem(old, report["period"]["until"], load_history(history_path(key))) is None


@needs_posix
def test_rotate_takes_its_time_once_the_lock_is_held(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    """Before, the command line read the clock before asking for the lock, so a report
    signed (with the old key) in between could end after `rotated_at`."""
    key = new_key(tmp_path / "data")
    held = {"now": False}
    real_rotating = key_lock.rotating

    def watched(path):  # type: ignore[no-untyped-def]
        cm = real_rotating(path)

        class Wrap:
            def __enter__(self) -> None:
                cm.__enter__()
                held["now"] = True

            def __exit__(self, *exc: object) -> None:
                held["now"] = False
                cm.__exit__(*exc)
        return Wrap()

    monkeypatch.setattr(key_lock, "rotating", watched)
    monkeypatch.setattr(key_rotation.time, "time",
                        lambda: 2_000_000_000.0 if held["now"] else 1_000_000_000.0)
    assert key_rotation.main(["rotate", "--key-file", str(key)]) == 0
    assert load_history(history_path(key))[-1]["rotated_at"] == 2_000_000_000
    # Library callers that pass a time keep it.
    monkeypatch.setattr(key_lock, "rotating", real_rotating)
    assert rotate(key, 2_000_000_500)["rotated_at"] == 2_000_000_500


# -- show during a rotation ----------------------------------------------------------------
@needs_posix
def test_show_in_the_middle_of_a_real_rotation_says_it_is_running(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = new_key(tmp_path / "data")
    child = slow_rotation(key)
    try:
        assert key_rotation.main(["show", "--key-file", str(key)]) == 2
        out = capsys.readouterr().out
        assert out.startswith(f"error: a key rotation is running on this signing key "
                              f"(process {child.pid}, started ")
        assert "interrupted" not in out  # the old, wrong advice
        assert len(out.strip().splitlines()) == 1
    finally:
        stop(child)
    # A rotation that really was interrupted (process gone, `.next` left) is still named so.
    assert key_rotation.main(["show", "--key-file", str(key)]) == 2
    assert "a rotation was interrupted" in capsys.readouterr().out


@needs_posix
def test_show_works_beside_a_serving_coordinator(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = new_key(tmp_path / "data")
    child = hold_in_child(key, "serving")
    try:
        assert key_rotation.main(["show", "--key-file", str(key)]) == 0
        assert capsys.readouterr().out.startswith("current ")
    finally:
        stop(child)


@needs_posix
def test_show_of_a_missing_key_still_creates_nothing(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = tmp_path / "data" / "coordinator-signing.key"
    assert key_rotation.main(["show", "--key-file", str(key)]) == 2
    assert not key.exists() and not key_lock.lock_path(key).exists()


# -- a rotation while a tool reads the key -------------------------------------------------
@needs_posix
@pytest.mark.parametrize("role, what", [("sign", "a reward report is being signed"),
                                        ("show", "`key_rotation show` is reading this key")])
def test_rotate_refuses_while_a_tool_reads_the_key(tmp_path: Path, role: str, what: str) -> None:
    key = new_key(tmp_path / "data")
    child = hold_reader_in_child(key, role)
    before = snapshot(key)
    try:
        with pytest.raises(KeyBusy) as caught:
            rotate(key, None)
        message = str(caught.value)
        assert message.startswith(f"{what} with this key (process {child.pid}, started ") \
            if role == "sign" else message.startswith(f"{what} (process {child.pid}, ")
        assert "Nothing was changed." in message
        assert snapshot(key) == before
    finally:
        stop(child)
    assert rotate(key, None)["sequence"] == 1  # free again once the reader is done


@needs_posix
def test_a_reader_leaves_a_serving_coordinators_note_alone(tmp_path: Path) -> None:
    """Otherwise, after one report was signed beside a running coordinator, `rotate` would
    blame a long-finished signer instead of naming the coordinator."""
    folder = tmp_path / "data"
    client = started(folder)
    key = folder / "coordinator-signing.key"
    try:
        with key_lock.reading(key, key_lock.ROLE_SIGN):
            pass
        reader = hold_reader_in_child(key, "sign")
        try:
            with pytest.raises(KeyBusy) as caught:
                rotate(key, None)
            assert str(caught.value).startswith(
                f"a coordinator is running with this signing key (process {os.getpid()}, ")
        finally:
            stop(reader)
    finally:
        client.__exit__(None, None, None)


@needs_posix
def test_signing_beside_a_serving_coordinator_still_works(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    child_db = ledger_in(folder)
    key = new_key(folder)
    coordinator = hold_in_child(key, "serving")
    other_reader = hold_reader_in_child(key, "show")
    try:
        out = tmp_path / "report.json"
        assert sign_cli(child_db, key, out) == 0
        assert json.loads(out.read_text())["signature"]["public_key"] == \
            ManifestSigner.load(key).public_key_hex
    finally:
        stop(other_reader)
        stop(coordinator)


@needs_posix
def test_a_coordinator_starts_while_a_report_is_being_signed(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    key = new_key(folder)
    reader = hold_reader_in_child(key, "sign")
    try:
        client = started(folder)
        try:
            assert client.app.state.signing_key_lock.held
        finally:
            client.__exit__(None, None, None)
    finally:
        stop(reader)


@needs_posix
def test_a_coordinator_starting_in_a_readers_instant_alone_names_the_reader(
        tmp_path: Path) -> None:
    folder = tmp_path / "data"
    key = new_key(folder)
    # The instant a reader holds the lock alone (exclusive, before turning it shared).
    code = ("import fcntl, os, time\nfrom app import key_lock\n"
            f"fd = key_lock._open(key_lock.lock_path({str(key)!r}))\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\nkey_lock._note(fd, 'sign')\n"
            "print('held', flush=True)\ntime.sleep(120)\n")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=PROTOTYPE, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stdout is not None and child.stdout.readline().strip() == "held"
    try:
        with pytest.raises(KeyBusy) as caught:
            started(folder)
        assert str(caught.value).startswith("a reward report is being signed with this key "
                                            f"(process {child.pid}, ")
        assert "Start the coordinator again in a moment." in str(caught.value)
    finally:
        stop(child)


@needs_posix
def test_a_killed_signer_frees_the_key(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    reader = hold_reader_in_child(key, "sign")
    stop(reader, signal.SIGKILL)
    assert rotate(key, None)["sequence"] == 1


# -- what a reader refuses -----------------------------------------------------------------
@needs_posix
def test_sign_refuses_a_planted_lock_link_in_one_line(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    key, db = new_key(folder), ledger_in(folder)
    target = tmp_path / "elsewhere"
    target.write_text("x")
    key_lock.lock_path(key).symlink_to(target)
    out = tmp_path / "report.json"
    assert sign_cli(db, key, out) == 2
    err = capsys.readouterr().err
    assert "lock file" in err and "Traceback" not in err
    assert not out.exists() and signed_events(db) == []
    assert target.read_text() == "x"


def test_sign_with_no_key_file_still_creates_none(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    db = ledger_in(folder)
    key = folder / "coordinator-signing.key"
    assert sign_cli(db, key, tmp_path / "r.json") == 2
    assert "not found" in capsys.readouterr().err
    assert not key.exists() and not key_lock.lock_path(key).exists()


def test_reading_needs_a_known_role(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    with pytest.raises(ValueError), key_lock.reading(key, "coordinator"):
        pass


@pytest.mark.parametrize("note, shown", [
    (b"pid=12 since=2026-12-05T10:00:00Z role=sign\n", True),
    (b"pid=12 since=2026-12-05T10:00:00Z role=show\n", True),
    (b"pid=12 since=2026-12-05T10:00:00Z role=signer\n", False),
    (b"pid=12 since=2026-12-05T10:00:00Z role=sign\x1b[2J\n", False),
])
def test_only_strict_reader_notes_are_shown(tmp_path: Path, note: bytes, shown: bool) -> None:
    path = tmp_path / "x.lock"
    path.write_bytes(note)
    fd = os.open(path, os.O_RDONLY)
    try:
        role, who = key_lock._holder(fd)
    finally:
        os.close(fd)
    assert (role in ("sign", "show")) is shown
    assert (who == " (process 12, started 2026-12-05T10:00:00Z)") is shown


def test_keybusy_is_still_a_signing_key_error() -> None:
    assert issubclass(KeyBusy, SigningKeyError)
    assert key_lock.READ_RULE == "key-read-v1"
