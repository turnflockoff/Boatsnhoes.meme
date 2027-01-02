"""`copy-read-v1` (app/ledger.py): a shared ledger copy is read as a stranger's file by
every tool, not only by the ones that asked for it.

Before (shown on 0.5.349, docs/BUILD-LOG.md): `rewards verify`, `ledger_copy compare` and
`publish_report` open a copy with `untrusted=True` (vetted by app/copy_guard.py), but
`review`, `vouches`, `incident status` and `practice_ledger status` asked for plain
`read_only=True`. So on a copy:
  * a time kept as text (`accepted_at = 'later'`) made `review --db <copy>` stop with a
    Python traceback (`ValueError: invalid literal for int()`);
  * a table swapped for a view that depends on today's date (`workers` -> a view with
    `date('now') < ...`) was read by `review` and `vouches` without a word, though
    `rewards verify` refuses that same file. The view decides what the report shows, and
    it can show something different next month from the same published bytes.
Now `Ledger(path, read_only=True)` looks first (immutable, nothing run, no side file) and
again from SQLite itself; a copy is then vetted and opened exactly as `untrusted=True`.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import copy_guard, incident, ledger_role, practice_ledger, review, vouches
from app.ledger import Ledger
from app.ledger_copy import export_copy
from tests.test_audits import make, pinned  # noqa: F401
from tests.test_ledger_copy import UNTIL, busy_period

TOOLS = {
    "review": lambda db: review.main(["--db", str(db)]),
    "review --json": lambda db: review.main(["--db", str(db), "--json"]),
    "vouches": lambda db: vouches.main(["--db", str(db)]),
    "incident status": lambda db: incident.main(["--db", str(db), "status"]),
    "practice_ledger status": lambda db: practice_ledger.main(["status", "--db", str(db)]),
}


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def folder_files(path: Path) -> list[str]:
    return sorted(p.name for p in Path(path).parent.iterdir())


def tamper(src: Path, dst: Path, *sql: str) -> Path:
    shutil.copy2(src, dst)
    with closing(sqlite3.connect(dst)) as db:
        for statement in sql:
            db.execute(statement)
        db.commit()
    return dst


@pytest.fixture
def copies(tmp_path: Path, pinned):  # noqa: F811
    """The live ledger of a busy closed period, an honest copy of it made for publishing,
    and two hostile ones next to it."""
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    folder = tmp_path / "shared"
    folder.mkdir()
    honest = folder / "ledger-copy.sqlite3"
    export_copy(ledger.path, honest, UNTIL, int(clock.t))
    text_time = tamper(honest, folder / "text-time.sqlite3",
                       "UPDATE submissions SET accepted_at='later'")
    view = tamper(honest, folder / "view.sqlite3",
                  "ALTER TABLE workers RENAME TO w2",
                  "CREATE VIEW workers AS SELECT * FROM w2 WHERE date('now') < '2027-02-01'")
    return ledger, honest, {"text-time": text_time, "view": view}


# -- the holes, replayed ----------------------------------------------------------------------

@pytest.mark.parametrize("tool", sorted(TOOLS))
@pytest.mark.parametrize("shape", ["text-time", "view"])
def test_every_read_only_tool_refuses_a_hostile_copy(copies, tool, shape, capsys) -> None:
    """Old code: `review` raised ValueError on the text time, and every tool read the view
    as the operator's own table and exited 0 (practice_ledger: 1)."""
    _, _, bad = copies
    path = bad[shape]
    before, files = digest(path), folder_files(path)
    assert TOOLS[tool](path) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.startswith(f"refusing to read {path}: ")
    assert out.err.count("\n") == 1  # one line, no traceback
    assert "Traceback" not in out.err
    assert ("copy-types-v1" in out.err) if shape == "text-time" else \
        ("view named 'workers'" in out.err)
    assert digest(path) == before
    assert folder_files(path) == files  # no -journal, -wal or -shm made


@pytest.mark.parametrize("shape", ["text-time", "view"])
def test_read_only_ledger_refuses_a_hostile_copy(copies, shape) -> None:
    _, _, bad = copies
    with pytest.raises(copy_guard.UnsafeCopyError):
        Ledger(bad[shape], read_only=True)


