"""`plain-read-v1` (app/read_guard.py): a ledger opened for reading never runs code of its
own, even when it isn't (or no longer looks like) a shared copy.

Before (shown on 0.5.350, docs/BUILD-LOG.md): `copy-read-v1` vets a copy because it has a
`copy_info` table. Drop that table from a published copy and swap `workers` for a view
that depends on today's date, and `review`, `vouches`, `incident status` and
`practice_ledger status` read the view through a plain `mode=ro` connection, without a
word (`review`, `vouches` and `incident status` exited 0). Now every plain read-only
connection is hardened and refuses a file with a view, trigger or virtual table: a ledger
made by `ledger.py` has none.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from app import copy_guard, read_guard, review
from app.ledger import Ledger
from tests.test_audits import make, pinned  # noqa: F401
from tests.test_copy_read import TOOLS, copies, digest, folder_files, tamper  # noqa: F401

VIEW = ("ALTER TABLE workers RENAME TO w2",
        "CREATE VIEW workers AS SELECT * FROM w2 WHERE date('now') < '2027-02-01'")


def stripped(honest: Path, name: str, *sql: str) -> Path:
    """A published copy with its copy_info table dropped (so nothing calls it a copy any
    more), then `sql`; owner-only, like a file someone saved."""
    path = tamper(honest, honest.with_name(name), "DROP TABLE copy_info", *sql)
    os.chmod(path, 0o600)
    return path


@pytest.fixture
def shapes(copies):  # noqa: F811
    ledger, honest, _ = copies
    return ledger, honest, {
        "view": stripped(honest, "view.sqlite3", *VIEW),
        "trigger": stripped(honest, "trigger.sqlite3",
                            "CREATE TRIGGER t AFTER INSERT ON events BEGIN "
                            "DELETE FROM events; END"),
        "virtual table": stripped(honest, "virtual.sqlite3",
                                  "CREATE VIRTUAL TABLE notes USING fts5(body)"),
    }


# -- the hole, replayed ---------------------------------------------------------------------

@pytest.mark.parametrize("tool", sorted(TOOLS))
@pytest.mark.parametrize("shape", ["view", "trigger", "virtual table"])
def test_every_read_only_tool_refuses_a_stripped_copy_with_code(shapes, tool, shape,
                                                                capsys) -> None:
    """Old code: every tool read these (the view as the `workers` table) and exited 0
    (practice_ledger: 1, "not a practice ledger")."""
    _, _, bad = shapes
    path = bad[shape]
    before, files = digest(path), folder_files(path)
    assert TOOLS[tool](path) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.startswith(f"refusing to read {path}: ")
    assert out.err.count("\n") == 1 and "Traceback" not in out.err
    assert f"a {shape} named " in out.err and "[rule=plain-read-v1]" in out.err
    assert digest(path) == before
    assert folder_files(path) == files  # no -journal, -wal or -shm made


@pytest.mark.parametrize("shape", ["view", "trigger", "virtual table"])
def test_read_only_ledger_raises_a_kind_of_unsafe_copy_error(shapes, shape) -> None:
    _, _, bad = shapes
    with pytest.raises(read_guard.UnsafeLedgerError) as err:
        Ledger(bad[shape], read_only=True)
    assert isinstance(err.value, copy_guard.UnsafeCopyError)
    assert isinstance(err.value, sqlite3.DatabaseError)


def test_without_the_guard_the_view_is_read_as_the_workers_table(shapes, monkeypatch,
                                                                 capsys) -> None:
    """Switch the guard off and `review` reads the stripped copy and exits 0: this is what
    0.5.350 did, and on Python 3.11 (which CI uses) nothing else would stop it."""
    _, _, bad = shapes
    monkeypatch.setattr(read_guard, "harden", lambda db: None)
    monkeypatch.setattr(read_guard, "refuse_code", lambda db, path: None)
    assert TOOLS["review"](bad["view"]) == 0
    assert "refusing" not in capsys.readouterr().err


def test_without_the_look_newer_python_still_stops_the_view(shapes, monkeypatch) -> None:
    """On Python 3.12+ the connection itself has views switched off, so even without the
    schema look the view can't be read as a table (two locks, not one)."""
    if not hasattr(sqlite3.Connection, "setconfig"):
        pytest.skip("Python 3.11 has no setconfig; the schema look is the only guard")
    _, _, bad = shapes
    monkeypatch.setattr(read_guard, "refuse_code", lambda db, path: None)
    opened = Ledger(bad["view"], read_only=True)
    with pytest.raises(sqlite3.DatabaseError):
        opened.review_groups()


