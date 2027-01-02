"""Practice ledgers for rehearsals (`practice-ledger-v1`, code audit eightieth pass).

The question for this pass: **how does a tool know it is talking to a test coordinator and
not the real one?** Until 0.5.153 the rehearsal (`python -m app.rehearsal --url ...`) could
only guess from the outside: no rigs, no results, no enrollment codes. A real coordinator
on day one, before the first rig joins, looks exactly like that. Shown on 0.5.153: the
rehearsal ran all 29 checks on a brand-new real ledger, and `GET /v1/rewards/report?sign=true`
then signed a report paying its two made-up rehearsal workers 5 points, ready for the
public logbook.

The rule: a ledger says what it is for. A practice ledger carries one record
(`practice_ledger_marked` in its events), made by this tool, and the mark is for good:

    python -m app.practice_ledger make --db ./data/practice.sqlite3    # a NEW file only
    python -m app.practice_ledger status --db ./data/practice.sqlite3

  * `make` only creates a new file. It refuses any ledger file that already exists (even an
    empty one: the real coordinator makes its ledger the first time it starts, so an empty
    file may be the real ledger on day one, and a coordinator may be serving it right now),
    and the path the real coordinator is set to use (DATABASE_PATH from the environment or
    `.env`, else ./data/prototype.sqlite3). Marking the real ledger would stop its points
    from ever being signed and let the rehearsal run on it. Run on a file that is already a
    practice ledger, it just says so.
  * The rehearsal (`rehearsal-target-v3`) runs only where the coordinator's health page says
    `practice_ledger: true`. Its older checks (no live rig, no real results, no unused
    code) still apply.
  * A reward report built from a practice ledger carries `practice_ledger: true` (covered
    by its hash). Signing refuses it (`rewards report --sign` and the coordinator's
    `?sign=true`), and so does `publish_report`.
  * A coordinator started on a practice ledger logs a warning, for the opposite mix-up: the
    real coordinator started with the practice `DATABASE_PATH`.

Start the practice coordinator with its own `DATABASE_PATH` (and port), for example:

    DATABASE_PATH=./data/practice.sqlite3 python -m app.serve --port 8001

Honest limits: the mark lives in the ledger file, so a coordinator that lies about its
health page (or a ledger edited by hand) can still fool the rehearsal; this stops a slip,
not a liar. There is no command to remove the mark; a ledger that was practice stays
practice (make a new file for real work). A backup of a practice ledger is a practice
ledger too, which is what you want, and `backup restore` never swaps one kind for the other
(`restore-purpose-v1`, app/backup.py): not a practice backup over a real ledger, not a real
backup over a practice one.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from . import code_files, config, ledger_clock, ledger_role
from .ledger import Ledger, NotEmptyLedger

RULE = "practice-ledger-v1"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.practice_ledger",
        description="Make or check a practice ledger: the only kind the rehearsal runs on, "
                    "and one whose points are never signed or published.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    # `help-text-v1`: until 0.5.157 this said "(or mark an empty one)", which `make` has
    # refused since 0.5.154 (an empty file may be the real ledger on day one).
    make = sub.add_parser("make", help="create a practice ledger in a new file",
                          description="Create a practice ledger in a new file. Refuses any "
                                      "file that already exists, even an empty one, and the "
                                      "real coordinator's DATABASE_PATH.")
    make.add_argument("--db", type=Path, required=True,
                      help="a new file, e.g. ./data/practice.sqlite3 (never an existing file, "
                           "never the real coordinator's DATABASE_PATH)")
    status = sub.add_parser("status", help="say whether a ledger is a practice ledger")
    status.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    # `code-before-ledger-v1`: before any byte of the ledger is read or a new one made.
    refusal = code_files.ledger_refusal(args.db)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2

    if args.cmd == "status":
        if not args.db.exists():
            print(f"database not found: {args.db}", file=sys.stderr)
            return 2
        try:
            practice = Ledger(args.db, read_only=True).is_practice()
        except (ledger_role.NotLiveLedger, OSError, ValueError,
                sqlite3.DatabaseError) as exc:  # `copy-read-v1`
            print(f"refusing to read {args.db}: {exc}", file=sys.stderr)
            return 2
        if practice:
            print(f"{args.db}: practice ledger (rehearsals only; its points are never signed)")
            return 0
        print(f"{args.db}: not a practice ledger")
        return 1

    if not args.db.parent.is_dir():
        print(f"folder not found: {args.db.parent}", file=sys.stderr)
        return 2
    real = config.database_path_setting()
    if args.db.resolve() == real.resolve():
        print(f"{args.db} can't be made a practice ledger: it is the DATABASE_PATH the real "
              f"coordinator uses ({real}). Pick a new file, e.g. ./data/practice.sqlite3 "
              "(and don't set DATABASE_PATH to it in this shell or in .env)", file=sys.stderr)
        return 2
    if os.path.lexists(args.db):
        try:
            already = Ledger(args.db, read_only=True).is_practice()
        except (ledger_role.NotLiveLedger, OSError, ValueError,
                sqlite3.DatabaseError) as exc:  # `copy-read-v1`
            print(f"{args.db} can't be made a practice ledger: {exc}", file=sys.stderr)
            return 2
        if already:
            print(f"{args.db}: already a practice ledger")
            return 0
        print(f"{args.db} can't be made a practice ledger: the file already exists, so it "
              "may be a real ledger (the coordinator makes its ledger the first time it "
              "starts, empty or not). Make a new practice ledger in a new file instead",
              file=sys.stderr)
        return 2
    try:
        ledger = Ledger(args.db)  # `ledger-role-v1`: refuses a backup, never writes into one
        # `ledger-clock-v1`: never earlier than the newest time already in the ledger.
        now = ledger_clock.tool_now(ledger.latest_time())
        outcome = ledger.mark_practice(now)
    except ledger_role.NotLiveLedger as exc:
        print(f"{args.db} can't be made a practice ledger: {exc}", file=sys.stderr)
        return 2
    except NotEmptyLedger as exc:
        print(f"{args.db} can't be made a practice ledger: {exc}", file=sys.stderr)
        return 2
    except (ledger_clock.ClockBehindError, ValueError, OSError) as exc:
        print(f"{args.db}: {exc}", file=sys.stderr)
        return 2
    if outcome == "already":
        print(f"{args.db}: already a practice ledger")
    else:
        print(f"{args.db}: now a practice ledger. Start a separate coordinator on it "
              f"(DATABASE_PATH={args.db}, its own port), then run the rehearsal against "
              "that one. Points earned here are never signed or published.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
