"""Shareable ledger copies (threat model #10, second step).

A signed reward report proves *who* issued the numbers, not that they are right. To check
the numbers, someone needs the ledger they came from. This module makes a redacted copy of
the ledger, up to the end of a closed period, that anyone can re-run a report against:

    python -m app.ledger_copy export --db ./data/prototype.sqlite3 --until 1800000000 \\
        --out ledger-copy.sqlite3
    python -m app.rewards verify report.json --db ledger-copy.sqlite3 --public-key <hex>
    python -m app.ledger_copy compare older-copy.sqlite3 newer-copy.sqlite3  # app/ledger_compare.py

The copy keeps the structure the checks need (which job re-ran which, who did each job,
which workers share an owner, when things happened, points and settlement) so both the
report and `check_consistency` give the same answers as on the coordinator. It removes
everything that is secret or not needed:

    removed     worker keys (hashes), enrollment codes, prompts/payloads, job signatures,
                answers and answer hashes, expected answers of hidden tests, what a hidden
                test was aimed at (a rig or a trust tier; trust tiers are operator-only),
                event details
                (they can contain owner names), worker capabilities and last-seen times
    kept        on comparison events (re-check, tie-breaker, hidden test), only the name
                of the tolerance rule used, e.g. `[rule=collapse-whitespace-v1]`
                (`report-rule-v1`, 0.5.114), so a report naming the rule re-checks
    replaced    owner labels -> owner-1, owner-2, ... (same owner = same label)
                payload hashes -> HMAC with a random key that is thrown away, so equal
                inputs still look equal inside the copy but can't be matched to live jobs
                SQLite's event counter -> the highest event id the copy keeps, not the
                live one (`copy-columns-v1`, 0.5.340)
    sorted      every column of every table is listed in `COPY_COLUMNS` with what the copy
                does with it; a ledger with anything unlisted is refused (`copy-columns-v1`)
    left out    jobs created at or after `until` (except re-checks of earlier jobs),
                events at or after `until` (except comparison events of kept jobs),
                workers that joined later

Rules: the period must be over, every job in it must be finished (no queued or leased
jobs, no re-check still waiting), and the source ledger must pass its own consistency
check. Deleted data is wiped (`secure_delete` + `VACUUM`), and the file is written to a
temporary name first, so a failed export never leaves a half-redacted copy behind.

Writing the file (`copy-export-v2`, code audit sixty-eighth pass, 0.5.132). Before, every
export built its copy under one fixed name, `<out>.partial`, made by SQLite with the usual
permissions, deleted whatever was there first, and moved it into place with a replace.
Shown on 0.5.131 with real processes (docs/BUILD-LOG.md): until redaction finished that
file was the *whole* ledger (hidden-test answers, prompts, AI answers) readable by every
user while the ledger itself is owner-only, and a `kill -9` left it in the folder copies
are published from, where git didn't ignore it; two exports to the same name at once
crashed each other (once both, so no copy at all); and a file saved at the name meanwhile
was replaced (exit 0). Now the name is checked first (any form, folder must exist), each
run builds in a private, locked scratch file of its own (app/scratch_file.py, shared with
`backup make`), the copy becomes readable by others only after redaction passed its
checks, and it gets its real name with a hard link, which never replaces anything
(app/out_file.py `place`). Leftovers of killed runs are removed by the next export to the
same name, but only when no live run holds them.

Trade-off (be honest about it): for the closed period, the copy shows which jobs were
hidden re-runs and hidden tests and how they came out. Not their prompts or answers, but
the fact that they were tests. Outsiders need that to check that no worker audited itself.
It reveals nothing about jobs created after `until`. Share copies with a delay.
Because each rig remembers the inputs it ran, the export is recorded in the live ledger
(`ledger_copy_made`), and from then on the coordinator refuses to reuse the input of a
hidden test from that period, or a near copy of it, as a new hidden test (`test-reuse-v2`,
app/ledger.py). So always export from the live ledger: since `ledger-role-v1` (app/ledger_role.py) a
backup, or a ledger a restore moved aside, is refused, because the record would land there.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from . import code_files, config, copy_guard, ledger_clock, ledger_role, out_file, scratch_file
from .ledger import DECISION_EVENTS, Ledger, rule_in_detail, rule_note
from .screen import MAX_SCREEN_LINE_CHARS, say, say_lines

COPY_FORMAT = "bnh-ledger-copy/1"
EXPORT_RULE = "copy-export-v2"
NOTHING_SHARED = "Nothing was written or recorded."
OPEN_STATES = ("queued", "leased")


class CopyError(ValueError):
    pass


# `copy-columns-v1` (code audit two-hundred-and-twenty-eighth pass, 0.5.340). Every column
# of every ledger table, sorted by what a copy does with it. Before, `_redact` blanked a
# hand-picked list and copied everything else as it was; `copy_guard` takes its schema
# from `ledger.py`, so a column added there later would have been published unredacted
# and accepted by every check. Now the export refuses a ledger that has a table or column
# not listed here (`_refuse_unsorted`), so a new column is "not shared" until someone
# decides, and tests/test_ledger_copy.py fails until this list matches a fresh ledger.
COPY_TREATMENTS = {
    "kept": "copied as it is: the report, the consistency check or compare needs it",
    "blanked": "emptied (NULL, '' or '[]')",
    "masked": "replaced by an HMAC with a key that is thrown away",
    "relabelled": "replaced by owner-1, owner-2, ... (same owner, same label)",
    "rule only": "emptied, except the bare tolerance-rule name on comparison events",
    "trimmed": "kept only if before `until`",
    "emptied table": "every row deleted",
}
COPY_COLUMNS: dict[str, dict[str, tuple[str, ...]]] = {
    "jobs": {
        "kept": ("job_id", "task_type", "reward_points", "expires_at", "status",
                 "worker_id", "lease_expires_at", "attempts", "max_attempts", "created_at",
                 "updated_at", "job_kind", "audit_of", "assigned_worker", "assigned_until",
                 "schema_version", "model_sha256",
                 # Always NULL in a copy: a held job is still queued, and the export
                 # refuses a period with queued jobs. Kept so compare sees any change.
                 "release_at"),
        "blanked": ("payload", "signature", "expected_result", "target"),
        "masked": ("payload_hash",),
    },
    "submissions": {
        "kept": ("job_id", "worker_id", "reward_points", "accepted_at", "verifier_method",
                 "confidence", "audit_status"),
        "blanked": ("result", "result_hash"),
    },
    "workers": {
        "kept": ("worker_id", "registered_at"),
        "blanked": ("key_hash", "capabilities", "last_seen_at"),
        "relabelled": ("owner",),
        "trimmed": ("revoked_at",),
    },
    "events": {
        "kept": ("id", "job_id", "worker_id", "event", "at"),
        "rule only": ("detail",),
    },
    "job_exclusions": {"kept": ("job_id", "worker_id")},
    "enrollments": {"emptied table": ("code_hash", "owner", "created_at", "expires_at",
                                      "used_at", "worker_id")},
}
SQLITE_OWN_TABLES = frozenset({"sqlite_sequence"})  # reset by `_reset_sequences`


def _refuse_unsorted(db: sqlite3.Connection) -> None:
    """`copy-columns-v1`: stop before anything is shared if the ledger has a table or a
    column that `COPY_COLUMNS` doesn't sort."""
    unsorted: list[str] = []
    tables = [r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for table in tables:
        if table in SQLITE_OWN_TABLES:
            continue
        how = COPY_COLUMNS.get(table)
        if how is None:
            unsorted.append(f"table {table}")
            continue
        listed = {c for cols in how.values() for c in cols}
        unsorted += [f"{table}.{r[1]}" for r in db.execute(f'PRAGMA table_info("{table}")')
                     if r[1] not in listed]
    if unsorted:
        raise CopyError("this ledger has data nobody has decided copies may show: "
                        + ", ".join(say(u, 80) for u in unsorted[:10])
                        + ". Update COPY_COLUMNS in app/ledger_copy.py (and what "
                        f"_redact does with it) first. {NOTHING_SHARED}")


def _reset_sequences(db: sqlite3.Connection) -> None:
    """`copy-columns-v1`: SQLite's `sqlite_sequence` keeps the highest id an AUTOINCREMENT
    table ever used. Copied as it was, it told readers how many events the live ledger
    wrote after `until`, up to the moment of the export. Each counter now says only what
    the copy's own rows already show."""
    for (name,) in db.execute("SELECT name FROM sqlite_sequence").fetchall():
        if name not in COPY_COLUMNS:  # `_refuse_unsorted` ran first; never a stranger's
            raise CopyError(f"unexpected counter for {say(str(name), 80)}")
        db.execute(f'UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX(rowid), 0) '
                   f'FROM "{name}") WHERE name = ?', (name,))


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _redact(db: sqlite3.Connection, until: int, now: int, salt: bytes) -> dict[str, int]:
    """Trim and scrub a fresh copy in place. Raises CopyError if the period isn't settled."""
    _refuse_unsorted(db)
    db.execute("CREATE TEMP TABLE keep(job_id TEXT PRIMARY KEY)")
    # Jobs created before `until`, plus every re-check (audit/tie-breaker) of those jobs,
    # even one created later: the settlement of an in-period result depends on it.
    db.execute(
        "WITH RECURSIVE k(job_id) AS (SELECT job_id FROM jobs WHERE created_at < ? "
        "UNION SELECT j.job_id FROM jobs j JOIN k ON j.audit_of = k.job_id) "
        "INSERT INTO keep SELECT job_id FROM k", (until,))
    marks = ",".join("?" * len(OPEN_STATES))
    still_open = db.execute(
        f"SELECT COUNT(*) FROM jobs WHERE job_id IN (SELECT job_id FROM keep) "
        f"AND status IN ({marks})", OPEN_STATES).fetchone()[0]
    if still_open:
        raise CopyError(f"{still_open} job(s) from this period, or re-checks of them, are "
                        "still queued or running; wait until they finish")
    pending = db.execute("SELECT COUNT(*) FROM submissions WHERE audit_status='pending' AND "
                         "job_id IN (SELECT job_id FROM keep)").fetchone()[0]
    if pending:
        raise CopyError(f"{pending} result(s) are still waiting for a re-check")

    not_kept = "NOT IN (SELECT job_id FROM keep)"
    db.execute(f"DELETE FROM job_exclusions WHERE job_id {not_kept}")
    db.execute(f"DELETE FROM submissions WHERE job_id {not_kept}")
    db.execute(f"DELETE FROM jobs WHERE job_id {not_kept}")
    # `report-rule-v1`: comparison events of kept jobs stay even when they happened at or
    # after `until` (a re-check of an in-period result often settles after the period ends,
    # and the report names the rule its latest comparison used). They add no timing that
    # isn't already here: the re-check's own result, with its accepted time, is kept.
    decided = ",".join("?" * len(DECISION_EVENTS))
    db.execute(f"DELETE FROM events WHERE (job_id IS NOT NULL AND job_id {not_kept}) OR "
               f"(at >= ? AND NOT (job_id IS NOT NULL AND event IN ({decided})))",
               (until, *DECISION_EVENTS))
    db.execute("DELETE FROM events WHERE event LIKE 'enrollment%'")
    # Every detail is dropped, except that a comparison event keeps the bare name of the
    # tolerance rule it used (`[rule=collapse-whitespace-v1]`), nothing else from its text
    # (job ids, trust tiers). Rule names come from the code, so this reveals nothing new.
    named = [(rule_note(None, rule_in_detail(detail)), event_id) for event_id, detail in
             db.execute(f"SELECT id, detail FROM events WHERE event IN ({decided})",
                        DECISION_EVENTS).fetchall()]
    db.execute("UPDATE events SET detail = NULL")
    db.executemany("UPDATE events SET detail = ? WHERE id = ?",
                   [(d, i) for d, i in named if d is not None])
    db.execute("DELETE FROM enrollments")

    # Workers: keep anyone who joined before `until` or shows up in what we kept.
    db.execute(
        "DELETE FROM workers WHERE registered_at >= ? AND worker_id NOT IN ("
        "SELECT worker_id FROM jobs WHERE worker_id IS NOT NULL "
        "UNION SELECT assigned_worker FROM jobs WHERE assigned_worker IS NOT NULL "
        "UNION SELECT worker_id FROM submissions "
        "UNION SELECT worker_id FROM job_exclusions "
        "UNION SELECT worker_id FROM events WHERE worker_id IS NOT NULL)", (until,))
    db.execute("UPDATE workers SET key_hash = NULL, capabilities = '[]', last_seen_at = NULL")
    db.execute("UPDATE workers SET revoked_at = NULL WHERE revoked_at >= ?", (until,))
    # `owner-name-v1`: owners that differ only in letter case are one owner (the ledger's
    # own comparisons ignore case), so they get one label here too.
    # Relabelled row by row, so a real owner that happens to be called `owner-1` can't be
    # merged with whoever was given that label first.
    owners: dict[str, str] = {}
    rows = db.execute("SELECT worker_id, lower(owner) FROM workers WHERE owner IS NOT NULL "
                      "ORDER BY registered_at, worker_id").fetchall()
    for worker_id, real in rows:
        label = owners.setdefault(real, f"owner-{len(owners) + 1}")
        db.execute("UPDATE workers SET owner = ? WHERE worker_id = ?", (label, worker_id))

    for (job_id, payload_hash) in db.execute("SELECT job_id, payload_hash FROM jobs").fetchall():
        masked = hmac.new(salt, payload_hash.encode("utf-8"), hashlib.sha256).hexdigest()
        db.execute("UPDATE jobs SET payload = '', signature = '', expected_result = NULL, "
                   "target = NULL, payload_hash = ? WHERE job_id = ?", (masked, job_id))
    db.execute("UPDATE submissions SET result = NULL, result_hash = ''")
    _reset_sequences(db)

    db.execute("CREATE TABLE copy_info (format TEXT NOT NULL, until INTEGER NOT NULL, "
               "created_at INTEGER NOT NULL, note TEXT NOT NULL)")
    db.execute("INSERT INTO copy_info VALUES (?,?,?,?)", (
        COPY_FORMAT, until, now,
        "Redacted ledger copy for re-running reward reports. Simulated points only."))
    counts = {}
    for table in ("jobs", "submissions", "workers", "events"):
        counts[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return counts


def refuse_unless_live(source: Path) -> None:
    """`ledger-role-v1`: the record of a copy must land in the live ledger, or the
    coordinator would hand out the period's hidden tests again (`test-reuse-v2`)."""
    role = ledger_role.of_file(source)
    if role == ledger_role.BACKUP:
        raise CopyError("that file is a backup, not the live ledger: the record that this "
                        "period's hidden tests were shared would land in the backup, and "
                        "the coordinator would keep using them. Export from the live ledger")
    try:
        ledger_role.refuse_unless_live(role, "that file")
    except ledger_role.NotLiveLedger as exc:
        raise CopyError(f"{exc}; export from the live ledger") from None


def export_copy(source: Path, dest: Path, until: int, now: int,
                salt: bytes | None = None) -> dict[str, Any]:
    """Write a redacted copy of `source` covering everything before `until` to `dest`."""
    source, dest = Path(source), Path(dest)
    if until > now:
        raise CopyError("period is still open; export only after `until` has passed")
    if not source.exists():
        raise CopyError(f"database not found: {source}")
    if dest.resolve() == source.resolve():
        raise CopyError("the copy must be a different file from the ledger")
    # `copy-export-v2`: the name is checked before anything is copied. Any form counts
    # (a link to nothing too), and a missing folder is a plain refusal, not a traceback.
    if os.path.lexists(dest):
        raise CopyError(f"{say(str(dest), 160)} already exists; pick a new file name. "
                        f"{NOTHING_SHARED}")
    if not dest.parent.is_dir():
        raise CopyError(f"folder {say(str(dest.parent), 160)} does not exist; make it first "
                        f"or pick another --out. {NOTHING_SHARED}")
    try:
        source_info = copy_info(source)
    except sqlite3.DatabaseError as exc:
        raise CopyError(f"not a readable ledger: {exc}") from None
    if source_info is not None:
        # Re-exporting a copy would also write the export record into a shared file.
        raise CopyError("that file is already a ledger copy; export from the live ledger")
    refuse_unless_live(source)
    problems = Ledger(source).check_consistency()
    if problems:
        raise CopyError("ledger fails its own consistency check; fix it before sharing: "
                        + "; ".join(problems[:3]))

    # A version before 0.5.132 left `<out>.partial` behind when it was killed: a full,
    # unredacted ledger readable by every user. Those versions removed it at every start;
    # so does this one (it never makes that name itself any more).
    for legacy in (dest.with_name(dest.name + ".partial"),
                   dest.with_name(dest.name + ".partial-journal")):
        legacy.unlink(missing_ok=True)
    scratch_file.sweep_leftovers(dest)  # only files no live run holds
    try:
        partial, hold = scratch_file.new_partial(dest)
    except OSError as exc:
        raise CopyError(f"can't write in {say(str(dest.parent), 160)}: "
                        f"{exc.strerror or exc}. {NOTHING_SHARED}") from None
    try:
        # The backup API gives a consistent snapshot even while the coordinator is running.
        # Until redaction is done this file is the whole ledger: it stays owner-only (0600,
        # and SQLite gives its side files the same mode) and locked by `hold`.
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(partial)) as out:
            src.backup(out)
        with closing(sqlite3.connect(partial, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal
            db.execute("PRAGMA secure_delete=ON")     # overwrite deleted rows with zeros
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            try:
                counts = _redact(db, until, now, salt or os.urandom(32))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("VACUUM")  # drop free pages so nothing deleted can be recovered
        # Redaction must not break any invariant the report relies on.
        # Vetted like a stranger's copy would be, so every honest export opens cleanly.
        try:
            after = Ledger(partial, untrusted=True).check_consistency()
        except copy_guard.UnsafeCopyError as exc:
            raise CopyError(f"redacted copy fails the copy check: {exc}") from None
        if after:
            raise CopyError("redacted copy fails the consistency check: " + "; ".join(after[:3]))
        os.fsync(hold)  # same file: the descriptor that holds the lock
        file_sha256 = _file_sha256(partial)
        # Redacted and checked: only now may others read it (it is meant to be published).
        os.fchmod(hold, out_file.PUBLIC_MODE)
        # Never replaces: a file that appeared at `dest` meanwhile is kept as it is.
        out_file.place(partial, dest, mode=out_file.PUBLIC_MODE, what="the copy")
        # `test-reuse-v2`: from now on the hidden tests in this period are known to the rigs
        # that ran them. If this can't be written down, don't leave the copy around either.
        try:
            Ledger(source).record_copy(now, until, file_sha256)
        except Exception as exc:  # noqa: BLE001 - any failure means "not recorded"
            dest.unlink(missing_ok=True)
            raise CopyError("could not record the copy in the ledger, so it was deleted "
                            f"({type(exc).__name__}); nothing was shared") from None
    except CopyError:
        raise
    except out_file.OutFileError as exc:
        raise CopyError(f"{exc}. Nothing was recorded; run again with another name") \
            from None
    except sqlite3.DatabaseError as exc:
        raise CopyError(f"export failed: {exc}. {NOTHING_SHARED}") from None
    except OSError as exc:
        raise CopyError(f"export failed: {exc.strerror or exc}. {NOTHING_SHARED}") from None
    finally:
        scratch_file.remove_with_side_files(partial)  # still holding the lock
        os.close(hold)
    return {"format": COPY_FORMAT, "until": until, "created_at": now, **counts,
            "file_sha256": file_sha256}


def copy_info(path: Path) -> dict[str, Any] | None:
    """The copy's header, or None if `path` is a normal (unredacted) ledger.

    A copy may come from anyone, so it is vetted before it is believed (app/copy_guard.py,
    `copy-open-v1`): plain ledger tables only, intact, one `copy_info` row. Raises
    copy_guard.UnsafeCopyError (a sqlite3.DatabaseError) otherwise. Opening is read-only
    and immutable, so it changes no bytes; a live WAL ledger still answers None."""
    path = Path(path)
    if not copy_guard.has_copy_info(path):
        return None
    return copy_guard.vet(path)


def _compare_cli(older: Path, newer: Path, out: Path | None) -> int:
    from .ledger_compare import CompareError, compare_copies  # it imports this module

    if out is not None:  # `out-file-v2`: refuse a used or impossible name before comparing
        try:
            out_file.check_new(out, out_file.CHECKED_NOTHING)
        except out_file.OutFileError as exc:
            print(f"not written: {exc}", file=sys.stderr)
            return 2
    try:
        result = compare_copies(older, newer)
    except CompareError as exc:
        print(say(str(exc), MAX_SCREEN_LINE_CHARS), file=sys.stderr)
        return 2
    # Both copies may come from someone else, and every name in a problem line (rigs, jobs,
    # events) is read from them, so all of it is printed safely (`operator-screen-v1`). The
    # --out JSON keeps the exact text.
    o, n, c = result["older"], result["newer"], result["compared"]
    lines = [f"older: {o['file']} until={o['until']} sha256={o['sha256']}",
             f"newer: {n['file']} until={n['until']} sha256={n['sha256']}",
             f"compared {c['jobs']} jobs, {c['results']} results, {c['rigs']} rigs, "
             f"{c['events']} events from the older copy"]
    if result["ok"]:
        lines.append("OK: the newer copy keeps the older copy's history unchanged "
                     "(nothing edited, deleted or back-dated)")
    else:
        lines.append(f"PROBLEM: {result['problem_count']} difference(s) in history that was "
                     "already shared:")
        lines += [f"  - {line}" for line in result["problems"]]
        hidden = result["problem_count"] - len(result["problems"])
        if hidden:
            lines.append(f"  ... and {hidden} more")
    lines.append(result["note"])
    sys.stdout.write(say_lines(lines))
    if out is not None:
        # Before 0.5.130: one fixed `<out>.partial` name for every run, renamed over `out`
        # even if a file had appeared there. Now a temporary name of its own and a link
        # that never replaces anything (`out-file-v2`).
        try:
            out_file.write_new(out, (json.dumps(result, indent=2, sort_keys=True)
                                     + "\n").encode("utf-8"))
        except out_file.OutFileError as exc:
            print(f"not written: {exc}", file=sys.stderr)
            return 2
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ledger_copy",
                                     description="Redacted ledger copies for re-running reports.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    exp = sub.add_parser("export", help="write a redacted copy up to the end of a closed period")
    exp.add_argument("--db", type=Path, default=None, help=config.DB_HELP)
    exp.add_argument("--until", type=int, required=True,
                     help="unix seconds; must be in the past (same `until` as the report)")
    exp.add_argument("--out", type=Path, required=True)
    info = sub.add_parser("info", help="show what a copy covers")
    info.add_argument("copy", type=Path)
    cmp_ = sub.add_parser("compare", help="check that a newer copy kept an older copy's "
                          "history unchanged (nothing edited, deleted or back-dated)")
    cmp_.add_argument("older", type=Path)
    cmp_.add_argument("newer", type=Path)
    cmp_.add_argument("--out", type=Path, help="also write the result as JSON (never overwrites)")
    args = parser.parse_args(argv)

    if args.cmd == "compare":
        return _compare_cli(args.older, args.newer, args.out)

    if args.cmd == "info":
        if not args.copy.exists():
            print(f"file not found: {args.copy}", file=sys.stderr)
            return 2
        try:
            meta = copy_info(args.copy)
        except sqlite3.DatabaseError as exc:  # includes copy_guard.UnsafeCopyError
            print(say(f"refusing to read {args.copy.name}: {exc}", MAX_SCREEN_LINE_CHARS),
                  file=sys.stderr)
            return 2
        if meta is None:
            print("not a ledger copy (this looks like a full, unredacted ledger)")
            return 1
        # The header was written by whoever made the copy (`operator-screen-v1`).
        sys.stdout.write(say_lines([
            f"format={meta['format']} until={meta['until']} created_at={meta['created_at']}",
            f"sha256={_file_sha256(args.copy)}", meta["note"]]))
        return 0

    # `tool-ledger-v1`: the ledger the coordinator uses unless --db says otherwise.
    args.db, source = config.tool_ledger_path(args.db)
    if not args.db.exists():
        print(config.tool_ledger_missing(args.db, source), file=sys.stderr)
        return 2
    # `code-before-ledger-v1`: before any byte of the ledger is read.
    refusal = code_files.ledger_refusal(args.db)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    note = config.tool_ledger_note(args.db, source)
    if note:
        print(note, file=sys.stderr)
    try:
        # `ledger-role-v1`: say so before anything else (the clock rule below would
        # otherwise read the backup's times).
        refuse_unless_live(args.db)
        # `ledger-clock-v1`: the export is recorded in the live ledger, never with a time
        # earlier than one already there (and `until` must not be after it).
        now = ledger_clock.tool_now(Ledger(args.db, read_only=True).latest_time()) \
            if args.db.exists() else int(time.time())
        out = export_copy(args.db, args.out, args.until, now)
    except (CopyError, ledger_clock.ClockBehindError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"wrote {args.out} until={out['until']} jobs={out['jobs']} "
          f"results={out['submissions']} workers={out['workers']} sha256={out['file_sha256']}")
    print("Check a signed report against it with: python -m app.rewards verify report.json "
          f"--db {args.out} --public-key <coordinator key>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