def test_every_connection_looks_again(shapes) -> None:
    """A file that was clean when opened and got a view afterwards is refused on the next
    read, not trusted for the life of the object."""
    _, honest, _ = shapes
    path = stripped(honest, "later.sqlite3")
    opened = Ledger(path, read_only=True)
    assert not opened.untrusted
    opened.review_groups()
    with closing(sqlite3.connect(path)) as db:
        for statement in VIEW:
            db.execute(statement)
        db.commit()
    with pytest.raises(read_guard.UnsafeLedgerError):
        opened.review_groups()


def test_a_hostile_name_cannot_act_on_the_terminal(shapes, capsys) -> None:
    _, honest, _ = shapes
    path = stripped(honest, "esc.sqlite3",
                    'CREATE VIEW "\x1b[2J\x1b[31mok\nfake line" AS SELECT 1')
    assert TOOLS["review"](path) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err and err.count("\n") == 1
    assert "?[2J?[31mok?fake line" in err


def test_many_views_are_named_up_to_three(shapes, capsys) -> None:
    _, honest, _ = shapes
    path = stripped(honest, "many.sqlite3",
                    *(f"CREATE VIEW v{i} AS SELECT {i}" for i in range(6)))
    assert TOOLS["vouches"](path) == 2
    err = capsys.readouterr().err
    assert err.count(" named ") == 3 and "; and more" in err


# -- the connection's own settings ----------------------------------------------------------

def test_a_plain_read_only_connection_cannot_attach_or_write(shapes) -> None:
    ledger, _, _ = shapes
    db = Ledger(ledger.path, read_only=True)._connect()
    try:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("ATTACH DATABASE ':memory:' AS other")
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("CREATE TEMP TABLE scratch(x)")
        assert db.execute("PRAGMA trusted_schema").fetchone()[0] == 0
        assert db.execute("PRAGMA query_only").fetchone()[0] == 1
    finally:
        db.close()


def test_the_writing_ledger_is_not_hardened(shapes) -> None:
    """The coordinator's own connections write; `query_only` there would stop it."""
    ledger, _, _ = shapes
    db = ledger._connect()
    try:
        assert db.execute("PRAGMA query_only").fetchone()[0] == 0
    finally:
        db.close()


# -- what still has to work -----------------------------------------------------------------

@pytest.mark.parametrize("tool", ["review", "review --json", "vouches", "incident status"])
def test_the_operators_own_ledger_still_reads(shapes, tool, capsys) -> None:
    ledger, _, _ = shapes
    before = digest(ledger.path)
    assert TOOLS[tool](ledger.path) == 0
    out = capsys.readouterr()
    assert out.out and "refusing" not in out.err
    assert digest(ledger.path) == before


def test_the_live_ledger_reads_while_the_coordinator_has_it_open(shapes) -> None:
    """WAL mode, the writing ledger still open: a plain read sees its rows, refuses nothing."""
    ledger, _, _ = shapes
    opened = Ledger(ledger.path, read_only=True)
    assert not opened.untrusted
    now = 10**9
    assert review.review_queue(opened, now)["counts"] == \
        review.review_queue(ledger, now)["counts"]


def test_a_stripped_copy_without_code_still_reads(shapes, capsys) -> None:
    """No view, trigger or virtual table: nothing for this rule to refuse (what the file's
    numbers are worth is for `rewards verify`, which refuses a file that isn't a copy)."""
    _, honest, _ = shapes
    path = stripped(honest, "plain.sqlite3")
    assert TOOLS["review"](path) == 0
    assert "refusing" not in capsys.readouterr().err


def test_honest_copies_still_take_the_copy_path(shapes) -> None:
    _, honest, _ = shapes
    opened = Ledger(honest, read_only=True)
    assert opened.untrusted and opened.read_only
    opened.review_groups()


def test_a_fresh_ledger_has_no_code_for_the_guard_to_find(tmp_path) -> None:
    """The rule's premise: `ledger.py` makes tables and indexes only, today and after any
    migration (checked on a fresh ledger built by the same code)."""
    path = tmp_path / "fresh.sqlite3"
    Ledger(path, check_code=False).close()
    with closing(sqlite3.connect(path)) as db:
        assert read_guard.code_in(db) == []
        kinds = {k for (k,) in db.execute("SELECT DISTINCT type FROM sqlite_master")}
    assert kinds <= {"table", "index"}


def test_python_version_decides_only_the_second_lock() -> None:
    """Documented in read_guard: on 3.11 the look is the guard; on 3.12+ both apply."""
    db = sqlite3.connect(":memory:")
    try:
        read_guard.harden(db)
        if sys.version_info >= (3, 12):
            assert db.getconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW) is False
        assert db.execute("PRAGMA trusted_schema").fetchone()[0] == 0
    finally:
        db.close()
