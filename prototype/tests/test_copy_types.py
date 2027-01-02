"""Every value in a stranger's ledger copy has its column's type (`copy-types-v1`, 0.5.346).

The ledger's tables aren't STRICT, so SQLite keeps whatever it is given: a result's time as
the text `'later'`, a reward as `'ten'`, a time as `150.5`. And `copy-open-v1` compares
column names and types, not NOT NULL, so a copy can drop NOT NULL and leave a time empty.
Shown on 0.5.345:
  * a result whose `accepted_at` was `'later'` passed the copy's own consistency check and
    silently vanished from the report (SQLite sorts text after every number, so
    `accepted_at < until` skipped it): 5 entries became 4;
  * `ledger_copy compare` crashed with a Python traceback on a text or empty event time
    (`'<' not supported between instances of 'str' and 'int'`);
  * a text reward made every report stop with `TypeError` instead of a clear refusal.
Now `copy_guard.vet` refuses the copy before any of that, with one plain line."""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import copy_guard, ledger_copy, rewards
from app.copy_guard import UnsafeCopyError
from app.ledger import Ledger
from app.ledger_compare import CompareError, compare_copies
from app.ledger_copy import CopyError, _file_sha256, copy_info, export_copy
from app.rewards import build_report
from tests.test_audits import make, pinned  # noqa: F401  (pytest fixture)
from tests.test_ledger_compare import two_copies
from tests.test_ledger_copy import UNTIL, busy_period, signed_report

RULE = "copy-types-v1"
NEWEST_EVENT = "(SELECT max(id) FROM events)"
FIRST_RESULT = "(SELECT min(job_id) FROM submissions)"


@pytest.fixture
def honest(tmp_path: Path, pinned) -> dict:  # noqa: F811
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    report = signed_report(client)
    path = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, path, UNTIL, int(clock.t))
    return {"copy": path, "report": report, "ledger": ledger, "tmp": tmp_path,
            "key": client.app.state.signer.public_key_hex}


def run_sql(path: Path, *sql: str) -> None:
    with closing(sqlite3.connect(path)) as db:
        for stmt in sql:
            db.execute(stmt)
        db.commit()


def variant(s: dict, name: str, *sql: str) -> Path:
    path = s["tmp"] / name
    shutil.copy(s["copy"], path)
    run_sql(path, *sql)
    return path


