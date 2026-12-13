"""Who else can change the code the worker and coordinator run (`code-files-v1`, code audit
seventy-fourth pass).

The last two passes asked who else on the machine can change `.env` (`env-file-v1`) and
the llama-cli program and model file (`run-files-v1`). This pass asks it of the Python code
itself: our own files, the packages they import, and the Python program that runs them.
Found on 0.5.137, with a real second account (`nobody`) on the same machine; the rig owner
(`rigowner`) ran `demo_worker.py` from a venv (tests/test_code_files.py replays each case
with permission bits; one root-only test uses the real accounts):

  * **A bytecode cache others can write.** Python keeps compiled copies of every module
    in `__pycache__/*.pyc` and runs the copy whenever its header matches the source's
    time and size. With `app/__pycache__` open to other accounts, `nobody` wrote its own
    `.pyc` for `app/screen.py`; the next start ran that code **as the rig owner** (it
    listed the owner's home folder). `app/screen.py` itself was never touched and stayed
    read-only: the code you can read is not always the code that runs.
  * **A shared venv.** In a venv others can write (made shared "so anyone can pip
    install"), `nobody` dropped a one-line `.pth` file into site-packages. Python runs
    such lines every time it starts, so it ran as the rig owner too. The same open
    folder lets anyone replace a package, or certifi's list of trusted certificate
    authorities, which decides whom the worker's https connections trust.
  * Nothing checked any of this; the worker went on to read its key and take jobs.

The rules, checked when the worker or coordinator starts (problems stop it, with the fix):

  1. **Every folder Python loads code from** (each entry of `sys.path`: the program's
     folder, the standard library, site-packages) and every folder inside it, except
     hidden ones like `.git`: belongs to this user or root, and nobody else can add or
     swap files in it. The sticky bit does *not* excuse these, because creating a new
     file is the attack (a new `json.py` is imported like any other).
  2. **Every file in those folders** (code, `.pyc`, `.pth`, shared libraries and data
     files such as certificate lists): belongs to this user or root, and nobody else can
     change it.
  3. **Folders above them**, up to `/`: belong to this user or root, and nobody else can
     swap them, unless sticky (like `/tmp`), the same rule as `run-files-v1`.
  4. **A folder on the path that doesn't exist yet** (Python lists some, such as
     `python313.zip`): nobody else can create it, so its nearest existing folder must
     follow rule 1.
  5. **The Python program** (`sys.executable`, through any link) follows `run-files-v1`,
     and a venv's `pyvenv.cfg` (it says which Python and which packages a venv uses)
     follows rule 2.
  6. **The bytecode cache folder** (`pycache-prefix-v1`, code audit hundred-and-twelfth
     pass, 0.5.188). With `PYTHONPYCACHEPREFIX` (or `-X pycache_prefix`) set, Python
     keeps every `.pyc` in a mirror tree under that folder instead of in `__pycache__`
     beside the code, and runs a cache from there whenever its header matches the
     source. That folder is not on `sys.path`, so rules 1-4 never looked at it. Found on
     0.5.187 with the real `nobody` account: the owner set
     `PYTHONPYCACHEPREFIX=/tmp/bnh-pyc-repro` (a folder that didn't exist yet); `nobody`
     created it first and wrote its own cache for `app/screen.py` (the header needs only
     the source's time and size, which anyone can read); `problems()` returned nothing
     and the next `import app.screen` ran `nobody`'s code as the owner. No link is
     involved, so Ubuntu's `fs.protected_*` switches don't stop it. Now the folder and
     everything in it follow rules 1 and 2, folders above it rule 3; a folder that doesn't
     exist yet must not be one others could create first (here even a sticky `/tmp`
     counts, since making it is the attack). A relative setting is read from the folder
     the program runs in, as Python does. A setting that names a file is harmless (Python
     can't keep caches there) and is skipped.
  7. **Shared libraries** (`loaded-libs-v1`, code audit hundred-and-thirteenth pass,
     0.5.189). Python's own modules load system libraries (`_sqlite3` loads
     `libsqlite3.so.0`, `_ssl` loads `libssl.so.3` on Ubuntu's Python), and the system
     loader looks for them first in the folders `LD_LIBRARY_PATH` names. None of those
     folders is on `sys.path`, so rules 1-6 never looked. Found on 0.5.188 with the real
     `nobody` account and Ubuntu's `/usr/bin/python3.13`: the owner set
     `LD_LIBRARY_PATH=/tmp/bnh-ldlib-repro`, a folder `nobody` made; `nobody` put its own
     `libsqlite3.so.0` there (it passes every call on to the real one, so nothing looks
     wrong); `import sqlite3` ran `nobody`'s code as the owner (uid 0) and `problems()`
     returned nothing. Now:
       a. **every file this process has mapped as code** (read from `/proc/self/maps`:
          libraries already loaded, wherever they came from, `LD_PRELOAD` included)
          follows `run-files-v1` (yours or root's, nobody else can change it or swap it
          in the folders above), except files rules 1-5 already checked;
       b. **every folder `LD_LIBRARY_PATH` names** (for libraries loaded later) and every
          folder inside it (the loader also looks in `glibc-hwcaps/...` subfolders)
          follows rules 1 and 2, folders above it rule 3, and one that doesn't exist yet
          must not be creatable by others (a sticky `/tmp` is no excuse). An empty entry
          (`a::b`, a leading or trailing `:` or `;`) means **the current folder** to the
          loader, so it is checked as that; an entry with `$` (`$ORIGIN`, `$LIB`,
          `$PLATFORM`) is refused, since what it expands to can't be checked from here.
          Both the value the loader read when Python started (`/proc/self/environ`) and
          the current one are checked.

"Nobody else" uses the same rule as `env-file-v1`: group bits count only when the group
holds another account. Messages name paths (printable ASCII, cut short) and the fix.
Standard library only, plus the two modules above. `python -m app.code_files` prints the
same report and exits 1 on any problem.

Honest limits: this runs **after** Python has started and loaded the modules it needs, so
code that was already planted has already run once; the check makes sure the open door is
found and the program stops before it reads keys or takes work, but it can't undo that run.
Close the door (`chmod go-w ...`) and, if others really had access, treat keys on that
machine as seen. A library file replaced after it was loaded (`(deleted)` in the map, as
after a system update) can't be looked at and is skipped; library folders named inside
other libraries (`RUNPATH`) are only checked once something from them is loaded. It guards against *other accounts*, not root or anything running as you.
It runs at start only (about 0.2 s here, even for a Python with ~46,000 code files on
its path), not before every job. The worker and coordinator check it when they start, and
since 0.5.190 (`code-before-keys-v1`) every program checks it before it opens a signing key
(the coordinator's key or the offline handover key: `app.signing`, `key_rotation`, `release
sign`, `rewards report --sign`, `workers`, and the coordinator before it loads or makes its
key) or sends the operator token (`challenge_pool issue|issue-leads|reclaim`, `submit send`,
`rehearsal --url`). Since 0.5.191 (`code-before-ledger-v1`) every program also checks it
before it opens the operator's own ledger or a backup of it (`Ledger()` itself, and first
thing in `workers`, `backup`, `incident`, `review`, `vouches`, `ledger_copy export`,
`rewards report`, `practice_ledger`, `rehearsal --local`): that file holds every hidden
test's answer and the enrollment codes, and the export that gets published is redacted by
this code. Tools that read only a stranger's ledger copy (`ledger_copy info|compare`,
`rewards report|verify` on a copy, `publish_report check`) or check a release don't: anyone
may check with any clone. Windows keeps permissions differently; there nothing is checked.
"""
from __future__ import annotations

