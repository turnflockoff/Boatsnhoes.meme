"""`plain-types-v1` (app/read_types.py): a read-only tool that trips over a wrong-typed
value in a file that isn't a copy says which column, in one line, instead of a traceback.

Before (shown on 0.5.351, docs/BUILD-LOG.md): a published copy with its copy_info table
dropped (so it is read as an ordinary ledger), then one wrong-typed value in one column.
Over every typed column of every ledger table, 23 of 625 runs of `review`,
`review --json`, `vouches` and `incident status` stopped with a Python traceback.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import copy_guard, read_guard, read_types, review, vouches
from app.ledger import Ledger
from tests.test_audits import make, pinned  # noqa: F401
from tests.test_copy_read import TOOLS, copies, digest, folder_files  # noqa: F401
from tests.test_plain_read import stripped

# (table.column = value, tools that stopped with a traceback on 0.5.351)
CRASHED = {
    "submissions.accepted_at='later'": ("review", "review --json"),
    "submissions.accepted_at=X'00'": ("review", "review --json"),
    "submissions.reward_points='later'": ("review", "review --json", "vouches"),
    "submissions.reward_points=X'00'": ("review", "review --json", "vouches"),
    "submissions.result=X'00'": ("review", "review --json"),
    "submissions.worker_id=X'00'": ("review --json",),
    "events.detail=X'00'": ("review", "review --json"),
    "jobs.expected_result=X'00'": ("review", "review --json"),
    "jobs.payload=X'00'": ("review", "review --json"),
    "jobs.job_kind=X'00'": ("review --json",),
    "jobs.task_type=X'00'": ("review --json",),
    "workers.owner=X'00'": ("review --json", "vouches"),
}
CASES = [(shape, tool) for shape, tools in sorted(CRASHED.items()) for tool in tools]
assert len(CASES) == 23


def edit(shape: str) -> str:
    column, value = shape.split("=", 1)
    table, col = column.split(".")
    return f"UPDATE {table} SET {col}={value}"


def every_wrong_type() -> list[tuple[str, str, str]]:
    """Every typed column of every ledger table, with each kind of value it must not hold."""
    cases = []
    for table, cols in sorted(copy_guard.expected_schema()["tables"].items()):
        if table in ("sqlite_sequence", "copy_info"):
            continue
        for col, kind, _pk in cols:
            for value in {"INTEGER": ("'later'", "1.5", "X'00'"),
                          "TEXT": ("7", "X'00'")}.get(kind, ()):
                cases.append((table, col, value))
    return cases


# -- the hole, replayed ---------------------------------------------------------------------

@pytest.mark.parametrize("shape,tool", CASES)
def test_each_old_traceback_is_one_line_naming_the_column(copies, shape, tool,
                                                          capsys) -> None:
    _, honest, _ = copies
    path = stripped(honest, "bad.sqlite3", edit(shape))
    before, files = digest(path), folder_files(path)
    assert TOOLS[tool](path) == 2
    out = capsys.readouterr()
    assert out.out == ""  # nothing printed before the answer was known
    assert out.err.startswith(f"refusing to read {path}: ")
    assert out.err.count("\n") == 1 and "Traceback" not in out.err
    assert re.search(re.escape(shape.split("=")[0]) + r" holds \d+ value\(s\) that are ",
                     out.err)
    assert "[rule=plain-types-v1]" in out.err
    assert digest(path) == before
    assert folder_files(path) == files  # no -journal, -wal or -shm made


def test_no_wrong_type_in_any_column_makes_any_tool_raise(copies, capsys) -> None:
    """The whole sweep that found the 23: every file x 5 tools, nothing raises, and a tool
    that refuses says which rule."""
    _, honest, _ = copies
    runs = 0
    for i, (table, col, value) in enumerate(every_wrong_type()):
        try:
            path = stripped(honest, f"w{i}.sqlite3", f"UPDATE {table} SET {col}={value}")
        except sqlite3.IntegrityError:  # a key or CHECK the table has refuses the edit
            continue
        for tool in sorted(TOOLS):
            code = TOOLS[tool](path)
            err = capsys.readouterr().err
            assert code in (0, 1, 2), (table, col, value, tool)
            assert "Traceback" not in err
            if code == 2:
                assert "[rule=" in err, (table, col, value, tool, err)
            runs += 1
        path.unlink()
    assert runs >= 500  # 108 files x 5 tools on 0.5.351; an edit a CHECK or key refuses is skipped


def test_the_value_itself_is_never_printed(copies, capsys) -> None:
    _, honest, _ = copies
    path = stripped(honest, "quiet.sqlite3",
                    "UPDATE submissions SET accepted_at='\x1b]0;owned\x07 SECRET'")
    assert TOOLS["review"](path) == 2
    err = capsys.readouterr().err
    assert "SECRET" not in err and "\x1b" not in err
    assert re.search(r"submissions\.accepted_at holds \d+ value\(s\) that are text", err)


def test_many_bad_columns_are_counted_not_all_listed(copies, capsys) -> None:
    _, honest, _ = copies
    path = stripped(honest, "many.sqlite3", "UPDATE submissions SET accepted_at='x'",
                    *(f"UPDATE jobs SET {c}=X'00'" for c in
                      ("payload", "task_type", "job_kind", "expected_result", "model_sha256",
                       "schema_version")))
    # (called directly: with task_type as bytes, `review` never reaches the bad time and
    # reads the file without failing, which is the limit the module docstring names)
    assert TOOLS["review"](path) == 0  # the named limit, pinned: read without failing
    reason = read_types.refusal(path)
    assert reason.endswith("; and 2 more column(s) [rule=plain-types-v1]")
    assert reason.count(" holds ") == read_types.SHOWN


def test_the_live_ledger_in_wal_mode_is_named_too(tmp_path: Path, pinned,  # noqa: F811
                                                 capsys) -> None:
    """The look uses the tool's own read-only connection, so a bad value still in the
    write-ahead log (not yet in the main file) is seen, not missed by an immutable look."""
    from tests.test_copy_read import busy_period
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("UPDATE submissions SET reward_points='lots'")
        db.commit()
        assert review.main(["--db", str(ledger.path)]) == 2
    err = capsys.readouterr().err
    assert "submissions.reward_points holds" in err and "plain-types-v1" in err


# -- what it must not hide --------------------------------------------------------------------

def test_a_bug_of_ours_on_an_honest_ledger_is_raised_unchanged(copies,
                                                               monkeypatch) -> None:
    """Every value has its type, so the failure is in our code: the original error comes
    out, not a refusal that blames the file."""
    ledger, _, _ = copies

    def broken(*_a, **_k):
        raise ValueError("a bug of ours")
    monkeypatch.setattr(review, "review_queue", broken)
    with pytest.raises(ValueError, match="a bug of ours"):
        review.main(["--db", str(ledger.path)])


def test_a_bug_of_ours_on_a_vetted_copy_is_raised_unchanged(copies, monkeypatch) -> None:
    """A copy's types were checked when it was opened; no second look, no blame."""
    _, honest, _ = copies
    monkeypatch.setattr(read_types, "problems",
                        lambda *a: pytest.fail("copies are not looked at again"))
    monkeypatch.setattr(vouches, "vouch_report",
                        lambda *a: (_ for _ in ()).throw(TypeError("ours")))
    with pytest.raises(TypeError, match="ours"):
        vouches.main(["--db", str(honest)])