def test_the_old_plain_opener_reads_the_view_without_complaint(copies) -> None:
    """What the old `read_only` path did: a plain `mode=ro` open runs the view (its rows
    depend on today's date), so nothing stopped the tool before it reported from it."""
    _, _, bad = copies
    with closing(sqlite3.connect(f"{bad['view'].resolve().as_uri()}?mode=ro", uri=True)) as db:
        (kind,) = db.execute("SELECT type FROM sqlite_master WHERE name='workers'").fetchone()
        (rows,) = db.execute("SELECT COUNT(*) FROM workers").fetchone()
        (real,) = db.execute("SELECT COUNT(*) FROM w2").fetchone()
    assert kind == "view"
    assert rows == real > 0  # today; from February the same bytes show no rigs at all


def test_second_look_catches_a_copy_the_first_look_could_not_decide_on(copies,
                                                                       monkeypatch) -> None:
    """If the immutable first look can't tell (None) or says no, the real connection asks
    SQLite again and the copy is still vetted."""
    ledger, honest, bad = copies
    for answer in (None, False):
        monkeypatch.setattr(ledger_role, "copy_in_file", lambda path, a=answer: a)
        with pytest.raises(copy_guard.UnsafeCopyError):
            Ledger(bad["view"], read_only=True)
        opened = Ledger(honest, read_only=True)
        assert opened.untrusted and opened.read_only
        assert not Ledger(ledger.path, read_only=True).untrusted


# -- what still has to work -------------------------------------------------------------------

def test_an_honest_copy_reads_hardened_and_unchanged(copies) -> None:
    _, honest, _ = copies
    before, files = digest(honest), folder_files(honest)
    opened = Ledger(honest, read_only=True)
    assert opened.untrusted and opened.read_only
    assert opened.review_groups() is not None
    assert digest(honest) == before
    assert folder_files(honest) == files


@pytest.mark.parametrize("tool", ["review", "review --json", "vouches", "incident status"])
def test_read_only_tools_still_read_an_honest_copy(copies, tool, capsys) -> None:
    _, honest, _ = copies
    before = digest(honest)
    assert TOOLS[tool](honest) == 0
    out = capsys.readouterr()
    assert out.out and "refusing" not in out.err
    assert digest(honest) == before


def test_practice_status_on_an_honest_copy_is_a_plain_no(copies, capsys) -> None:
    _, honest, _ = copies
    assert TOOLS["practice_ledger status"](honest) == 1
    assert "not a practice ledger" in capsys.readouterr().out


def test_honest_copy_shows_the_same_review_queue_as_the_live_ledger(copies) -> None:
    """Vetting changes how the file is opened, not what it says: the copy's held cases are
    the live ledger's (both reads at the same `now`)."""
    ledger, honest, _ = copies
    now = 10**9
    live = review.review_queue(Ledger(ledger.path, read_only=True), now)
    copy = review.review_queue(Ledger(honest, read_only=True), now)
    assert [c["case_id"] for c in copy["cases"]] == [c["case_id"] for c in live["cases"]]
    assert copy["counts"] == live["counts"]


def test_the_operators_own_ledger_is_not_treated_as_a_copy(copies) -> None:
    ledger, _, _ = copies
    opened = Ledger(ledger.path, read_only=True)
    assert opened.read_only and not opened.untrusted
    assert ledger_role.copy_in_file(ledger.path) is False


def test_a_wal_mode_copy_is_vetted_before_any_plain_open(copies) -> None:
    """A copy whose header says WAL mode: a plain `mode=ro` open would make `-wal` and
    `-shm` files beside it (and replay a `-wal` someone left there). The first, immutable
    look spots the copy before that open, so nothing appears in the folder."""
    _, honest, _ = copies
    wal = honest.with_name("wal-mode.sqlite3")
    shutil.copy2(honest, wal)
    with closing(sqlite3.connect(wal)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    assert folder_files(wal) == folder_files(honest)  # closing removed -wal and -shm
    before, files = digest(wal), folder_files(wal)
    opened = Ledger(wal, read_only=True)
    assert opened.untrusted
    opened.review_groups()
    assert digest(wal) == before
    assert folder_files(wal) == files
