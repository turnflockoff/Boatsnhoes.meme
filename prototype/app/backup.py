"""Backing up and restoring the ledger (`backup-restore-v1`, code audit sixteenth pass).

The question for this pass: **what happens when the ledger is restored from a backup?**
Disks die and mistakes happen, so an operator will one day put an older copy of the ledger
back. Before this module there was no backup tool, and the obvious ways went wrong (shown
on the old code, docs/BUILD-LOG.md 0.5.67; tests/test_backup_restore.py replays each):

  * `cp ledger.sqlite3 backup.sqlite3` while the coordinator runs copied a file with
    **no rigs and no jobs in it**: SQLite keeps recent writes in the `-wal` side file until
    it folds them in, so the main file alone was hours behind, with no error;
  * SQLite's own `.backup` command wrote the copy readable by every user on the machine,
    and the ledger holds the answer to every hidden test;
  * copying a backup over the ledger after a crash, with the crash's `-wal` file still
    next to it, made SQLite replay that old `-wal` into the backup:
    "database disk image is malformed";
  * a correct restore quietly **undid security decisions**: a rig revoked after the
    backup could log in again, an enrollment code used after the backup worked a second
    time (for anyone who had seen it), and the records of shared ledger copies and signed
    reports were gone, so revealed hidden tests could be reused and new work could be
    filed into a period that was already signed.

Commands:

    python -m app.backup make --db ./data/prototype.sqlite3 --out ./backups/ledger-1.sqlite3
    python -m app.backup check ./backups/ledger-1.sqlite3
    python -m app.backup restore ./backups/ledger-1.sqlite3 --db ./data/prototype.sqlite3
    python -m app.backup restore ./backups/ledger-1.sqlite3 --db ./data/prototype.sqlite3 --yes

`make` takes a consistent snapshot while the coordinator keeps running (SQLite's backup
API, which includes the `-wal`), writes it owner-only (0600) as one self-contained file,
under a temporary name of its own first, and checks it before giving it its real name,
which never replaces a file already there (`backup-make-v2`, 0.5.131: two `make` runs to
the same name at once no longer break each other, see the note above `make_backup`).

Every backup `make` writes is marked as one in the SQLite header (`ledger-role-v1`,
app/ledger_role.py): the coordinator and every tool that records something refuse to
write into it, so a copy exported or a report signed from it can't go unrecorded, and a
backup copied over the ledger by hand won't start (use `restore`). `restore` clears the
mark on the ledger it puts in place and marks the one it moves aside as replaced.

`check` opens a backup without changing it and says whether it is safe to restore:
owner-only, a real SQLite file, nothing but the ledger's own tables and indexes (no
views, triggers or extra tables, which would run inside the live coordinator after a
restore), `integrity_check` ok, not a shared ledger copy, and (`backup-layout-v1`, 0.5.341)
nothing missing: every table, and for a backup that says it is ledger format 1 or newer,
exactly the columns and indexes every ledger of that format has (a missing column would
come back empty after a restore and quietly change what rows mean; see the note above
`_layout_problems`). It also says whether the backup is a practice ledger.

`restore` (`restore-purpose-v1`, 0.5.342) never swaps one kind of ledger for the other: a
practice backup over a real ledger, or a real backup over a practice ledger, is refused,
dry run or not, and nothing is changed (see the note above `_purpose_refusal`).

`restore` without `--yes` changes nothing and prints what the restore would undo. With
`--yes`, and only when nothing else has the ledger open (app/run_lock.py), it:

  1. builds the restored ledger next to the live one from the backup;
  2. **carries forward** from the ledger it replaces whatever must never be undone:
     revocations, the records of shared ledger copies and signed reports (with their
     original times, so the clock rule still holds, app/ledger_clock.py), and a pause;
  3. cancels every enrollment code that is still unused in the backup (some may have
     been used after the backup; make new ones);
  4. writes a `ledger_restored` event saying which backup, and what was lost;
  5. keeps the old ledger as `<ledger>.replaced-<time>` (owner-only, never deleted, never
     put over anything: a `-2`, `-3`, ... is added if the name is taken, `restore-keep-v1`)
     together with its side files, so no stale `-wal` can be replayed into the restored
     one, and puts the restored ledger in its place in one step.

Honest limits: work accepted after the backup is gone from the restored ledger (the tool
says how many results, per rig; the replaced ledger is kept so you can look). Rigs that
enrolled after the backup have to enroll again. If the ledger being replaced is lost too
(dead disk), nothing can be carried forward: revoke again any rig you had revoked, and
check the public logbook (`reports/`) for periods already signed. A backup holds every
secret the ledger holds: keep it owner-only and encrypt it before it leaves the machine.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from . import (
    code_files,
    config,
    copy_guard,
    ledger_clock,
    ledger_format,
    ledger_role,
    lock_alias,
    out_file,
    run_lock,
    scratch_file,
    secret_file,
)
from .ledger import COPY_MADE_EVENT, PAUSE_EVENTS, PRACTICE_EVENT, REPORT_SIGNED_EVENT, Ledger
from .screen import say

RULE = run_lock.RULE
BACKUP_FORMAT = "bnh-ledger-backup/1"
RESTORED_EVENT = "ledger_restored"
# Events that record something already shown to the outside world; never undone.
CARRIED_EVENTS = (COPY_MADE_EVENT, REPORT_SIGNED_EVENT)
PURPOSE_RULE = "restore-purpose-v1"
INTEGRITY_ERRORS_SHOWN = 3
RIGS_SHOWN = 20


class BackupError(ValueError):
    """A backup can't be made, trusted or restored. Nothing was changed."""


