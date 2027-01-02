"""`backup-layout-v1` (app/backup.py `_layout_problems`): a backup has nothing missing.

Before (shown on 0.5.340, docs/BUILD-LOG.md): `backup check` let a backup miss any column
or index "because older ledgers may", and asked for five tables from a list typed by hand
that never got `job_exclusions`. A format-4 backup without `jobs.target` was called safe,
`restore` said OK, and the coordinator added the column back empty: a hidden test aimed at
rig wk-b went to wk-a. Without `jobs.release_at` every held re-check came out at once.
Without `job_exclusions`, `check` and `restore` stopped with a raw traceback.

Now a backup whose header says format N (N >= 1) must have exactly format N's frozen layout
(`ledger_format.FINGERPRINTS`), and every table of today's ledger, whatever its format."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from app import backup, copy_guard, ledger_format
from app.config import Settings
from app.ledger import Ledger
from app.main import create_app
from tests.auth_helpers import WorkerClient
from tests.test_aimed_tests import OP, NoAuditRng, aim, claim, make
from tests.test_audits import pinned  # noqa: F401  (pytest fixture)
from tests.test_backup_restore import wall


def fresh_backup(tmp_path: Path) -> Path:
    live = tmp_path / "data" / "db.sqlite3"
    Ledger(live).close()
    return Path(backup.make_backup(live, tmp_path / "backups" / "b.sqlite3")["file"])


def edit(path: Path, *sql: str) -> None:
    with sqlite3.connect(path) as db:
        for statement in sql:
            db.execute(statement)


def today() -> dict:
    want = copy_guard.expected_schema()
    tables = {k: v for k, v in want["tables"].items()
              if k != "copy_info" and k not in copy_guard.SQLITE_OWN_TABLES}
    return {"tables": tables, "indexes": {k: v for k, v in want["indexes"].items()
                                          if not k.startswith("sqlite_autoindex_")}}


def refused(path: Path, match: str) -> str:
    with pytest.raises(backup.BackupError, match=match) as exc:
        backup.vet(path)
    return str(exc.value)


def test_an_honest_backup_still_checks_clean(tmp_path: Path) -> None:
    info = backup.vet(fresh_backup(tmp_path))
    assert info["ledger_format"] == ledger_format.FORMAT and info["consistency_problems"] == []


def test_every_format_up_to_todays_has_a_frozen_layout() -> None:
    """The rule needs a fingerprint for every format a backup can say it is."""
    assert sorted(ledger_format.FINGERPRINTS) == list(range(1, ledger_format.FORMAT + 1))


@pytest.mark.parametrize("sql,match", [
    (("ALTER TABLE jobs DROP COLUMN target",), r"missing the column jobs\.target"),
    (("DROP INDEX jobs_held", "ALTER TABLE jobs DROP COLUMN release_at"),
     r"missing the column jobs\.release_at"),
    (("DROP TABLE job_exclusions",), "missing the 'job_exclusions' table"),
    (("DROP INDEX jobs_work_by_type",), "missing the index 'jobs_work_by_type'"),
])
def test_a_todays_format_backup_missing_a_piece_is_refused_and_not_restored(
        tmp_path: Path, sql: tuple[str, ...], match: str) -> None:
    b = fresh_backup(tmp_path)
    edit(b, *sql)
    msg = refused(b, match)
    assert "Traceback" not in msg
    live = tmp_path / "data" / "db.sqlite3"
    before = live.read_bytes()
    with pytest.raises(backup.BackupError, match=match):
        backup.restore(b, live, wall=wall())
    assert live.read_bytes() == before  # the live ledger is untouched
    assert not list(live.parent.glob("*.replaced-*")) and not list(live.parent.glob("*.restoring*"))


def test_every_table_of_todays_ledger_is_required(tmp_path: Path) -> None:
    """Taken from a fresh ledger, not typed by hand: a table added later is covered too."""
    names = sorted(today()["tables"])
    assert "job_exclusions" in names and len(names) >= 6
    for i, name in enumerate(names):
        b = fresh_backup(tmp_path / f"t{i}")
        edit(b, f'DROP TABLE "{name}"')
        refused(b, f"missing the '{name}' table")


def test_every_column_of_todays_ledger_is_required(tmp_path: Path) -> None:
    """Each column dropped on its own (with any index that mentions it dropped first) is
    named. SQLite can't drop a primary key column at all; only those are skipped."""
    skipped, checked = [], 0
    for table, cols in sorted(today()["tables"].items()):
        for col, _type, pk in cols:
            if pk:
                skipped.append(f"{table}.{col}")
                continue
            b = fresh_backup(tmp_path / f"{table}-{col}")
            with sqlite3.connect(b) as db:
                on_it = [n for n, sql in db.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
                    "AND sql IS NOT NULL", (table,)) if re.search(rf"\b{col}\b", sql)]
            edit(b, *[f'DROP INDEX "{n}"' for n in on_it],
                 f'ALTER TABLE "{table}" DROP COLUMN "{col}"')
            refused(b, rf"missing the column {table}\.{col} ")
            checked += 1
    assert checked >= 40
    assert sorted(skipped) == ["enrollments.code_hash", "events.id", "job_exclusions.job_id",
                               "job_exclusions.worker_id", "jobs.job_id", "submissions.job_id",
                               "workers.worker_id"]


