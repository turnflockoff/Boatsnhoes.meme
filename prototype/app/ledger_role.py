"""Which ledger file is the live one (`ledger-role-v1`, code audit twenty-second pass).

The question for this pass: **what happens when a tool is pointed at a backup instead of
the live ledger?** Several tools write a record into the ledger they are given, and the
coordinator's safety rules read those records back later:

  * `ledger_copy export` writes "a copy of this period was shared" (`ledger_copy_made`);
    from then on the coordinator refuses to reuse that period's hidden tests, because
    every rig remembers the inputs it ran (`test-reuse-v2`, threat model #11);
  * `rewards report --sign` writes "this period was signed" (`reward_report_signed`), so
    nothing is ever filed into a signed period afterwards (`ledger-clock-v1`);
  * `workers revoke`, `incident pause` change who may work and whether work is handed out.

Shown on the old code (docs/BUILD-LOG.md 0.5.73; tests/test_ledger_role.py replays each):
exporting a copy from a backup wrote the "shared" record into the *backup*, so the live
coordinator still accepted the same hidden test again (`200`, not `409`); signing from a
backup left the live ledger free to file results into the signed period; and a backup
copied into place by hand (`cp backup.sqlite3 data/prototype.sqlite3`) started without a
word, letting a rig revoked after the backup log in again: everything `backup restore`
carries forward was skipped. The module docstring of `ledger_copy` already said "always
export from the live ledger, not from a backup", but nothing checked it.

The rule: a file's role sits in SQLite's own header (`PRAGMA application_id`, 4 bytes at
offset 68, which no table, query or layout check sees):

    0        the live ledger (every ledger made before this rule is 0 too)
    BACKUP   made by `python -m app.backup make`
    REPLACED the ledger a restore moved aside (`<ledger>.replaced-<time>`)

Opening a ledger for writing (the coordinator and every tool that records something)
refuses any role but live, before a single byte changes, and says what to do instead.
Reading is still allowed (`backup check`, a report without `--sign`, `review`), and
`backup restore` is the one way to turn a backup back into the live ledger: it clears
the mark on the restored file and marks the file it moved aside.

Shared ledger copies (`copy-write-v1`, code audit two-hundred-and-thirty-seventh pass,
0.5.349). A redacted copy made by `ledger_copy export` carries the live mark too (0), so
the rule above let every writing tool open one. Shown on 0.5.348 with a copy made for
publishing and the `chmod 600` the ledger's own permission check asks for:
`incident pause --db <copy>` printed "PAUSED" and exited 0 while the live coordinator kept
handing out work, `workers enroll --db <copy>` printed a working one-time code that no real
coordinator knows, the coordinator itself started on the copy, and merely opening it
switched it to WAL mode and changed its bytes, so its sha256 no longer matched the one the
public logbook lists. A copy is now recognised by its `copy_info` table and refused for
writing like a backup: read first from a read-only, immutable look at the file (no lock or
side file made, and before the permission check, so the message is this one and not
"chmod"), then again from SQLite itself under the real connection, before any byte changes.
Reading a copy is unchanged (`rewards verify`, `ledger_copy compare`, `backup check`).

Honest limits: a file is only marked by these tools. A backup made with `cp` or another
program (after stopping the coordinator) carries the live mark, and so does every backup
made before this version; a hand-made copy of the live ledger looks live. And the mark
says what a file *is*, not that it is the *only* live ledger: two live ledgers on two
machines can't be told apart from inside.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

RULE = "ledger-role-v1"

LIVE = 0
BACKUP = int.from_bytes(b"BNHB", "big")    # 0x424E4842
REPLACED = int.from_bytes(b"BNHR", "big")  # 0x424E4852
NAMES = {LIVE: "live", BACKUP: "backup", REPLACED: "replaced"}

HEADER_OFFSET = 68  # SQLite file format: "Application ID", 4-byte big-endian integer
SQLITE_MAGIC = b"SQLite format 3\x00"


class NotLiveLedger(RuntimeError):
    """Refused: the file is a backup, a replaced ledger, or not a $BNH ledger at all."""

    def __init__(self, role: int, what: str = "this file") -> None:
        self.role = role
        if role == BACKUP:
            msg = (f"{what} is a backup made by `python -m app.backup make`, not the live "
                   "ledger. Anything written here (a shared copy, a signed report, a "
                   "revocation) would never reach the coordinator. Point the tool at the "
                   "live ledger; to put a backup back, use `python -m app.backup restore` "
                   "(a plain copy over the ledger skips what the restore carries forward)")
        elif role == REPLACED:
            msg = (f"{what} is an old ledger that `python -m app.backup restore` moved aside, "
                   "not the live ledger. It is kept to look at. Point the tool at the live "
                   "ledger; to go back to this one, use `python -m app.backup restore` "
                   "with it as the backup")
        else:
            msg = (f"{what} is not a $BNH ledger: its header belongs to another program "
                   f"(application id {role})")
        super().__init__(msg)


COPY_RULE = "copy-write-v1"
COPY_TABLE = "copy_info"  # app/ledger_copy.py writes it into every shared copy
_COPY_QUERY = "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?"
_LOOK_SECONDS = 5.0


class SharedCopy(NotLiveLedger):
    """Refused (`copy-write-v1`): the file is a redacted ledger copy made for sharing."""

    def __init__(self, what: str = "this file") -> None:
        self.role = LIVE  # the header says live; the copy_info table says otherwise
        RuntimeError.__init__(self, (
            f"{what} is a shared ledger copy made by `python -m app.ledger_copy export`, not "
            "the live ledger (`copy-write-v1`). Anything written here (a pause, a one-time "
            "code, a revocation, a signature) would never reach the coordinator, and opening "
            "it for writing would change the file, so its sha256 would no longer match the "
            "one published for it. Nothing was changed. Point the tool at the live ledger; "
            "to check a copy, use `python -m app.rewards verify` or `python -m app.ledger_copy "
            "compare`"))


def _has_copy_table(db: sqlite3.Connection) -> bool:
    return db.execute(_COPY_QUERY, (COPY_TABLE,)).fetchone() is not None


def copy_in_file(path: Path) -> bool | None:
    """True if the file at `path` is a shared ledger copy, False if it isn't, None if the
    look couldn't decide (the caller checks again with its real connection). Read-only and
    immutable: no lock, no side file, nothing changed; a schema someone else wrote is never
    trusted (no views or triggers run, a time limit on the look). A missing, empty or
    non-SQLite file is not a copy."""
    if of_file(path) is None:
        return False
    try:
        db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True,
                             isolation_level=None)
    except sqlite3.Error:
        return None
    try:
        deadline = time.monotonic() + _LOOK_SECONDS
        db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        for pragma in ("trusted_schema=OFF", "query_only=ON", "mmap_size=0"):
            db.execute(f"PRAGMA {pragma}")
        return _has_copy_table(db)
    except sqlite3.Error:
        # e.g. a live ledger mid-checkpoint read without a lock: undecided, not refused.
        return None
    finally:
        db.close()


def refuse_copy_file(path: Path, what: str = "this file") -> None:
    """`copy-write-v1`, first look: from the file, before any lock or side file exists."""
    if copy_in_file(path):
        raise SharedCopy(what)


def refuse_copy_db(db: sqlite3.Connection, what: str = "this file") -> None:
    """`copy-write-v1`, again from SQLite itself under the real connection, before the WAL
    switch or any other write."""
    if _has_copy_table(db):
        raise SharedCopy(what)


def name(role: int) -> str:
    return NAMES.get(role, f"unknown ({role})")


def of_db(db: sqlite3.Connection) -> int:
    """The role in an open database's header."""
    return int(db.execute("PRAGMA application_id").fetchone()[0])


