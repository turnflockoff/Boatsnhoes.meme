"""Who else can read or change `.env` (`env-file-v1`, code audit seventy-second pass).

`.env` is where the Quick start puts `OPERATOR_TOKEN` (and where `SUBMITTER_TOKEN` and a
rig's `BNH_ENROLLMENT_CODE` go), and every protection the coordinator has is switched by a
line in it. The eighth pass (`secret-file-v1`) made the ledger and the key files
owner-only, but `.env` itself was never checked. Found on 0.5.135, with a real second
account (`nobody`) on the machine (tests/test_env_file.py replays each one):

  * the Quick start (`cp .env.example .env`, then `echo OPERATOR_TOKEN=... >> .env`) makes
    the file 0644 under the usual umask: the other account printed the operator token,
    which opens every operator route (hidden tests and their answers, enrollment codes,
    the pause button). The coordinator started without a word;
  * a `.env` other users can change (0666, or a group-writable one): the other account
    rewrote `TIEBREAK=false` and every `AUDIT_RATE*` to 0, and the next start switched
    off re-checks and tie-breakers, again without a word;
  * python-dotenv's `find_dotenv` looks for `.env` in the code's folder and then in every
    folder above it. With no `prototype/.env`, a `.env` the other account dropped in a
    shared folder above the clone was loaded as the coordinator's own settings (the same
    four lines). On a rig, the same trick can set `BNH_COORDINATOR_KEY` to a stranger's key.

The rules, checked on the file python-dotenv found, opened once and never blocking:

  1. it is a regular file (not a pipe or a device);
  2. it belongs to this user (or root): a file another account made is refused, because
     that account can rewrite every setting;
  3. nobody else can change it (no group or other write bit): else `chmod 600 <file>`;
  4. if it holds a token or code (OPERATOR_TOKEN, SUBMITTER_TOKEN, BNH_ENROLLMENT_CODE, or
     an unknown name that looks secret), nobody else can read it either: else
     `chmod 600 <file>` *and* a new token or code, because others may already have it;
  5. the folder holding it (and, for a link, the folder of the real file) belongs to this
     user or root, and others can't add or swap files in it, unless it has the sticky bit
     (like /tmp), where they can't remove or rename a file that isn't theirs.

"Others" means other accounts. Group bits count only when the group has someone else in
it: Debian and Ubuntu give each user a private group of their own and a umask of 002, so a
clone there is 0775 and a new `.env` 0664, and that group holds nobody but the owner.

Messages name settings, never values. Standard library only.

Honest limits: this guards against *other accounts* on the same machine and against an
easy mistake in the Quick start; anyone who is root or runs as the same user can still read
and change everything. python-dotenv has already loaded the file when this check runs, so
the check stops the start; it does not un-read anything. Windows keeps permissions
differently; there only rule 1 applies.
"""
from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import acl

RULE = "env-file-v1"

# Far more than any real settings file (.env.example is about 11 KB).
MAX_ENV_BYTES = 1024 * 1024

_POSIX = os.name == "posix"
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


@dataclass
class EnvFile:
    text: str | None = None
    errors: list[str] = field(default_factory=list)
    info: os.stat_result | None = None


def _shown(path: Path | str) -> str:
    """A path as it may be shown: printable ASCII only, cut short."""
    clean = "".join(ch if " " <= ch <= "~" else "?" for ch in str(path))
    return clean if len(clean) <= 160 else clean[:160] + "..."


def _ours(info: os.stat_result) -> bool:
    return info.st_uid in (os.geteuid(), 0)


def _private_group(gid: int, uid: int) -> bool:
    """True when nobody but account `uid` is in group `gid` (a "user private group")."""
    try:
        import grp
        import pwd
        group = grp.getgrgid(gid)
        owner = pwd.getpwuid(uid)
        everyone = pwd.getpwall()
    except (ImportError, KeyError, OSError):
        return False
    if any(member != owner.pw_name for member in group.gr_mem):
        return False
    return not any(acct.pw_gid == gid and acct.pw_uid != uid for acct in everyone)


def _others(info: os.stat_result, bits: int, where: str | os.PathLike[str] | int) -> int:
    """The `bits` (0o222 write, 0o444 read) other accounts have on this file or folder.
    `where` (its path, or an open descriptor) is where an access list is read from."""
    group = bits & 0o070
    mask = bits & 0o007
    if not _private_group(info.st_gid, info.st_uid):
        mask |= group
    found = info.st_mode & mask
    # acl-v1: with an access list, the group bits are its mask, the most any account named
    # on the list can get. They are only worth reading when they hold the bits asked about.
    if not found and info.st_mode & group:
        perm = acl.READ if bits & 0o444 else acl.WRITE
        if acl_others(where, info, perm, _private_group):
            found = info.st_mode & group
    return found


