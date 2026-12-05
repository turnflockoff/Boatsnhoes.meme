"""Write a result file that must not exist yet, whole or not at all (`report-out-v1`, code
audit sixty-fifth pass).

Before 0.5.129 `python -m app.rewards report --out <file>` wrote with a plain
`Path.write_text`. Shown on 0.5.128 with real runs (docs/BUILD-LOG.md):

  * the same `--out` name for period 2 silently replaced period 1's *signed* report
    (exit 0, "wrote ...");
  * an `--out` that was a link wrote the report into the file it pointed at;
  * a folder that didn't exist crashed with a traceback *after* the ledger had already
    recorded the period as signed, so the signature was made, recorded and lost;
  * `--out` naming the ledger itself replaced the whole ledger with JSON.

The rules here:

  * `check_new` runs before anything is built or signed: the name must not exist in any
    form (file, folder, link, even a dangling link) and its folder must exist. A refusal
    changes nothing.
  * `stage` writes the whole file under a temporary name of its own in the same folder
    (`.<name>.<random>.partial`), flushes it to disk and makes it readable by others
    (0644: reward reports are published).
  * `place` gives the staged file its real name with a hard link, which never replaces an
    existing name: if a file appeared since `check_new` it is kept and this one dropped.
    On a folder without hard links (a FAT-formatted USB stick, say) it falls back to
    creating the name exclusively (`O_EXCL`, no links followed) and copying the bytes in;
    a power cut in that one case can leave a short file, which `rewards verify` refuses.
  * `discard` removes a staged file; safe to call twice.

Since 0.5.130 (`out-file-v2`, code audit sixty-sixth pass) the checkers' `--out` uses it
too: `site_check`, `a11y_check`, `deps_check`, `vuln_check`, `workflow_check` and
`ledger_copy compare` call `check_new(..., CHECKED_NOTHING)` before they check anything and
`write_new` at the end. Before, the site and accessibility checkers replaced or wrote
through whatever had the name (shown: a stand-in ledger), a missing folder crashed after
the whole check, `compare` shared one `<out>.partial` name between runs, and the other
three left a short file behind on a write error. This module imports only the standard
library and `screen`: the live site check runs on GitHub with no packages installed.

Since 0.5.131 (`backup-make-v2`, code audit sixty-seventh pass) `backup make` gives its
snapshot its real name through `place` too, with `mode=0o600` (a backup holds every secret
the ledger holds) for the no-hard-link fallback, which now copies in chunks instead of
reading the whole file into memory.

Honest limits: this guards against mistakes and races on one machine, not against someone
who can already write to the folder (they could edit the report afterwards anyway; the
signature is what protects it).
"""
from __future__ import annotations

import errno
import os
import tempfile
from pathlib import Path

# `screen` only, not `worker_guard` (httpx): the site checker runs in CI with no packages
# installed (`.github/workflows/site-check.yml`) and writes its --out through here.
from .screen import say

PUBLIC_MODE = 0o644
PARTIAL_SUFFIX = ".partial"


class OutFileError(ValueError):
    """A plain-language reason the file was not written."""


SIGNED_NOTHING = "Nothing was signed or changed."
CHECKED_NOTHING = "Nothing was checked or written."


def check_new(path: Path, nothing: str = SIGNED_NOTHING) -> Path:
    """Refuse a name that exists in any form, or whose folder doesn't exist.

    `nothing` ends the message: what the refusal left undone (a report tool says nothing
    was signed; a checker, called before it checks, says nothing was checked)."""
    path = Path(path)
    if os.path.lexists(path):
        kind = ("a link" if path.is_symlink() else "a folder" if path.is_dir()
                else "a file")
        raise OutFileError(f"{say(str(path))} already exists ({kind}); pick another --out "
                           f"name or move the old one away. {nothing}")
    folder = path.parent
    if not folder.is_dir():
        raise OutFileError(f"folder {say(str(folder))} does not exist; make it first or "
                           f"pick another --out. {nothing}")
    return path


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _fsync_folder(folder: Path) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def stage(path: Path, data: bytes) -> Path:
    """Write `data` in full under a temporary name next to `path`, flushed to disk."""
    path = Path(path)
    try:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                   suffix=PARTIAL_SUFFIX)
    except OSError as exc:
        raise OutFileError(f"can't write in {say(str(path.parent))}: {exc.strerror}") from exc
    try:
        try:
            _write_all(fd, data)
            if hasattr(os, "fchmod"):  # mkstemp makes it owner-only
                os.fchmod(fd, PUBLIC_MODE)
            os.fsync(fd)
        finally:
            os.close(fd)
    except BaseException as exc:
        Path(tmp).unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise OutFileError(f"couldn't write {say(str(path))}: "
                               f"{exc.strerror or exc}") from exc
        raise
    return Path(tmp)


def _appeared(path: Path, what: str = "the report") -> OutFileError:
    return OutFileError(f"{say(str(path))} appeared while {what} was being made "
                        "(another program saved a file there); it was kept as it is")


def place(staged: Path, path: Path, *, mode: int = PUBLIC_MODE,
          what: str = "the report") -> None:
    """Give the staged file its real name without ever replacing an existing one.

    `mode` only matters for the no-hard-link fallback (a hard link keeps the staged file's
    own mode); `backup make` passes 0600 (`backup-make-v2`). `what` names the file in the
    "appeared" message."""
    path = Path(path)
    try:
        try:
            os.link(staged, path, follow_symlinks=False)
        except FileExistsError:
            raise _appeared(path, what) from None
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK,
                                 errno.ENOSYS, errno.EXDEV):
                raise OutFileError(f"couldn't write {say(str(path))}: "
                                   f"{exc.strerror or exc}") from exc
            _copy_exclusive(staged, path, mode, what)
        _fsync_folder(path.parent)
    finally:
        discard(staged)


def _copy_exclusive(staged: Path, path: Path, mode: int = PUBLIC_MODE,
                    what: str = "the report") -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, mode)
    except FileExistsError:
        raise _appeared(path, what) from None
    except OSError as exc:
        raise OutFileError(f"couldn't write {say(str(path))}: {exc.strerror or exc}") from exc
    try:
        try:
            # Read through an open file in chunks: a backup can be as big as the ledger.
            with open(staged, "rb") as src:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    _write_all(fd, chunk)
            if hasattr(os, "fchmod"):  # whatever the umask
                os.fchmod(fd, mode)
            os.fsync(fd)
        finally:
            os.close(fd)
    except BaseException as exc:
        path.unlink(missing_ok=True)  # ours: made with O_EXCL a moment ago
        if isinstance(exc, OSError):
            raise OutFileError(f"couldn't write {say(str(path))}: "
                               f"{exc.strerror or exc}") from exc
        raise


def write_new(path: Path, data: bytes) -> None:
    """`stage` then `place`: the whole of `data` under `path`, never replacing anything.

    For the checkers' `--out` (`out-file-v2`), which have nothing to record between the two
    steps. Raises OutFileError (nothing left behind) or leaves the complete file."""
    place(stage(path, data), path)


def discard(staged: Path | None) -> None:
    if staged is not None:
        Path(staged).unlink(missing_ok=True)
