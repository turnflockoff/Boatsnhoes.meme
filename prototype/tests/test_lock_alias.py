"""`lock-alias-v1` (app/lock_alias.py, code audit two-hundred-and-thirty-third pass): the
ledger and the signing key are never locked under a second name.

Three locks keep a running coordinator and the owner's tools apart, and each is a file
named after the path it was given: `<ledger>.lock` (a restore waits for every program that
has the ledger open, app/run_lock.py), `<ledger>.coordinator.lock` (one coordinator per
ledger, app/coordinator_lock.py) and `<key>.lock` (no rotation while a coordinator serves
with the key, app/key_lock.py).

Shown on 0.5.344 (docs/BUILD-LOG.md): with `alias.sqlite3 -> db.sqlite3`, a ledger opened
as `alias.sqlite3` held `alias.sqlite3.lock`, and a restore aimed at `db.sqlite3` was given
its exclusive lock on `db.sqlite3.lock` while that ledger was open, the exact case the lock
exists for (it damages the ledger). Two coordinators, one per name, both got their "only
one" lock. And a coordinator serving `alias.key` didn't stop `rotate` on `sign.key`. Each
program saw only its own name, so none of them saw the other.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from app import backup, coordinator_lock, key_lock, lock_alias, run_lock, secret_file
from app.config import Settings
from app.ledger import Ledger
from app.main import create_app
from tests.auth_helpers import OP
from tests.test_backup_restore import wall
from tests.test_restore_purpose import backed_up, real_ledger


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def listing(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def a_ledger(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    db = folder / "db.sqlite3"
    Ledger(db).close()
    return db


def a_key(tmp_path: Path) -> Path:
    folder = tmp_path / "keys"
    folder.mkdir(mode=0o700)
    key = folder / "sign.key"
    key.write_bytes(b"k" * 32)
    key.chmod(0o600)
    return key


def linked(target: Path, name: str) -> Path:
    link = target.with_name(name)
    link.symlink_to(target.name)
    return link


# --- the ledger ---------------------------------------------------------------------

def test_a_ledger_opened_through_a_link_is_refused_and_nothing_is_made(tmp_path: Path) -> None:
    db = a_ledger(tmp_path)
    alias = linked(db, "alias.sqlite3")
    files, before = listing(db.parent), sha(db)
    with pytest.raises(lock_alias.AliasedPath) as err:
        Ledger(alias)
    text = str(err.value)
    assert "symbolic link" in text and "db.sqlite3" in text
    assert f"[rule={lock_alias.RULE}]" in text
    assert isinstance(err.value, secret_file.UnsafeFileError)  # every tool already says it
    assert listing(db.parent) == files  # no alias.sqlite3.lock, no side file
    assert sha(db) == before


def test_the_restore_lock_can_no_longer_be_taken_under_the_other_name(tmp_path: Path) -> None:
    """The attack from 0.5.344, both ways round: whichever name each side uses, either the
    link is refused or the two locks are the same file."""
    db = a_ledger(tmp_path)
    alias = linked(db, "alias.sqlite3")
    with pytest.raises(lock_alias.AliasedPath):
        run_lock.shared(alias)
    with pytest.raises(lock_alias.AliasedPath):
        run_lock.exclusive(alias)
    assert not run_lock.lock_path(alias).exists()
    opened = Ledger(db)  # opened by its real name, the restore by its real name: busy
    try:
        with pytest.raises(run_lock.LedgerBusy):
            run_lock.exclusive(db)
    finally:
        opened.close()


def test_a_dangling_link_is_refused_and_nothing_is_made_where_it_points(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    alias = folder / "alias.sqlite3"
    alias.symlink_to("nowhere.sqlite3")
    with pytest.raises(lock_alias.AliasedPath, match="nowhere.sqlite3"):
        Ledger(alias)
    assert listing(folder) == ["alias.sqlite3"]


def test_a_linked_folder_is_fine_because_its_locks_are_the_same_files(tmp_path: Path) -> None:
    db = a_ledger(tmp_path)
    folder_link = tmp_path / "data-link"
    folder_link.symlink_to("data", target_is_directory=True)
    opened = Ledger(folder_link / "db.sqlite3")
    try:
        with pytest.raises(run_lock.LedgerBusy):
            run_lock.exclusive(db)  # the restore's lock meets the open ledger's
        first = coordinator_lock.take(folder_link / "db.sqlite3")
        try:
            with pytest.raises(coordinator_lock.CoordinatorRunning):
                coordinator_lock.take(db)
        finally:
            first.release()
    finally:
        opened.close()


def test_read_only_views_through_a_link_still_work(tmp_path: Path) -> None:
    """They take no lock, so there is nothing for a second name to dodge."""
    db = a_ledger(tmp_path)
    alias = linked(db, "alias.sqlite3")
    view = Ledger(alias, read_only=True)
    assert view.read_only


def test_a_second_coordinator_lock_under_a_link_is_refused(tmp_path: Path) -> None:
    db = a_ledger(tmp_path)
    alias = linked(db, "alias.sqlite3")
    first = coordinator_lock.take(db)
    try:
        with pytest.raises(lock_alias.AliasedPath):
            coordinator_lock.take(alias)
    finally:
        first.release()
    assert not coordinator_lock.lock_path(alias).exists()


def test_the_coordinator_does_not_start_on_a_linked_ledger(tmp_path: Path) -> None:
    db = a_ledger(tmp_path)
    alias = linked(db, "alias.sqlite3")
    settings = Settings(database_path=alias, operator_token=OP["X-Operator-Token"],
                        signing_key_path=tmp_path / "sign.key")
    with pytest.raises(lock_alias.AliasedPath, match="DATABASE_PATH"):
        create_app(settings)


# --- restore ------------------------------------------------------------------------

@pytest.mark.parametrize("yes", [False, True])
def test_a_restore_onto_a_link_is_refused_and_changes_nothing(tmp_path: Path, yes: bool) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(live, "b.sqlite3")
    alias = linked(live, "alias.sqlite3")
    files, before = listing(live.parent), sha(live)
    with pytest.raises(backup.BackupError) as err:
        (backup.restore(b, alias, wall()) if yes else backup.plan_restore(b, alias))
    assert "symbolic link" in str(err.value) and "Nothing was changed" in str(err.value)
    assert alias.is_symlink() and os.readlink(alias) == "db.sqlite3"  # not swapped for a file
    assert listing(live.parent) == files
    assert sha(live) == before


def test_the_restore_command_says_so(tmp_path: Path, capsys) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(live, "b.sqlite3")
    alias = linked(live, "alias.sqlite3")
    for extra in ([], ["--yes"]):
        assert backup.main(["restore", str(b), "--db", str(alias), *extra]) == 2
        err = capsys.readouterr().err
        assert "symbolic link" in err and lock_alias.RULE in err
        assert "Traceback" not in err


def test_a_restore_by_the_real_name_still_works(tmp_path: Path) -> None:
    live = real_ledger(tmp_path)
    b = backed_up(live, "b.sqlite3")
    linked(live, "alias.sqlite3")  # a link lying around doesn't matter
    assert backup.restore(b, live, wall())["replaced"]


# --- the signing key ----------------------------------------------------------------

def test_a_key_served_through_a_link_is_refused(tmp_path: Path) -> None:
    key = a_key(tmp_path)
    alias = linked(key, "alias.key")
    with pytest.raises(lock_alias.AliasedPath, match="sign.key"):
        key_lock.serving(alias)
    assert not key_lock.lock_path(alias).exists()


@pytest.mark.parametrize("how", ["rotating", "reading"])
def test_rotating_or_reading_a_key_through_a_link_is_refused(tmp_path: Path, how: str) -> None:
    key = a_key(tmp_path)
    alias = linked(key, "alias.key")
    with pytest.raises(lock_alias.AliasedPath):
        if how == "rotating":
            with key_lock.rotating(alias):
                pass
        else:
            with key_lock.reading(alias, key_lock.ROLE_SHOW):
                pass
    assert not key_lock.lock_path(alias).exists()
    assert key.read_bytes() == b"k" * 32


def test_the_key_rotation_race_from_0_5_344_is_closed(tmp_path: Path) -> None:
    key = a_key(tmp_path)
    held = key_lock.serving(key)
    try:
        with pytest.raises(key_lock.KeyBusy):
            with key_lock.rotating(key):
                pass
        with pytest.raises(lock_alias.AliasedPath):
            with key_lock.rotating(linked(key, "alias.key")):
                pass
    finally:
        held.release()


def test_the_message_is_short_and_safe_for_a_terminal(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    alias = folder / "alias.sqlite3"
    alias.symlink_to("x\x1b[2J" + "/y" * 1500)
    text = lock_alias.problem(alias, "the ledger", "DATABASE_PATH")
    assert text is not None and "\x1b" not in text and len(text) < 1200
    assert lock_alias.problem(folder, "the ledger", "DATABASE_PATH") is None
    assert lock_alias.problem(folder / "missing", "the ledger", "DATABASE_PATH") is None