# -- helpers --------------------------------------------------------------------------
def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ro(path: Path) -> sqlite3.Connection:
    """Read-only connection to a self-contained file (a backup): never writes, ignores
    any side file next to it."""
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True,
                         isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def _side_files(path: Path) -> list[Path]:
    return [p for p in (Path(f"{path}{s}") for s in Ledger.SIDE_FILES) if p.exists()]


def _fsync_folder(folder: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# `backup-layout-v1` (code audit two-hundred-and-twenty-ninth pass, 0.5.341). Before, a
# backup could miss any column and any index "because older ledgers may", and had to hold
# only five tables from a list typed by hand, which never got `job_exclusions`. Shown on
# 0.5.340 (docs/BUILD-LOG.md): a format-4 backup without `jobs.target` passed `check` and
# `restore` said OK; the coordinator then added the column back empty, so a hidden test
# aimed at rig wk-b went to wk-a. Without `jobs.release_at` every held re-check came out at
# once; without `job_exclusions`, `check` and `restore` stopped with a raw traceback.
#
# But the header says which format a file is (`ledger-format-v1`), and every format's
# layout is frozen in `ledger_format.FINGERPRINTS`. A file that says format 1 or newer and
# lacks part of that layout was not written by any version of the coordinator: it is
# damaged or edited by hand, and restoring it would quietly change what rows mean. Only a
# format-0 file (from before formats were numbered) may still miss columns, which the
# coordinator adds on start; it must still have every table of today's ledger.


def _layout_problems(db: sqlite3.Connection, found: int, want_tables: dict[str, Any],
                     want_indexes: dict[str, Any], have: dict[str, Any]) -> list[str]:
    """What a format-`found` backup lacks of the layout every format-`found` ledger has."""
    if found < 1:
        return []
    problems: list[str] = []
    if found == ledger_format.FORMAT:  # today's layout: name what is missing
        for name in sorted(set(want_tables) & set(have["tables"])):
            have_cols = {c[0]: c for c in have["tables"][name]}
            for col in want_tables[name]:
                if col[0] not in have_cols:
                    problems.append(f"is missing the column {name}.{col[0]} (every "
                                    f"format-{found} ledger has it; a restore would add it "
                                    "back empty)")
                elif have_cols[col[0]] != col:
                    problems.append(f"column {name}.{col[0]} has a different type or key")
        for name in sorted(n for n in set(want_indexes) - set(have["indexes"])
                           if not n.startswith("sqlite_autoindex_")):
            problems.append(f"is missing the index {name!r}")
    if not problems and ledger_format.fingerprint(db) != ledger_format.FINGERPRINTS.get(found):
        problems.append(f"its tables, columns or indexes are not the ones every "
                        f"format-{found} ledger has (something is missing or changed)")
    return problems


def _schema_problems(db: sqlite3.Connection, found: int = ledger_format.FORMAT) -> list[str]:
    """A backup may hold only the ledger's own tables and indexes: extra ones, views and
    triggers aren't allowed (after a restore they would sit inside the live coordinator).
    It must have every table a ledger has, and (`backup-layout-v1`) a backup that says it
    is format 1 or newer must have exactly that format's layout; only a format-0 one may
    miss columns (the coordinator adds them on start)."""
    want = copy_guard.expected_schema()
    want_tables = {k: v for k, v in want["tables"].items() if k != "copy_info"}
    found_format, found = found, copy_guard._schema_of(db)
    problems = [f"has a {kind} named {say(name, 60)!r} (a ledger holds tables only)"
                for kind, name in found["others"]]
    problems += [f"has a virtual table {say(name, 60)!r}" for name in found["virtual"]]
    if "copy_info" in found["tables"]:
        problems.append("is a shared ledger copy (redacted), not a backup of the ledger")
    allowed = set(want_tables) | copy_guard.SQLITE_OWN_TABLES
    for name in sorted(set(found["tables"]) - allowed - {"copy_info"}):
        problems.append(f"has an unexpected table {say(name, 60)!r}")
    # `backup-layout-v1`: every table of today's ledger, not a list typed by hand.
    for name in sorted(n for n in set(want_tables) - set(found["tables"])
                       if n not in copy_guard.SQLITE_OWN_TABLES):
        problems.append(f"is missing the {name!r} table")
    for name in sorted(set(want_tables) & set(found["tables"])):
        extra = set(found["tables"][name]) - set(want_tables[name])
        if extra:
            problems.append(f"table {name!r} has columns a ledger doesn't have")
    for name, spec in sorted(found["indexes"].items()):
        table, _cols, _unique, partial = spec
        if name.startswith("sqlite_autoindex_"):
            if table not in want_tables or partial:
                problems.append(f"has an unexpected index {say(name, 60)!r}")
            continue
        if want["indexes"].get(name) != spec:
            problems.append(f"has an unexpected or changed index {say(name, 60)!r}")
    if problems:
        return problems
    return _layout_problems(db, found_format, want_tables, want["indexes"], found)


def _integrity(db: sqlite3.Connection) -> list[str]:
    rows = [r[0] for r in db.execute("PRAGMA integrity_check").fetchall()]
    return [] if rows == ["ok"] else [f"integrity check: {say(r, 120)}"
                                      for r in rows[:INTEGRITY_ERRORS_SHOWN]]


def _summary(db: sqlite3.Connection) -> dict[str, Any]:
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    newest = one("SELECT MAX(m) FROM (SELECT MAX(at) AS m FROM events "
                 "UNION ALL SELECT MAX(updated_at) FROM jobs "
                 "UNION ALL SELECT MAX(accepted_at) FROM submissions)")
    return {"jobs": one("SELECT COUNT(*) FROM jobs"),
            "results": one("SELECT COUNT(*) FROM submissions"),
            "rigs": one("SELECT COUNT(*) FROM workers"),
            "newest_time": None if newest is None else int(newest)}


def vet(path: Path) -> dict[str, Any]:
    """Every check `check` runs. Returns the backup's summary; raises BackupError."""
    path = Path(path)
    try:
        secret_file.check_path(path, "the backup", secret=True, folder=False)
    except FileNotFoundError:
        raise BackupError(f"backup not found: {say(str(path), 160)}") from None
    except secret_file.UnsafeFileError as exc:
        raise BackupError(str(exc)) from None
    try:
        copy_guard.check_file(path, max_bytes=float("inf"))
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"not a ledger backup: {exc}") from None
    try:
        with closing(_ro(path)) as db:
            # `ledger-format-v1`: a backup from a newer version can't be put back by this
            # one (it would run without that version's rules). Checked first: a newer
            # backup has columns this code doesn't know, and this says why.
            found = ledger_format.read(db)
            ledger_format.refuse_if_newer(found, "the backup")
            # `ledger-role-v1`: a backup, a ledger a restore moved aside, or an unmarked
            # (older or hand-made) one may be put back; another program's file may not.
            role = ledger_role.of_db(db)
            if not ledger_role.is_ours(role):
                raise ledger_role.NotLiveLedger(role, "the backup")
            problems = _integrity(db) or _schema_problems(db, found)
            if problems:
                raise BackupError("the backup can't be trusted: " + "; ".join(problems))
            info = _summary(db)
            info["ledger_format"] = found
            info["ledger_role"] = ledger_role.name(role)
            info["practice_ledger"] = _is_practice(db, "main")
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"not a readable ledger backup: {exc}") from None
    except (ledger_format.LedgerTooNew, ledger_role.NotLiveLedger) as exc:
        raise BackupError(str(exc)) from None
    try:
        info["consistency_problems"] = Ledger(path, read_only=True).check_consistency()
    except sqlite3.DatabaseError as exc:  # `backup-layout-v1`: a refusal, not a traceback
        raise BackupError(f"the backup can't be read as a ledger: {say(str(exc), 160)}") \
            from None
    return info


