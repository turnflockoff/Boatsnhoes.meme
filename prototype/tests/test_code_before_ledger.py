"""`code-before-ledger-v1` (code audit hundred-and-fifteenth pass, 0.5.191): the code check
(`code-files-v1`, app/code_files.py) comes before any program opens the operator's own
ledger or a backup of it, not only before keys and the operator token (0.5.190).

The ledger holds every hidden test's expected answer, enrollment codes and key hashes; the
tools that open it make one-time codes, write backups, restore, and export the redacted
copy that gets published (the redaction is this code). Shown before the fix, on a copy of
the prototype with `app/__pycache__` open to other accounts (`python -m app.code_files`
named it): `workers enroll` printed a new one-time code, `backup make` wrote a full backup,
`incident pause` paused the coordinator, `review` read the held results and `ledger_copy
export` wrote a copy for publishing, all with exit 0 and not a word.

Each test replays one of those with a fake problem list, so nothing depends on this
machine's folders. A stranger's ledger copy is still checked with the door open: anyone
may check a copy with any clone, and the copy holds nothing secret."""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from app import (
    backup,
    code_files,
    copy_guard,
    incident,
    ledger_copy,
    practice_ledger,
    rehearsal,
    review,
    rewards,
    vouches,
    workers,
)
from app.ledger import Ledger

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")
WORDS = "so it stopped before opening the ledger"