def acl_others(where: str | os.PathLike[str] | int, info: os.stat_result, perm: int,
               private_group: Callable[[int, int], bool], *, default: bool = False) -> bool:
    """True when the access list on `where` (`default`: the list a folder gives new files)
    gives `perm` (acl.READ or acl.WRITE) to an account other than the owner, this user or
    root, or to a group with someone else in it (acl-v1). A list that can't be read or
    decoded counts as True: the fix the callers print (chmod go-w) works either way."""
    try:
        entries = acl.read(where, acl.DEFAULT if default else acl.ACCESS)
    except (OSError, acl.AclError):
        return True
    if not entries:
        return False
    me = os.geteuid()
    for entry in acl.granted(entries, perm, default=default):
        if entry.tag == acl.USER and entry.ident not in (info.st_uid, me, 0):
            return True
        if entry.tag == acl.GROUP and not (private_group(entry.ident, info.st_uid)
                                           or private_group(entry.ident, me)):
            return True
        if entry.tag == acl.GROUP_OBJ:  # default list: the new file's group
            gid = info.st_gid if info.st_mode & stat.S_ISGID else os.getegid()
            if not (private_group(gid, info.st_uid) or private_group(gid, me)):
                return True
        if entry.tag == acl.OTHER:
            return True
    return False


def read(path: str | os.PathLike[str]) -> EnvFile:
    """Open `.env` once (never blocking), check rules 1-3 and 5 on that open file, and read
    it. OSError and UnicodeDecodeError are left to the caller (a missing or unreadable file
    is something python-dotenv would quietly skip too)."""
    path = Path(path)
    found = EnvFile()
    fd = os.open(path, os.O_RDONLY | _O_NONBLOCK | _O_CLOEXEC)
    try:
        info = os.fstat(fd)
        found.info = info
        if not stat.S_ISREG(info.st_mode):
            found.errors.append(f".env ({_shown(path)}) is not a regular file; make it a "
                                "plain text file")
            return found
        if info.st_size > MAX_ENV_BYTES:
            found.errors.append(f".env ({_shown(path)}) is {info.st_size} bytes, too big "
                                "for a settings file")
            return found
        chunks, size = [], 0
        while size <= MAX_ENV_BYTES:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > MAX_ENV_BYTES:
            found.errors.append(f".env ({_shown(path)}) grew past {MAX_ENV_BYTES} bytes "
                                "while it was read")
            return found
        found.text = b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)
    if _POSIX:
        found.errors.extend(_owner_and_write_problems(path, info))
        for folder in _folders(path):
            found.errors.extend(_folder_problems(folder))
    return found


def secret_problems(path: str | os.PathLike[str], found: EnvFile,
                    secret_names: Iterable[str]) -> list[str]:
    """Rule 4: a file holding these (non-empty) secret settings must be owner-only."""
    names = sorted(set(secret_names))
    if not _POSIX or not names or found.info is None:
        return []
    if not _others(found.info, 0o444, path):
        return []
    listed = ", ".join(names)
    shown = _shown(path)
    return [(f".env ({shown}) holds {listed} and other users on this machine can read it; "
            f"run: chmod 600 {shown}, then make a new {listed} (others may already have "
            "copied it)")]


def _owner_and_write_problems(path: Path, info: os.stat_result) -> list[str]:
    shown = _shown(path)
    if not _ours(info):
        return [(f".env ({shown}) belongs to another user (uid {info.st_uid}), who can change "
                "every setting in it; if you didn't put it there, delete it, else make your "
                "own copy (chmod 600)")]
    if _others(info, 0o222, path):
        return [(f"other users can change .env ({shown}) and so switch protections off; "
                f"run: chmod 600 {shown}, then check its settings are still yours")]
    return []


def _folders(path: Path) -> list[Path]:
    """The folder holding the name, and the real file's folder when `.env` is a link."""
    folders = [path.absolute().parent]
    real = path.resolve().parent
    if real != folders[0]:
        folders.append(real)
    return folders


def _folder_problems(folder: Path) -> list[str]:
    try:
        info = os.stat(folder)
    except OSError as exc:
        return [(f"the folder of .env ({_shown(folder)}) can't be checked "
                f"({exc.strerror or 'error'})")]
    if not _ours(info):
        return [(f"the folder of .env ({_shown(folder)}) belongs to another user, who could "
                "swap the file; keep .env in your own folder")]
    if _others(info, 0o222, folder) and not info.st_mode & stat.S_ISVTX:
        return [(f"other users can add or swap files in the folder of .env "
                f"({_shown(folder)}); run: chmod go-w {_shown(folder)}")]
    return []
