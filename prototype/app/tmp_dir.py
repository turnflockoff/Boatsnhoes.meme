"""Who else can change the temporary folder this project's tools work in (`tmp-dir-v1`,
code audit ninety-eighth pass).

Python's `tempfile` puts its folders in the place named by `TMPDIR` (else `TEMP`, `TMP`,
else /tmp). Three things here use one:

  * the worker's AI jobs (`llm_runner`): every prompt, hidden tests included, is written to
    `prompt.txt` in a private `bnh-llm-*` folder and llama-cli is told to read that path;
  * the checks on a stranger's ledger copy or a backup (`copy_guard.expected_schema`): a
    reference ledger is built there and its tables are what a copy is compared with;
  * `rehearsal --local`: its throwaway ledger.

The private folder itself is made safely (random name, owner-only). But in a folder where
other accounts may rename entries, they can move ours aside and put their own in its place
under the same name. Shown on 0.5.173 on this cloud machine, with a real second account
(`nobody`) and a stand-in llama-cli that prints the prompt file it is given after a
1.5-second "model load":

    mkdir -m 777 /tmp/bnh-shared-tmp                      (shared, no sticky bit)
    nobody: wait for bnh-llm-*, mv it aside, mkdir the same name, write prompt.txt
    TMPDIR=/tmp/bnh-shared-tmp ... llm_runner.run(..., "the REAL hidden-test prompt")
        -> llama-cli was given: 'EVIL PROMPT from nobody'

So another account on a shared rig could make every AI job answer the wrong question (the
rig then fails its checks), and the same swap reaches the reference ledger a copy is
checked against. The rule now, for all three:

  * the temporary folder is picked once (`TMPDIR`, `TEMP`, `TMP`, then /tmp, /var/tmp,
    /usr/tmp: the first that is a folder this account can write to) and passed to
    `tempfile` by name, so the folder checked is the folder used;
  * it must belong to this user or root, and if other accounts can add files to it
    (permission bits or an access list), it must have the sticky bit, like /tmp: then
    nobody else can rename or remove what we put there;
  * no folder above it (as written and behind links) may let others swap it, exactly as
    `run-files-v1` checks the folders above llama-cli;
  * the folder made in it is checked after it is made: a folder, ours, owner-only.

A problem stops that step before anything is written there: the worker stops offering
`llm:generate` (and refuses a job it already took, without running llama-cli), a ledger copy
or backup is not opened, and the rehearsal does not start. The message names the variable
and the fix. `python -m app.tmp_dir` checks this shell's setting on its own.

Honest limits: like the other file rules this guards against *other accounts* on the
machine, not root or programs running as you. llama-cli itself still receives the `TMPDIR`
it is given; it doesn't use it for prompts or answers. Other temporary files (the atomic
saves of `out_file`, `model_registry`, `meme_gallery`, `publish_report`) are made next to
their final file, not here, and SQLite's own scratch files are not covered. Windows keeps
permissions differently; there only the "is a folder" rule applies.
"""
from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from . import run_files
from .env_file import _others, _ours, _shown

RULE = "tmp-dir-v1"

# The order Python's tempfile reads them in.
VARIABLES = ("TMPDIR", "TEMP", "TMP")
# Python's own fallbacks on Linux and macOS, after the variables.
SYSTEM_FOLDERS = ("/tmp", "/var/tmp", "/usr/tmp")

_POSIX = os.name == "posix"


class TmpDirError(ValueError):
    """The temporary folder isn't safe to use. Nothing was written there."""


def chosen(environ: Mapping[str, str] | None = None) -> tuple[Path, str | None]:
    """(folder, variable that named it or None) for the temporary folder this run would use:
    the first of TMPDIR, TEMP, TMP, /tmp, /var/tmp, /usr/tmp that is a folder this account
    can write to, as Python's tempfile picks it. Raises TmpDirError when there is none."""
    env = os.environ if environ is None else environ
    candidates: list[tuple[str, str | None]] = []
    for name in VARIABLES:
        value = env.get(name, "")
        if value:
            candidates.append((value, name))
    if _POSIX:
        candidates += [(folder, None) for folder in SYSTEM_FOLDERS]
    for value, name in candidates:
        folder = Path(os.path.abspath(value))
        if folder.is_dir() and os.access(folder, os.W_OK | os.X_OK):
            return folder, name
    raise TmpDirError(f"{RULE}: no temporary folder this account can write to (tried "
                      f"{', '.join(VARIABLES)} and the system ones); set TMPDIR to a folder "
                      f"of your own. Nothing was written.")


