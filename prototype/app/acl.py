"""Extra access lists (POSIX ACLs) (`acl-v1`, code audit seventy-fifth pass).

Three checks ask "can another account on this machine change (or read) this file?":
`.env` (env-file-v1), the llama-cli program and model file (run-files-v1) and the worker's
own Python code (code-files-v1). All three looked only at the nine `rwxrwxrwx` bits, and
forgave the group bits when the group holds nobody but the owner (Debian and Ubuntu give
each account a private group like that).

Linux has a second way to hand out access: an access list on the file (`setfacl -m
u:someone:rw file`). `ls -l` shows it only as a `+` after the bits. Once a file has one,
the group bits stop meaning "the group" and become the list's *mask*: the most any named
account or group on the list can get. Found on 0.5.138, with real accounts (`rigowner` runs
the rig, `nobody` is the stranger, private group `rigowner`):

  * `setfacl -m u:nobody:rwx` on the llama-cli folder, `u:nobody:rw` on the model file and
    on `.env`: `nobody` put a file in the llama-cli folder, changed the model file and
    added `OPERATOR_TOKEN=x` to `.env`. All three checks said "no problems", because the
    only bits that changed were the group bits of a private group.

The list is stored in the extended attribute `system.posix_acl_access` (and a folder's
list for *new* files in `system.posix_acl_default`). This module reads and decodes those
bytes; env_file and code_files decide who counts as "another account".

Format (Linux, little-endian): a 4-byte version (2), then 8-byte entries of
tag (2 bytes), permission (2 bytes, r=4 w=2 x=1) and id (4 bytes, uid or gid).

Standard library only. Honest limits: Linux POSIX ACLs only. NFSv4 access lists
(`system.nfs4_acl`, some network drives), macOS (`chmod +a`) and Windows keep their own and
are not read here.
"""
from __future__ import annotations

import errno
import os
import struct
from typing import NamedTuple

RULE = "acl-v1"

ACCESS = "system.posix_acl_access"
DEFAULT = "system.posix_acl_default"

USER_OBJ = 0x01  # the file's owner (the "user" bits)
USER = 0x02      # a named account
GROUP_OBJ = 0x04  # the file's group
GROUP = 0x08     # a named group
MASK = 0x10      # the most any named entry or the file's group can get
OTHER = 0x20     # everyone else (the "other" bits)

READ, WRITE, EXECUTE = 4, 2, 1

_VERSION = 2
_HEADER = struct.Struct("<I")
_ENTRY = struct.Struct("<HHI")
# Far more entries than any real list (the kernel's own limit is lower on ext4).
MAX_ENTRIES = 8192

# "This file has no list" or "this file system doesn't keep lists": nothing extra granted.
_NONE = frozenset(e for e in (getattr(errno, "ENODATA", None), getattr(errno, "ENOATTR", None),
                              errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS) if e is not None)


class Entry(NamedTuple):
    tag: int
    perm: int
    ident: int


class AclError(ValueError):
    """The list's bytes don't decode; callers treat it as "others may have access"."""


def parse(raw: bytes) -> list[Entry]:
    if len(raw) < _HEADER.size or (len(raw) - _HEADER.size) % _ENTRY.size:
        raise AclError(f"access list is {len(raw)} bytes, not a header and whole entries")
    (version,) = _HEADER.unpack_from(raw, 0)
    if version != _VERSION:
        raise AclError(f"access list version {version}, expected {_VERSION}")
    count = (len(raw) - _HEADER.size) // _ENTRY.size
    if count > MAX_ENTRIES:
        raise AclError(f"access list has {count} entries")
    return [Entry(*_ENTRY.unpack_from(raw, _HEADER.size + i * _ENTRY.size))
            for i in range(count)]


def read(where: str | os.PathLike[str] | int, name: str = ACCESS) -> list[Entry] | None:
    """The list stored on `where` (a path, links followed, or an open file descriptor), or
    None when it has none or the system keeps none. Other errors are raised (OSError, or
    AclError for bytes that don't decode)."""
    getxattr = getattr(os, "getxattr", None)
    if getxattr is None:  # not Linux
        return None
    try:
        raw = getxattr(where, name)
    except OSError as exc:
        if exc.errno in _NONE:
            return None
        raise
    return parse(raw)


def granted(entries: list[Entry], perm: int, *, default: bool = False) -> list[Entry]:
    """Entries that really give `perm` (READ or WRITE) to someone, after the mask.

    For an access list only the named entries (USER, GROUP) are returned: the owner's,
    group's and others' entries are already the file's mode bits. For a folder's default
    list (what new files inside will get), GROUP_OBJ and OTHER are returned too, since the
    new file's mode comes from the list instead of the umask."""
    mask = next((e.perm for e in entries if e.tag == MASK), READ | WRITE | EXECUTE)
    found = []
    for entry in entries:
        if entry.tag in (USER, GROUP) or (default and entry.tag == GROUP_OBJ):
            if entry.perm & mask & perm:
                found.append(entry)
        elif default and entry.tag == OTHER and entry.perm & perm:
            found.append(entry)
    return found