# -- make -----------------------------------------------------------------------------
#
# `backup-make-v2` (code audit sixty-seventh pass, 0.5.131). Before, every `make` built its
# snapshot under one fixed name, `<out>.partial`, deleted whatever was there first, and
# gave the snapshot its real name with `os.replace`, which replaces anything at that name.
# Shown on 0.5.130 with real processes (docs/BUILD-LOG.md): two `make` runs to the same
# `--out` at the same moment (a scheduled backup and one typed by hand during an incident)
# deleted each other's snapshot mid-copy; in 3 of 6 rounds *both* failed ("disk I/O
# error") and no backup was written at all, in 2 more one crashed with a traceback, and a
# file saved at the name while a backup ran was silently replaced (exit 0).
#
# Now each run builds under a name of its own (`.<out>.<random>.partial`), locked
# (`flock`) for as long as the run lives, and gives it the real name with a hard link,
# which never replaces a name (app/out_file.py `place`; on a FAT stick an owner-only
# exclusive copy). Leftovers of runs that were killed are found by that lock: a partial
# file nobody holds is removed by the next `make` to the same name; one a live run holds
# is left alone.

# The scratch-file helpers moved to app/scratch_file.py in 0.5.132 (`copy-export-v2`), so
# `ledger_copy export` builds its copy the same way. These names stay for older callers.
PARTIAL_SUFFIX = scratch_file.PARTIAL_SUFFIX
_is_partial_of = scratch_file.is_partial_of
_remove_with_side_files = scratch_file.remove_with_side_files
sweep_leftovers = scratch_file.sweep_leftovers
_new_partial = scratch_file.new_partial


