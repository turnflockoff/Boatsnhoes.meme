"""One `publish_report` change at a time on a reports folder (`publish-lock-v1`, code audit
sixty-first pass).

`publish_report add` checks a period against what is already published (no overlap, comes
after the last one, no gap, history unchanged, signed by a key the published key history
allows), then writes the period's folder and the index. `publish_report keys` checks the
published periods against a new key history, then writes it. Before 0.5.125 nothing stopped
two of them running at once. Shown on 0.5.124 with real processes (docs/BUILD-LOG.md):

  * two `add` runs for two different reports covering overlapping periods both checked
    against the same old index, both printed "published", and left a folder that
    `publish_report check` (and so CI) refuses: "overlaps the period before it" and
    "'previous' doesn't name the period before it". Published periods are never replaced,
    so the only way out was deleting a published period by hand;
  * the same `add` run twice at once: both copied into the same staging folder, and the
    second one ended in a Python traceback (`OSError: Directory not empty`) after the other
    had already published;
  * the index was written through one fixed temporary name (`index.json.partial`) shared by
    every run, so one run could swap in the other's half-written index.

So `add` and `keys` hold an exclusive lock on `<folder>.lock` (for the default `reports/`
folder that is `reports.lock` next to it, ignored by git and never published) from their
first check to their last write, and a second one stops at once with a plain message naming
the process that holds it. It never waits and never touches the folder. `check` and
`add --dry-run` only read and don't lock: every file is swapped in whole, so they never see
half a file. The operating system drops the lock when the process ends, even on a crash or
`kill -9`.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`hold` does
nothing there); not reliable for a folder on a network drive. Two people publishing from
two different clones aren't stopped either: that shows up as a merge conflict on
`reports/index.json` in the pull request, and CI's `check` refuses the result.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
from collections.abc import Iterator
from pathlib import Path

from . import secret_file
from .screen import say

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "publish-lock-v1"

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) "
                   r"cmd=(add|keys)\n?\Z")


class PublishBusy(RuntimeError):
    """Another `publish_report` command is changing this folder. The message says what to
    do."""


def lock_path(folder: str | os.PathLike[str]) -> Path:
    folder = Path(folder)
    return folder.with_name(folder.name + ".lock")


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
    return (f" (`publish_report {match.group(3)}`, process {match.group(1)}, "
            f"started {match.group(2)})")


@contextlib.contextmanager
def hold(folder: str | os.PathLike[str], cmd: str) -> Iterator[None]:
    """Hold the folder's lock for the `with` block. Never waits: raises PublishBusy if
    another process has it. `cmd` ("add" or "keys") goes in the note for the other one."""
    if cmd not in ("add", "keys"):
        raise ValueError("cmd must be 'add' or 'keys'")
    if fcntl is None:
        yield
        return
    path = lock_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the publish lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and run the command again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the publish lock file", secret=False)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PublishBusy(
                f"another publish_report command is changing this reports folder"
                f"{_holder(fd)}. Wait for it to finish, then run this one again: two at "
                "once could publish overlapping periods that can never be taken back. "
                f"Nothing was changed. Lock file: {say(str(path), 160)}") from None
        when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"pid={os.getpid()} since={when} cmd={cmd}\n".encode("ascii"), 0)
        yield
    finally:
        os.close(fd)  # closing drops the lock; the note is overwritten next time
