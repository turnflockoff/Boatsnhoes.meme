"""`restore-keep-v1` (app/backup.py, code audit two-hundred-and-thirty-first pass): the
ledger a restore moves aside is never lost, not even to another restore.

`restore --yes` promises to keep the ledger it replaces as `<ledger>.replaced-<time>`,
"owner-only, never deleted". The time in that name is the tool's clock in whole seconds:
`max(server clock, newest time in the ledger)` (`ledger-clock-v1`).

Shown on 0.5.342 (docs/BUILD-LOG.md): two restores that get the same time (within one
second, or at any distance while the server clock is behind the ledger, which the clock
rule allows up to a limit) build the same name, and the old ledger was moved there with
`os.replace`, which overwrites. So "restore backup A, see it was the wrong one, restore
backup B" silently deleted the only copy of the ledger from before both restores: the one
with the work accepted after either backup. Both commands said "Restored" and printed the
same `.replaced-` name.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path

import pytest

from app import backup, ledger_role
from app.ledger import Ledger
from tests.auth_helpers import enroll
from tests.test_audits import Clock
from tests.test_backup_restore import make_app, run_job, wall


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def results(path: Path) -> int:
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]


def ledger_with_two_backups(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A ledger with three results; backup A holds one, backup B two."""
    client = make_app(tmp_path, Clock())
    enroll(client, "wk-a")
    live = tmp_path / "data" / "db.sqlite3"
    run_job(client, "wk-a", "one")
    a = tmp_path / "backups" / "a.sqlite3"
    backup.make_backup(live, a)
    run_job(client, "wk-a", "two")
    b = tmp_path / "backups" / "b.sqlite3"
    backup.make_backup(live, b)
    run_job(client, "wk-a", "three")
    client.app.state.ledger.close()  # the coordinator stops, as before any restore
    client.close()
    return live, a, b


def assert_untouched(live: Path) -> None:
    """Still the ledger from before the restore: all three results, still the live one.
    (Its bytes may differ: a restore folds the ledger's -wal into it first, on purpose.)"""
    assert results(live) == 3
    assert ledger_role.of_file(live) == ledger_role.LIVE
    assert Ledger(live, read_only=True).check_consistency() == []


def replaced(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if ".replaced-" in p.name)


def test_a_second_restore_in_the_same_second_keeps_both_old_ledgers(tmp_path: Path) -> None:
    live, a, b = ledger_with_two_backups(tmp_path)
    assert results(live) == 3
    original = file_sha(live)
    first = backup.restore(a, live, wall())
    assert results(live.with_name(first["replaced"])) == 3
    second = backup.restore(b, live, wall())  # the same second: A was the wrong backup
    assert second["replaced"] != first["replaced"]
    kept = replaced(live.parent)
    assert [p.name for p in kept] == sorted([first["replaced"], second["replaced"]])
    # The ledger from before both restores, with all three results, is still there.
    assert results(live.with_name(first["replaced"])) == 3
    assert results(live.with_name(second["replaced"])) == 1  # the one A put in place
    assert results(live) == 2
    for p in kept:
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
        assert ledger_role.of_file(p) == ledger_role.REPLACED
    # Only the role mark in the header differs from the ledger before the restores.
    assert file_sha(live.with_name(first["replaced"])) != original  # marked REPLACED


def test_a_clock_behind_the_ledger_gives_every_restore_the_same_time(tmp_path: Path) -> None:
    """The server clock may lag the ledger (up to the limit): then every restore's time is
    the ledger's newest time, however far apart the restores are."""
    live, a, b = ledger_with_two_backups(tmp_path)
    first = backup.restore(a, live, wall())
    ahead = first["restored_at"]
    second = backup.restore(b, live, wall(ahead - 30))
    third = backup.restore(a, live, wall(ahead - 20))
    names = [first["replaced"], second["replaced"], third["replaced"]]
    assert len(set(names)) == 3
    assert [p.name for p in replaced(live.parent)] == sorted(names)
    assert [results(live.with_name(n)) for n in names] == [3, 1, 2]


def test_the_restored_event_names_the_file_the_old_ledger_really_went_to(
        tmp_path: Path) -> None:
    live, a, b = ledger_with_two_backups(tmp_path)
    backup.restore(a, live, wall())
    second = backup.restore(b, live, wall())
    uri = f"{live.resolve().as_uri()}?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        details = [json.loads(r[0]) for r in db.execute(
            "SELECT detail FROM events WHERE event='ledger_restored' ORDER BY id")]
    assert details[-1]["replaced"] == second["replaced"]
    assert live.with_name(second["replaced"]).exists()


def test_a_file_put_at_the_next_name_by_someone_else_is_not_replaced(tmp_path: Path) -> None:
    """Whatever is at a `.replaced-` name already (an older kept ledger, or anything else)
    stays exactly as it was."""
    live, a, _b = ledger_with_two_backups(tmp_path)
    first = backup.restore(a, live, wall())
    squatter = live.with_name(f"{live.name}.replaced-{first['restored_at']}-2")
    squatter.write_bytes(b"not mine")
    os.chmod(squatter, 0o600)
    second = backup.restore(a, live, wall())
    assert squatter.read_bytes() == b"not mine"
    assert second["replaced"] not in (first["replaced"], squatter.name)
    assert results(live.with_name(first["replaced"])) == 3


