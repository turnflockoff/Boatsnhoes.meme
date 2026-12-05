"""One key rotation at a time, and never while a coordinator serves with that key
(`key-lock-v1`, code audit fifty-ninth pass).

`python -m app.key_rotation rotate` reads the handover history and the current key, writes
a new key to `<key>.next`, writes the history back with one more handover, and swaps the
new key in. The README said "stop the coordinator first", but nothing checked it, and
nothing stopped two `rotate` runs at once. Shown on 0.5.122 (docs/BUILD-LOG.md):

  * with a real uvicorn coordinator serving, `rotate` printed "rotated K0 -> K1" and exit 0,
    while the coordinator kept serving K0 with no handover and kept signing new jobs with
    K0, the key the rotation had just retired (perhaps because it was stolen), until
    someone restarted it;
  * two `rotate` runs overlapping (one slow to write its history): both printed "rotated";
    the second read the history before the first wrote it and the key after the first
    swapped it in, so it wrote a history holding only its own handover. Handover #1 was
    gone, the first private key with it, and every rig pinned to the first key had no
    signed chain to follow;
  * in another overlap the first printed "rotated K0 -> K1" (and K1's public key, to give
    rigs by hand) while the key file ended up as the second run's key, and the second
    crashed with a traceback (`FileNotFoundError`), because both used `<history>.tmp`.

So, with one lock file per signing key, `<key>.lock`:

  * a serving coordinator holds a SHARED lock from start to stop (several coordinators on
    one key, as some test setups have, still start);
  * `rotate` holds an EXCLUSIVE lock for its whole run, so it refuses while any coordinator
    serves with the key, or while another `rotate` runs, saying which, and changes nothing;
  * a coordinator that starts while a rotation is running refuses to start; one whose key
    changed between loading it and taking the lock (a rotation ran in between) refuses too.

Never waits. The operating system drops the lock when the process ends, even on a crash or
`kill -9`. The lock file is owner-only, never a planted link, and only a note that looks
exactly like `pid=123 since=... role=coordinator` is ever printed.

Honest limits: advisory `flock`, same machine only. No lock on Windows (`held` is False);
not reliable for a key on a network drive; `uvicorn --lifespan off` skips the coordinator's
side. A tool that reads the key without this module (`rewards report --sign` from the
command line, a script of your own) isn't stopped, and replacing the key file by hand
isn't either.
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
from .signing import SigningKeyError

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks
    fcntl = None  # type: ignore[assignment]

RULE = "key-lock-v1"
ROLE_COORDINATOR, ROLE_ROTATE = "coordinator", "rotate"

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_NOTE_BYTES = 200
_NOTE = re.compile(r"pid=(\d{1,10}) since=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) "
                   r"role=(coordinator|rotate)\n?\Z")


class KeyBusy(SigningKeyError):
    """The signing key is in use (a coordinator serves with it, or a rotation runs).
    The message says what to do."""


def lock_path(key_path: str | os.PathLike[str]) -> Path:
    key_path = Path(key_path)
    return key_path.with_name(key_path.name + ".lock")


def _holder(fd: int) -> tuple[str, str]:
    """(role, ' (process N, started T)') from the note, or ('', '') if it isn't one of ours.
    Read once, capped, and only the strict pattern is ever shown."""
    try:
        raw = os.pread(fd, _NOTE_BYTES + 1, 0)
    except OSError:
        return "", ""
    try:
        match = _NOTE.fullmatch(raw.decode("ascii")) if len(raw) <= _NOTE_BYTES else None
    except UnicodeDecodeError:
        match = None
    if not match:
        return "", ""
    return match.group(3), f" (process {match.group(1)}, started {match.group(2)})"


def _busy_for_rotate(path: Path, fd: int) -> KeyBusy:
    role, who = _holder(fd)
    tail = f" Nothing was changed. Lock file: {say(str(path), 160)}"
    if role == ROLE_ROTATE:
        return KeyBusy(f"another key rotation is running on this signing key{who}. Wait for "
                       "it to finish and check `python -m app.key_rotation show`: two at once "
                       "can lose a handover, and rigs pinned to the old key would then have "
                       "no signed chain to follow." + tail)
    return KeyBusy(f"a coordinator is running with this signing key{who}. Stop it first, "
                   "then rotate, then start it again: a running coordinator keeps the old "
                   "key in memory and would go on serving it and signing jobs with it after "
                   "the rotation retired it." + tail)


def _busy_for_coordinator(path: Path, fd: int) -> KeyBusy:
    _, who = _holder(fd)
    return KeyBusy(f"a key rotation is running on this signing key{who}. Wait for it to "
                   "finish, then start the coordinator again (it will load the new key). "
                   f"Lock file: {say(str(path), 160)}")


def _open(path: Path) -> int:
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
                     0o600)
    except OSError as exc:  # a planted link (ELOOP), a folder, no permission
        raise secret_file.UnsafeFileError(
            f"the signing key lock file {say(str(path), 160)} can't be opened "
            f"({exc.strerror or 'error'}); it must be a plain file of yours, not a link: "
            "remove it and try again") from None
    try:
        # A pipe, someone else's file, or one others may change is refused before it is
        # locked or written.
        secret_file.check_open_file(fd, path, "the signing key lock file", secret=False)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _note(fd: int, role: str) -> None:
    when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"pid={os.getpid()} since={when} role={role}\n".encode("ascii"), 0)


class ServingLock:
    """The shared lock a serving coordinator holds on its signing key. Never waits."""

    def __init__(self, key_path: str | os.PathLike[str]) -> None:
        self.path = lock_path(key_path)
        self._fd: int | None = None
        if fcntl is None:
            return
        fd = _open(self.path)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _busy_for_coordinator(self.path, fd) from None
            _note(fd, ROLE_COORDINATOR)
        except BaseException:
            os.close(fd)  # closing drops a lock we may have taken
            raise
        self._fd = fd

    @property
    def held(self) -> bool:
        return self._fd is not None

    def describe(self) -> dict[str, object]:
        """For operator health: is a rotation kept out while this coordinator runs?"""
        if self.held:
            note = ("held: `key_rotation rotate` refuses while this coordinator runs; stop "
                    "it, rotate, start it again")
        elif fcntl is None:
            note = "no lock on this system (Windows); stop the coordinator before rotating"
        else:
            note = "lock released"
        return {"rule": RULE, "held": self.held, "note": note}

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)  # closing drops the lock

    def __del__(self) -> None:
        with contextlib.suppress(Exception):  # never raise from a finalizer
            self.release()


def serving(key_path: str | os.PathLike[str]) -> ServingLock:
    return ServingLock(key_path)


def not_started() -> dict[str, object]:
    """Operator health while the server's start-up step (the ASGI lifespan) hasn't run."""
    return {"rule": RULE, "held": False,
            "note": "not taken: the server's start-up step didn't run (uvicorn "
                    "--lifespan off?); stop the coordinator before rotating its key"}


@contextlib.contextmanager
def rotating(key_path: str | os.PathLike[str]) -> Iterator[None]:
    """Hold the key's exclusive lock for the `with` block. Never waits: raises KeyBusy if a
    coordinator serves with this key or another rotation runs."""
    if fcntl is None:
        yield
        return
    path = lock_path(key_path)
    fd = _open(path)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _busy_for_rotate(path, fd) from None
        _note(fd, ROLE_ROTATE)
        yield
    finally:
        os.close(fd)  # closing drops the lock