def make_backup(source: Path, dest: Path) -> dict[str, Any]:
    """Snapshot the ledger at `source` into a new owner-only file at `dest`. Never replaces
    a file at `dest`, even one that appears while the backup is being made."""
    source, dest = Path(source), Path(dest)
    if not source.exists():
        raise BackupError(f"ledger not found: {say(str(source), 160)}")
    if os.path.lexists(dest):
        raise BackupError(f"{say(str(dest), 160)} already exists; pick a new file name")
    if dest.resolve() == source.resolve():
        raise BackupError("the backup must be a different file from the ledger")
    if copy_guard.has_copy_info(source):
        raise BackupError("that file is a shared ledger copy; back up the live ledger")
    try:
        secret_file.make_private_folder(dest.parent, "the backup folder")
    except secret_file.UnsafeFileError as exc:
        raise BackupError(str(exc)) from None
    sweep_leftovers(dest)
    try:
        partial, hold = _new_partial(dest)
    except OSError as exc:
        raise BackupError(f"can't write in {say(str(dest.parent), 160)}: "
                          f"{exc.strerror or exc}") from None
    try:
        # The backup API copies a consistent snapshot, `-wal` included, while the
        # coordinator keeps running; a plain `cp` of the main file misses the `-wal`.
        with closing(sqlite3.connect(source, timeout=10)) as src, \
                closing(sqlite3.connect(partial)) as out:
            src.backup(out)
        with closing(sqlite3.connect(partial, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal
            # `ledger-role-v1`: marked as a backup, so no tool writes a record into it
            # and the coordinator won't start on it if it is copied into place by hand.
            ledger_role.mark(db, ledger_role.BACKUP)
        os.fsync(hold)  # same file: the descriptor that holds the lock
        info = vet(partial)
        # Never replaces: a file that appeared at `dest` meanwhile is kept as it is.
        out_file.place(partial, dest, mode=0o600, what="the backup")
    except BackupError:
        raise
    except out_file.OutFileError as exc:
        raise BackupError(f"{exc}. Nothing was written; run again with another name") \
            from None
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"backup failed: {exc}") from None
    except OSError as exc:
        raise BackupError(f"backup failed: {exc.strerror or exc}") from None
    finally:
        _remove_with_side_files(partial)  # still holding the lock
        os.close(hold)
    return {"format": BACKUP_FORMAT, "file": str(dest), "sha256": _file_sha256(dest),
            "bytes": dest.stat().st_size, **info}


# -- restore --------------------------------------------------------------------------
def _attach(db: sqlite3.Connection, path: Path, name: str) -> None:
    db.execute(f"ATTACH DATABASE ? AS {name}",
               (f"{Path(path).resolve().as_uri()}?mode=ro",))


def _compare(db: sqlite3.Connection, has_live: bool) -> dict[str, Any]:
    """What the restore keeps and what it loses. `main` is the restored ledger (or the
    backup itself on a dry run); `live` (attached) is the ledger being replaced."""
    plan: dict[str, Any] = {
        "unused_codes": db.execute("SELECT COUNT(*) FROM main.enrollments WHERE used_at IS "
                                   "NULL").fetchone()[0],
        "backup_paused": _paused(db, "main") is not None,
    }
    if not has_live:
        plan.update(live=False, revocations=[], carried_events=0, pause=None,
                    rigs_to_reenroll=[], lost_jobs=0, lost_results={}, signed_with_lost=[])
        return plan
    plan["live"] = True
    plan["revocations"] = [dict(r) for r in db.execute(
        "SELECT l.worker_id, l.revoked_at FROM live.workers l JOIN main.workers m "
        "USING(worker_id) WHERE l.revoked_at IS NOT NULL AND m.revoked_at IS NULL "
        "ORDER BY l.worker_id")]
    marks = ",".join("?" * len(CARRIED_EVENTS))
    plan["carried"] = [dict(r) for r in db.execute(
        f"SELECT event, detail, at FROM live.events l WHERE event IN ({marks}) AND NOT "
        f"EXISTS (SELECT 1 FROM main.events m WHERE m.event=l.event AND m.detail IS "
        f"l.detail AND m.at=l.at) ORDER BY id", CARRIED_EVENTS)]
    plan["carried_events"] = len(plan["carried"])
    live_pause, main_pause = _paused(db, "live"), _paused(db, "main")
    plan["pause"] = dict(live_pause) if live_pause is not None and main_pause is None else None
    plan["rigs_to_reenroll"] = [r[0] for r in db.execute(
        "SELECT worker_id FROM live.workers l WHERE key_hash IS NOT NULL AND revoked_at IS "
        "NULL AND NOT EXISTS (SELECT 1 FROM main.workers m WHERE m.worker_id=l.worker_id "
        "AND m.key_hash IS l.key_hash) ORDER BY worker_id")]
    plan["lost_jobs"] = db.execute(
        "SELECT COUNT(*) FROM live.jobs l WHERE NOT EXISTS (SELECT 1 FROM main.jobs m "
        "WHERE m.job_id=l.job_id)").fetchone()[0]
    lost = db.execute(
        "SELECT worker_id, COUNT(*) AS n, MIN(accepted_at) AS first, MAX(accepted_at) AS last "
        "FROM live.submissions l WHERE NOT EXISTS (SELECT 1 FROM main.submissions m WHERE "
        "m.job_id=l.job_id) GROUP BY worker_id ORDER BY worker_id").fetchall()
    plan["lost_results"] = {r["worker_id"]: r["n"] for r in lost}
    # A signed report whose period holds a result the restored ledger won't have can no
    # longer be re-made from it.
    plan["signed_with_lost"] = []
    for r in db.execute("SELECT detail FROM live.events WHERE event=? ORDER BY id",
                        (REPORT_SIGNED_EVENT,)):
        try:
            d = json.loads(r["detail"] or "{}")
            since, until = int(d["since"]), int(d["until"])
        except (ValueError, KeyError, TypeError):
            continue
        n = db.execute(
            "SELECT COUNT(*) FROM live.submissions l WHERE accepted_at>=? AND accepted_at<? "
            "AND NOT EXISTS (SELECT 1 FROM main.submissions m WHERE m.job_id=l.job_id)",
            (since, until)).fetchone()[0]
        if n:
            plan["signed_with_lost"].append({"since": since, "until": until, "results": n})
    return plan


def _paused(db: sqlite3.Connection, schema: str) -> sqlite3.Row | None:
    marks = ",".join("?" * len(PAUSE_EVENTS))
    row = db.execute(f"SELECT event, detail, at FROM {schema}.events WHERE event IN "
                     f"({marks}) ORDER BY id DESC LIMIT 1", PAUSE_EVENTS).fetchone()
    return row if row is not None and row["event"] == "coordinator_paused" else None


def _latest(db: sqlite3.Connection, schema: str) -> int | None:
    row = db.execute(
        f"SELECT MAX(m) FROM (SELECT MAX(at) AS m FROM {schema}.events "
        f"UNION ALL SELECT MAX(updated_at) FROM {schema}.jobs "
        f"UNION ALL SELECT MAX(created_at) FROM {schema}.jobs "
        f"UNION ALL SELECT MAX(accepted_at) FROM {schema}.submissions "
        f"UNION ALL SELECT MAX(registered_at) FROM {schema}.workers "
        f"UNION ALL SELECT MAX(last_seen_at) FROM {schema}.workers "
        f"UNION ALL SELECT MAX(revoked_at) FROM {schema}.workers "
        f"UNION ALL SELECT MAX(created_at) FROM {schema}.enrollments "
        f"UNION ALL SELECT MAX(used_at) FROM {schema}.enrollments)").fetchone()
    return None if row[0] is None else int(row[0])


# `restore-purpose-v1` (code audit two-hundred-and-thirtieth pass, 0.5.342). A ledger says
# what it is for (`practice-ledger-v1`): a practice ledger's points are never signed, and
# the rehearsal, which makes up rigs and jobs, only runs where the health page says
# `practice_ledger: true`. `practice_ledger make` refuses the real coordinator's ledger for
# that reason. But until 0.5.341 a restore never looked: shown on 0.5.341,
# `restore <practice backup> --db <real ledger> --yes` said "Restored" and the real
# coordinator came back up on a practice ledger (health `practice_ledger: true`, so the
# rehearsal would run against the rigs' own coordinator, and no later period could be
# signed). The other way round put an unmarked copy of the real ledger (rig keys, hidden-test
# answers, points) where the practice coordinator runs, and reports signed there counted.
# Neither kind of swap has a use: a practice ledger stays practice (make a new one), and a
# real ledger has one home. So either is refused before anything is touched. Restoring to a
# path with no ledger yet swaps nothing and stays allowed (the new file is what the backup
# was), so a practice backup can still be looked at in a file of its own.
def _is_practice(db: sqlite3.Connection, schema: str) -> bool:
    return db.execute(f"SELECT EXISTS(SELECT 1 FROM {schema}.events WHERE event=?)",
                      (PRACTICE_EVENT,)).fetchone()[0] == 1


def _purpose_refusal(backup_practice: bool, live_practice: bool, live: Path) -> str | None:
    if backup_practice == live_practice:
        return None
    where = say(str(live), 160)
    if backup_practice:
        return (f"the backup is a practice ledger (made for rehearsals) and {where} is a real "
                "ledger: restoring it would turn the real ledger into a practice one (its "
                "points could never be signed, and the rehearsal would run against the "
                "coordinator your rigs use). Nothing was changed. To look at the practice "
                f"backup, restore it to a new file with --db [rule={PURPOSE_RULE}]")
    return (f"the backup is a real ledger and {where} is a practice ledger: restoring it "
            "would put a second copy of the real ledger (rig keys, hidden-test answers, "
            "points) where the practice coordinator runs, and reports signed there would "
            "count. Nothing was changed. Restore it over the real coordinator's ledger, or "
            f"to a new file with --db [rule={PURPOSE_RULE}]")


def _refuse_linked_ledger(live: Path) -> None:
    """`lock-alias-v1` (app/lock_alias.py): a restore onto a symbolic link would take its
    lock under the link's name, missing a coordinator that has the real name open, and
    would then swap the link itself for a file, leaving the real ledger as it was."""
    text = lock_alias.problem(live, "the ledger", "DATABASE_PATH, and --db for a tool")
    if text is not None:
        raise BackupError(text.replace(" [rule=", " Nothing was changed. [rule="))


def plan_restore(backup: Path, live: Path) -> dict[str, Any]:
    """Dry run: what `restore --yes` would carry forward and lose. Changes nothing."""
    backup, live = Path(backup), Path(live)
    _refuse_linked_ledger(live)
    info = vet(backup)
    with closing(_ro(backup)) as db:
        has_live = live.exists()
        if has_live:
            _attach(db, live, "live")  # read-only, but with the -wal: it may be running
            refusal = _purpose_refusal(info["practice_ledger"], _is_practice(db, "live"),
                                       live)
            if refusal:
                raise BackupError(refusal)
        plan = _compare(db, has_live)
    return {"backup": info, **plan}


def restore(backup: Path, live: Path, wall: Any = None) -> dict[str, Any]:
    """Put `backup` in place of the ledger at `live` (see the module docstring)."""
    backup, live = Path(backup), Path(live)
    _refuse_linked_ledger(live)
    if live.exists() and backup.resolve() == live.resolve():
        raise BackupError("the backup and the ledger are the same file")
    backup_sha = _file_sha256(backup) if backup.exists() else None
    info = vet(backup)
    try:
        secret_file.make_private_folder(live.parent, "the ledger")
    except secret_file.UnsafeFileError as exc:
        raise BackupError(str(exc)) from None
    try:
        lock = run_lock.exclusive(live)
    except run_lock.LedgerBusy as exc:
        raise BackupError(str(exc)) from None
    staged = live.with_name(live.name + ".restoring")
    staged_files = [staged, *(Path(f"{staged}{s}") for s in Ledger.SIDE_FILES),
                    run_lock.lock_path(staged)]
    try:
        has_live = live.exists()
        if has_live:
            # `restore-purpose-v1`: before the live ledger is touched at all. Read-only;
            # a -wal left by a crash is read too, and with none there, no side file is
            # made (the exclusive lock means nobody writes meanwhile).
            try:
                if _side_files(live):
                    reader = sqlite3.connect(":memory:", isolation_level=None)
                    _attach(reader, live, "live")
                    schema = "live"
                else:
                    reader, schema = _ro(live), "main"
                with closing(reader) as db:
                    live_practice = _is_practice(db, schema)
            except sqlite3.DatabaseError as exc:
                raise BackupError(f"can't read the ledger being replaced ({exc}); move it "
                                  "aside yourself (keep it) and restore again") from None
            refusal = _purpose_refusal(info["practice_ledger"], live_practice, live)
            if refusal:
                raise BackupError(refusal)
            # Fold the live ledger's -wal into it and drop the side files, so the file
            # moved aside is complete on its own and nothing stale is left to replay.
            # Safe: the exclusive lock means nobody else has it open.
            try:
                secret_file.check_path(live, "the ledger", secret=True, folder=False)
                with closing(sqlite3.connect(live, timeout=10, isolation_level=None)) as db:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    db.execute("PRAGMA journal_mode=DELETE")
                    if _integrity(db):
                        raise BackupError("the ledger being replaced fails its integrity "
                                          "check, so nothing can be carried forward from "
                                          "it; move it aside yourself (keep it) and restore "
                                          "again")
            except (sqlite3.DatabaseError, secret_file.UnsafeFileError) as exc:
                raise BackupError(f"can't read the ledger being replaced ({exc}); move it "
                                  "aside yourself (keep it) and restore again") from None
            leftovers = _side_files(live)
            if leftovers:
                raise BackupError("the ledger being replaced still has side files after "
                                  f"folding them in ({', '.join(p.name for p in leftovers)})"
                                  "; is another program using it?")
        for f in staged_files:
            f.unlink(missing_ok=True)
        secret_file.create_empty(staged, "the restored ledger")
        with closing(_ro(backup)) as src, closing(sqlite3.connect(staged)) as out:
            src.backup(out)
            # `ledger-role-v1`: the restored file becomes the live ledger (the backup's
            # mark, or a replaced ledger's, came along with the pages).
            out.execute("PRAGMA journal_mode=DELETE")
            ledger_role.mark(out, ledger_role.LIVE)
            out.commit()
        # Bring an older backup up to the current layout (adds missing columns/indexes).
        Ledger(staged).close()
        run_lock.lock_path(staged).unlink(missing_ok=True)
        # uri=True so the ATTACH below opens the replaced ledger read-only.
        with closing(sqlite3.connect(staged.resolve().as_uri(), uri=True,
                                     isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=DELETE")
            if has_live:
                _attach(db, live, "live")
            plan = _compare(db, has_live)
            latest = max(x for x in (_latest(db, "main"),
                                     _latest(db, "live") if has_live else None, 0)
                         if x is not None)
            try:
                now = ledger_clock.tool_now(latest or None, wall)
            except ledger_clock.ClockBehindError as exc:
                raise BackupError(str(exc)) from None
            db.execute("BEGIN IMMEDIATE")
            try:
                for r in plan["revocations"]:
                    db.execute("UPDATE main.workers SET revoked_at=? WHERE worker_id=? AND "
                               "revoked_at IS NULL", (r["revoked_at"], r["worker_id"]))
                    db.execute("INSERT INTO main.events(job_id, worker_id, event, detail, at) "
                               "VALUES(NULL, ?, 'worker_revoked', ?, ?)",
                               (r["worker_id"], json.dumps({"carried_by": RULE}),
                                r["revoked_at"]))
                for e in plan.get("carried", []):
                    db.execute("INSERT INTO main.events(job_id, worker_id, event, detail, at) "
                               "VALUES(NULL, NULL, ?, ?, ?)", (e["event"], e["detail"], e["at"]))
                if plan["pause"] is not None:
                    db.execute("INSERT INTO main.events(job_id, worker_id, event, detail, at) "
                               "VALUES(NULL, NULL, 'coordinator_paused', ?, ?)",
                               (plan["pause"]["detail"], plan["pause"]["at"]))
                cancelled = db.execute(
                    "UPDATE main.enrollments SET expires_at=? WHERE used_at IS NULL AND "
                    "expires_at>?", (now, now)).rowcount
                # `restore-keep-v1`: a name nothing is at yet (see `_free_replaced_name`).
                replaced_name = _free_replaced_name(live, now) if has_live else None
                detail = {
                    "rule": RULE, "backup_sha256": backup_sha,
                    "backup_newest_time": info["newest_time"], "replaced": replaced_name,
                    "revocations_carried": len(plan["revocations"]),
                    "records_carried": plan["carried_events"],
                    "pause_carried": plan["pause"] is not None,
                    "codes_cancelled": cancelled,
                    "rigs_to_reenroll": len(plan["rigs_to_reenroll"]),
                    "lost_jobs": plan["lost_jobs"],
                    "lost_results": sum(plan["lost_results"].values()),
                }
                db.execute("INSERT INTO main.events(job_id, worker_id, event, detail, at) "
                           "VALUES(NULL, NULL, ?, ?, ?)",
                           (RESTORED_EVENT, json.dumps(detail, sort_keys=True), now))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            if has_live:
                db.execute("DETACH DATABASE live")
            problems = _integrity(db)
        problems = problems or Ledger(staged, read_only=True).check_consistency()
        if problems:
            raise BackupError("the restored ledger fails its checks, nothing was changed: "
                              + "; ".join(problems[:3]))
        with open(staged, "rb+") as fh:
            os.fsync(fh.fileno())
        if has_live:
            _swap_keeping_old(staged, live, live.with_name(replaced_name))
        else:
            os.replace(staged, live)
        _fsync_folder(live.parent)
        replaced_marked = bool(has_live) and _mark_replaced(live.with_name(replaced_name))
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"restore failed, nothing was changed: {exc}") from None
    finally:
        for f in staged_files:
            f.unlink(missing_ok=True)
        lock.release()
    plan.pop("carried", None)
    if plan["pause"] is not None:
        plan["pause"] = json.loads(plan["pause"]["detail"] or "{}").get("reason", "")
    return {"backup": info, **plan, "codes_cancelled": cancelled, "restored_at": now,
            "replaced": replaced_name, "replaced_marked": replaced_marked}


# `restore-keep-v1` (code audit two-hundred-and-thirty-first pass, 0.5.343). The ledger a
# restore moves aside is kept "owner-only, never deleted" as `<ledger>.replaced-<time>`,
# with the time in whole seconds from the tool's clock: `max(server clock, newest time in
# the ledger)`. Until 0.5.342 it was moved there with `os.replace`, which overwrites. Shown
# on 0.5.342 (docs/BUILD-LOG.md): restore backup A, see it was the wrong one, restore
# backup B in the same second, and the second restore moved A's ledger onto the first
# one's `.replaced-` name, deleting the only copy of the ledger from before both restores
# (the one holding the work accepted after either backup). While the server clock is
# behind the ledger, which the clock rule allows up to its limit, every restore gets the
# ledger's newest time, so this did not even need the same second. Both said "Restored".
#
# Now the name is the first of `.replaced-<time>`, `-2`, `-3`, ... that nothing is at
# (no file, folder or link, not even a dangling one), and the old ledger gets it with a
# hard link, which never replaces a name; the restored ledger then takes the ledger's name
# in one `os.replace`. So the ledger's own path is never missing, not even for a moment
# (before, a crash between the two moves left no ledger at all). Where hard links don't
# work (a FAT stick), the old ledger is copied to that name with O_EXCL instead, which
# can't replace a name either.
REPLACED_TRIES = 1000


def _free_replaced_name(live: Path, now: int) -> str:
    base = f"{live.name}.replaced-{now}"
    for n in range(1, REPLACED_TRIES + 1):
        name = base if n == 1 else f"{base}-{n}"
        if not os.path.lexists(live.with_name(name)):
            return name
    raise BackupError(f"{REPLACED_TRIES} kept ledgers already have the time {now} in their "
                      "name; move some elsewhere (keep them) and restore again. Nothing was "
                      "changed")


def _swap_keeping_old(staged: Path, live: Path, keep: Path) -> None:
    """Put `staged` at `live`, keeping the old ledger at `keep`. Never replaces `keep`,
    and `live` always holds a whole ledger, old or new."""
    appeared = (f"{say(keep.name, 160)} appeared while restoring (another program saved a "
                "file there; it was kept as it is); nothing was changed. Restore again")
    try:
        os.link(live, keep, follow_symlinks=False)
    except FileExistsError:
        raise BackupError(appeared) from None
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK,
                             errno.ENOSYS, errno.EXDEV):
            raise BackupError(f"can't keep the old ledger as {say(keep.name, 160)} "
                              f"({exc.strerror or exc}); nothing was changed") from None
        # No hard links here (a FAT stick): an owner-only copy made with O_EXCL, which
        # can't replace a name either. It costs a full copy; it never leaves a gap.
        try:
            out_file._copy_exclusive(live, keep, 0o600, "the kept ledger")
        except out_file.OutFileError as exc2:
            if os.path.lexists(keep):  # a failed copy removes itself: someone else's
                raise BackupError(appeared) from None
            raise BackupError(f"{exc2}; nothing was changed") from None
    try:
        os.replace(staged, live)  # the old ledger stays at `keep`
    except BaseException:
        keep.unlink(missing_ok=True)  # ours, made a moment ago; the ledger is still at `live`
        raise


def _mark_replaced(path: Path) -> bool:
    """`ledger-role-v1`: mark the ledger a restore moved aside, so no tool writes into it
    and nobody starts the coordinator on it by mistake. Done after the restored ledger is
    in place (a failure here must never leave the ledger missing) and while the restore
    still holds the lock; only the 4-byte mark in the header changes. False if it
    couldn't be marked (the restore itself has worked)."""
    try:
        with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as db:
            ledger_role.mark(db, ledger_role.REPLACED)
        return ledger_role.of_file(path) == ledger_role.REPLACED
    except (sqlite3.DatabaseError, OSError):
        return False


# -- command line ---------------------------------------------------------------------
def _when(t: int | None) -> str:
    return "-" if t is None else time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(t))


