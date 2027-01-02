"""A read-only tool that trips over a wrong-typed value says which column, in one line
(`plain-types-v1`, code audit 240th pass).

Since `copy-types-v1` (0.5.346) a shared ledger copy is refused if any value has the
wrong type for its column. A file that isn't a copy (the live ledger, a backup, or a copy
someone edited to drop its `copy_info` table) doesn't get that check: reading every row
on every read-only open would slow `incident status` during an incident, for a file only
the operator can write (see app/read_guard.py). Shown on 0.5.351 (docs/BUILD-LOG.md): a
stripped copy with one wrong-typed value in one column, for every typed column of every
ledger table, fed to `review`, `review --json`, `vouches` and `incident status`. 23 of
the 625 runs stopped with a Python traceback: `ValueError: invalid literal for int()`
(a result's time or points kept as text), `TypeError: cannot use a string pattern on a
bytes-like object`, `Object of type bytes is not JSON serializable` (raw bytes where a
ledger keeps text).

This module checks types only after a tool has already failed, so a normal read costs
exactly what it did. `guarded(path, work)` runs the tool's own work (reading *and*
rendering, so nothing is printed before the answer is known). If that raises anything
other than a database error:

  - every value in the file is looked at once (copy_guard's `copy-types-v1` check, on the
    tables the file has, through the same hardened read-only connection the tool used);
  - if some column holds the wrong kind of value, `WrongTypesError` names the column,
    the kind found and how many, never the value itself. It is a kind of
    read_guard.UnsafeLedgerError, so every tool's existing `refusing to read` line
    prints it, exit 2;
  - if every value has its column's type, the failure is a bug in our code, not in the
    file, and the original error is raised unchanged: it must not be hidden.

What it doesn't do: a wrong-typed value that doesn't make a tool fail is still read.
SQLite sorts text after every number, so a time kept as text can drop a row out of a
`WHERE at < until` without a word; only a copy (vetted up front) is safe from that.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Callable, TypeVar

from . import copy_guard
from .ledger import Ledger
from .read_guard import UnsafeLedgerError

RULE = "plain-types-v1"
SHOWN = 5

T = TypeVar("T")


class WrongTypesError(UnsafeLedgerError):
    """A read-only tool failed and the file has values of the wrong type."""


def problems(db: sqlite3.Connection) -> list[str]:
    """copy_guard's type check on the ledger tables this file has (a file that isn't a
    copy has no `copy_info`, and a stripped one may lack others). Names come from the
    reference schema, never from the file."""
    present = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    want = copy_guard.expected_schema()
    want = dict(want, tables={name: cols for name, cols in want["tables"].items()
                              if name in present})
    return copy_guard._type_problems(db, want)


def refusal(path: Path) -> str | None:
    """The one-line reason a tool failed on this file, or None if every value has its
    column's type (then the failure is ours). A vetted copy returns None: its types were
    already checked when it was opened."""
    path = Path(path)
    ledger = Ledger(path, read_only=True)
    if ledger.untrusted:
        return None
    with closing(ledger._connect()) as db:
        found = problems(db)
    if not found:
        return None
    more = len(found) - SHOWN
    return (f"{path.name} has values of the wrong type, which no ledger made by "
            f"`ledger.py` holds: " + "; ".join(found[:SHOWN])
            + (f"; and {more} more column(s)" if more > 0 else "")
            + f" [rule={RULE}]")


def guarded(path: Path, work: Callable[[], T]) -> T:
    """Run `work`; if it fails on the file's values, raise WrongTypesError naming them."""
    try:
        return work()
    except sqlite3.DatabaseError:
        raise
    except Exception as exc:
        try:
            reason = refusal(path)
        except sqlite3.DatabaseError:
            reason = None  # can't look: show the original failure, not a second one
        if reason is None:
            raise
        raise WrongTypesError(reason) from exc