def _named(folder: Path, name: str | None) -> str:
    return f"{_shown(folder)}, named by {name}" if name else _shown(folder)


def problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """Every problem with the temporary folder this run would use (empty when it is safe)."""
    try:
        folder, name = chosen(environ)
    except TmpDirError as exc:
        return [str(exc).removeprefix(f"{RULE}: ").removesuffix(" Nothing was written.")]
    what = "temporary folder"
    try:
        info = os.stat(folder)
    except OSError as exc:
        detail = exc.strerror or "error"
        return [f"the {what} ({_named(folder, name)}) can't be checked ({detail})"]
    if not stat.S_ISDIR(info.st_mode):
        return [f"the {what} ({_named(folder, name)}) is not a folder"]
    if not _POSIX:
        return []
    found: list[str] = []
    if not _ours(info):
        found.append(f"the {what} ({_named(folder, name)}) belongs to another user (uid "
                     f"{info.st_uid}), who can rename or replace anything in it; use a "
                     f"folder of your own")
    elif _others(info, 0o222, folder) and not info.st_mode & stat.S_ISVTX:
        found.append(f"other users can rename or replace files in the {what} "
                     f"({_named(folder, name)}), which has no sticky bit; run: chmod +t "
                     f"{_shown(folder.resolve())} (as /tmp has it), or chmod go-w")
    for above in run_files._folders(folder):
        problem = run_files._folder_problem(above, what)
        if problem is not None:
            found.append(problem)
    return list(dict.fromkeys(found))


def reason(found: list[str]) -> str:
    """One paragraph: what the folder is for, every problem, the way out."""
    return (f"{RULE}: the temporary folder isn't private: " + "; ".join(found) + ". Anyone "
            "who can swap files there can change what this run reads back (an AI job's "
            "prompt, the reference a ledger copy is checked against). Fix it, or set "
            "TMPDIR to a folder of your own (mkdir -m 700 ~/tmp; export TMPDIR=~/tmp). "
            "Nothing was written.")


def check(environ: Mapping[str, str] | None = None) -> Path:
    """The checked temporary folder. Raises TmpDirError (one paragraph) otherwise."""
    found = problems(environ)
    if found:
        raise TmpDirError(reason(found))
    return chosen(environ)[0]


def _check_made(path: Path) -> None:
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode):
        raise TmpDirError(f"{RULE}: the private folder {_shown(path)} is not a folder after "
                          f"it was made. Nothing was written.")
    if _POSIX and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise TmpDirError(f"{RULE}: the private folder {_shown(path)} isn't owner-only "
                          f"after it was made. Nothing was written.")


@contextmanager
def private_dir(prefix: str, environ: Mapping[str, str] | None = None) -> Iterator[str]:
    """Like `tempfile.TemporaryDirectory(prefix=prefix)`, but only in a checked temporary
    folder, and the new folder is checked too. Yields its path; removed afterwards."""
    folder = check(environ)
    with tempfile.TemporaryDirectory(prefix=prefix, dir=folder) as tmp:
        _check_made(Path(tmp))
        yield tmp


def main(argv: list[str] | None = None) -> int:
    """`python -m app.tmp_dir`: check this shell's temporary folder on its own, without
    writing anything there."""
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m app.tmp_dir",
        description=f"Check that no other account on this machine can swap files in the "
                    f"temporary folder AI jobs and copy checks use ({', '.join(VARIABLES)}; "
                    f"{RULE}).")
    parser.parse_args(argv)
    found = problems()
    if found:
        print(f"{len(found)} problem(s) ({RULE}):\n{reason(found)}")
        return 1
    folder, name = chosen()
    print(f"OK ({RULE}): no other account can swap files in the temporary folder "
          f"({_named(folder, name)}).")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
