"""A saved file survives a power cut (`durable-v1`, code audit seventy-first pass).

A file is on the disk only when two things are: its bytes and its *name*. The name lives
in the folder, so after creating a file, renaming one, or swapping one in with
`os.replace`, the folder has to be flushed too. Until it is, a power cut (or a kernel
crash) a few seconds after the tool said "done" can bring back the old file, or no file.

Before 0.5.135 only `out_file` and `backup` flushed the folder. Found on 0.5.134 (a recorder
of every name change and flush the code asked for, tests/test_durable.py):

  * `key_rotation rotate` swapped in the new key and its handover history without
    flushing either name: after a power cut the old (rotated-away) key could come back;
  * `secret_file` (worker keys, the pinned coordinator key, the first signing key) never
    flushed the folder of a new or replaced key file;
  * `model_registry pin` and a finished `download`, `challenge_pool`, `meme_gallery add`
    and a second `release sign`, the same;
  * `publish_report add` flushed nothing at all: an index could reach the disk naming a
    period whose files were still empty;
  * the ledger relied on SQLite's built-in `synchronous` level, which some builds set to
    NORMAL (in WAL mode the last commits before a power cut can then be lost).

`flush_folder` is best effort, like `out_file` since 0.5.129: a file system that can't flush
a folder (some network or FAT drives answer EINVAL) has still saved the file, so that is
not turned into an error. Standard library only.
"""
from __future__ import annotations

import os
from pathlib import Path

_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)


def flush_folder(folder: str | os.PathLike[str]) -> None:
    """Ask the system to write `folder`'s list of names to disk (new, renamed or removed
    names in it). No-op where folders can't be opened (Windows) or flushed."""
    if os.name != "posix":
        return
    try:
        fd = os.open(folder, os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def flush_file(path: str | os.PathLike[str]) -> None:
    """Write a file's bytes to disk (for files made by code that doesn't flush, such as
    `shutil.copyfile`). Never follows a link."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | _O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """`os.replace(src, dst)`, then flush `dst`'s folder so the swap itself is on disk.
    The caller has already flushed `src`'s bytes."""
    os.replace(src, dst)
    flush_folder(Path(dst).parent)
