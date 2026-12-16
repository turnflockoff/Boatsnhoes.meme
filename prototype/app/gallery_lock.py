"""One `meme_gallery add` at a time on a Meme Lab gallery (`gallery-lock-v1`, code audit
sixty-third pass).

`meme_gallery add` checks the gallery, checks the new name isn't taken, reads
`assets/memes/gallery.json`, then writes the cleaned picture and the whole list back from
what it read. Before 0.5.127 nothing stopped two of them overlapping (two terminals, or a
script adding a batch of approved memes in parallel). Shown on 0.5.126 with real processes
(docs/BUILD-LOG.md):

  * two adds with two different names both printed "added". The one that wrote last put
    back the list it read before the other's write, so the other picture sat in
    `assets/memes/` unlisted: the gallery check (and so CI) refused the push, and the
    picture was public on GitHub the moment anyone pushed it anyway;
  * two adds with the same name both passed the "already in the gallery folder" check,
    both printed "added" and "gallery check: ok". The second picture was silently
    replaced by the first and its alt text was gone, so the terminal that said "added"
    for it was wrong, and nothing ever said so.

So `add` now reads and cleans the new picture first, without the lock and without
changing anything, and only then takes an exclusive lock on `<site root>/.meme-gallery.lock`
(git-ignored, outside `assets/`, never published). Holding it, it checks the gallery, the
name and the list size, writes, and checks again. The lock is held for well under a second,
so a second `add` waits for it (up to `WAIT_SECONDS`) instead of failing; if it's still
held after that, it stops with a plain message naming the process and changes nothing.
`check` and `inspect` don't lock: both files are swapped in whole, so they never see half a
file. The operating system drops the lock when the process ends, even on a crash or
`kill -9`.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`hold` does nothing
there); not reliable for a folder on a network drive. A picture copied into the folder by
hand, or an editor saving `gallery.json`, isn't stopped (the gallery check in CI still
catches an unlisted or uncleaned picture). Two people adding from two different clones
show up as a merge conflict on `gallery.json`.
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

RULE = "gallery-lock-v1"
LOCK_NAME = ".meme-gallery.lock"
WAIT_SECONDS = 10.0
_STEP = 0.05

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) cmd=add\n?\Z")


class GalleryBusy(RuntimeError):
    """Another `meme_gallery add` kept the gallery's lock too long. The message says what
    to do."""


def lock_path(root: str | os.PathLike[str]) -> Path:
    """The lock file for the site at `root`: at the top of the site, outside `assets/`."""
    return Path(root) / LOCK_NAME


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
    return f" (`meme_gallery add`, process {match.group(1)}, started {match.group(2)})"


@contextlib.contextmanager
def hold(root: str | os.PathLike[str], wait: float | None = None,
         sleep: Callable[[float], None] = time.sleep) -> Iterator[None]:
    """Hold the gallery's lock for the `with` block. Waits up to `wait` seconds (default
    `WAIT_SECONDS`) for another `add` to finish, then raises GalleryBusy."""
    wait = WAIT_SECONDS if wait is None else wait
    if not 0 <= wait <= 60:
        raise ValueError("wait must be 0-60 seconds")
    if fcntl is None:
        yield
        return
    path = lock_path(root)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the gallery lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and run the command again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the gallery lock file", secret=False)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise GalleryBusy(
                        f"another meme_gallery add is changing this gallery{_holder(fd)} "
                        f"and hasn't finished after {wait:g} seconds. Check it isn't "
                        "stuck, then run this one again: two at once can drop a picture "
                        "from the list or replace one. Nothing was changed. Lock file: "
                        f"{say(str(path), 160)}") from None
                sleep(_STEP)
        when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"pid={os.getpid()} since={when} cmd=add\n".encode("ascii"), 0)
        yield
    finally:
        os.close(fd)  # closing drops the lock; the note is overwritten next time