import argparse
import functools
import os
import stat
import sys
from collections.abc import Iterable
from pathlib import Path

from . import acl, env_file, run_files

RULE = "code-files-v1"

# Stop walking after this many folders and files under one path entry: a folder that big on
# the import path (a home folder, `/`) is itself the mistake.
MAX_ENTRIES = 500_000
# Problems listed in full; the rest are counted.
MAX_SHOWN = 12

_POSIX = os.name == "posix"


class CodeFilesError(Exception):
    """Other accounts can change code this program runs."""


@functools.lru_cache(maxsize=256)
def _private_group(gid: int, uid: int) -> bool:
    # env_file's check reads the whole account list; cached so a walk over thousands of
    # files costs it once per (group, owner).
    return env_file._private_group(gid, uid)


def _ours(info: os.stat_result) -> bool:
    return info.st_uid in (os.geteuid(), 0)


def _others_write(info: os.stat_result, where: str | os.PathLike[str]) -> bool:
    mask = 0o002
    if not _private_group(info.st_gid, info.st_uid):
        mask |= 0o020
    if info.st_mode & mask:
        return True
    # acl-v1: a group-writable file in a private group may still name other accounts on
    # its access list (the group bits are then the list's mask).
    return bool(info.st_mode & 0o020) and env_file.acl_others(where, info, acl.WRITE,
                                                              _private_group)


