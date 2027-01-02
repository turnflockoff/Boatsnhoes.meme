"""A file is locked under one name only (`lock-alias-v1`, code audit two-hundred-and-thirty-
third pass, 0.5.345).

Three locks keep a running coordinator and the owner's tools apart, and each is a file
named after the path it was given:

  * `<ledger>.lock` (app/run_lock.py): a restore waits until nothing has the ledger open;
  * `<ledger>.coordinator.lock` (app/coordinator_lock.py): one coordinator per ledger;
  * `<key>.lock` (app/key_lock.py): no key rotation while a coordinator serves that key.

A symbolic link gives a file a second name, and the locks only compared names. Shown on
0.5.344: with `alias.sqlite3 -> db.sqlite3`, a ledger opened as `alias.sqlite3` held
`alias.sqlite3.lock`, and `backup restore --db db.sqlite3` was given its exclusive lock on
`db.sqlite3.lock` while that ledger was open (the case that damages the ledger, 0.5.67).
Two coordinators, one per name, both got their "only one" lock, and a coordinator serving
`alias.key` didn't stop `key_rotation rotate` on `sign.key`.

So the three locks, and the ledger before it is opened for writing, refuse a path whose
last part is a symbolic link, with a message naming the real path to use instead. A link
to the *folder* is fine: `<folder-link>/db.sqlite3.lock` and `<real folder>/db.sqlite3.lock`
are the same file, so both sides still meet (a test checks that). Read-only views take no
lock, so they may still go through a link. The refusal is a `secret_file.UnsafeFileError`,
which every tool and the coordinator's start-up already report as a plain message.

Honest limits: a hard link (a second name made with `ln` without `-s`) is not detected
here, because an interrupted restore can leave one on purpose for a moment
(`restore-keep-v1`); use the same path everywhere. The one-at-a-time locks of single tools
(`publish-lock-v1`, `release-lock-v1`, `pool-lock-v1`, `gallery-lock-v1`) aren't changed:
there both runs would have to be given different names for the same file by hand.
"""
from __future__ import annotations

import os
from pathlib import Path

from app import secret_file
from app.screen import say

RULE = "lock-alias-v1"


class AliasedPath(secret_file.UnsafeFileError):
    """The path is a symbolic link, so a lock named after it could miss another program's
    lock on the real name. The message says which path to use."""


def problem(path: str | os.PathLike[str], what: str, setting: str) -> str | None:
    """Why `path` can't be locked under its own name, or None. `what` names the file
    ("the ledger"), `setting` where its path comes from ("DATABASE_PATH or --db")."""
    path = Path(path)
    if not os.path.islink(path):
        return None
    try:
        target = os.readlink(path)
    except OSError:
        target = "?"
    real = os.path.realpath(path)
    return (f"{what} {say(str(path), 160)} is a symbolic link (to {say(target, 160)}). The "
            "locks that keep a restore, a key rotation or a second coordinator away from a "
            "file in use are named after its path, so a program using the link and one "
            "using the real name wouldn't see each other. Use the real path everywhere "
            f"({setting}): {say(real, 160)}. A link to the folder is fine. [rule={RULE}]")


def refuse(path: str | os.PathLike[str], what: str, setting: str) -> None:
    text = problem(path, what, setting)
    if text is not None:
        raise AliasedPath(text)


def refuse_ledger(path: str | os.PathLike[str]) -> None:
    refuse(path, "the ledger", "DATABASE_PATH, and --db for a tool")


def refuse_key(path: str | os.PathLike[str]) -> None:
    refuse(path, "the signing key", "SIGNING_KEY_PATH, and the key option of a tool")