def _print_plan(plan: dict[str, Any], done: bool) -> None:
    b = plan["backup"]
    print(f"backup: {b['jobs']} jobs, {b['results']} results, {b['rigs']} rigs, "
          f"newest entry {_when(b['newest_time'])}")
    will = "" if done else "would be "
    if not plan["live"]:
        print("WARNING: there is no ledger to replace, so nothing can be carried forward. "
              "Revoke again any rig you had revoked after this backup, and check the "
              "public logbook (reports/) for periods already signed.")
    else:
        print(f"lost (accepted after the backup): {plan['lost_jobs']} jobs, "
              f"{sum(plan['lost_results'].values())} results")
        for rig, n in list(plan["lost_results"].items())[:RIGS_SHOWN]:
            print(f"  {say(rig, 64)}: {n} results")
        for s in plan["signed_with_lost"]:
            print(f"WARNING: the signed report for {_when(s['since'])} to {_when(s['until'])}"
                  f" counts {s['results']} results the restored ledger won't have. Don't "
                  "sign that period again; publish a note next to it instead.")
        revs = ", ".join(say(r["worker_id"], 64) for r in plan["revocations"][:RIGS_SHOWN])
        print(f"revocations {will}carried forward: {len(plan['revocations'])}"
              + (f" ({revs})" if revs else ""))
        print(f"records of shared copies and signed reports {will}carried forward: "
              f"{plan['carried_events']}")
        if plan["pause"] is not None:
            print(f"the pause {will}carried forward (the ledger stays paused)")
        rigs = ", ".join(say(w, 64) for w in plan["rigs_to_reenroll"][:RIGS_SHOWN])
        print(f"rigs that must enroll again: {len(plan['rigs_to_reenroll'])}"
              + (f" ({rigs})" if rigs else ""))
    if plan["backup_paused"]:
        print("the backup was taken while paused; resume with `python -m app.incident "
              "resume` when ready")
    n = plan.get("codes_cancelled", plan["unused_codes"])
    print(f"unused enrollment codes {will}cancelled: {n} (make new ones with "
          "`python -m app.workers enroll`)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.backup",
                                     description="Back up and restore the ledger safely.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make", help="consistent owner-only backup while the coordinator runs")
    mk.add_argument("--db", type=Path, default=None, help=config.DB_HELP)
    mk.add_argument("--out", type=Path, required=True)
    ck = sub.add_parser("check", help="is this backup safe to restore? (changes nothing)")
    ck.add_argument("backup", type=Path)
    rs = sub.add_parser("restore", help="put a backup in place of the ledger "
                                        "(dry run unless --yes; coordinator stopped)")
    rs.add_argument("backup", type=Path)
    rs.add_argument("--db", type=Path, default=None, help=config.DB_HELP)
    rs.add_argument("--yes", action="store_true", help="really restore")
    args = parser.parse_args(argv)
    if args.cmd in ("make", "restore"):
        # `tool-ledger-v1`: the ledger the coordinator uses unless --db says otherwise.
        args.db, source = config.tool_ledger_path(args.db)
        if args.cmd == "make" and source != "--db" and not args.db.exists():
            print(config.tool_ledger_missing(args.db, source), file=sys.stderr)
            return 2
        note = config.tool_ledger_note(args.db, source)
        if note:
            print(note, file=sys.stderr)
    # `code-before-ledger-v1`: before any byte of the ledger or the backup is read (a
    # backup holds every secret the ledger does).
    refusal = code_files.ledger_refusal(args.backup if args.cmd == "check" else args.db)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    try:
        if args.cmd == "make":
            out = make_backup(args.db, args.out)
            print(json.dumps(out, indent=2, sort_keys=True))
            print("The backup holds every secret the ledger does (hidden-test answers, key "
                  "hashes): keep it owner-only, and encrypt it before it leaves this machine.",
                  file=sys.stderr)
            return 0
        if args.cmd == "check":
            info = vet(args.backup)
            print(json.dumps(info | {"sha256": _file_sha256(args.backup)}, indent=2,
                             sort_keys=True))
            if info["consistency_problems"]:
                print("WARNING: the backup fails the ledger's consistency check",
                      file=sys.stderr)
                return 1
            return 0
        if not args.yes:
            if args.backup.exists() and args.db.exists() \
                    and args.backup.resolve() == args.db.resolve():
                raise BackupError("the backup and the ledger are the same file")
            plan = plan_restore(args.backup, args.db)
            _print_plan(plan, done=False)
            print("Nothing was changed. Stop the coordinator, then run again with --yes.")
            return 0
        done = restore(args.backup, args.db)
        _print_plan(done, done=True)
        if done["replaced"]:
            print(f"The old ledger was kept as {say(done['replaced'], 160)} (owner-only).")
            if done["replaced_marked"]:
                print("It is marked as replaced: tools only read it, and to go back to it "
                      "use `python -m app.backup restore` with it as the backup.")
            else:
                print("WARNING: it couldn't be marked as replaced; never point a tool or the "
                      "coordinator at it.", file=sys.stderr)
        print("Restored. Start the coordinator again.")
        return 0
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