def test_an_older_format_backup_must_have_exactly_that_formats_layout(tmp_path: Path) -> None:
    """Format 3 is today's layout without the `jobs_work_by_type` index (0.5.158)."""
    b = fresh_backup(tmp_path / "ok")
    edit(b, "DROP INDEX jobs_work_by_type", "PRAGMA user_version=3")
    assert backup.vet(b)["ledger_format"] == 3
    b = fresh_backup(tmp_path / "bad")
    edit(b, "DROP INDEX jobs_work_by_type", "ALTER TABLE jobs DROP COLUMN target",
         "PRAGMA user_version=3")
    refused(b, "not the ones every format-3 ledger has")
    b = fresh_backup(tmp_path / "said-3")  # today's layout can't say it is format 3 either
    edit(b, "PRAGMA user_version=3")
    refused(b, "not the ones every format-3 ledger has")


def test_a_format_0_backup_may_still_miss_a_column_honest_limit(tmp_path: Path) -> None:
    """Formats weren't numbered before 0.5.68, so such a file has no layout to be held to;
    the coordinator adds missing columns on start. It must still have every table."""
    b = fresh_backup(tmp_path / "col")
    edit(b, "DROP INDEX jobs_held", "ALTER TABLE jobs DROP COLUMN release_at",
         "PRAGMA user_version=0")
    assert backup.vet(b)["ledger_format"] == 0
    b = fresh_backup(tmp_path / "table")
    edit(b, "DROP TABLE job_exclusions", "PRAGMA user_version=0")
    refused(b, "missing the 'job_exclusions' table")


def test_a_ledger_error_while_checking_is_a_refusal_not_a_traceback(
        tmp_path: Path, monkeypatch) -> None:
    b = fresh_backup(tmp_path)

    def broken(self):  # noqa: ANN001
        raise sqlite3.OperationalError("no such table: something_new")
    monkeypatch.setattr(Ledger, "check_consistency", broken)
    refused(b, "can't be read as a ledger: no such table: something_new")


def test_the_cli_check_says_what_is_missing(tmp_path: Path, capsys) -> None:
    b = fresh_backup(tmp_path)
    edit(b, "ALTER TABLE jobs DROP COLUMN target")
    assert backup.main(["check", str(b)]) == 2
    err = capsys.readouterr().err
    assert "jobs.target" in err and "Traceback" not in err


@pytest.mark.usefixtures("pinned")
def test_an_aimed_hidden_test_stays_aimed_and_a_backup_without_target_is_refused(
        tmp_path: Path) -> None:
    """The 0.5.340 story: a backup without `jobs.target` restored fine, and wk-a then got
    the hidden test aimed at wk-b. Now that backup is refused; an honest one keeps the aim."""
    client, clock, ledger = make(tmp_path, assign=60, active=300)
    job_id = aim(client, ttl=3000, target_worker="wk-b").json()["job_id"]
    live = tmp_path / "db.sqlite3"
    honest = Path(backup.make_backup(live, tmp_path / "b" / "honest.sqlite3")["file"])
    broken = Path(backup.make_backup(live, tmp_path / "b" / "broken.sqlite3")["file"])
    edit(broken, "ALTER TABLE jobs DROP COLUMN target")
    ledger.close()
    client.close()
    with pytest.raises(backup.BackupError, match=r"jobs\.target"):
        backup.restore(broken, live, wall=wall(clock.t))
    backup.restore(honest, live, wall=wall(clock.t))
    clock.t += 1000  # past the pick window: only the aim keeps it for wk-b
    settings = Settings(database_path=live, lease_seconds=30, max_attempts=2,
                        operator_token=OP["X-Operator-Token"], audit_rate=0.25,
                        audit_rate_new=0.5, audit_rate_suspect=0.9, audit_new_until=1,
                        audit_assign_seconds=60, auditor_active_seconds=300,
                        rate_limit_per_minute=0)
    again = WorkerClient(create_app(settings, clock=clock, rng=NoAuditRng(1)))
    again.worker_keys.update(client.worker_keys)
    assert claim(again, "wk-a").status_code == 404
    assert claim(again, "wk-b").json()["job_id"] == job_id
    again.app.state.ledger.close()
    again.close()
