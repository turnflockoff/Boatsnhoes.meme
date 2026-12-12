"""`ledger_copy export` keeps its unredacted scratch file private, never breaks another
export and never replaces a file (`copy-export-v2`, code audit sixty-eighth pass, 0.5.132).

Before, every export built its copy under one fixed name (`<out>.partial`), made by SQLite
with the usual permissions (0644), deleted whatever was there first, and moved it into
place with a replace. Shown on 0.5.131 with real processes (docs/BUILD-LOG.md): until
redaction finished that file was the whole ledger (hidden-test answers, prompts, AI
answers), readable by every user while the ledger is owner-only, and `kill -9` left it in
the folder, where git didn't ignore it; two exports to the same name at once crashed each
other (once both, no copy at all); a file saved at the name meanwhile was replaced (exit
0); a missing folder was a traceback.
"""
from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from app import backup, ledger_copy, out_file, scratch_file
from app.ledger import COPY_MADE_EVENT
from app.ledger_copy import CopyError, export_copy
from tests.test_audits import T0, make, pinned  # noqa: F401  (pytest fixture)
from tests.test_ledger_copy import ANSWER, EXPECTED, PROMPT, UNTIL, busy_period
from tests.test_rewards import sha_job

PROTOTYPE = Path(__file__).resolve().parents[1]
REPO = PROTOTYPE.parent
NOW = T0 + 1000
SECRETS = (PROMPT.encode(), ANSWER.encode(), EXPECTED.encode())


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def scratch(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if ".partial" in p.name
                  or p.name.endswith(".staging"))


def records(ledger_path: Path) -> int:
    with closing(sqlite3.connect(ledger_path)) as db:
        return db.execute("SELECT COUNT(*) FROM events WHERE event = ?",
                          (COPY_MADE_EVENT,)).fetchone()[0]


def secret_ledger(tmp_path: Path) -> Path:
    client, clock, ledger = make(tmp_path / "live")
    busy_period(client)
    clock.t += 200
    return ledger.path


def plain_ledger(tmp_path: Path, jobs: int = 3) -> Path:
    client, clock, ledger = make(tmp_path / "live")
    for i in range(jobs):
        sha_job(client, "wk-a", payload=f"boat-{i}")
    clock.t += 200
    return ledger.path


def pause_first_redact(monkeypatch, during):
    """Run `during(scratch_path)` inside the first export's redaction transaction, after
    every row was redacted but before COMMIT (so the -journal still holds the old rows)."""
    real = ledger_copy._redact
    calls = []

    def redact(db, *a, **k):
        counts = real(db, *a, **k)
        calls.append(1)
        if len(calls) == 1:
            path = Path(db.execute("PRAGMA database_list").fetchone()[2])
            during(path)
        return counts

    monkeypatch.setattr(ledger_copy, "_redact", redact)
    return calls


# -- the scratch file holds the whole ledger: owner-only ------------------------------------

@pytest.mark.usefixtures("pinned")
def test_the_unredacted_scratch_file_and_its_journal_are_owner_only(
        tmp_path: Path, monkeypatch) -> None:
    live = secret_ledger(tmp_path)
    out = tmp_path / "pub" / "copy.sqlite3"
    out.parent.mkdir()
    seen: dict = {}

    def during(path: Path) -> None:
        journal = Path(f"{path}-journal")
        seen["modes"] = (mode(path), mode(journal))
        # Before COMMIT the journal holds the original pages, secrets included.
        seen["journal_has_secret"] = any(s in journal.read_bytes() for s in SECRETS)
        seen["names"] = [p.name for p in scratch(out.parent)]

    pause_first_redact(monkeypatch, during)
    export_copy(live, out, UNTIL, NOW)
    assert seen["journal_has_secret"]  # what makes the modes matter
    assert seen["modes"] == (0o600, 0o600)  # 0.5.131: 0644, readable by every user
    assert all(scratch_file.is_partial_of(out, n.removesuffix("-journal"))
               for n in seen["names"])
    assert mode(out) == 0o644  # the finished, redacted copy is meant to be published
    assert not any(s in out.read_bytes() for s in SECRETS)
    assert scratch(out.parent) == []


def test_the_copy_is_readable_by_others_whatever_the_umask(tmp_path: Path) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"
    old = os.umask(0o077)
    try:
        export_copy(live, out, UNTIL, NOW)
    finally:
        os.umask(old)
    assert mode(out) == 0o644


# -- never replaces, never breaks another export -------------------------------------------