def drop_not_null(path: Path, table: str, column: str) -> None:
    """What a hand-made copy can do: the same columns and types, without NOT NULL."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA writable_schema=ON")
        db.execute("UPDATE sqlite_master SET sql = replace(sql, ?, ?) WHERE name = ?",
                   (f"{column} INTEGER NOT NULL", f"{column} INTEGER", table))
        db.commit()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        nn = {r[1]: r[3] for r in db.execute(f"PRAGMA table_info({table})")}
        assert nn[column] == 0


def test_honest_copies_pass_and_every_column_is_typed(honest: dict) -> None:
    assert copy_guard.vet(honest["copy"])["until"] == UNTIL
    want = copy_guard.expected_schema()
    # Every ledger column is INTEGER or TEXT, so none escapes the check by having no type.
    for table, cols in want["tables"].items():
        if table in copy_guard.SQLITE_OWN_TABLES:
            continue
        assert {kind for _c, kind, _pk in cols} <= {"INTEGER", "TEXT"}, table
        assert set(want["notnull"][table]) == {c for c, _k, _pk in cols}
    # NOT NULL comes from the ledger's own tables, not from the copy.
    assert want["notnull"]["events"]["at"] is True
    assert want["notnull"]["workers"]["revoked_at"] is False


def test_a_text_time_no_longer_hides_a_result_from_the_report(honest: dict) -> None:
    before = build_report(Ledger(honest["copy"], untrusted=True), 0, UNTIL)
    assert len(before["entries"]) == 5
    bad = variant(honest, "later.sqlite3",
                  f"UPDATE submissions SET accepted_at = 'later' WHERE job_id = {FIRST_RESULT}")
    with pytest.raises(UnsafeCopyError,
                       match=r"submissions\.accepted_at holds 1 value\(s\) that are text, "
                             r"where a ledger keeps a whole number"):
        Ledger(bad, untrusted=True).check_consistency()
    with pytest.raises(UnsafeCopyError, match=RULE):
        build_report(Ledger(bad, untrusted=True), 0, UNTIL)


def test_a_text_reward_is_refused_not_a_traceback(honest: dict) -> None:
    bad = variant(honest, "ten.sqlite3",
                  f"UPDATE submissions SET reward_points = 'ten' WHERE job_id = {FIRST_RESULT}")
    with pytest.raises(UnsafeCopyError, match=r"submissions\.reward_points holds 1 value"):
        build_report(Ledger(bad, untrusted=True), 0, UNTIL)


@pytest.mark.parametrize("value, kind", [
    ("150.5", "a decimal number"),
    ("x'3135'", "raw bytes"),
    ("'soon'", "text"),
])
def test_every_wrong_kind_is_named(honest: dict, value: str, kind: str) -> None:
    bad = variant(honest, "kind.sqlite3",
                  f"UPDATE events SET at = {value} WHERE id = {NEWEST_EVENT}")
    with pytest.raises(UnsafeCopyError, match=rf"events\.at holds 1 value\(s\) that are {kind}"):
        copy_guard.vet(bad)


def test_raw_bytes_in_a_text_column_are_refused(honest: dict) -> None:
    bad = variant(honest, "blob.sqlite3",
                  f"UPDATE jobs SET task_type = x'736861' WHERE job_id = {FIRST_RESULT}")
    with pytest.raises(UnsafeCopyError, match=r"jobs\.task_type holds 1 value\(s\) that are "
                                              r"raw bytes, where a ledger keeps text"):
        copy_guard.vet(bad)


def test_an_empty_time_under_a_dropped_not_null_is_refused(honest: dict) -> None:
    bad = honest["tmp"] / "nonull.sqlite3"
    shutil.copy(honest["copy"], bad)
    drop_not_null(bad, "events", "at")
    # The schema check alone still lets this copy through: same names, types and keys.
    assert copy_guard._schema_problems(copy_guard._schema_of(sqlite3.connect(bad))) == []
    run_sql(bad, f"UPDATE events SET at = NULL WHERE id = {NEWEST_EVENT}")
    with pytest.raises(UnsafeCopyError,
                       match=r"events\.at holds 1 value\(s\) that are empty \(NULL\), where a "
                             r"ledger keeps a whole number and never leaves it empty"):
        copy_guard.vet(bad)


def test_empty_is_fine_where_the_ledger_allows_it(honest: dict) -> None:
    ok = variant(honest, "nullable.sqlite3",
                 "UPDATE events SET detail = NULL", "UPDATE workers SET revoked_at = NULL")
    assert copy_guard.vet(ok)["until"] == UNTIL


def test_compare_says_what_is_wrong_instead_of_crashing(
        tmp_path: Path, pinned, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    s = two_copies(tmp_path)
    assert compare_copies(s["old"], s["new"])["ok"]
    run_sql(s["new"], f"UPDATE events SET at = 'zz' WHERE id = {NEWEST_EVENT}")
    with pytest.raises(CompareError, match=RULE):
        compare_copies(s["old"], s["new"])
    capsys.readouterr()
    assert ledger_copy.main(["compare", str(s["old"]), str(s["new"])]) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert "events.at holds 1 value(s) that are text" in out.err
    assert "Traceback" not in out.err and "TypeError" not in out.err


def test_compare_with_an_empty_time_is_refused_too(tmp_path: Path, pinned) -> None:  # noqa: F811
    s = two_copies(tmp_path)
    drop_not_null(s["new"], "events", "at")
    run_sql(s["new"], f"UPDATE events SET at = NULL WHERE id = {NEWEST_EVENT}")
    with pytest.raises(CompareError, match=r"empty \(NULL\).*" + RULE):
        compare_copies(s["old"], s["new"])


def test_rewards_verify_refuses_in_one_line(
        honest: dict, capsys: pytest.CaptureFixture[str]) -> None:
    report_file = honest["tmp"] / "report.json"
    report_file.write_text(json.dumps(honest["report"]))
    assert rewards.main(["verify", str(report_file), "--db", str(honest["copy"]),
                         "--public-key", honest["key"]]) == 0
    bad = variant(honest, "later.sqlite3",
                  f"UPDATE submissions SET accepted_at = 'later' WHERE job_id = {FIRST_RESULT}")
    capsys.readouterr()
    assert rewards.main(["verify", str(report_file), "--db", str(bad),
                         "--public-key", honest["key"]]) == 2
    err = capsys.readouterr().err
    assert RULE in err and "Traceback" not in err


def test_values_are_counted_never_quoted(honest: dict) -> None:
    """The copy is a stranger's file: the message says which column and how many, and
    never prints a value (which could hold terminal codes)."""
    bad = variant(honest, "esc.sqlite3", "UPDATE events SET at = char(27) || '[2J'")
    with closing(sqlite3.connect(bad)) as db:
        n = db.execute("SELECT count(*) FROM events").fetchone()[0]
    assert n > 1
    with pytest.raises(UnsafeCopyError) as err:
        copy_guard.vet(bad)
    text = str(err.value)
    assert f"events.at holds {n} value(s) that are text" in text
    assert "\x1b" not in text and "[2J" not in text


def test_many_bad_columns_are_summed_up(honest: dict) -> None:
    bad = variant(honest, "many.sqlite3",
                  "UPDATE events SET at = 'a'", "UPDATE jobs SET created_at = 'b'",
                  "UPDATE jobs SET expires_at = 'c'", "UPDATE jobs SET reward_points = 'd'",
                  "UPDATE submissions SET reward_points = 'e'",
                  "UPDATE submissions SET accepted_at = 'f'",
                  "UPDATE workers SET registered_at = 'g'")
    with pytest.raises(UnsafeCopyError, match=r"; and 2 more column\(s\) \[rule=copy-types-v1\]"):
        copy_guard.vet(bad)


def test_export_never_shares_a_ledger_with_a_wrong_type(honest: dict) -> None:
    """The check runs on export's own output too, so a ledger edited by hand can't be
    shared as a copy that every checker would then refuse."""
    run_sql(honest["ledger"].path,
            f"UPDATE submissions SET confidence = x'00' WHERE job_id = {FIRST_RESULT}")
    out = honest["tmp"] / "second.sqlite3"
    with pytest.raises(CopyError, match=RULE):
        export_copy(honest["ledger"].path, out, UNTIL, UNTIL + 500)
    assert not out.exists()


def test_checking_a_bad_copy_changes_nothing(honest: dict) -> None:
    bad = variant(honest, "later.sqlite3",
                  f"UPDATE submissions SET accepted_at = 'later' WHERE job_id = {FIRST_RESULT}")
    before = _file_sha256(bad)
    with pytest.raises(UnsafeCopyError):
        copy_info(bad)
    assert _file_sha256(bad) == before
    assert sorted(p.name for p in honest["tmp"].glob("later.sqlite3*")) == ["later.sqlite3"]
