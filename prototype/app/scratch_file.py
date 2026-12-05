"""Private, locked scratch files for tools that build a SQLite file and then give it a name
(`backup-make-v2`, 0.5.131; shared with `ledger_copy export` since `copy-export-v2`, 0.5.132).

A run builds its file under a name of its own, `.<out>.<random>.partial`, owner-only
(0600) from the first byte and locked (`flock`) for as long as the run lives. The real
name is given afterwards with app/out_file.py `place` (a hard link, which never replaces a
name).

Leftovers of runs that were killed (`kill -9`, a power cut) are found by that lock: a
partial file nobody holds is removed by the next run to the same name, one a live run
holds is left alone. Before, both tools shared one fixed name (`<out>.partial`) between
runs and deleted it before starting, which deleted a live run's file (shown for backups on
0.5.130 and for ledger copies on 0.5.131; docs/BUILD-LOG.md).

Standard library only. On Windows there are no advisory locks: nothing is ever swept.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

PARTIAL_SUFFIX = ".partial"
TOKEN_CHARS = 16  # hex characters
# SQLite's side files, which hold the same data as the file itself.
SIDE_FILES = ("-wal", "-shm", "-journal")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)


def is_partial_of(dest: Path, name: str) -> bool:
    """True only for `.<dest name>.<16 hex>.partial`, the names `new_partial` makes."""
    head, tail = f".{Path(dest).name}.", PARTIAL_SUFFIX
    if not (name.startswith(head) and name.endswith(tail)):
        return False
    token = name[len(head):len(name) - len(tail)]
    return len(token) == TOKEN_CHARS and all(c in "0123456789abcdef" for c in token)


def remove_with_side_files(path: Path) -> None:
    for leftover in [Path(path), *(Path(f"{path}{s}") for s in SIDE_FILES)]:
        leftover.unlink(missing_ok=True)


def sweep_leftovers(dest: Path) -> int:
    """Remove the partial files (and their SQLite side files) that killed runs to `dest`
    left behind. A partial file is only removed when nobody holds its lock, so a run still
    going is never touched. Returns how many were removed."""
    if fcntl is None:  # pragma: no cover - Windows: can't tell a live run from a dead one
        return 0
    dest = Path(dest)
    removed = 0
    try:
        names = os.listdir(dest.parent)
    except OSError:
        return 0
    for name in names:
        if not is_partial_of(dest, name):
            continue
        path = dest.parent / name
        try:
            fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC)
        except OSError:  # gone already, or a link someone planted: leave it
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:  # a live run holds it
            os.close(fd)
            continue
        try:
            # Still the same file? (Not swapped between listing and locking.)
            if os.path.samestat(os.fstat(fd), os.lstat(path)):
                remove_with_side_files(path)
                removed += 1
        except OSError:
            pass
        finally:
            os.close(fd)
    return removed


def new_partial(dest: Path) -> tuple[Path, int]:
    """An owner-only empty file named `.<dest>.<random>.partial`, locked by the returned
    descriptor until it is closed. It is made and locked under a name the sweep never
    matches, then renamed, so no other run can ever see it unlocked."""
    dest = Path(dest)
    token = secrets.token_hex(TOKEN_CHARS // 2)
    staging = dest.with_name(f".{dest.name}.{token}.staging")
    partial = dest.with_name(f".{dest.name}.{token}{PARTIAL_SUFFIX}")
    fd = os.open(staging, os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC,
                 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.rename(staging, partial)  # owner-only before SQLite writes a byte
    except BaseException:
        os.close(fd)
        staging.unlink(missing_ok=True)
        raise
    return partial, fd
