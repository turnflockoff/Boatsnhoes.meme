"""One worker process per rig key on a machine (`worker-lock-v1`, code audit seventy-sixth
pass).

The worker stops when the queue is empty, so a rig owner naturally starts it again and again:
from cron every minute, a `while true` loop, a systemd timer, or by hand in a second terminal.
An AI job may run for minutes, so the next start often comes while the last one is still busy.
Before 0.5.148 nothing stopped that. Shown on 0.5.147 with a real uvicorn coordinator, the
real worker and a fake llama-cli that logs each run (docs/BUILD-LOG.md): two runs of rig
`rig-a` started together both asked for work with the same key, both were given AI jobs,
and **two llama-cli runs were on card 0 at the same moment**. On a real rig that is two
copies of the model in one card's memory (the second one fails or both crawl and time out),
two leases the coordinator believes are one rig's, and the rig's reported model files
(`rig-fit-v1`) flipping between whatever each run last said.

So the worker holds an exclusive lock on `<key file>.lock` (default
`data/worker-<id>.key.lock`) from before its first request until it exits. A second worker
with the same key file stops at once, before contacting the coordinator, with a plain
message naming the process that holds it, and exit code 2 (cron: "skipped this turn").
It never waits: a queue of waiting workers would all pile onto the card the moment the first
one finished.

The lock file is empty except for a short note (`pid=... since=...`), owner-only, never
followed through a planted link, and refused if others can change it. It is opened
close-on-exec, so llama-cli and other child programs never hold it. The operating system
drops the lock when the worker ends for any reason (crash, `kill -9`), so a crash never
leaves the rig locked out.

Honest limits: advisory `flock`, same machine only; no lock on Windows; not reliable for a
key file on a network drive. Two workers with *different* keys pointed at the same card
(`LLM_VK_DEVICE` the same or unset on both) are stopped by the separate card lock
(`app.card_lock`, `card-lock-v1`, 0.5.149). A copy of the key file under another name is
another lock.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

from . import secret_file
from .screen import say

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "worker-lock-v1"
BUSY_EXIT = 2

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\n?\Z")


class WorkerBusy(RuntimeError):
    """Another worker on this machine is running with this key. The message says what to do."""


def lock_path(key_file: str | os.PathLike[str]) -> Path:
    key_file = Path(key_file)
    return key_file.with_name(key_file.name + ".lock")


def _alive(pid: int) -> bool:
    """Whether a process with this id exists now (signal 0 checks without sending).
    Another user's process answers 'not permitted', which still means it exists."""
    if pid <= 0:  # 0 and below mean process groups to kill(), never one process
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _note_once(fd: int) -> str:
    """The holder's note read once, capped, only a strict pattern, and only if the process
    it names still exists; otherwise ''."""
    try:
        raw = os.pread(fd, _NOTE_BYTES + 1, 0)
    except OSError:
        return ""
    try:
        match = _NOTE.fullmatch(raw.decode("ascii")) if len(raw) <= _NOTE_BYTES else None
    except UnicodeDecodeError:
        match = None
    if not match or not _alive(int(match.group(1))):
        return ""
    return f" (process {match.group(1)}, started {match.group(2)})"


# How long a refused run re-reads the note (`holder-note-v1`, 0.5.151). The winner locks
# first and writes its note just after, so a run refused in that gap finds an empty file, or
# the note of the last run, which has ended. Seen in CI on 0.5.150: a refused worker named
# nobody. The lock itself never waits; only this message does, for at most this long.
NOTE_WAIT = 1.0


def holder(fd: int) -> str:
    """Who holds the lock, from the note it wrote: ' (process N, started T)', or '' if there
    is no current note of ours after a short, bounded wait. A note naming a process that no
    longer exists is left over from an earlier run and is never shown."""
    deadline = time.monotonic() + NOTE_WAIT
    while not (found := _note_once(fd)) and time.monotonic() < deadline:
        time.sleep(0.05)
    return found


_holder = holder  # older name


def open_lock_file(path: Path, what: str) -> int:
    """Open (or create, 0600) a lock file the safe way and return it: never through a
    planted link, never blocking on a pipe, close-on-exec, and refused if it isn't a plain
    file of ours or others can change it. Shared with `app.card_lock`."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"{what} {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and start the worker again") from None
    try:
        secret_file.check_open_file(fd, path, what, secret=False)
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_note(fd: int) -> None:
    """Write this process's `pid=... since=...` note into a lock it holds exclusively."""
    when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"pid={os.getpid()} since={when}\n".encode("ascii"), 0)


def take(key_file: str | os.PathLike[str]) -> int | None:
    """Lock this rig's key file for this process and return the open lock (pass it to
    `release`), or None where there are no advisory locks (Windows). Never waits.
    Raises WorkerBusy if another process holds it, secret_file.UnsafeFileError for a lock
    file that is a link, a pipe, someone else's or changeable by others."""
    if fcntl is None:
        return None
    path = lock_path(key_file)
    # The key's folder is created owner-only on the first run anyway (save_key); the lock
    # comes first now, so it makes the folder the same way and checks an existing one.
    secret_file.make_private_folder(path.parent, "the worker key folder")
    fd = open_lock_file(path, "the worker lock file")
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WorkerBusy(
                f"another worker with this key is already running on this machine"
                f"{holder(fd)}. Nothing was done; this run is skipped. Two at once would "
                "put two AI jobs on the same card. If you start the worker from cron or a "
                "loop, this is normal while the last run is still busy. Lock file: "
                f"{say(str(path), 160)} ({RULE})") from None
        write_note(fd)
    except BaseException:
        os.close(fd)  # closing drops a lock we may have taken
        raise
    return fd


def release(fd: int | None) -> None:
    """Drop the lock (closing the file drops it; the note is overwritten next time)."""
    if fd is not None:
        os.close(fd)


@contextlib.contextmanager
def hold(key_file: str | os.PathLike[str]) -> Iterator[None]:
    """Hold this rig's lock for the `with` block; see `take`."""
    fd = take(key_file)
    try:
        yield
    finally:
        release(fd)
