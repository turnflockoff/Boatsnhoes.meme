"""One `challenge_pool` command at a time on a pool file (`pool-lock-v1`, code audit
fifty-eighth pass).

Every `challenge_pool` command that changes the pool reads the whole file, works on its own
copy in memory, and writes the whole file back. Before 0.5.122 nothing stopped two of them
running at once (a scheduled `issue` and an `add` by hand, or two `issue` runs). Shown on
0.5.121 with real processes against a slow fake coordinator (docs/BUILD-LOG.md):

  * two `issue --count 2` runs on a pool of 2 tests sent each test twice (4 hidden tests
    out of 2, each answer sent twice) and kept only 2 "used" records;
  * an `add` of 5 tests in the middle printed "Added 5 test(s); 5 ready", and the next
    save by `issue` wrote them all away (0 ready afterwards);
  * both used the same temporary file name, so one process moved the *other's* half-written
    file into place and then crashed with a traceback (`FileNotFoundError`).

So a command that changes the pool holds an exclusive lock on `<pool>.lock` from reading
the file to its last write, and a second one stops at once with a plain message naming the
process that holds it (never waits, never touches the pool). Nested use in one process
(`issue-leads` calls `issue` once per lead) takes it once. `status` only reads and doesn't
lock: the pool file is always swapped in whole, so it never sees half a file. The
operating system drops the lock when the process ends, even on a crash or `kill -9`.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`held` is False
there); not reliable for a pool file on a network drive. A program that writes the pool file
without this module (an editor, a script of your own) isn't stopped.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path

from . import secret_file
from .screen import say

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "pool-lock-v1"

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\n?\Z")

_guard = threading.Lock()
_held: dict[str, list[int]] = {}  # real lock path -> [fd, depth], for nested use


class PoolBusy(RuntimeError):
    """Another `challenge_pool` command has this pool open. The message says what to do."""


def lock_path(pool: str | os.PathLike[str]) -> Path:
    pool = Path(pool)
    return pool.with_name(pool.name + ".lock")


def _key(pool: str | os.PathLike[str]) -> str:
    return os.path.realpath(lock_path(pool))


def held(pool: str | os.PathLike[str]) -> bool:
    """Does this process hold the lock on `pool` right now?"""
    with _guard:
        return _key(pool) in _held


def _holder(fd: int) -> str:
    """Who holds the lock, from the note it wrote, or '' if the note isn't one of ours.
    Read once, capped, and only a strict pattern is ever shown."""
    try:
        raw = os.pread(fd, _NOTE_BYTES + 1, 0)
    except OSError:
        return ""
    try:
        match = _NOTE.fullmatch(raw.decode("ascii")) if len(raw) <= _NOTE_BYTES else None
    except UnicodeDecodeError:
        match = None
    return f" (process {match.group(1)}, started {match.group(2)})" if match else ""


def _take(path: Path) -> int:
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the pool lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and run the command again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the pool lock file", secret=False)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PoolBusy(
                f"another challenge_pool command is using this pool file{_holder(fd)}. "
                "Wait for it to finish, then run this one again: two at once could send "
                "the same hidden test twice or lose tests you just added. Nothing was "
                f"changed. Lock file: {say(str(path), 160)}") from None
        when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        note = f"pid={os.getpid()} since={when}\n".encode("ascii")
        os.ftruncate(fd, 0)
        os.pwrite(fd, note, 0)
    except BaseException:
        os.close(fd)  # closing drops a lock we may have taken
        raise
    return fd


@contextlib.contextmanager
def hold(pool: str | os.PathLike[str]) -> Iterator[None]:
    """Hold the pool's lock for the `with` block. Never waits: raises PoolBusy if another
    process has it. Nested use in the same process is fine (taken once, freed at the end of
    the outermost block)."""
    if fcntl is None:
        yield
        return
    key = _key(pool)
    with _guard:
        entry = _held.get(key)
        if entry is not None:
            entry[1] += 1
        else:
            _held[key] = [_take(lock_path(pool)), 1]
    try:
        yield
    finally:
        with _guard:
            entry = _held[key]
            entry[1] -= 1
            if entry[1] == 0:
                del _held[key]
                os.close(entry[0])  # closing drops the lock; the note is overwritten next time