def _new_files_open(folder: Path, info: os.stat_result) -> bool:
    """acl-v1: the folder's default access list makes new files in it (Python's .pyc
    caches, a package pip adds) writable by other accounts, whatever the umask."""
    return env_file.acl_others(folder, info, acl.WRITE, _private_group, default=True)


_shown = env_file._shown


def _code_folder(folder: Path, info: os.stat_result) -> str | None:
    """Rule 1: a folder Python loads code from (no sticky exception)."""
    if not _ours(info):
        return (f"the folder {_shown(folder)}, which Python loads code from, belongs to "
                f"another user (uid {info.st_uid}), who can add or change that code; use "
                f"your own copy")
    if _others_write(info, folder):
        return (f"other users can add files to {_shown(folder)}, which Python loads code "
                f"from; run: chmod go-w {_shown(folder)}")
    if _new_files_open(folder, info):
        return (f"new files made in {_shown(folder)}, which Python loads code from, would "
                f"be writable by other users (its default access list says so); run: "
                f"setfacl -k {_shown(folder)}")
    return None


def _code_file(path: Path, info: os.stat_result) -> str | None:
    """Rule 2: a file in a folder Python loads code from."""
    if not _ours(info):
        return (f"{_shown(path)}, which Python may load, belongs to another user (uid "
                f"{info.st_uid}); if you didn't put it there, delete it, and treat this "
                f"machine's keys as seen")
    if _others_write(info, path):
        return (f"other users can change {_shown(path)}, which Python may load; run: "
                f"chmod go-w {_shown(path)}")
    return None


def _above(folder: Path) -> list[str]:
    """Rule 3: folders above a code folder (sticky ones are fine)."""
    found = []
    for parent in run_files._folders(folder / "x")[1:]:
        problem = run_files._folder_problem(parent, "Python code")
        if problem is not None:
            found.append(problem)
    return found


def _walk(root: Path, found: list[str], seen: set[str],
          too_many: str = "which Python loads code from; start the program from its own "
                          "project folder") -> None:
    """Rules 1 and 2 on `root` and everything under it (hidden folders skipped). A link
    inside is checked where it points; a linked folder is walked as a root of its own."""
    queue = [root]
    count = 0
    while queue:
        folder = queue.pop()
        real = os.path.realpath(folder)
        if real in seen:
            continue
        seen.add(real)
        try:
            info = os.stat(folder)
        except OSError:
            continue
        problem = _code_folder(folder, info)
        if problem is not None:
            found.append(problem)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue  # unreadable: nothing in it can be listed or checked from here
        for entry in entries:
            count += 1
            if count > MAX_ENTRIES:
                found.append(f"more than {MAX_ENTRIES:,} files under {_shown(root)}, "
                             f"{too_many}")
                return
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    target = Path(os.path.realpath(path))
                    tinfo = os.stat(target)
                    if stat.S_ISDIR(tinfo.st_mode):
                        if not entry.name.startswith("."):
                            found.extend(_above(target))
                            queue.append(target)
                        continue
                    if stat.S_ISREG(tinfo.st_mode):
                        found.extend(_above(target))
                        problem = _code_file(path, tinfo)
                        if problem is not None:
                            found.append(problem)
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not entry.name.startswith("."):
                        queue.append(path)
                    continue
                if entry.is_file(follow_symlinks=False):
                    problem = _code_file(path, entry.stat(follow_symlinks=False))
                    if problem is not None:
                        found.append(problem)
            except OSError:
                continue