def test_a_file_saved_at_the_name_during_an_export_is_kept(tmp_path: Path, monkeypatch) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"
    pause_first_redact(monkeypatch, lambda _p: out.write_bytes(b"keep me"))
    with pytest.raises(CopyError, match="appeared while the copy was being made"):
        export_copy(live, out, UNTIL, NOW)
    assert out.read_bytes() == b"keep me"  # 0.5.131: replaced by the copy, exit 0
    assert records(live) == 0  # not shared, so not recorded
    assert scratch(tmp_path) == []


def test_a_second_export_to_the_same_name_leaves_the_first_ones_file_alone(
        tmp_path: Path, monkeypatch) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "pub" / "copy.sqlite3"
    out.parent.mkdir()
    ready, go_on = threading.Event(), threading.Event()
    result: dict = {}

    def during(path: Path) -> None:
        result["first_scratch"] = path
        ready.set()
        assert go_on.wait(30)

    pause_first_redact(monkeypatch, during)

    def first() -> None:
        try:
            export_copy(live, out, UNTIL, NOW)
            result["first"] = "ok"
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            result["first"] = exc

    t = threading.Thread(target=first)
    t.start()
    assert ready.wait(30)
    assert scratch_file.sweep_leftovers(out) == 0  # a live run's file: left alone
    second = export_copy(live, out, UNTIL, NOW + 1)  # 0.5.131: deleted the first's file
    assert result["first_scratch"].exists()
    go_on.set()
    t.join(30)
    assert isinstance(result["first"], CopyError), result["first"]  # not a traceback
    assert "appeared while the copy was being made" in str(result["first"])
    assert ledger_copy.copy_info(out)["until"] == UNTIL
    assert second["file_sha256"] == ledger_copy._file_sha256(out)
    assert records(live) == 1
    assert scratch(out.parent) == []


# PAUSE: sleep that long mid-redaction (after writing READY). WAIT_FOR (test-overlap-v1,
# 0.5.146): instead of a fixed pause, wait mid-redaction until that file exists (at most 60 s),
# so "the other export is mid-copy too" is a fact, not a guess about how fast a busy machine
# starts a second Python. READY alone just says "I am mid-redaction now".
DRIVER = (
    "import os, sys, time\n"
    "from app import ledger_copy\n"
    "pause = float(os.environ.get('PAUSE', '0'))\n"
    "wait_for = os.environ.get('WAIT_FOR')\n"
    "if pause or wait_for or os.environ.get('READY'):\n"
    "    real = ledger_copy._redact\n"
    "    def slow(*a, **k):\n"
    "        open(os.environ['READY'], 'w').close()\n"
    "        time.sleep(pause)\n"
    "        deadline = time.monotonic() + 60\n"
    "        while wait_for and not os.path.exists(wait_for) and time.monotonic() < deadline:\n"
    "            time.sleep(0.02)\n"
    "        return real(*a, **k)\n"
    "    ledger_copy._redact = slow\n"
    f"ledger_copy.time.time = lambda: {float(NOW)}\n"
    "sys.exit(ledger_copy.main(sys.argv[1:]))\n"
)


def cli(live: Path, out: Path, **env: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", DRIVER, "export", "--db", str(live), "--until", str(UNTIL),
         "--out", str(out)], cwd=PROTOTYPE, env={**os.environ, **env},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@pytest.mark.parametrize("round_", range(3))
def test_two_real_exports_at_once_make_one_copy_and_one_plain_refusal(
        tmp_path: Path, round_: int) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "pub" / "copy.sqlite3"
    out.parent.mkdir()
    ready = tmp_path / "ready"
    b_ready = tmp_path / "b-ready"
    # The first waits mid-redaction until the second is mid-redaction too, so they always
    # overlap. Before 0.5.146 it slept a fixed 2 s; on a busy machine the second Python took
    # longer than that to start, found the finished copy and gave the up-front "already
    # exists" refusal instead (also correct, but not the case this test is about).
    a = cli(live, out, READY=str(ready), WAIT_FOR=str(b_ready))
    deadline = time.monotonic() + 60
    while not ready.exists():
        assert a.poll() is None, a.communicate()
        assert time.monotonic() < deadline
        time.sleep(0.02)
    b = cli(live, out, READY=str(b_ready))
    outs = [p.communicate(timeout=120) for p in (a, b)]
    codes = sorted(p.returncode for p in (a, b))
    text = "".join(o + e for o, e in outs)
    assert "Traceback" not in text, text
    assert codes == [0, 2], text  # 0.5.131: one or both crashed
    assert "appeared while the copy was being made" in text
    assert ledger_copy.copy_info(out)["until"] == UNTIL
    assert records(live) == 1
    assert [p.name for p in out.parent.iterdir()] == ["copy.sqlite3"]


