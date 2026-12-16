"""One `release sign` at a time on a release's signature file (`release-lock-v1`, code audit
sixty-fourth pass).

`release sign` reads `release.sigs.json`, adds one signature, and writes the whole file
back. Before 0.5.128 nothing stopped two signers overlapping on the same machine (a shared
signing box, or one person signing a rehearsal with two keys in two terminals). Shown on
0.5.127 with real processes (docs/BUILD-LOG.md):

  * alice had signed; bob and carol then signed at once. Both terminals printed "Signed",
    but the file kept only alice and bob: carol's signature was gone, with nothing to say
    so. A 2-of-3 release can then look one signature short, or carol can believe she
    signed a release that doesn't carry her name;
  * the first two signers at once (no signature file yet): one printed "Signed", the other
    crashed with a raw Python traceback (`FileExistsError`).

So `sign` now does the harmless part first (checks the name and the release, loads the key,
makes the signature) without the lock, and only then takes an exclusive lock on
`<signature file>.lock` (`release.sigs.json.lock`, ignored by git). Holding it, it reads
the signature file, checks it still belongs to this release and that this signer or key
hasn't signed yet, and writes. The lock is held for milliseconds, so a second signer waits
for it (up to `WAIT_SECONDS`); if it's still held after that, it stops with a plain message
naming the process and changes nothing. `verify` doesn't lock: the file is always swapped
in whole, so it never sees half a file. The operating system drops the lock when the
process ends, even on a crash or `kill -9`.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`hold` does nothing
there); not reliable for a folder on a network drive. Signers who sign on their own
machines and merge the file through git aren't covered: that shows up as a merge conflict.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from . import secret_file
from .screen import say

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "release-lock-v1"
WAIT_SECONDS = 10.0
_STEP = 0.05

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) cmd=sign\n?\Z")


class ReleaseBusy(RuntimeError):
    """Another `release sign` kept the signature file's lock too long. The message says
    what to do."""


def lock_path(sigs: str | os.PathLike[str]) -> Path:
    sigs = Path(sigs)
    return sigs.with_name(sigs.name + ".lock")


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
    if not match:
        return ""
    return f" (`release sign`, process {match.group(1)}, started {match.group(2)})"


@contextlib.contextmanager
def hold(sigs: str | os.PathLike[str], wait: float | None = None,
         sleep: Callable[[float], None] = time.sleep) -> Iterator[None]:
    """Hold the signature file's lock for the `with` block. Waits up to `wait` seconds
    (default `WAIT_SECONDS`) for another signer to finish, then raises ReleaseBusy."""
    wait = WAIT_SECONDS if wait is None else wait
    if not 0 <= wait <= 60:
        raise ValueError("wait must be 0-60 seconds")
    if fcntl is None:
        yield
        return
    path = lock_path(sigs)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the signature lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and run the command again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the signature lock file", secret=False)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ReleaseBusy(
                        f"another release sign is changing this signature file"
                        f"{_holder(fd)} and hasn't finished after {wait:g} seconds. Check "
                        "it isn't stuck, then sign again: two at once can drop a "
                        f"signature. Nothing was changed. Lock file: {say(str(path), 160)}"
                    ) from None
                sleep(_STEP)
        when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"pid={os.getpid()} since={when} cmd=sign\n".encode("ascii"), 0)
        yield
    finally:
        os.close(fd)  # closing drops the lock; the note is overwritten next time