# More "others can write" problems than this under one path entry become one line.
FOLD_OVER = 3


def _fold(root: Path, inside: list[str]) -> list[str]:
    """Files planted by another account are listed one by one (they need looking at);
    many "others can write" problems under one path entry become one `chmod -R` line."""
    writes = [p for p in inside if p.startswith("other users can")]
    if len(writes) > FOLD_OVER:
        inside = [p for p in inside if not p.startswith("other users can")]
        inside.append(f"other users can change {len(writes)} files and folders under "
                      f"{_shown(root)}, which Python loads code from; run: chmod -R go-w "
                      f"{_shown(root)}")
    lists = [p for p in inside if p.startswith("new files made in")]
    if len(lists) > FOLD_OVER:
        inside = [p for p in inside if not p.startswith("new files made in")]
        inside.append(f"new files made in {len(lists)} folders under {_shown(root)}, which "
                      f"Python loads code from, would be writable by other users (their "
                      f"default access lists say so); run: setfacl -R -k {_shown(root)}")
    return inside


def _missing(entry: Path) -> list[str]:
    """Rule 4: a path entry that doesn't exist must not be creatable by others."""
    parent = entry.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    try:
        info = os.stat(parent)
    except OSError:
        return []
    found = []
    if not _ours(info):
        found.append(f"Python looks for code in {_shown(entry)}, which doesn't exist, and "
                     f"{_shown(parent)} belongs to another user (uid {info.st_uid}), who "
                     f"could create it")
    elif _others_write(info, parent):
        found.append(f"Python looks for code in {_shown(entry)}, which doesn't exist, and "
                     f"other users can create it in {_shown(parent)}; run: chmod go-w "
                     f"{_shown(parent)}")
    return found + _above(parent)


PYCACHE_RULE = "pycache-prefix-v1"
_PYCACHE_WHAT = ("Python's bytecode cache folder, set by PYTHONPYCACHEPREFIX or -X "
                 "pycache_prefix")
_PYCACHE_FIX = ("point PYTHONPYCACHEPREFIX at a folder of your own (mkdir -m 700 "
                "~/.cache/bnh-pycache) or unset it")


def _cache_prefix(raw: str | None, seen: set[str]) -> list[str]:
    """Rule 6 (`pycache-prefix-v1`): the folder Python keeps and loads `.pyc` files from
    when a cache prefix is set. Not on `sys.path`, so rules 1-4 don't reach it."""
    if not raw:
        return []
    entry = Path(os.path.abspath(raw))  # relative: from the current folder, as Python does
    try:
        info = os.stat(entry)
    except FileNotFoundError:
        return _cache_prefix_missing(entry)
    except OSError:
        return []
    if not stat.S_ISDIR(info.st_mode):
        return []  # Python can't keep (or find) caches under a file
    inside: list[str] = []
    _walk(entry, inside, seen)
    found = _above(entry) + _fold(entry, inside)
    return [f"{p} [{_PYCACHE_WHAT}; {PYCACHE_RULE}]" for p in found]