def test_kill_9_leaves_an_owner_only_leftover_the_next_export_removes(tmp_path: Path) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "pub" / "copy.sqlite3"
    out.parent.mkdir()
    ready = tmp_path / "ready"
    p = cli(live, out, PAUSE="60", READY=str(ready))
    deadline = time.monotonic() + 60
    while not ready.exists():
        assert p.poll() is None, p.communicate()
        assert time.monotonic() < deadline
        time.sleep(0.02)
    p.send_signal(signal.SIGKILL)
    p.communicate(timeout=30)
    left = scratch(out.parent)
    assert left and all(mode(f) == 0o600 for f in left)  # 0.5.131: 0644, whole ledger
    assert all(scratch_file.is_partial_of(out, f.name) for f in left)
    export_copy(live, out, UNTIL, NOW)
    assert scratch(out.parent) == []
    assert ledger_copy.copy_info(out)["until"] == UNTIL


def test_a_leftover_from_an_older_version_is_still_removed(tmp_path: Path) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"
    for name in ("copy.sqlite3.partial", "copy.sqlite3.partial-journal"):
        shutil.copyfile(live, tmp_path / name)  # what a killed 0.5.131 export left
    export_copy(live, out, UNTIL, NOW)
    assert scratch(tmp_path) == []


# -- the name is checked before anything is copied ------------------------------------------

def test_a_link_to_nothing_is_refused_and_left_alone(tmp_path: Path) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"
    out.symlink_to(tmp_path / "elsewhere.sqlite3")
    with pytest.raises(CopyError, match="already exists"):
        export_copy(live, out, UNTIL, NOW)
    assert out.is_symlink() and os.readlink(out) == str(tmp_path / "elsewhere.sqlite3")
    assert records(live) == 0 and scratch(tmp_path) == []


def test_a_missing_folder_is_a_plain_refusal_before_any_copying(
        tmp_path: Path, monkeypatch, capsys) -> None:
    live = plain_ledger(tmp_path)
    called = []
    monkeypatch.setattr(ledger_copy, "_redact", lambda *a, **k: called.append(1))
    with pytest.raises(CopyError, match="does not exist; make it first"):
        export_copy(live, tmp_path / "nope" / "copy.sqlite3", UNTIL, NOW)
    assert called == []
    monkeypatch.setattr(ledger_copy.time, "time", lambda: float(NOW))
    assert ledger_copy.main(["export", "--db", str(live), "--until", str(UNTIL),
                             "--out", str(tmp_path / "nope" / "copy.sqlite3")]) == 2
    err = capsys.readouterr().err
    assert "Nothing was written or recorded" in err and "Traceback" not in err
    assert records(live) == 0


def test_a_failed_placing_records_nothing_and_leaves_nothing(tmp_path: Path, monkeypatch) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"

    def no_room(staged, path, **_k):
        out_file.discard(staged)
        raise out_file.OutFileError(f"couldn't write {path}: No space left on device")

    monkeypatch.setattr(out_file, "place", no_room)
    with pytest.raises(CopyError, match="No space left on device"):
        export_copy(live, out, UNTIL, NOW)
    assert not os.path.lexists(out) and records(live) == 0 and scratch(tmp_path) == []


def test_a_sqlite_error_mid_export_is_a_plain_refusal(tmp_path: Path, monkeypatch) -> None:
    live = plain_ledger(tmp_path)
    out = tmp_path / "copy.sqlite3"

    def broken(*_a, **_k):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ledger_copy, "_redact", broken)
    with pytest.raises(CopyError, match="export failed: database or disk is full"):
        export_copy(live, out, UNTIL, NOW)
    assert not os.path.lexists(out) and records(live) == 0 and scratch(tmp_path) == []


# -- shared helpers and the git safety net --------------------------------------------------

def test_backup_and_export_share_one_scratch_file_implementation() -> None:
    assert backup._new_partial is scratch_file.new_partial
    assert backup.sweep_leftovers is scratch_file.sweep_leftovers
    assert backup._is_partial_of is scratch_file.is_partial_of


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(),
                    reason="needs the git checkout")
@pytest.mark.parametrize("name", [
    "prototype/ledger-copy.sqlite3.partial",                       # before 0.5.132
    "prototype/.ledger-copy.sqlite3.0123456789abcdef.partial",
    "prototype/.ledger-copy.sqlite3.0123456789abcdef.partial-journal",
    "reports/.period-1.sqlite3.0123456789abcdef.partial",
    "prototype/data/.b.sqlite3.0123456789abcdef.staging",
])
def test_git_never_picks_up_a_scratch_file(name: str) -> None:
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=REPO,
                       check=False)
    assert r.returncode == 0, f"{name} is not ignored by git"


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(),
                    reason="needs the git checkout")
def test_git_still_sees_the_copy_itself() -> None:
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index",
                        "reports/period-1.sqlite3"], cwd=REPO, check=False)
    assert r.returncode == 1  # published copies live in reports/ and must be committable
