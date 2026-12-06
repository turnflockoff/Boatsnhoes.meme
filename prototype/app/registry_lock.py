"""One `model_registry pin` change at a time on a model registry (`registry-lock-v1`, code
audit sixty-second pass).

`model_registry pin` reads the registry, hashes the model file (seconds for a 400 MB file,
much longer for a bigger one), then writes the whole registry back. Before 0.5.126 nothing
stopped two pins overlapping. Shown on 0.5.125 with real processes (docs/BUILD-LOG.md):

  * two pins of two different models at once both printed "pinned", but the one that wrote
    last put back the registry it read before the other's pin, so the other model was
    unpinned again. Jobs for it are then refused ("not pinned") with nothing to say why;
  * two pins of the same model with two different files, neither with `--replace`, both
    printed "pinned". The later write silently replaced the earlier pin, which is exactly
    what `--replace` exists to stop, and one terminal showed a sha256 that isn't the pinned
    one. Hidden-test answers are tied to the pinned file (0.5.96), so making them from the
    file that terminal named would waste them all.

So `pin` now hashes first, without the lock and without changing anything, and only then
takes an exclusive lock on `<registry>.lock` (`models/registry.json.lock`, ignored by git).
Holding it, it reads the registry again, checks again (model known, no different pin
without `--replace`) and writes. The lock is held for milliseconds, so a second pin waits
for it (up to `WAIT_SECONDS`) instead of making you hash a big file again; if it's still
held after that, it stops with a plain message naming the process and changes nothing.
Readers (`list`, `verify`, the coordinator, `challenge_pool`) don't lock: the registry is
always swapped in whole, so they never see half a file. The operating system drops the lock
when the process ends, even on a crash or `kill -9`.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`hold` does nothing
there); not reliable for a registry on a network drive. An editor or a script of your own
that writes the registry isn't stopped.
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

RULE = "registry-lock-v1"
WAIT_SECONDS = 10.0
_STEP = 0.05

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) cmd=pin\n?\Z")


class RegistryBusy(RuntimeError):
    """Another `model_registry pin` kept the registry's lock too long. The message says
    what to do."""


def lock_path(registry: str | os.PathLike[str]) -> Path:
    registry = Path(registry)
    return registry.with_name(registry.name + ".lock")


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
    return f" (`model_registry pin`, process {match.group(1)}, started {match.group(2)})"


@contextlib.contextmanager
def hold(registry: str | os.PathLike[str], wait: float | None = None,
         sleep: Callable[[float], None] = time.sleep) -> Iterator[None]:
    """Hold the registry's lock for the `with` block. Waits up to `wait` seconds
    (default `WAIT_SECONDS`) for another pin to finish, then raises RegistryBusy."""
    wait = WAIT_SECONDS if wait is None else wait
    if not 0 <= wait <= 60:
        raise ValueError("wait must be 0-60 seconds")
    if fcntl is None:
        yield
        return
    path = lock_path(registry)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the registry lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and run the command again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the registry lock file", secret=False)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RegistryBusy(
                        f"another model_registry pin is changing this registry"
                        f"{_holder(fd)} and hasn't finished after {wait:g} seconds. Check "
                        "it isn't stuck, then run this one again: two at once can undo a "
                        f"pin. Nothing was changed. Lock file: {say(str(path), 160)}"
                    ) from None
                sleep(_STEP)
        when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"pid={os.getpid()} since={when} cmd=pin\n".encode("ascii"), 0)
        yield
    finally:
        os.close(fd)  # closing drops the lock; the note is overwritten next time