def _cache_prefix_missing(entry: Path) -> list[str]:
    """Python makes the cache folder on its first write; until then, whoever can create
    it first decides what's in it. A sticky folder (`/tmp`) is no excuse here."""
    parent = entry.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    try:
        info = os.stat(parent)
    except OSError:
        return []
    start = (f"the bytecode cache folder {_shown(entry)} (set by PYTHONPYCACHEPREFIX or -X "
             f"pycache_prefix) doesn't exist yet, and ")
    found = []
    if not _ours(info):
        found.append(f"{start}{_shown(parent)} belongs to another user (uid {info.st_uid}), "
                     f"who could create it with their own code in it; {_PYCACHE_FIX} "
                     f"({PYCACHE_RULE})")
    elif _others_write(info, parent):
        found.append(f"{start}other users can create it first in {_shown(parent)}, with "
                     f"their own code in it; {_PYCACHE_FIX} ({PYCACHE_RULE})")
    elif _new_files_open(parent, info):
        found.append(f"{start}new folders made in {_shown(parent)} would be writable by "
                     f"other users (its default access list says so); {_PYCACHE_FIX} "
                     f"({PYCACHE_RULE})")
    return found + [f"{p} [{_PYCACHE_WHAT}; {PYCACHE_RULE}]" for p in _above(parent)]


LIBS_RULE = "loaded-libs-v1"
_LIB_WHAT = "shared library loaded into this Python"
_LIBPATH_WHAT = ("a folder LD_LIBRARY_PATH tells the system loader to load libraries from "
                 "before the system's own")
_LIBPATH_FIX = "write it out in full, or unset LD_LIBRARY_PATH"
# Map names that are not files anyone could swap: the kernel's own areas and memory files.
_NOT_FILES = ("/memfd:", "/dev/", "/SYSV", "/anon_hugepage", "/proc/", "/[")


def mapped_code(maps_text: str) -> list[str]:
    """Rule 7a: the files a `/proc/<pid>/maps` text shows mapped as code (an `x` in the
    permissions), each once, in order. Kernel areas (`[vdso]`), anonymous memory, memory
    files and files deleted since they were mapped are left out."""
    found: list[str] = []
    for line in maps_text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6 or "x" not in parts[1]:
            continue
        name = parts[5]
        if not name.startswith("/") or name.startswith(_NOT_FILES):
            continue
        if name.endswith(" (deleted)"):
            continue  # replaced since it was loaded (a system update): nothing to look at
        found.append(name)
    return list(dict.fromkeys(found))


def _this_mapped() -> list[str]:
    try:
        with open("/proc/self/maps", encoding="utf-8", errors="surrogateescape") as f:
            return mapped_code(f.read())
    except OSError:
        return []  # no /proc (macOS, some sandboxes): nothing to read


def _this_library_paths() -> list[str]:
    """LD_LIBRARY_PATH as the loader read it when this process started (the start-up
    environment in /proc/self/environ) and as it is now, each value once."""
    values: list[str] = []
    try:
        with open("/proc/self/environ", "rb") as f:
            for item in f.read().split(b"\0"):
                if item.startswith(b"LD_LIBRARY_PATH="):
                    values.append(os.fsdecode(item[len(b"LD_LIBRARY_PATH="):]))
    except OSError:
        pass
    now = os.environ.get("LD_LIBRARY_PATH")
    if now is not None:
        values.append(now)
    return list(dict.fromkeys(values))


def _mapped_problems(mapped: Iterable[str], seen: set[str], skip: set[str]) -> list[str]:
    """Rule 7a: each mapped file not already checked follows `run-files-v1`."""
    found: list[str] = []
    for name in mapped:
        real = os.path.realpath(name)
        if real in skip or os.path.dirname(real) in seen:
            continue  # the Python program, or a file in a folder rules 1-2 walked
        found.extend(f"{p} [{LIBS_RULE}]" for p in run_files.problems(name, _LIB_WHAT))
    return found