@pytest.mark.parametrize("make_dir", [False, True])
def test_a_name_that_is_a_dangling_link_or_a_folder_is_skipped(tmp_path: Path,
                                                                 make_dir: bool) -> None:
    live, a, _b = ledger_with_two_backups(tmp_path)
    t = int(wall()())
    taken = live.with_name(f"{live.name}.replaced-{t}")
    if make_dir:
        taken.mkdir(mode=0o700)
    else:
        os.symlink(tmp_path / "nowhere", taken)
    done = backup.restore(a, live, wall())
    assert done["replaced"] != taken.name
    assert os.path.lexists(taken)
    assert results(live.with_name(done["replaced"])) == 3


def test_where_hard_links_dont_work_the_old_ledger_is_still_kept(tmp_path: Path,
                                                                   monkeypatch) -> None:
    """A FAT stick has no hard links: the old ledger is copied to its name with O_EXCL,
    and a second restore in the same second still keeps both, owner-only."""
    live, a, b = ledger_with_two_backups(tmp_path)
    monkeypatch.setattr(backup.os, "link", no_links)
    first = backup.restore(a, live, wall())
    second = backup.restore(b, live, wall())
    assert second["replaced"] == f"{first['replaced']}-2"
    assert [results(live.with_name(n)) for n in (first["replaced"], second["replaced"])] \
        == [3, 1]
    assert results(live) == 2
    for n in (first["replaced"], second["replaced"]):
        assert stat.S_IMODE(live.with_name(n).stat().st_mode) == 0o600


def test_a_failure_after_the_link_leaves_the_ledger_as_it_was(tmp_path: Path,
                                                              monkeypatch) -> None:
    live, a, _b = ledger_with_two_backups(tmp_path)
    files = sorted(p.name for p in live.parent.iterdir())
    real_replace = os.replace

    def broken(src, dst, *args, **kwargs):
        if Path(dst) == live:
            raise OSError(errno.EIO, "Input/output error")
        return real_replace(src, dst, *args, **kwargs)
    monkeypatch.setattr(backup.os, "replace", broken)
    with pytest.raises(OSError):
        backup.restore(a, live, wall())
    assert_untouched(live)
    assert sorted(p.name for p in live.parent.iterdir()) == files  # no extra link left


def test_a_name_that_appears_while_restoring_stops_the_restore(tmp_path: Path,
                                                               monkeypatch) -> None:
    live, a, _b = ledger_with_two_backups(tmp_path)
    real_free = backup._free_replaced_name

    def then_taken(path: Path, now: int) -> str:
        name = real_free(path, now)
        path.with_name(name).write_bytes(b"someone else's")
        return name
    monkeypatch.setattr(backup, "_free_replaced_name", then_taken)
    with pytest.raises(backup.BackupError, match="appeared while restoring .*nothing was changed"):
        backup.restore(a, live, wall())
    assert_untouched(live)
    taken = replaced(live.parent)
    assert len(taken) == 1 and taken[0].read_bytes() == b"someone else's"
    assert not list(live.parent.glob("*.restoring*"))


def test_the_cli_says_where_each_old_ledger_went(tmp_path: Path, capsys,
                                                monkeypatch) -> None:
    live, a, b = ledger_with_two_backups(tmp_path)
    monkeypatch.setattr(time, "time", wall())  # the tests' ledger is in 2027-01-15
    assert backup.main(["restore", str(a), "--db", str(live), "--yes"]) == 0
    assert backup.main(["restore", str(b), "--db", str(live), "--yes"]) == 0
    out = capsys.readouterr().out
    kept = [p.name for p in replaced(live.parent)]
    assert len(kept) == 2
    for name in kept:
        assert f"The old ledger was kept as {name} (owner-only)." in out


def no_links(*_a, **_k):
    raise OSError(errno.EPERM, "Operation not permitted")


def test_without_hard_links_a_name_that_appears_is_kept_and_the_restore_stops(
        tmp_path: Path, monkeypatch) -> None:
    live, a, _b = ledger_with_two_backups(tmp_path)
    monkeypatch.setattr(backup.os, "link", no_links)
    real_free = backup._free_replaced_name

    def then_taken(path: Path, now: int) -> str:
        name = real_free(path, now)
        path.with_name(name).write_bytes(b"someone else's")
        return name
    monkeypatch.setattr(backup, "_free_replaced_name", then_taken)
    with pytest.raises(backup.BackupError, match="appeared while restoring"):
        backup.restore(a, live, wall())
    assert_untouched(live)
    taken = replaced(live.parent)
    assert len(taken) == 1 and taken[0].read_bytes() == b"someone else's"


def test_without_hard_links_a_failed_swap_still_leaves_the_ledger_in_place(
        tmp_path: Path, monkeypatch) -> None:
    """No moment without a ledger at its path, on a FAT stick too."""
    live, a, _b = ledger_with_two_backups(tmp_path)
    files = sorted(p.name for p in live.parent.iterdir())
    monkeypatch.setattr(backup.os, "link", no_links)
    real_replace = os.replace

    def broken(src, dst, *args, **kwargs):
        if Path(dst) == live:
            raise OSError(errno.EIO, "Input/output error")
        return real_replace(src, dst, *args, **kwargs)
    monkeypatch.setattr(backup.os, "replace", broken)
    with pytest.raises(OSError):
        backup.restore(a, live, wall())
    assert_untouched(live)
    assert sorted(p.name for p in live.parent.iterdir()) == files