def of_file(path: Path) -> int | None:
    """The role in a file's header, read as plain bytes: no SQLite, no lock, no side
    files, nothing changed. None if the file is missing, empty or not a SQLite file (a
    brand-new ledger is created live). Accurate for a live ledger in WAL mode too: the
    mark is only ever set or cleared on files in rollback-journal mode (backups, the file
    a restore moved aside, a restore being built), where the header is always on disk."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEADER_OFFSET + 4)
    except (FileNotFoundError, IsADirectoryError):
        return None
    if len(head) < HEADER_OFFSET + 4 or not head.startswith(SQLITE_MAGIC):
        return None
    return int.from_bytes(head[HEADER_OFFSET:HEADER_OFFSET + 4], "big", signed=True)


def refuse_unless_live(role: int | None, what: str = "this file") -> None:
    if role not in (None, LIVE):
        raise NotLiveLedger(role, what)


def is_ours(role: int | None) -> bool:
    return role in (None, LIVE, BACKUP, REPLACED)


def mark(db: sqlite3.Connection, role: int) -> None:
    """Set the role of an open database. Callers use it only on a file in rollback-journal
    mode that nothing else has open (see `of_file`)."""
    if role not in NAMES:
        raise ValueError(f"unknown ledger role {role!r}")
    db.execute(f"PRAGMA application_id={int(role)}")