def _library_path(raw: str, seen: set[str]) -> list[str]:
    """Rule 7b: every folder one LD_LIBRARY_PATH value names. The loader splits on `:` and
    `;`, and reads an empty entry as the current folder; an empty value names nothing."""
    if not raw:
        return []
    found: list[str] = []
    for part in raw.replace(";", ":").split(":"):
        if "$" in part:
            found.append(f"LD_LIBRARY_PATH names {_shown(part)}, which the loader expands "
                         f"($ORIGIN, $LIB, $PLATFORM) to a folder this check can't be sure "
                         f"of; {_LIBPATH_FIX} ({LIBS_RULE})")
            continue
        entry = Path(os.path.abspath(part or os.curdir))
        empty = " (an empty entry: the current folder)" if not part else ""
        tag = f" [{_LIBPATH_WHAT}{empty}; {LIBS_RULE}]"
        try:
            info = os.stat(entry)
        except FileNotFoundError:
            found.extend(_library_folder_missing(entry, tag))
            continue
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            continue  # the loader looks for libraries only inside folders
        inside: list[str] = []
        _walk(entry, inside, seen, too_many="which LD_LIBRARY_PATH names; point it at a "
                                            "folder that holds only the libraries you need")
        found.extend(p + tag for p in _above(entry) + _fold(entry, inside))
    return found


def _library_folder_missing(entry: Path, tag: str) -> list[str]:
    """A missing LD_LIBRARY_PATH folder: whoever can create it first decides which
    libraries load (a sticky folder like `/tmp` is no excuse)."""
    parent = entry.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    try:
        info = os.stat(parent)
    except OSError:
        return []
    start = f"LD_LIBRARY_PATH names {_shown(entry)}, which doesn't exist yet, and "
    found = []
    if not _ours(info):
        found.append(f"{start}{_shown(parent)} belongs to another user (uid {info.st_uid}), "
                     f"who could create it with their own libraries in it; "
                     f"{_LIBPATH_FIX.replace('write it out in full', 'remove that entry')}")
    elif _others_write(info, parent):
        found.append(f"{start}other users can create it first in {_shown(parent)}, with "
                     f"their own libraries in it; "
                     f"{_LIBPATH_FIX.replace('write it out in full', 'remove that entry')}")
    elif _new_files_open(parent, info):
        found.append(f"{start}new folders made in {_shown(parent)} would be writable by "
                     f"other users (its default access list says so); "
                     f"{_LIBPATH_FIX.replace('write it out in full', 'remove that entry')}")
    return [p + tag for p in found + _above(parent)]


_THIS_PROCESS = object()


def problems(paths: Iterable[str] | None = None, executable: str | None = None,
             prefix: str | None = None,
             cache_prefix: str | None | object = _THIS_PROCESS,
             mapped: Iterable[str] | object = _THIS_PROCESS,
             library_paths: Iterable[str] | object = _THIS_PROCESS) -> list[str]:
    """Every rule-1..7 problem, each listed once (empty when nobody else can change the
    code). Defaults: this process's `sys.path`, `sys.executable`, `sys.prefix`,
    `sys.pycache_prefix`, the files it has mapped as code and its LD_LIBRARY_PATH."""
    if not _POSIX:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for raw in (sys.path if paths is None else paths):
        entry = Path(os.path.abspath(raw or os.curdir))
        try:
            info = os.stat(entry)
        except FileNotFoundError:
            found.extend(_missing(entry))
            continue
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode):
            found.extend(_above(entry))
            inside: list[str] = []
            _walk(entry, inside, seen)
            found.extend(_fold(entry, inside))
        elif stat.S_ISREG(info.st_mode):  # a .zip or .egg on the path
            found.extend(run_files.problems(entry, "Python code archive"))
    program = sys.executable if executable is None else executable
    if program:
        found.extend(run_files.problems(program, "Python program"))
    cfg = Path(sys.prefix if prefix is None else prefix) / "pyvenv.cfg"
    try:
        cfg_info = os.stat(cfg)
    except OSError:
        cfg_info = None
    if cfg_info is not None and stat.S_ISREG(cfg_info.st_mode):
        problem = _code_file(cfg, cfg_info)
        if problem is not None:
            found.append(problem)
    raw = sys.pycache_prefix if cache_prefix is _THIS_PROCESS else cache_prefix
    found.extend(_cache_prefix(raw if isinstance(raw, str) else None, seen))
    values = _this_library_paths() if library_paths is _THIS_PROCESS else library_paths
    for value in values:  # type: ignore[union-attr]
        found.extend(_library_path(value, seen))
    skip = {os.path.realpath(program)} if program else set()
    maps = _this_mapped() if mapped is _THIS_PROCESS else mapped
    found.extend(_mapped_problems(maps, seen, skip))  # type: ignore[arg-type]
    return list(dict.fromkeys(found))


