"""Who else can change the program and model file a rig runs (`run-files-v1`, code audit
seventy-third pass).

An AI job runs a third-party program (`llama-cli`, from LLAMA_CLI or PATH) on a model file
(MODEL_DIR/<file>). The seventy-second pass (`env-file-v1`) stopped other accounts on the
machine from reading or changing `.env`; this pass asks the same question of those two
files. Found on 0.5.136, with a real second account (`nobody`) on the same machine
(tests/test_run_files.py replays each one with permission bits; one root-only test uses the
real account):

  * **llama-cli in a folder others can write.** A build folder made group- or
    world-writable (`chmod -R 777` "to fix permissions", a shared `/opt/llama.cpp`) let the
    other account replace `llama-cli` with its own script. The next AI job ran that script
    **as the rig's owner**, with access to the worker key and everything else in the
    owner's home folder. The worker checked nothing about the program.
  * **A model file others can change.** The worker hashes the model before every run, but
    llama-cli opens it again by name afterwards. With the file or its folder writable by
    others, the other account swapped in a different file in that gap: the run used a
    model that no longer matched its pin (an honest rig then fails its re-checks and loses
    points), and a crafted model file is also how bugs in llama.cpp's file reader get
    reached.
  * **A file another account owns.** `LLAMA_CLI=/home/bob/llama-cli` or a model linked
    from someone else's folder works until that account changes it.

The rules, checked on the program and on the model file before every AI job and when the
worker starts (a problem then means the rig doesn't offer AI jobs and says why):

  1. the real file (after following links) is a regular file;
  2. it belongs to this user or root;
  3. nobody else can change it (no group or other write bit);
  4. every folder from `/` down to the file, both along the path as written and along the
     real path behind any link, belongs to this user or root and nobody else can add or
     swap files in it, unless it has the sticky bit (like /tmp), where they can't remove
     or rename what isn't theirs.

"Nobody else" uses the same rule as `env-file-v1`: group bits count only when the group
holds another account (Debian and Ubuntu give each user a private group). Messages name
the file and the fix; they never hold a prompt. Standard library only.

Honest limits: this guards against *other accounts* on the rig, not against root or
anything running as the rig's owner. The model is still opened by name after it is hashed,
so the owner (or root) could swap it in between; re-checks and hidden tests exist for
that. Nothing here makes llama-cli itself safe to run, and nothing ran on a GPU. Windows
keeps permissions differently; there only rule 1 applies.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from .env_file import _others, _ours, _shown

RULE = "run-files-v1"

_POSIX = os.name == "posix"


def _folders(path: Path) -> list[Path]:
    """Every folder from the file's own folder up to `/`, along the path as written and
    along the real path, each listed once (nearest first)."""
    seen: list[Path] = []
    for start in (path.absolute(), path.resolve()):
        for folder in start.parents:
            if folder not in seen:
                seen.append(folder)
    return seen


def _folder_problem(folder: Path, what: str) -> str | None:
    try:
        info = os.stat(folder)
    except OSError as exc:
        return (f"the folder {_shown(folder)} above the {what} can't be checked "
                f"({exc.strerror or 'error'})")
    if not _ours(info):
        return (f"the folder {_shown(folder)} above the {what} belongs to another user "
                f"(uid {info.st_uid}), who could swap the {what}; keep it in your own folder")
    if _others(info, 0o222, folder) and not info.st_mode & stat.S_ISVTX:
        return (f"other users can add or swap files in {_shown(folder)}, above the {what}; "
                f"run: chmod go-w {_shown(folder)}")
    return None


def problems(path: str | os.PathLike[str], what: str) -> list[str]:
    """Every rule-1..4 problem with the file at `path` (empty when it's safe to run).
    `what` names it in messages ("llama-cli program", "model file")."""
    path = Path(path)
    try:
        info = os.stat(path)  # follows links; stat never waits on a pipe
    except OSError as exc:
        return [f"the {what} ({_shown(path)}) can't be checked ({exc.strerror or 'error'})"]
    if not stat.S_ISREG(info.st_mode):
        return [f"the {what} ({_shown(path)}) is not a regular file"]
    if not _POSIX:
        return []
    found: list[str] = []
    if not _ours(info):
        found.append(f"the {what} ({_shown(path)}) belongs to another user (uid "
                     f"{info.st_uid}), who can change it; use your own copy")
    elif _others(info, 0o222, path):
        found.append(f"other users can change the {what} ({_shown(path)}); run: chmod go-w "
                     f"{_shown(path.resolve())}, then check it is still the file you meant")
    for folder in _folders(path):
        problem = _folder_problem(folder, what)
        if problem is not None:
            found.append(problem)
    return found


def check(program: str | os.PathLike[str], model: str | os.PathLike[str]) -> list[str]:
    """Problems with the program and the model file of one AI job, program first."""
    return problems(program, "llama-cli program") + problems(model, "model file")


def reason(found: list[str]) -> str:
    """One line for the worker's screen: the rule and every problem."""
    return f"{RULE}: " + "; ".join(found)


# Variables that make the system loader put extra code into a program we start. That code is
# not the program file anyone checked or hashed. One list for the whole project (since
# 0.5.169): `gpu_run` refuses a recording with one set (`run-env-v1`, 0.5.168) and
# `release make` refuses to ask git about a commit with one set (`release-git-env-v1`).
LOADER_CODE_NAMES = ("LD_PRELOAD", "LD_AUDIT")


def loader_code(env) -> list[str]:
    """The loader variables in `env` that are set to something that loads code (an empty one,
    or one of only spaces and colons, loads nothing)."""
    return [n for n in LOADER_CODE_NAMES if env.get(n, "").strip(" \t:")]
