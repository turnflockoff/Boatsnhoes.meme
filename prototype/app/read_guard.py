"""A ledger opened for reading holds no code (`plain-read-v1`, code audit 239th pass).

Since `copy-read-v1` (0.5.350) `Ledger(path, read_only=True)` vets a shared ledger copy
like any stranger's file (app/copy_guard.py). It knows a copy by its `copy_info` table. A
copy someone edited to drop that table was read as the operator's own ledger again:
through a plain `mode=ro` connection that runs whatever views the file defines. Shown on
0.5.350 (docs/BUILD-LOG.md): a published copy with `copy_info` dropped and `workers`
swapped for a view that depends on today's date, fed to `review`, `vouches`,
`incident status` and `practice_ledger status`: each read the view without a word
(`review` and `vouches` exited 0). The same bytes show different rigs next month.

A real ledger never holds code. `ledger.py` creates tables and indexes only: no views,
no triggers, no virtual tables. So a file that has one isn't a ledger we made, whatever
it is called, and there is nothing to lose by refusing it. This module does two things
on every plain read-only connection (not on the coordinator's own writing ones):

  1. `harden`: `trusted_schema=OFF` (functions that aren't marked safe can't run from
     inside the schema), `query_only=ON`, no `ATTACH`, and on Python 3.12+ defensive mode
     with views and triggers switched off at the connection itself;
  2. `refuse_code`: before any of our queries, one look at `sqlite_master`. A view,
     trigger or virtual table means `UnsafeLedgerError`, naming what was found (through
     `screen.say`, so a hostile name can't act on the terminal). Python 3.11, which CI
     uses, has no way to switch views off at the connection, so this look is the guard
     there, and it runs on every connection, not once: the file may change between them.

What it doesn't do: it doesn't check values' types in a file that isn't a copy up front
(a copy still gets `copy-types-v1`). Reading every row of a live ledger on every
read-only open would cost the operator time during an incident, for a file only the
operator can write. Since `plain-types-v1` (app/read_types.py, 0.5.352) a tool that
fails on such a value looks at the types then and names the column in one line, instead
of a traceback. It doesn't harden the coordinator's own connections either.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .copy_guard import UnsafeCopyError
from .screen import say

RULE = "plain-read-v1"

# One look at the schema's text, never at a table: nothing in the file runs.
_CODE_QUERY = ("SELECT type, name FROM sqlite_master WHERE type IN ('view', 'trigger') "
               "OR (type = 'table' AND upper(ltrim(coalesce(sql, ''))) "
               "LIKE 'CREATE VIRTUAL%') ORDER BY type, name LIMIT 4")


class UnsafeLedgerError(UnsafeCopyError):
    """The file holds code (a view, trigger or virtual table), so it isn't a ledger we
    made. A kind of copy_guard.UnsafeCopyError, so every tool that already refuses an
    unsafe copy in one line refuses this the same way."""


def harden(db: sqlite3.Connection) -> None:
    """Settings for a plain read-only connection. None of them limits what the ledger's
    own queries do: they only stop code that came with the file."""
    db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    if hasattr(db, "setconfig"):  # Python 3.12+
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
    for pragma in ("trusted_schema=OFF", "query_only=ON"):
        db.execute(f"PRAGMA {pragma}")


def code_in(db: sqlite3.Connection) -> list[tuple[str, str]]:
    """(kind, name) of up to 4 views, triggers or virtual tables in the file."""
    found = []
    for kind, name in db.execute(_CODE_QUERY).fetchall():
        if kind == "table":
            kind = "virtual table"
        found.append((str(kind), name))
    return found


def refuse_code(db: sqlite3.Connection, path: Path) -> None:
    """UnsafeLedgerError if the file holds a view, trigger or virtual table."""
    found = code_in(db)
    if not found:
        return
    what = "; ".join(f"a {kind} named {say(name, 60)!r}" for kind, name in found[:3])
    more = "; and more" if len(found) > 3 else ""
    raise UnsafeLedgerError(
        f"{Path(path).name} has {what}{more}, and a ledger holds tables and indexes only "
        f"(a view or trigger is code written by whoever made the file, and would run "
        f"while we read it) [rule={RULE}]")