def reason(found: list[str]) -> str:
    """Problems as indented lines, the first MAX_SHOWN in full and the rest counted."""
    lines = [f"  - {p}" for p in found[:MAX_SHOWN]]
    if len(found) > MAX_SHOWN:
        lines.append(f"  - and {len(found) - MAX_SHOWN} more like these")
    return "\n".join(lines)


_ok_in_this_process = False


def enforce(program: str, stopped_before: str = "") -> None:
    """Raise CodeFilesError when other accounts can change code `program` runs. Checked
    once per process: after one clean check, later calls return at once.
    `stopped_before` (`code-before-keys-v1`) names what the program didn't do because of
    it, for programs where that isn't obvious ("opening the signing key ...")."""
    global _ok_in_this_process
    if _ok_in_this_process:
        return
    found = problems()
    if found:
        before = f", so it stopped before {stopped_before}" if stopped_before else ""
        raise CodeFilesError(
            f"other users on this machine can change code the {program} runs ({RULE})"
            f"{before}; code they put there may already have run once, so fix these, "
            f"start again, and if others really had access, make new keys:\n{reason(found)}")
    _ok_in_this_process = True


LEDGER_RULE = "code-before-ledger-v1"


def before_ledger(path: str | os.PathLike[str]) -> None:
    """`code-before-ledger-v1`: raise CodeFilesError when other accounts can change code
    this program runs, before it opens the operator's own ledger (or a backup of it).
    That file holds every hidden test's expected answer, enrollment codes and key hashes,
    and the tools that open it make codes, write backups and export the copy that gets
    published (its redaction is this code). Called by `Ledger()` for every ledger that
    isn't a stranger's copy, and first thing by each tool that opens one, so the refusal
    comes before any byte of the file is read. A stranger's copy (`untrusted=True`) is
    not checked: checking one is what anyone may do with any clone."""
    enforce("program", f"opening the ledger {Path(path).name}")


def ledger_refusal(path: str | os.PathLike[str]) -> str | None:
    """before_ledger() for command-line tools: the message to print (exit 2), or None."""
    try:
        before_ledger(path)
    except CodeFilesError as exc:
        return f"error: {exc}"
    return None


POOL_RULE = "code-before-pool-v1"


def before_pool(path: str | os.PathLike[str]) -> None:
    """`code-before-pool-v1`: raise CodeFilesError when other accounts can change code
    this program runs, before it opens the private pool of hidden tests
    (`app/challenge_pool.py`). The pool holds the expected answer of every test not sent
    yet, `make-demo` computes those answers with this code, and `add` reads an answers
    file. Before 0.5.192 only `issue`, `issue-leads` and `reclaim` checked (through the
    operator URL check); `init`, `add`, `make-demo`, `stamp-model` and `status` read or
    wrote the answers with the door open, exit 0. Called first by each of those commands
    and by `load_pool`/`save_pool`/`init_pool`/`locked_pool`, so no lock file is made and
    no byte is read."""
    enforce("program", f"opening the hidden-test pool {Path(path).name}")