def test_if_the_look_itself_fails_the_original_error_is_raised(copies,
                                                               monkeypatch) -> None:
    _, honest, _ = copies
    path = stripped(honest, "bad.sqlite3", "UPDATE submissions SET accepted_at='later'")

    def look_fails(_db):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(read_types, "problems", look_fails)
    with pytest.raises(ValueError, match="invalid literal for int"):
        review.main(["--db", str(path)])


def test_a_database_error_is_passed_on_without_a_look(copies, monkeypatch) -> None:
    _, honest, _ = copies
    monkeypatch.setattr(read_types, "refusal",
                        lambda p: pytest.fail("a database error needs no type look"))
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        read_types.guarded(honest, lambda: (_ for _ in ()).throw(
            sqlite3.OperationalError("database is locked")))


def test_wrong_types_error_is_printed_by_every_existing_handler() -> None:
    assert issubclass(read_types.WrongTypesError, read_guard.UnsafeLedgerError)
    assert issubclass(read_types.WrongTypesError, copy_guard.UnsafeCopyError)
    assert issubclass(read_types.WrongTypesError, sqlite3.DatabaseError)


# -- what it must not change -----------------------------------------------------------------

def test_a_normal_read_never_looks_at_types(copies, monkeypatch, capsys) -> None:
    """The look costs nothing unless a tool has already failed."""
    ledger, _, _ = copies
    monkeypatch.setattr(read_types, "refusal",
                        lambda p: pytest.fail("looked at types on a normal read"))
    for tool in ("review", "review --json", "vouches", "incident status"):
        assert TOOLS[tool](ledger.path) == 0
        assert capsys.readouterr().out


@pytest.mark.parametrize("tool", ["review", "review --json", "vouches", "incident status"])
def test_honest_files_read_exactly_as_before(copies, tool, capsys) -> None:
    ledger, honest, _ = copies
    plain = stripped(honest, "plain.sqlite3")
    for path in (ledger.path, honest, plain):
        assert TOOLS[tool](path) == 0
        out = capsys.readouterr()
        assert out.out and "refusing" not in out.err


def test_a_stripped_copy_is_still_read_as_an_ordinary_ledger(copies) -> None:
    _, honest, _ = copies
    assert not Ledger(stripped(honest, "plain.sqlite3"), read_only=True).untrusted
