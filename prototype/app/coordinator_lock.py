"""One coordinator per ledger (`one-coordinator-v1`, code audit fifty-seventh pass).

Several protections live in the coordinator's memory, not in the ledger: the request limit
and the lock-out after wrong tokens (app/rate_limit.py), the guess slots that hold that
lock-out when many wrong tokens arrive at once, the public counts taken once per window
(app/public_counts.py), the browser refusals, the model files each rig said it has
(`rig-fit-v1`), the clock-step watch, and the timer that releases held re-checks. Each
process has its own copy. So a second coordinator process on the same ledger (uvicorn
`--workers 4`, or a second `uvicorn` started by hand or by a service next to the first)
quietly multiplied them: shown on 0.5.120 with a real uvicorn and `--workers 4`, 200 wrong
operator tokens got 40 checked instead of 10.

So a serving coordinator holds an exclusive lock on `<ledger>.coordinator.lock` from start
to stop, and a second one on the same ledger refuses to start, saying which process holds
it. Operator tools are unaffected (they take the shared lock of app/run_lock.py, as
before). The operating system drops the lock when the process ends, even on a crash or
`kill -9`, so nothing is ever left locked.

Honest limits: advisory `flock`, same machine only (not on Windows, where no lock is taken
and `held` is False; not reliable for a ledger on a network drive). Taken when the server
starts (the ASGI lifespan), so `uvicorn --lifespan off` skips it; operator health shows
whether it is held.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
import time
from pathlib import Path

from . import lock_alias, secret_file
from .screen import say

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "one-coordinator-v1"

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\n?\Z")


class CoordinatorRunning(RuntimeError):
    """Another coordinator already serves this ledger. The message says what to do."""


def lock_path(ledger: str | os.PathLike[str]) -> Path:
    ledger = Path(ledger)
    return ledger.with_name(ledger.name + ".coordinator.lock")


def _holder(fd: int) -> str:
    """Who holds the lock, from the note it wrote, or '' if the note isn't one of ours.
    The file is read at most once, capped, and only a strict pattern is ever shown."""
    try:
        raw = os.pread(fd, _NOTE_BYTES + 1, 0)
    except OSError:
        return ""
    try:
        match = _NOTE.fullmatch(raw.decode("ascii")) if len(raw) <= _NOTE_BYTES else None
    except UnicodeDecodeError:
        match = None
    return f" (process {match.group(1)}, started {match.group(2)})" if match else ""


def _holder_soon(fd: int, wait: float = 1.0) -> str:
    """The holder locks the file first and writes its note just after, so a second process
    that arrives in that gap (two uvicorn workers starting together) reads an empty file.
    Re-read for a short, bounded time; the lock itself never waits."""
    deadline = time.monotonic() + wait
    while not (holder := _holder(fd)) and time.monotonic() < deadline:
        time.sleep(0.05)
    return holder


def _refusal(path: Path, holder: str) -> CoordinatorRunning:
    return CoordinatorRunning(
        f"another coordinator is already running on this ledger{holder}. Run one "
        "coordinator per ledger: stop the other one first, or give this one its own "
        "DATABASE_PATH. With uvicorn, leave out --workers (or use --workers 1): request "
        "limits, lock-outs and the re-check timer live in one process's memory, so more "
        f"processes would multiply them. Lock file: {say(str(path), 160)}")


class CoordinatorLock:
    """The exclusive lock for one serving coordinator. Never waits."""

    def __init__(self, ledger: str | os.PathLike[str],
                 now: float | None = None) -> None:
        # `lock-alias-v1`: a second coordinator on the ledger's other name would get a lock
        # of its own.
        lock_alias.refuse_ledger(ledger)
        self.path = lock_path(ledger)
        self._fd: int | None = None
        if fcntl is None:
            return
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC
                         | _O_NONBLOCK, 0o600)
        except OSError as exc:  # a planted link (ELOOP), a folder, no permission
            raise secret_file.UnsafeFileError(
                f"the coordinator lock file {say(str(self.path), 160)} can't be opened "
                f"({exc.strerror or 'error'}); it must be a plain file of yours, not a "
                "link: remove it and start again") from None
        try:
            # A planted link is refused by O_NOFOLLOW; a pipe, someone else's file, or
            # one others may change is refused here, before it is locked or written.
            secret_file.check_open_file(fd, self.path, "the coordinator lock file",
                                        secret=False)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _refusal(self.path, _holder_soon(fd)) from None
            when = (dt.datetime.now(dt.UTC) if now is None else
                    dt.datetime.fromtimestamp(now, dt.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
            note = f"pid={os.getpid()} since={when}\n".encode("ascii")
            os.ftruncate(fd, 0)
            os.pwrite(fd, note, 0)
        except BaseException:
            os.close(fd)  # closing drops a lock we may have taken
            raise
        self._fd = fd

    @property
    def held(self) -> bool:
        return self._fd is not None

    def describe(self) -> dict[str, object]:
        """For operator health: is this process the one coordinator on its ledger?"""
        if self.held:
            note = "this process holds the lock; a second coordinator on this ledger refuses to start"
        elif fcntl is None:
            note = "no lock on this system (Windows); make sure only one coordinator runs"
        else:
            note = "lock released"
        return {"rule": RULE, "held": self.held, "note": note}

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)  # closing drops the lock; the note stays and is overwritten next time

    def __del__(self) -> None:
        with contextlib.suppress(Exception):  # never raise from a finalizer
            self.release()


def take(ledger: str | os.PathLike[str], now: float | None = None) -> CoordinatorLock:
    return CoordinatorLock(ledger, now)


def not_started() -> dict[str, object]:
    """Operator health while the server's start-up step (the ASGI lifespan) hasn't run."""
    return {"rule": RULE, "held": False,
            "note": "not taken: the server's start-up step didn't run (uvicorn "
                    "--lifespan off?); make sure only one coordinator runs on this ledger"}