def pool_refusal(path: str | os.PathLike[str]) -> str | None:
    """before_pool() for the command line: the message to print (exit 2), or None."""
    try:
        before_pool(path)
    except CodeFilesError as exc:
        return f"Refusing: {exc}"
    return None


REGISTRY_RULE = "code-before-registry-v1"


def before_registry(doing: str) -> None:
    """`code-before-registry-v1`: raise CodeFilesError when other accounts can change code
    this program runs, before `app/model_registry.py` decides which model file is trusted.
    `pin` writes the sha256 every job's model is checked against, `verify` answers "is this
    the pinned file?", and `download` fetches a model and checks its hash, all with this
    code. Before 0.5.193 none of them checked: with the door open, `pin` wrote a new pin,
    `verify` said ok and `download` went to the network, all exit 0 or a network error.
    Called first by those three commands and by `pin()`/`download()` themselves, so the
    registry, its lock file, the model file and the network are not touched. `list` (it
    only shows what the file says) is not checked. `doing` names the step ("pinning a
    model in registry.json")."""
    enforce("program", doing)


def registry_refusal(doing: str) -> str | None:
    """before_registry() for the command line: the message to print (exit 2), or None."""
    try:
        before_registry(doing)
    except CodeFilesError as exc:
        return f"Refusing: {exc}"
    return None


REPEAT_RULE = "code-before-repeat-v1"


def before_repeat(doing: str) -> None:
    """`code-before-repeat-v1`: raise CodeFilesError when other accounts can change code
    this program runs, before `app/repeat_check.py` measures how much honest AI answers
    differ. `collect` re-hashes the pinned model file, runs the job through the worker's
    own code and saves each answer; `compare` re-hashes those answers ("edited or
    swapped?") and says whether the tolerance rule holds, which is what the owner sets
    the rule from. Before 0.5.194 neither checked: with the door open, `collect` ran the
    job and saved its answers and `compare` said "Current rule holds", both exit 0.
    Called first by both commands and by `collect()`, `load_folder()` and `compare()`
    themselves, so no card is locked, no folder made, no job run and no answer read.
    `doing` names the step ("comparing the answers in 2 folders")."""
    enforce("program", doing)


def repeat_refusal(doing: str) -> str | None:
    """before_repeat() for the command line: the message to print (exit 2), or None."""
    try:
        before_repeat(doing)
    except CodeFilesError as exc:
        return f"Refusing: {exc}"
    return None


RIG_RULE = "code-before-rig-v1"


def before_rig(doing: str) -> None:
    """`code-before-rig-v1`: raise CodeFilesError when other accounts can change code
    this program runs, before one of the Phase 3 rig tools makes or judges evidence that
    a card really did the work. `hw_inventory` records the rig (OS, kernel, PCI slots,
    Vulkan devices), `gpu_sensors` records temperature, power and VRAM, `gpu_run` runs a
    test command on a card and records its exit code, output hash and which card was
    busy, and `phase3_check` reads those files and ticks the Phase 3 checklist. Before
    0.5.195 none of them checked: with the door open, all four wrote their reports
    (`gpu_run` ran the test command) and `phase3_check` gave its verdict. Called first by
    each command and by `collect_inventory()`, `collect()`, `run()` and `check()`
    themselves, so no command runs, no sensor or file is read and nothing is saved.
    `doing` names the step ("running the test command on card0")."""
    enforce("program", doing)


def rig_refusal(doing: str) -> str | None:
    """before_rig() for the command line: the message to print (exit 2), or None."""
    try:
        before_rig(doing)
    except CodeFilesError as exc:
        return f"Refusing: {exc}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.code_files",
        description="Check that no other account on this machine can change the Python "
                    f"code this Python runs ({RULE}).")
    parser.parse_args(argv)
    found = problems()
    if found:
        print(f"{len(found)} problem(s) ({RULE}):\n{reason(found)}")
        return 1
    print(f"OK ({RULE}): no other account can change the code this Python runs "
          f"({sys.executable}).")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