def _shut(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


def _open(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


def _snapshot(folder: Path) -> dict[str, str]:
    """Every file in the folder and its sha256: what a refused tool must leave alone."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.iterdir()) if p.is_file()}


@pytest.fixture
def made(monkeypatch, tmp_path):
    """A live ledger with one rig code, a backup of it and a shared copy, all made with
    the door shut; then the door is opened."""
    _shut(monkeypatch)
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    db = folder / "ledger.sqlite3"
    ledger = Ledger(db)
    workers.issue_code(ledger, "alice", 3600, 1_000)
    ledger.close()
    backup.make_backup(db, folder / "backup.sqlite3")
    ledger_copy.export_copy(db, folder / "copy.sqlite3", 1_500, 2_000)
    _open(monkeypatch)
    return db


# --- the one place every ledger goes through ------------------------------------------

def test_a_new_ledger_is_not_made(monkeypatch, tmp_path) -> None:
    _open(monkeypatch)
    path = tmp_path / "ledger.sqlite3"
    with pytest.raises(code_files.CodeFilesError) as exc:
        Ledger(path)
    assert "code-files-v1" in str(exc.value) and f"{WORDS} ledger.sqlite3" in str(exc.value)
    assert "chmod go-w /rig/app/__pycache__" in str(exc.value)
    assert list(tmp_path.iterdir()) == []  # no file, no lock, no side file


@pytest.mark.parametrize("read_only", [False, True])
def test_an_existing_ledger_is_not_touched(made, read_only) -> None:
    before = _snapshot(made.parent)
    with pytest.raises(code_files.CodeFilesError, match="code-files-v1"):
        Ledger(made, read_only=read_only)
    assert _snapshot(made.parent) == before


def test_the_refusal_comes_before_reading_any_byte(made, monkeypatch) -> None:
    opened: list[str] = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect",
                        lambda *a, **k: opened.append(str(a[0])) or real(*a, **k))
    with pytest.raises(code_files.CodeFilesError):
        Ledger(made)
    assert opened == []


def test_a_strangers_copy_is_still_checked_with_the_door_open(made) -> None:
    copy = made.parent / "copy.sqlite3"
    copy_guard.expected_schema.cache_clear()  # builds its private reference ledger again
    try:
        ledger = Ledger(copy, untrusted=True)
        assert ledger.check_consistency() == []
    finally:
        copy_guard.expected_schema.cache_clear()


def test_with_the_door_shut_ledgers_open_and_the_check_runs_once(monkeypatch,
                                                                  tmp_path) -> None:
    calls = _shut(monkeypatch)
    Ledger(tmp_path / "a.sqlite3").close()
    Ledger(tmp_path / "a.sqlite3", read_only=True)
    Ledger(tmp_path / "b.sqlite3").close()
    assert calls == [1]
    assert code_files.ledger_refusal(tmp_path / "a.sqlite3") is None


def test_the_check_is_asked_again_after_a_refusal(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    with pytest.raises(code_files.CodeFilesError):
        Ledger(tmp_path / "l.sqlite3")
    Ledger(tmp_path / "l.sqlite3").close()  # fixed: works without a restart


def test_a_refusal_is_never_remembered_as_a_pass(made) -> None:
    # One process may open several ledgers (the coordinator, then a backup); the second
    # must be refused too while the door is still open.
    for _ in range(3):
        with pytest.raises(code_files.CodeFilesError):
            Ledger(made, read_only=True)
    assert code_files.ledger_refusal(made) is not None


def test_ledger_refusal_is_one_printable_error(monkeypatch, tmp_path) -> None:
    _open(monkeypatch)
    text = code_files.ledger_refusal(tmp_path / "x.sqlite3")
    assert text is not None and text.startswith("error: other users on this machine")
    assert f"{WORDS} x.sqlite3" in text and code_files.LEDGER_RULE == "code-before-ledger-v1"


# --- every tool that opens the operator's own ledger ----------------------------------

def _commands(db: Path) -> list[tuple[object, list[str]]]:
    d = str(db)
    folder = db.parent
    return [
        (workers, ["--db", d, "enroll", "--owner", "bob"]),
        (workers, ["--db", d, "list"]),
        (workers, ["--db", d, "near"]),
        (workers, ["--db", d, "revoke", "w-1"]),
        (backup, ["make", "--db", d, "--out", str(folder / "b2.sqlite3")]),
        (backup, ["check", str(folder / "backup.sqlite3")]),
        (backup, ["restore", str(folder / "backup.sqlite3"), "--db", d]),
        (backup, ["restore", str(folder / "backup.sqlite3"), "--db", d, "--yes"]),
        (incident, ["--db", d, "status"]),
        (incident, ["--db", d, "pause", "--reason", "test"]),
        (incident, ["--db", d, "resume", "--note", "test"]),
        (review, ["--db", d]),
        (vouches, ["--db", d]),
        (ledger_copy, ["export", "--db", d, "--until", "1500",
                       "--out", str(folder / "copy2.sqlite3")]),
        (rewards, ["report", "--db", d, "--since", "0"]),
        (practice_ledger, ["status", "--db", d]),
        (practice_ledger, ["make", "--db", str(folder / "practice.sqlite3")]),
    ]


@pytest.mark.parametrize("index", range(17))
def test_each_tool_stops_with_a_plain_error_and_changes_nothing(made, index,
                                                                capsys) -> None:
    module, argv = _commands(made)[index]
    before = _snapshot(made.parent)
    code = module.main(argv)
    out, err = capsys.readouterr()
    assert code == 2, (argv, out, err)
    assert "code-files-v1" in err and WORDS in err and "chmod go-w" in err
    assert "Traceback" not in err and "bnhe_" not in out  # no code made or shown
    assert _snapshot(made.parent) == before


def test_the_list_covers_every_tool_that_opens_a_ledger(made) -> None:
    assert len(_commands(made)) == 17


def test_the_local_rehearsal_stops_too(made, tmp_path, capsys) -> None:
    out = tmp_path / "rehearsal.json"
    assert rehearsal.main(["--local", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "code-files-v1" in err and WORDS in err and "Traceback" not in err
    assert not out.exists()


def test_the_local_rehearsal_puts_the_log_level_back(made, tmp_path) -> None:
    # The first full run with this change found it: the rehearsal turned the `bnh` log
    # level down before making its ledger and never put it back when that was refused, so
    # three later tests in the same process saw no log lines.
    import logging
    quiet = logging.getLogger("bnh")
    before = quiet.level
    assert rehearsal.main(["--local", "--out", str(tmp_path / "r.json")]) == 2
    assert quiet.level == before


# --- what anyone may do with a stranger's copy, door open or not ----------------------

def test_a_report_from_a_strangers_copy_still_works(made, capsys) -> None:
    copy = made.parent / "copy.sqlite3"
    copy_guard.expected_schema.cache_clear()
    try:
        code = rewards.main(["report", "--db", str(copy), "--since", "0", "--until", "1500"])
    finally:
        copy_guard.expected_schema.cache_clear()
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "code-files-v1" not in err and '"consistency_problems": []' in out


def test_copy_info_and_compare_still_work(made, capsys) -> None:
    copy = made.parent / "copy.sqlite3"
    copy_guard.expected_schema.cache_clear()
    try:
        assert ledger_copy.main(["info", str(copy)]) == 0
        assert ledger_copy.main(["compare", str(copy), str(copy)]) == 0
    finally:
        copy_guard.expected_schema.cache_clear()
    assert "code-files-v1" not in capsys.readouterr().err


# --- with the door shut, the same tools work -------------------------------------------

def test_with_the_door_shut_the_tools_work(made, monkeypatch, capsys) -> None:
    calls = _shut(monkeypatch)
    assert review.main(["--db", str(made)]) == 0
    assert workers.main(["--db", str(made), "list"]) == 0
    assert incident.main(["--db", str(made), "status"]) == 0
    assert "code-files-v1" not in capsys.readouterr().err
    assert calls == [1]
