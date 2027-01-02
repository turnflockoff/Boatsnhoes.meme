"""`restore-purpose-v1` (app/backup.py, code audit two-hundred-and-thirtieth pass): a restore
never swaps a practice ledger for a real one, or a real one for a practice one.

A ledger says what it is for (`practice-ledger-v1`, app/practice_ledger.py): a practice
ledger carries one `practice_ledger_marked` record, its points are never signed, and the
rehearsal only runs where the coordinator's health page says `practice_ledger: true`.
`practice_ledger make` refuses the real coordinator's ledger for that reason.

Shown on 0.5.341 (docs/BUILD-LOG.md): `backup restore <practice backup> --db <real ledger>
--yes` said "Restored" and put a practice ledger where the real coordinator runs: its health
page then said `practice_ledger: true`, so the rehearsal (which makes made-up rigs and jobs)
would run against the coordinator the real rigs use. The other way round put a second,
unmarked copy of the real ledger (rig keys, hidden-test answers, points) where the practice
coordinator runs, and a report signed there counted as real. Neither was even mentioned.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import textwrap
from contextlib import closing
from pathlib import Path

import pytest

from app import backup, practice_ledger
from app.ledger import Ledger
from tests.auth_helpers import enroll
from tests.test_audits import Clock
from tests.test_backup_restore import PROTOTYPE, make_app, run_job, wall


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def real_ledger(tmp_path: Path) -> Path:
    """A real ledger with a rig and an accepted result in it."""
    client = make_app(tmp_path, Clock())
    enroll(client, "wk-a")
    run_job(client, "wk-a", "real work")
    client.app.state.ledger.close()  # the coordinator stops, as before any restore
    client.close()
    return tmp_path / "data" / "db.sqlite3"


def practice(tmp_path: Path) -> Path:
    folder = tmp_path / "practice"
    folder.mkdir(mode=0o700)
    db = folder / "practice.sqlite3"
    assert practice_ledger.main(["make", "--db", str(db)]) == 0
    return db


def backed_up(db: Path, name: str) -> Path:
    out = db.parent.parent / "backups" / name
    backup.make_backup(db, out)
    return out


def listing(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_a_practice_backup_is_not_restored_over_the_real_ledger(tmp_path: Path) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(practice(tmp_path), "practice-1.sqlite3")
    before = file_sha(live)
    files = listing(live.parent)
    with pytest.raises(backup.BackupError, match="practice") as err:
        backup.restore(b, live, wall())
    assert "Nothing was changed" in str(err.value)
    assert file_sha(live) == before
    assert listing(live.parent) == files  # no .replaced-, no .restoring, no side file
    assert not Ledger(live, read_only=True).is_practice()


def test_a_real_backup_is_not_restored_over_a_practice_ledger(tmp_path: Path) -> None:
    b = backed_up(real_ledger(tmp_path), "real-1.sqlite3")
    live = practice(tmp_path)
    before = file_sha(live)
    files = listing(live.parent)
    with pytest.raises(backup.BackupError, match="practice") as err:
        backup.restore(b, live, wall())
    assert "Nothing was changed" in str(err.value)
    assert file_sha(live) == before
    assert listing(live.parent) == files
    assert Ledger(live, read_only=True).is_practice()


@pytest.mark.parametrize("way", ["practice-over-real", "real-over-practice"])
def test_the_dry_run_gives_the_same_refusal(tmp_path: Path, way: str, capsys) -> None:
    real = real_ledger(tmp_path)
    prac = practice(tmp_path)
    if way == "practice-over-real":
        b, live = backed_up(prac, "p.sqlite3"), real
    else:
        b, live = backed_up(real, "r.sqlite3"), prac
    before = file_sha(live)
    with pytest.raises(backup.BackupError, match="practice"):
        backup.plan_restore(b, live)
    assert backup.main(["restore", str(b), "--db", str(live)]) == 2
    err = capsys.readouterr().err
    assert "practice" in err and "Nothing was changed" in err
    assert file_sha(live) == before


def test_a_practice_backup_still_restores_over_a_practice_ledger(tmp_path: Path) -> None:
    live = practice(tmp_path)
    b = backed_up(live, "p.sqlite3")
    done = backup.restore(b, live, wall())
    assert done["replaced"]
    assert Ledger(live, read_only=True).is_practice()


def test_a_real_backup_still_restores_over_the_real_ledger(tmp_path: Path) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(live, "r.sqlite3")
    done = backup.restore(b, live, wall())
    assert done["replaced"] and done["lost_results"] == {}
    assert not Ledger(live, read_only=True).is_practice()


def test_with_no_ledger_to_replace_either_kind_restores_as_what_it_is(tmp_path: Path) -> None:
    """Nothing is swapped, so nothing to refuse: a new file becomes what the backup was."""
    p = backed_up(practice(tmp_path), "p.sqlite3")
    r = backed_up(real_ledger(tmp_path), "r.sqlite3")
    fresh = tmp_path / "fresh"
    fresh.mkdir(mode=0o700)
    backup.restore(p, fresh / "a.sqlite3", wall())
    backup.restore(r, fresh / "b.sqlite3", wall())
    assert Ledger(fresh / "a.sqlite3", read_only=True).is_practice()
    assert not Ledger(fresh / "b.sqlite3", read_only=True).is_practice()


def fresh_practice_in_wal_only(folder: Path) -> tuple[Path, Ledger]:
    """A practice ledger whose mark is still only in its -wal side file (held open)."""
    folder.mkdir(mode=0o700)
    db = folder / "practice.sqlite3"
    holder = Ledger(db)
    assert holder.mark_practice(int(wall()())) == "marked"
    with closing(backup._ro(db)) as main_file_only:  # immutable: ignores the -wal
        assert not backup._is_practice(main_file_only, "main")
    return db, holder


def test_a_running_practice_ledger_is_seen_even_with_its_mark_in_the_wal(
        tmp_path: Path) -> None:
    """The dry run reads the live ledger while the coordinator may have it open, with recent
    writes (here the practice mark itself) still in the -wal side file."""
    b = backed_up(real_ledger(tmp_path), "r.sqlite3")
    live, holder = fresh_practice_in_wal_only(tmp_path / "practice")
    try:
        with pytest.raises(backup.BackupError, match="practice"):
            backup.plan_restore(b, live)
    finally:
        holder.close()


def test_a_practice_mark_left_in_a_crashed_wal_is_seen_by_the_restore(tmp_path: Path) -> None:
    b = backed_up(real_ledger(tmp_path), "r.sqlite3")
    folder = tmp_path / "practice"
    live = folder / "practice.sqlite3"
    script = textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {str(PROTOTYPE)!r})
        from tests.test_restore_purpose import fresh_practice_in_wal_only
        kept = fresh_practice_in_wal_only(__import__("pathlib").Path({str(folder)!r}))
        os._exit(0)  # crash: no clean close, the mark stays in the -wal
    """)
    out = subprocess.run([sys.executable, "-c", script], check=True, cwd=PROTOTYPE,
                         capture_output=True, text=True)
    assert backup._side_files(live), out.stderr
    # Every byte of the ledger and its -wal stays as the crash left it. (The -shm file is
    # SQLite's own index of the -wal, rewritten by any reader; it holds no ledger data.)
    files = lambda: {p.name: p.read_bytes() for p in folder.iterdir()  # noqa: E731
                     if not p.name.endswith("-shm")}
    before = files()
    with pytest.raises(backup.BackupError, match="practice"):
        backup.restore(b, live, wall())
    assert files() == before


def test_check_says_which_kind_of_ledger_a_backup_is(tmp_path: Path, capsys) -> None:
    p = backed_up(practice(tmp_path), "p.sqlite3")
    r = backed_up(real_ledger(tmp_path), "r.sqlite3")
    assert backup.vet(p)["practice_ledger"] is True
    assert backup.vet(r)["practice_ledger"] is False
    capsys.readouterr()
    assert backup.main(["check", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["practice_ledger"] is True


def test_the_refusal_names_the_rule(tmp_path: Path) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(practice(tmp_path), "p.sqlite3")
    with pytest.raises(backup.BackupError) as err:
        backup.restore(b, live, wall())
    assert backup.PURPOSE_RULE == "restore-purpose-v1"
    assert backup.PURPOSE_RULE in str(err.value)
    assert os.stat(live).st_mode & 0o077 == 0
