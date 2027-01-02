"""`copy-write-v1` (app/ledger_role.py): a shared ledger copy is never opened for writing.

Before (shown on 0.5.348, docs/BUILD-LOG.md): a redacted copy made by `ledger_copy export`
carries the same "live" header mark as the real ledger, so `ledger-role-v1` let every
writing tool open it once it was `chmod 600` (the fix the ledger's permission check itself
printed). `incident pause --db <copy>` printed "PAUSED" and exited 0 while the real
coordinator kept handing out work, `workers enroll --db <copy>` printed a one-time code no
real coordinator knows, the coordinator started on the copy, and the open alone changed
the copy's bytes (WAL switch), so its sha256 no longer matched the published one.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from app import backup, incident, ledger_copy, ledger_role, rewards, workers
from app.config import Settings
from app.ledger import Ledger
from app.ledger_copy import export_copy
from app.main import create_app
from tests.test_audits import make, pinned  # noqa: F401
from tests.test_ledger_copy import UNTIL, busy_period


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def neighbours(path: Path) -> list[str]:
    """Files next to `path` that SQLite or the run lock would create."""
    return sorted(p.name for p in Path(path).parent.iterdir()
                  if p.name.startswith(Path(path).name) and p != Path(path))


def events(path: Path, name: str) -> int:
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1",
                                 uri=True)) as db:
        return db.execute("SELECT COUNT(*) FROM events WHERE event=?", (name,)).fetchone()[0]


@pytest.fixture
def shared(tmp_path: Path, pinned):  # noqa: F811
    """A coordinator with a busy closed period and a copy of it in its own folder, made
    exactly as for publishing (0644), plus a second one the operator has `chmod 600`d."""
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    folder = tmp_path / "shared"
    folder.mkdir()
    out = folder / "ledger-copy.sqlite3"
    export_copy(ledger.path, out, UNTIL, int(clock.t))
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    tight = private / "ledger-copy.sqlite3"
    shutil.copy2(out, tight)
    tight.chmod(0o600)
    return client, clock, ledger, out, tight


# -- the holes, replayed ----------------------------------------------------------------------

@pytest.mark.parametrize("which", ["published", "chmod600"])
def test_opening_a_copy_for_writing_is_refused_and_changes_no_byte(shared, which) -> None:
    """Old code: the 0600 copy opened (and switched to WAL); the 0644 one was refused only
    with "run: chmod 600", the step that let the write go ahead."""
    *_, out, tight = shared
    path = out if which == "published" else tight
    before = digest(path)
    with pytest.raises(ledger_role.SharedCopy, match="copy-write-v1") as exc:
        Ledger(path)
    assert "chmod" not in str(exc.value)
    assert isinstance(exc.value, ledger_role.NotLiveLedger)  # every tool already catches it
    assert digest(path) == before
    assert neighbours(path) == []  # no -wal, -shm, -journal or .lock


def test_pausing_a_copy_is_refused_and_the_live_coordinator_is_untouched(
        shared, capsys, monkeypatch) -> None:
    """Old code: "PAUSED", exit 0, a `coordinator_paused` event in the copy, and the real
    coordinator still handed out work."""
    client, clock, ledger, _out, tight = shared
    monkeypatch.setattr(time, "time", lambda: float(clock.t))
    before = digest(tight)
    assert incident.main(["--db", str(tight), "pause", "--reason", "drill"]) == 2
    captured = capsys.readouterr()
    assert "PAUSED" not in captured.out
    assert "shared ledger copy" in captured.err and "Traceback" not in captured.err
    assert digest(tight) == before and events(tight, "coordinator_paused") == 0
    # The live one really can be paused, so the refusal above is about the file.
    assert incident.main(["--db", str(ledger.path), "pause", "--reason", "drill"]) == 0


def test_enrolling_revoking_and_resuming_on_a_copy_are_refused(shared, capsys,
                                                               monkeypatch) -> None:
    """Old code: `enroll` printed a working one-time code (exit 0) stored only in the copy."""
    _client, clock, _ledger, _out, tight = shared
    monkeypatch.setattr(time, "time", lambda: float(clock.t))
    before = digest(tight)
    db = str(tight)
    assert workers.main(["--db", db, "enroll", "--owner", "bob"]) == 2
    assert workers.main(["--db", db, "revoke", "wk-b"]) == 2
    assert incident.main(["--db", db, "resume", "--note", "x"]) == 2
    captured = capsys.readouterr()
    assert "bnhe_" not in captured.out + captured.err  # no code printed
    assert captured.err.count("shared ledger copy") == 3 and "Traceback" not in captured.err
    assert digest(tight) == before and events(tight, "enrollment_created") == 0
    assert neighbours(tight) == []


def test_the_coordinator_refuses_to_start_on_a_copy(shared, tmp_path) -> None:
    """Old code: it started and served the copy."""
    _client, clock, _ledger, _out, tight = shared
    before = digest(tight)
    settings = Settings(database_path=tight, operator_token="x" * 40,
                        signing_key_path=tmp_path / "other-sign.key")
    with pytest.raises(ledger_role.SharedCopy):
        create_app(settings, clock=clock)
    assert digest(tight) == before


def test_the_copy_is_checked_again_from_sqlite_itself(shared, monkeypatch) -> None:
    """Second fence: even if the first look can't decide (or misses it), the open refuses
    before the WAL switch."""
    *_, tight = shared
    before = digest(tight)
    monkeypatch.setattr(ledger_role, "copy_in_file", lambda path: None)
    with pytest.raises(ledger_role.SharedCopy):
        Ledger(tight)
    assert digest(tight) == before
    assert not [n for n in neighbours(tight) if n.endswith(("-wal", "-shm", "-journal"))]
    monkeypatch.setattr(ledger_role, "copy_in_file", lambda path: False)
    with pytest.raises(ledger_role.SharedCopy):
        Ledger(tight)
    assert digest(tight) == before


# -- what still works -------------------------------------------------------------------------

def test_reading_and_checking_a_copy_still_work(shared, tmp_path, capsys, monkeypatch) -> None:
    _client, clock, ledger, out, _tight = shared
    before = digest(out)
    monkeypatch.setattr(rewards.time, "time", lambda: float(clock.t))
    report = tmp_path / "report.json"
    assert rewards.main(["report", "--db", str(ledger.path), "--until", str(UNTIL),
                         "--out", str(report)]) == 0
    assert rewards.main(["verify", str(report), "--db", str(out)]) == 0
    assert Ledger(out, untrusted=True).check_consistency() == []
    assert ledger_copy.main(["compare", str(out), str(out)]) == 0
    assert digest(out) == before


def test_the_live_ledger_still_opens_while_the_coordinator_writes(shared) -> None:
    """The first look reads without a lock; on the live ledger (WAL, open elsewhere) it
    must say "not a copy" or "can't tell", never refuse."""
    client, _clock, ledger, *_ = shared
    assert ledger_role.copy_in_file(ledger.path) in (False, None)
    for i in range(5):
        assert client.post("/v1/jobs", json={"payload": f"more-{i}"}).status_code == 200
        other = Ledger(ledger.path)
        assert other.copy_until() is None
        other.close()


def test_copy_in_file_never_guesses(shared, tmp_path: Path) -> None:
    *_, out, _tight = shared
    assert ledger_role.copy_in_file(out) is True
    assert ledger_role.copy_in_file(tmp_path / "missing") is False
    (tmp_path / "empty").write_bytes(b"")
    assert ledger_role.copy_in_file(tmp_path / "empty") is False
    (tmp_path / "text").write_bytes(b"x" * 200)
    assert ledger_role.copy_in_file(tmp_path / "text") is False
    # SQLite's header and then nonsense: can't tell, so the real open decides.
    (tmp_path / "junk").write_bytes(ledger_role.SQLITE_MAGIC + b"\x07" * 4000)
    assert ledger_role.copy_in_file(tmp_path / "junk") is None
    # A view of that name is not the table a copy has.
    view = tmp_path / "view.sqlite3"
    with closing(sqlite3.connect(view)) as db:
        db.execute("CREATE VIEW copy_info AS SELECT 1 AS until")
    assert ledger_role.copy_in_file(view) is False


def test_a_hostile_copy_schema_is_only_looked_at(tmp_path: Path) -> None:
    """A hand-made file with a `copy_info` table and a trigger is only looked at: refused,
    and byte-for-byte the same afterwards."""
    path = tmp_path / "hostile.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE copy_info (format TEXT, until INTEGER, created_at INTEGER, "
                   "note TEXT)")
        db.execute("CREATE TABLE log (x)")
        db.execute("CREATE TRIGGER t AFTER INSERT ON copy_info BEGIN "
                   "INSERT INTO log VALUES (1); END")
        db.commit()
    path.chmod(0o600)
    before = digest(path)
    assert ledger_role.copy_in_file(path) is True
    with pytest.raises(ledger_role.SharedCopy):
        Ledger(path)
    assert digest(path) == before


def test_backups_keep_their_own_message(shared, tmp_path) -> None:
    """A backup is still refused as a backup, not as a copy."""
    _client, _clock, ledger, *_ = shared
    made = backup.make_backup(ledger.path, tmp_path / "backups" / "b1.sqlite3")
    with pytest.raises(ledger_role.NotLiveLedger, match="is a backup") as exc:
        Ledger(Path(made["file"]))
    assert not isinstance(exc.value, ledger_role.SharedCopy)


def test_the_first_look_needs_no_lock(shared) -> None:
    """Immutable and read-only: it answers even while another program holds the file's
    write lock, and it takes none itself."""
    *_, tight = shared
    holder = sqlite3.connect(tight, isolation_level=None)
    try:
        holder.execute("BEGIN EXCLUSIVE")
        assert ledger_role.copy_in_file(tight) is True
    finally:
        holder.execute("ROLLBACK")
        holder.close()
