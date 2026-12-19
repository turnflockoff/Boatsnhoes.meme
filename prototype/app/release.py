"""Signed worker releases with checksums and several signers (`release-sign-v1`).

Threat (README SECURITY #2, #8): a fake or tampered copy of the worker software handed to a
rig owner ("download the new miner here"), or one person's stolen key being enough to push
a bad release. Defense: every release is a list of file fingerprints, and it only counts
when at least `threshold` *different* people from a pinned signer list have each signed it
with their own key.

Files:
  * `release.json` (`bnh-release/1`): name, version, source commit, and every file under the
    release folder that git tracks, with its sha256 and size. Only tracked files, so `.env`,
    keys and databases that sit in the folder are never swept in. Written with a plain
    `SHA256SUMS` next to it, so anyone can check the files with `sha256sum -c` too.
  * `release.sigs.json` (`bnh-release-signatures/1`): one Ed25519 signature per signer over
    the release's sha256. Each signer adds theirs on their own machine with their own key.
  * the signer list (`bnh-release-signers/1`): names, public keys and the threshold (at
    least 2). Rigs keep their own pinned copy; a release can't bring its own list.

Commands (run from `prototype/`):
    python -m app.release keygen --out ~/bnh-private/release-signer.key --name alice
    python -m app.release make --root . --version 0.5.49 --out ../release/release.json
    python -m app.release sign --key ~/bnh-private/release-signer.key --name alice ../release/release.json
    python -m app.release verify --signers ../release-signers.json ../release/release.json --root .

`verify` (since `signers-place-v1`, 0.5.235) fails when the signer list sits inside the folder
it checks or next to the manifest: a list that came with the release could name the release's
own keys. The repo keeps `release-signers.json` at its top level, outside `prototype/`, so no
release carries it. To check a download, run `verify` from your own copy of the repo with
that list and `--root` pointing at the download, never the download's own checker (a fake copy
can bring one that prints OK for anything); a note says so when the checker runs from inside
the folder it checks.

`verify` exits 0 only when the manifest is well formed, enough distinct pinned signers
signed exactly this manifest, every signature present is valid, and (with `--root`) every
file on disk matches and nothing else in the folder could be imported by Python
(`release-folder-v1`: no extra `.py`/`.pyc`/`.so`/`.pth`, no links, and every
`__pycache__` file Python might load is byte-for-byte what this Python builds from the
checked source), and the `SHA256SUMS` next to the manifest (or `--sums`), if there is one,
is exactly the signed list (`release-files-v1`, 0.5.134: nothing signs that file, so a copy
rewritten to match a swapped file made `sha256sum -c` say OK). It never runs, installs or
downloads anything.

`make` (since `release-git-v1`, 0.5.166) runs only a safe `git` (`tool-path-v1` rules, no
GIT_* variables, no fsmonitor), never `git status`, and compares every committed file with
the commit byte for byte (its git blob id), so the release matches its commit whatever the
index, a filter or skip-worktree says. Since `release-git-env-v1` (0.5.169) git also gets
only the environment it needs (no LD_*, HOME or secrets; `release make` refuses to start
with LD_PRELOAD/LD_AUDIT set) and ignores replacement objects (`git replace`), which made
`ls-tree` list another commit's files under this commit's id.

`make` (since `release-files-v1`) checks all three names in any form, links to nothing
included, before hashing anything, and writes `release.json` and `SHA256SUMS` through
`app/out_file.py`: both whole or neither, never replacing a name. The signature file is
written the same way.

What it does not prove: that the signed code is safe (only that enough named people agreed
to ship it), or that a signer's machine wasn't compromised when they signed.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.machinery
import importlib.util
import json
import marshal
import os
import re
import stat
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any

from packaging.version import InvalidVersion, Version

from . import durable, json_file, out_file, release_lock, secret_file
from .security import canonical_json
from .signing import (ManifestSigner, SigningKeyError, fingerprint, parse_public_key,
                      verify_manifest)
from .worker_guard import say

RULE = "release-sign-v1"
MANIFEST_FORMAT = "bnh-release/1"
SIGS_FORMAT = "bnh-release-signatures/1"
SIGNERS_FORMAT = "bnh-release-signers/1"
CHECK_FORMAT = "bnh-release-check/1"
SIGN_PURPOSE = "bnh-release-signature/1"  # separate from job and report signatures
SUMS_NAME = "SHA256SUMS"
# release-files-v1 (code audit seventieth pass): `make` checks every name first and writes
# release.json + SHA256SUMS whole or not at all; `verify` checks SHA256SUMS is the signed list.
FILES_RULE = "release-files-v1"
# signers-place-v1 (code audit hundred-and-thirty-second pass): the signer list must not come
# with the release it vouches for, and the checker should not be the release's own.
PLACE_RULE = "signers-place-v1"
SIGNERS_HOME = "release-signers.json"  # at the repo's top level, outside any release root
MADE_NOTHING = "Nothing was hashed or written."
MIN_THRESHOLD = 2
MAX_FILES = 5000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}\Z")
HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}\Z")
# Folders a running rig keeps next to the code (keys, databases, virtualenvs). Python caches
# (`__pycache__`) are not skipped: they are checked against the source (`release-folder-v1`).
IGNORED_DIRS = {"data", "venv", "node_modules"}
VERSION_RE = re.compile(r"^[0-9A-Za-z.+!_-]{1,64}\Z")


class ReleaseError(ValueError):
    """A release, signature or signer file can't be used, or a command was refused."""


def _now_iso(t: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if t is None else t))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def inside_git_folder(path: Path) -> Path | None:
    for parent in [path.resolve().parent, *path.resolve().parent.parents]:
        if (parent / ".git").exists():
            return parent
    return None


def _write_new(path: Path, data: bytes, mode: int = 0o644) -> None:
    """Write a file that must not exist yet (never overwrite), whole or not at all.

    Since `release-files-v1` through `app/out_file.py`: staged under a name of its own, then
    linked into place. Raises FileExistsError if something has the name (kept as it is),
    ReleaseError for any other write problem (nothing left behind)."""
    path = Path(path)
    try:
        out_file.write_new(path, data, mode=mode)
    except out_file.OutFileError as exc:
        if os.path.lexists(path):
            raise FileExistsError(errno.EEXIST, "File exists", str(path)) from None
        raise ReleaseError(str(exc)) from None


def _replace(path: Path, data: bytes) -> None:
    """Swap in a new version of `path` whole. Before `release-files-v1` this wrote through
    one shared `<path>.tmp` name with `write_bytes`, which follows a link planted there."""
    path = Path(path)
    try:
        staged = out_file.stage(path, data)
    except out_file.OutFileError as exc:
        raise ReleaseError(str(exc)) from None
    try:
        durable.replace(staged, path)  # `durable-v1`
    except OSError as exc:
        raise ReleaseError(f"couldn't write {say(str(path))}: {exc.strerror or exc}") from None
    finally:
        out_file.discard(staged)


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _load_json(path: Path, what: str) -> Any:
    # Release files come from whoever published the download: read them with the limits in
    # app/json_file.py (`json-file-v1`): size, depth, no NaN, no key written twice.
    try:
        return json_file.load(path, what)
    except FileNotFoundError as exc:
        raise ReleaseError(f"{what} {say(str(path))} does not exist") from exc
    except (OSError, ValueError) as exc:
        raise ReleaseError(str(exc) if isinstance(exc, json_file.UnsafeJSONError)
                           else f"{what} {say(str(path))} is not readable") from None


# ---- paths ------------------------------------------------------------------------------

def check_rel_path(path: Any) -> str | None:
    """Problem with one manifest path, or None. Paths are relative, forward-slash, inside the
    release folder, with no `..`, no empty parts and nothing hidden-looking like `.git`."""
    if not isinstance(path, str) or not path or len(path) > 400:
        return "path must be a non-empty string of at most 400 characters"
    if "\\" in path or "\x00" in path or any(ord(c) < 32 for c in path):
        return "path has a backslash or control character"
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return "path must be relative"
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "path has an empty, '.' or '..' part"
    if parts[0] == ".git" or ".git" in parts:
        return "path is inside .git"
    return None


# ---- manifest ---------------------------------------------------------------------------

def manifest_sha256(manifest: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(manifest)).hexdigest()


def check_manifest(manifest: Any) -> list[str]:
    """Problems with a release manifest's shape (not its files on disk)."""
    if not isinstance(manifest, dict):
        return ["release manifest is not a JSON object"]
    problems: list[str] = []
    expected = {"format", "name", "version", "source_commit", "made_at", "files", "rule"}
    if set(manifest) != expected:
        extra = sorted(set(manifest) - expected)
        missing = sorted(expected - set(manifest))
        problems.append(f"release manifest fields wrong (extra {extra}, missing {missing})")
    if manifest.get("format") != MANIFEST_FORMAT:
        problems.append(f"release format must be {MANIFEST_FORMAT}")
    if manifest.get("rule") != RULE:
        problems.append(f"release rule must be {RULE}")
    if not isinstance(manifest.get("name"), str) or not NAME_RE.match(manifest.get("name", "")):
        problems.append("release name must be lowercase letters, digits, '-' or '_'")
    try:
        Version(str(manifest.get("version")))
        if not isinstance(manifest.get("version"), str) \
                or not VERSION_RE.match(manifest["version"]):
            raise InvalidVersion  # no spaces, line breaks or other hidden characters
    except InvalidVersion:
        problems.append("release version is not a valid version number")
    commit = manifest.get("source_commit")
    if not (isinstance(commit, str) and COMMIT_RE.match(commit)):
        problems.append("source_commit must be a 40-character lowercase git commit hash")
    if not isinstance(manifest.get("made_at"), str):
        problems.append("made_at must be a time string")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        problems.append("release has no files")
        return problems
    if len(files) > MAX_FILES:
        problems.append(f"release lists more than {MAX_FILES} files")
    seen: set[str] = set()
    paths: list[str] = []
    for i, entry in enumerate(files):
        if not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size"}:
            problems.append(f"file #{i + 1} must have exactly path, sha256 and size")
            continue
        path = entry["path"]
        bad = check_rel_path(path)
        if bad:
            problems.append(f"file #{i + 1}: {bad}")
            continue
        if path.casefold() in seen:
            problems.append(f"{path}: listed twice (or twice differing only in case)")
        seen.add(path.casefold())
        paths.append(path)
        if not (isinstance(entry["sha256"], str) and HEX64.match(entry["sha256"])):
            problems.append(f"{path}: sha256 must be 64 lowercase hex characters")
        size = entry["size"]
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            problems.append(f"{path}: size must be a whole number 0 or more")
    if paths != sorted(paths):
        problems.append("files must be sorted by path")
    return problems


# `release-git-v1` (code audit ninety-first pass). Before 0.5.166 `make` ran whichever `git`
# came first on the caller's PATH, with the caller's GIT_* variables, and trusted
# `git status` to say the folder matched its commit. Shown on 0.5.165:
#   * a `.` or empty PATH entry ran a planted `git` from the folder `make` started in, as the
#     signer (the hole `tool-path-v1` closed for the rig tools);
#   * after `git update-index --skip-worktree` or `--assume-unchanged`, an edited file passed
#     as clean, so release.json listed the edited bytes under the old commit;
#   * a clean filter in the repo's config (`filter.<x>.clean`) made an edited file pass as
#     clean, and `git status` ran the filter program; `core.fsmonitor` ran a hook;
#   * GIT_DIR / GIT_WORK_TREE / GIT_INDEX_FILE pointed git at another repository, and
#     GIT_CONFIG_* added settings such as an fsmonitor hook.
# Now git is found the `tool-path-v1` way, runs without GIT_* variables and with
# `core.fsmonitor=false`, and is only asked for data (`rev-parse`, `ls-tree`, `ls-files -s`),
# none of which run filters or hooks. Each committed file is read once and hashed both with
# sha256 (for the manifest) and the way git names it (a blob id), and the blob id must equal
# the commit's: the release matches its commit byte for byte, whatever the index says.
GIT_RULE = "release-git-v1"

# `release-git-env-v1` (code audit ninety-fourth pass, 0.5.169). `release-git-v1` dropped
# GIT_* variables but handed git everything else from the signer's shell. Shown on 0.5.168:
#   * a replacement object (`git replace <commit> <other>`, a ref under refs/replace/ that a
#     copied folder, tarball or shared checkout carries): `rev-parse HEAD` still printed the
#     real commit id while `ls-tree` listed the *other* commit's files, so with those files
#     checked out (`git status` clean) release.json said "commit X" and listed the bytes of
#     commit Y. A signer who checks X on GitHub sees the honest code and signs Y's bytes.
#     (Replacing an object's *file* in .git/objects does not work: git 2.43 checks the hash
#     of every commit and tree it reads, and this tool hashes every file itself.)
#   * LD_PRELOAD / LD_AUDIT in the shell loaded extra code into every git it ran; HOME and
#     XDG_CONFIG_HOME chose which personal git settings applied; tokens in the environment
#     (OPERATOR_TOKEN, ...) were passed on to git.
# Now git runs with `--no-replace-objects` (it also wins over `core.useReplaceRefs=true` in
# the repo's config) and an allow-listed environment: PATH (absolute entries), LC_ALL=C and
# GIT_NO_REPLACE_OBJECTS=1, nothing else. A set LD_PRELOAD/LD_AUDIT is refused before any git
# runs: it is in your shell, so it also loaded into this Python. Replacements found are named
# on screen (`make` notes them) and ignored, the way GitHub ignores them.
GIT_ENV_RULE = "release-git-env-v1"
_MAX_REPLACEMENTS_SHOWN = 3
_HEX40 = re.compile(r"^[0-9a-f]{40}\Z")


def git_environment(ambient: dict[str, str] | None = None) -> dict[str, str]:
    """`release-git-env-v1`: the whole environment git gets from `make`. Refuses a set
    LD_PRELOAD/LD_AUDIT in `ambient` (default: this process's environment)."""
    from app import run_files  # standard library only
    from app.hw_inventory import DEFAULT_PATH, _absolute_entries

    ambient = dict(os.environ) if ambient is None else ambient
    loaders = run_files.loader_code(ambient)
    if loaders:
        raise ReleaseError(
            f"{GIT_ENV_RULE}: {' and '.join(loaders)} is set in your shell; it loads extra "
            "code into every program started from it (this one and git included), so a "
            "release made here can't be trusted to match its commit. Open a fresh terminal "
            f"(or run `unset {' '.join(loaders)}`) and make the release again")
    return {"PATH": os.pathsep.join(_absolute_entries(ambient.get("PATH", DEFAULT_PATH)))
            or DEFAULT_PATH,
            "LC_ALL": "C",
            "GIT_NO_REPLACE_OBJECTS": "1"}
_GIT_FILE_MODES = {"100644", "100755"}
_MAX_PROBLEMS_SHOWN = 5

# `release-git-run-v1` (code audit hundred-and-twenty-eighth pass, 0.5.224). Before, git ran
# through `subprocess.run(capture_output=True, timeout=60)`. Shown on 0.5.223: a git that hung
# ended `make` with a TimeoutExpired traceback after 60 s and only git itself was stopped
# (anything it started kept running); a committed file whose name isn't UTF-8 crashed it with
# UnicodeDecodeError; and every git failure read "is not inside a git checkout", also for a
# checkout with no commits yet and a damaged one. Now git runs the `rig-commands-v1` way (own
# process group, stdin closed, output capped, every wait limited), and each failure says
# what git said, in one line.
GIT_RUN_RULE = "release-git-run-v1"
GIT_TIMEOUT = 60.0  # seconds per git call; the real ones take well under a second
GIT_MAX_READ = 64 << 20  # bytes per stream; `ls-tree -r` of this repo prints about 0.1 MB
_GIT_SAID_MAX = 200


def find_git() -> tuple[str | None, list[str]]:
    """The first safe `git` on PATH (`tool-path-v1` rules) and every copy passed over."""
    from app.hw_inventory import DEFAULT_PATH, find_program  # standard library only

    return find_program("git", os.environ.get("PATH", DEFAULT_PATH))


def _git_runner(root: Path):
    exe, skipped = find_git()
    if not exe:
        if skipped:
            raise ReleaseError(f"{GIT_RULE}: no safe git found on PATH; passed over: "
                               + "; ".join(skipped))
        raise ReleaseError("git is not installed")
    env = git_environment()

    def git(*args: str) -> bytes:
        from app.hw_inventory import _run_capped  # standard library only

        code, out, err, error = _run_capped(
            [exe, "--no-replace-objects", "-c", "core.fsmonitor=false", "-C", str(root),
             *args], env, GIT_TIMEOUT, GIT_MAX_READ)
        if error is not None:
            if error.startswith("could not start it"):
                raise ReleaseError(f"git is not installed or can't be started: {error}")
            raise ReleaseError(f"{GIT_RUN_RULE}: `git {args[0]}` didn't finish: {error}. "
                               "Nothing was written; try again, and if it happens again "
                               "check the disk and the checkout (`git fsck`)")
        if code == 0:
            return out
        if b"dubious ownership" in err:
            raise ReleaseError(f"{root}: git refuses a folder another account owns "
                               "(safe.directory); make the release from your own "
                               "checkout")
        if b"not a git repository" in err:
            raise ReleaseError(f"{root} is not inside a git checkout")
        if args[:1] == ("rev-parse",) and code == 1 and not err.strip():
            # `--verify --quiet HEAD^{commit}` in a checkout whose branch has no commit yet
            raise ReleaseError(f"{root}: this checkout has no commits yet; commit the files "
                               "first, then make the release from that commit")
        raise ReleaseError(f"{GIT_RUN_RULE}: `git {args[0]}` failed in {root} (exit {code}): "
                           f"{_git_said(err)}. The checkout may be damaged or unfinished; "
                           "`git fsck` checks it")
    return git


def _git_said(err: bytes) -> str:
    """git's most telling stderr line, shortened and with control characters (a file name
    could hold terminal escapes) replaced by '?'."""
    lines = [ln.strip() for ln in err.decode("utf-8", "replace").splitlines() if ln.strip()]
    pick = next((ln for ln in lines if ln.startswith("fatal:")),
                next((ln for ln in lines if ln.startswith("error:")),
                     lines[0] if lines else "git said nothing"))
    pick = "".join(ch if ch.isprintable() else "?" for ch in pick)
    return pick if len(pick) <= _GIT_SAID_MAX else pick[:_GIT_SAID_MAX - 3] + "..."


def replacements(root: Path) -> list[str]:
    """Object ids that `git replace` swaps for others in the checkout at `root` (sorted).
    `make` ignores them (`release-git-env-v1`); this is only so it can say so."""
    raw = _git_runner(root)("for-each-ref", "--format=%(refname)", "refs/replace/")
    names = (line.rsplit("/", 1)[-1] for line in raw.decode("utf-8", "replace").splitlines())
    return sorted(n for n in names if _HEX40.match(n))


def replacement_note(found: list[str]) -> str | None:
    """The `make` screen line for replacements found, or None."""
    if not found:
        return None
    shown = ", ".join(oid[:12] for oid in found[:_MAX_REPLACEMENTS_SHOWN])
    more = len(found) - min(len(found), _MAX_REPLACEMENTS_SHOWN)
    return (f"note ({GIT_ENV_RULE}): this checkout swaps {len(found)} git object(s) for others "
            f"(git replace: {shown}{f', and {more} more' if more else ''}); ignored, the "
            "release lists the commit's own files. If you didn't make them, find out who did "
            "(`git replace -l`)")


def _tree_entries(raw: bytes, fields: int) -> dict[str, list[str]]:
    """`path -> [mode, ...]` from `ls-tree -r -z` (mode type oid) or `ls-files -s -z`
    (mode oid stage) output."""
    out: dict[str, list[str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        head, _, path = record.partition(b"\t")
        parts = head.decode("ascii", "replace").split(" ")
        if len(parts) != fields or not path or not head.isascii():
            raise ReleaseError(f"git printed an entry this tool can't read: {record[:80]!r}")
        try:
            name = path.decode("utf-8")
        except UnicodeDecodeError:
            shown = "".join(ch if ch.isprintable() else "?"
                            for ch in path[:200].decode("utf-8", "backslashreplace"))
            raise ReleaseError(
                f"`{shown}`: this committed file name isn't UTF-8 text ({GIT_RUN_RULE}); "
                "release.json lists names as UTF-8, so rename it (`git mv`), commit, and "
                "make the release again") from None
        out[name] = parts
    return out


def _committed(root: Path) -> tuple[str, dict[str, tuple[str, str]], list[str]]:
    """The commit, its files under `root` (`path -> (mode, blob id)`), and every path where
    git's index differs from that commit (staged but not committed)."""
    git = _git_runner(root)
    commit = git("rev-parse", "--verify", "--quiet", "HEAD^{commit}").decode(
        "ascii", "replace").strip()
    if re.fullmatch(r"[0-9a-f]{64}", commit):
        raise ReleaseError(f"{root}: only SHA-1 git repositories are supported (the release "
                           "format records a 40-character commit id)")
    if not _HEX40.match(commit):
        raise ReleaseError(f"git printed a commit id this tool can't read: {commit[:80]!r}")
    tree = {p: (e[0], e[2]) for p, e in
            _tree_entries(git("ls-tree", "-r", "-z", commit, "--", "."), 3).items()}
    # `ls-files -s`: mode, blob id, merge stage (not 0 while a merge conflict is open).
    index = {p: (e[0], e[1], e[2]) for p, e in
             _tree_entries(git("ls-files", "-s", "-z", "--", "."), 3).items()}
    staged = sorted(p for p in set(tree) | set(index)
                    if p not in tree or p not in index or index[p] != (*tree[p], "0"))
    return commit, tree, staged


def _hash_committed_file(full: Path, oid_len: int) -> tuple[str, str, int]:
    """sha256, git blob id and size of a plain file, read once without following a final
    link or blocking on a pipe or device."""
    fd = _open_regular(full)
    with os.fdopen(fd, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        sha = hashlib.sha256()
        blob = hashlib.sha1(b"blob %d\0" % size) if oid_len == 40 else None
        read = 0
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            sha.update(chunk)
            if blob is not None:
                blob.update(chunk)
            read += len(chunk)
    if read != size:
        raise OSError(f"{full} changed size while it was read")
    return sha.hexdigest(), blob.hexdigest() if blob is not None else "", size


def committed_files(root: Path) -> tuple[list[dict[str, Any]], str]:
    """Every committed file under `root` as `{path, sha256, size}`, checked byte for byte
    against the commit (`release-git-v1`), and the commit id. Refuses anything that isn't
    exactly the commit: edited, missing or staged files, links, submodules."""
    root = Path(root)
    commit, tree, staged = _committed(root)
    real_root = os.path.realpath(root)
    problems: list[str] = [f"{p}: staged but not committed" for p in staged]
    files: list[dict[str, Any]] = []
    for rel in sorted(tree):
        mode, oid = tree[rel]
        bad = check_rel_path(rel)
        if bad:
            raise ReleaseError(f"{rel}: {bad}")
        if mode == "160000":
            problems.append(f"{rel}: is a submodule (a link to another repository); releases "
                            "hold plain files only")
            continue
        full = root / rel
        if mode not in _GIT_FILE_MODES or full.is_symlink():
            raise ReleaseError(f"{rel} is a symlink or not a regular file; releases hold "
                               "plain files only")
        if not os.path.lexists(full):
            problems.append(f"{rel}: committed but missing on disk")
            continue
        if os.path.realpath(full) != os.path.join(real_root, *rel.split("/")):
            problems.append(f"{rel}: reached through a link to a folder elsewhere; releases "
                            "hold plain files only")
            continue
        try:
            sha, blob, size = _hash_committed_file(full, len(oid))
        except OSError:
            raise ReleaseError(f"{rel} is a symlink or not a regular file; releases hold "
                               "plain files only") from None
        if blob != oid:
            problems.append(f"{rel}: the file on disk is not the committed one")
            continue
        files.append({"path": rel, "sha256": sha, "size": size})
    if problems:
        shown = problems[:_MAX_PROBLEMS_SHOWN]
        more = len(problems) - len(shown)
        raise ReleaseError(
            f"{root} has uncommitted changes ({GIT_RULE}): " + "; ".join(shown)
            + (f"; and {more} more" if more else "")
            + ". Commit or restore them so the release matches its commit (git status can "
            "miss edits hidden by skip-worktree, assume-unchanged or a clean filter; this "
            "check compares the bytes)")
    return files, commit


def git_tracked_files(root: Path) -> tuple[list[str], str]:
    """Files committed under `root` (relative to it) and the commit, after checking every
    one matches the commit byte for byte (`release-git-v1`)."""
    files, commit = committed_files(root)
    return [f["path"] for f in files], commit


def make_manifest(root: Path, name: str, version: str, now: float | None = None) -> dict[str, Any]:
    root = Path(root)
    files, commit = committed_files(root)
    if not files:
        raise ReleaseError(f"git tracks no files under {root}")
    manifest = {"format": MANIFEST_FORMAT, "rule": RULE, "name": name, "version": version,
                "source_commit": commit, "made_at": _now_iso(now), "files": files}
    problems = check_manifest(manifest)
    if problems:
        raise ReleaseError("; ".join(problems))
    return manifest


def sums_text(manifest: dict[str, Any]) -> str:
    """`sha256sum -c` compatible lines, so the files can be checked without this tool."""
    return "".join(f"{f['sha256']}  {f['path']}\n" for f in manifest["files"])


def check_release_names(out: Path) -> tuple[Path, Path, Path]:
    """Refuse `--out` before anything is hashed (`release-files-v1`).

    Before 0.5.134 only `Path.exists` was asked, after hashing: a link to nothing at
    `release.json`, `SHA256SUMS` or `release.sigs.json` passed it and the write then crashed
    with a traceback, in the SHA256SUMS case after release.json was already written (so the
    retry was refused as "already exists"). Every name is checked in any form now."""
    out = Path(out)
    if out.name == SUMS_NAME:
        raise ReleaseError(f"--out can't be named {SUMS_NAME}: that name is the checksum file "
                           f"written next to it. {MADE_NOTHING}")
    names = (out, out.with_name(SUMS_NAME), sigs_path_for(out))
    for path in names:
        if os.path.lexists(path):
            kind = ("a link" if path.is_symlink() else "a folder" if path.is_dir()
                    else "a file")
            raise ReleaseError(f"{say(str(path))} already exists ({kind}); releases are never "
                               f"overwritten. Pick an empty --out folder. {MADE_NOTHING}")
    for folder in (out.parent, *out.parent.parents):
        if os.path.lexists(folder):
            if not folder.is_dir():
                raise ReleaseError(f"{say(str(folder))} is not a folder, so --out can't go "
                                   f"inside it. {MADE_NOTHING}")
            break
    return names


def write_release(manifest: dict[str, Any], out: Path) -> Path:
    """Write release.json and SHA256SUMS whole, or neither (`release-files-v1`).

    Both are staged in full first, then linked into place without replacing any name. If
    SHA256SUMS can't be placed (a file appeared there, the disk filled up), the release.json
    this call just placed is taken back, so a retry isn't refused and no manifest sits
    beside someone else's checksum file. Returns the SHA256SUMS path."""
    out, sums, _sigs = check_release_names(out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ReleaseError(f"can't make folder {say(str(out.parent))}: "
                           f"{exc.strerror or exc}. {MADE_NOTHING}") from None
    staged_manifest = staged_sums = None
    try:
        staged_manifest = out_file.stage(out, _dump(manifest))
        staged_sums = out_file.stage(sums, sums_text(manifest).encode("utf-8"))
        out_file.place(staged_manifest, out, what="the release")
        placed = os.lstat(out)
        try:
            out_file.place(staged_sums, sums, what="the release")
        except out_file.OutFileError:
            _take_back(out, placed)
            raise
    except out_file.OutFileError as exc:
        raise ReleaseError(f"{exc}. The release was not written; fix that and run make "
                           "again.") from None
    finally:
        out_file.discard(staged_manifest)
        out_file.discard(staged_sums)
    return sums


def _take_back(path: Path, placed: os.stat_result) -> None:
    """Remove the file this run just placed at `path`, only if it is still that file."""
    try:
        now = os.lstat(path)
        if (now.st_dev, now.st_ino) == (placed.st_dev, placed.st_ino):
            path.unlink()
    except OSError:
        pass


# ---- signer list ------------------------------------------------------------------------

def check_signers(signers: Any) -> list[str]:
    if not isinstance(signers, dict):
        return ["signer list is not a JSON object"]
    problems: list[str] = []
    if signers.get("format") != SIGNERS_FORMAT:
        problems.append(f"signer list format must be {SIGNERS_FORMAT}")
    entries = signers.get("signers")
    if not isinstance(entries, list) or not entries:
        return problems + ["signer list has no signers"]
    names: set[str] = set()
    keys: set[str] = set()
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            problems.append(f"signer #{i + 1} is not an object")
            continue
        name, key = entry.get("name"), entry.get("public_key")
        if not isinstance(name, str) or not NAME_RE.match(name):
            problems.append(f"signer #{i + 1}: name must be lowercase letters, digits, - or _")
        elif name in names:
            problems.append(f"signer {name} listed twice")
        names.add(name if isinstance(name, str) else "")
        try:
            parse_public_key(key if isinstance(key, str) else "")
            if key != key.strip().lower():
                raise ValueError
        except ValueError:
            problems.append(f"signer #{i + 1}: public_key must be 64 lowercase hex characters")
            continue
        if key in keys:
            problems.append(f"signer #{i + 1}: the same public key is listed twice (one key "
                            "must not count as two people)")
        keys.add(key)
    threshold = signers.get("threshold")
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        problems.append("threshold must be a whole number")
    elif threshold < MIN_THRESHOLD:
        problems.append(f"threshold must be at least {MIN_THRESHOLD}: one person alone must "
                        "not be able to sign a release")
    elif threshold > len(entries):
        problems.append(f"threshold {threshold} is more than the {len(entries)} signers listed")
    return problems


def load_signers(path: Path) -> dict[str, Any]:
    signers = _load_json(path, "signer list")
    problems = check_signers(signers)
    if problems:
        raise ReleaseError("signer list: " + "; ".join(problems))
    return signers


# ---- signatures -------------------------------------------------------------------------

def sigs_path_for(manifest_path: Path) -> Path:
    manifest_path = Path(manifest_path)
    stem = manifest_path.name[:-5] if manifest_path.name.endswith(".json") else manifest_path.name
    return manifest_path.with_name(stem + ".sigs.json")


def signed_fields(manifest: dict[str, Any]) -> dict[str, Any]:
    return {"purpose": SIGN_PURPOSE, "name": manifest["name"], "version": manifest["version"],
            "release_sha256": manifest_sha256(manifest)}


def sign_release(manifest_path: Path, key_path: Path, signer_name: str,
                 sigs_path: Path | None = None, now: float | None = None) -> dict[str, Any]:
    """Add one signer's signature to the release's signature file (created if missing)."""
    if not isinstance(signer_name, str) or not NAME_RE.match(signer_name):
        raise ReleaseError("signer name must be lowercase letters, digits, '-' or '_'")
    manifest = _load_json(manifest_path, "release manifest")
    problems = check_manifest(manifest)
    if problems:
        raise ReleaseError("won't sign a malformed release: " + "; ".join(problems))
    key_path = Path(key_path)
    if not key_path.exists():
        raise ReleaseError(f"{key_path} does not exist (plug in the key's drive?)")
    try:
        signer = ManifestSigner.load(key_path)
    except SigningKeyError as exc:
        raise ReleaseError(str(exc)) from exc
    sigs_path = Path(sigs_path) if sigs_path else sigs_path_for(manifest_path)
    release_sha = manifest_sha256(manifest)
    # The signature covers only the release, never the signature file, so it is made before
    # the lock and nothing here waits on another signer.
    entry = {"signer": signer_name, "public_key": signer.public_key_hex,
             "signature": signer.sign(signed_fields(manifest)), "signed_at": _now_iso(now)}
    # release-lock-v1 (app/release_lock.py): read, check and write the signature file under
    # one lock, so two signers at once can't drop each other's signature.
    sigs_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with release_lock.hold(sigs_path):
            _add_signature(sigs_path, release_sha, entry)
    except (release_lock.ReleaseBusy, secret_file.UnsafeFileError) as exc:
        raise ReleaseError(str(exc)) from None
    return entry


def _add_signature(sigs_path: Path, release_sha: str, entry: dict[str, Any]) -> None:
    """Read the signature file, check it, add `entry`, write it back. Call only while
    holding `release_lock.hold(sigs_path)`."""
    if sigs_path.exists():
        sigs = _load_json(sigs_path, "signature file")
        if not isinstance(sigs, dict) or sigs.get("format") != SIGS_FORMAT \
                or not isinstance(sigs.get("signatures"), list):
            raise ReleaseError(f"{sigs_path} is not a {SIGS_FORMAT} file")
        if sigs.get("release_sha256") != release_sha:
            raise ReleaseError(f"{sigs_path} belongs to a different release (or this one "
                               "was changed after others signed it)")
    else:
        sigs = {"format": SIGS_FORMAT, "release_sha256": release_sha, "signatures": []}
    for existing in sigs["signatures"]:
        if not isinstance(existing, dict):
            continue
        if existing.get("signer") == entry["signer"]:
            raise ReleaseError(f"{entry['signer']} has already signed this release")
        if existing.get("public_key") == entry["public_key"]:
            raise ReleaseError("this key has already signed this release under the name "
                               f"{existing.get('signer')!r}")
    sigs["signatures"].append(entry)
    data = _dump(sigs)
    if sigs_path.exists():
        _replace(sigs_path, data)
    else:
        try:
            _write_new(sigs_path, data)
        except FileExistsError:  # written by something that doesn't take the lock
            raise ReleaseError(f"{sigs_path} appeared while signing; nothing was changed, "
                               "sign again") from None


def keygen(out: Path, name: str) -> dict[str, str]:
    """New signer key, owner-only, never overwriting and never inside a git folder."""
    if not NAME_RE.match(name or ""):
        raise ReleaseError("signer name must be lowercase letters, digits, '-' or '_'")
    out = Path(out)
    if out.exists():
        raise ReleaseError(f"{out} already exists; never overwrite a signing key")
    repo = inside_git_folder(out)
    if repo is not None:
        raise ReleaseError(f"{out} is inside the git folder {repo}; keep signing keys out of "
                           "repositories (a USB stick or ~/bnh-private)")
    try:
        signer = ManifestSigner.load_or_create(out)
    except SigningKeyError as exc:  # incl. `code-before-keys-v1`
        raise ReleaseError(str(exc)) from None
    return {"name": name, "public_key": signer.public_key_hex,
            "fingerprint": signer.fingerprint}


# ---- verify -----------------------------------------------------------------------------

# ---- the release folder on disk (`release-folder-v1`) -----------------------------------
#
# `verify --root` is run on a folder someone else handed over (a download, a USB stick, a
# "fixed" copy). Python runs more than `.py` files: a sourceless `json.pyc` or an extension
# module `json.so` next to the code shadows the standard library (the folder is first on
# sys.path under `python -m`), a `__pycache__/worker.cpython-313.pyc` whose header matches
# the source's time and size is run *instead of* the checked source, and a linked folder
# named like a module is imported through the link. All three passed `release-sign-v1`
# and ran their code (see tests/test_release_folder.py). Now anything Python could import
# that isn't in the signed release is a problem, and a compiled cache only passes when it
# is byte-for-byte what this Python builds from the checked source.

FOLDER_RULE = "release-folder-v1"
# Every ending Python can import or load (plus `.pth`, `.pyw`, `.pyd` and the old `.pyo`).
CODE_SUFFIXES = tuple(sorted(set(importlib.machinery.all_suffixes())
                             | {".py", ".pyc", ".pyo", ".pyw", ".pyd", ".pth", ".so"}))
CACHE_NAME_RE = re.compile(r"^(?P<stem>[^./]+)\.(?P<tag>[^./]+)(?:\.opt-(?P<opt>[12]))?\.pyc\Z")
MAX_FOLDER_ENTRIES = 100_000  # an honest prototype/ holds a few hundred
MAX_LISTED_NOTES = 50         # extra non-code files listed one by one before summarising


def _open_regular(full: Path) -> int:
    """File descriptor for a plain file, never following a final symlink and never
    blocking on a pipe or device. Raises OSError otherwise."""
    fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{full} is not a regular file")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_regular(full: Path, size: int) -> bytes | None:
    """The file's bytes if it is a plain file of exactly `size` bytes, else None. Reads at
    most `size + 1` bytes (the signed size), so a huge file is never read in full."""
    try:
        fd = _open_regular(full)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(size + 1)
    return data if len(data) == size else None


def expected_cache(source: bytes, source_path: Path, source_mtime: float, flags: int,
                   opt: int) -> bytes | None:
    """The exact `.pyc` this Python writes for `source` (CPython's layout: magic, flags,
    then time+size or a source hash, then the compiled code). Our own compile of a source
    that already matched its signed hash; untrusted cache bytes are only compared, never
    unmarshalled (marshal isn't safe on hostile data)."""
    if flags not in (0, 1, 3):
        return None
    try:
        code = compile(source, str(source_path), "exec", dont_inherit=True, optimize=opt)
    except (SyntaxError, ValueError):
        return None
    head = bytearray(importlib.util.MAGIC_NUMBER) + flags.to_bytes(4, "little")
    if flags == 0:
        head += (int(source_mtime) & 0xFFFFFFFF).to_bytes(4, "little")
        head += (len(source) & 0xFFFFFFFF).to_bytes(4, "little")
    else:
        head += importlib.util.source_hash(source)
    return bytes(head) + marshal.dumps(code)


def _is_code(name: str) -> bool:
    return name.endswith(CODE_SUFFIXES)


def _scan_folder(root: Path, listed: set[str]) -> tuple[list[str], list[str], list[str]]:
    """Walk the folder without following links. Returns (problems, extra non-code files,
    `__pycache__` folders to check). Hidden names and IGNORED_DIRS are skipped."""
    problems: list[str] = []
    extras: list[str] = []
    caches: list[str] = []
    stack = [""]
    seen = 0
    while stack:
        rel_dir = stack.pop()
        try:
            with os.scandir(root / rel_dir if rel_dir else root) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            problems.append(f"{rel_dir or '.'}/: can't read this folder, so can't confirm "
                            "it holds no extra code (fix its permissions and check again)")
            continue
        for entry in entries:
            seen += 1
            if seen > MAX_FOLDER_ENTRIES:
                problems.append(f"more than {MAX_FOLDER_ENTRIES} files and folders; not an "
                                "honest worker folder (stopped looking)")
                return problems, extras, caches
            name = entry.name
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if name.startswith("."):
                continue
            try:
                is_link = entry.is_symlink()
                is_dir = not is_link and entry.is_dir(follow_symlinks=False)
            except OSError:
                problems.append(f"{rel}: can't be inspected")
                continue
            if is_dir:
                if name == "__pycache__":
                    caches.append(rel)
                elif name not in IGNORED_DIRS:
                    stack.append(rel)
                continue
            if rel in listed:
                continue  # compared against its signed hash in check_files
            if is_link:
                if name in IGNORED_DIRS:
                    continue
                problems.append(f"{rel}: link not in the signed release (a link can bring "
                                "in code from anywhere; Python follows it)")
            elif _is_code(name):
                problems.append(f"{rel}: Python code not in the signed release (Python can "
                                "import it)")
            else:
                extras.append(rel)
    return problems, extras, caches


def _check_cache_folder(root: Path, rel_dir: str, verified: dict[str, dict[str, Any]],
                        problems: list[str], notes: list[str]) -> None:
    """Every cache in one `__pycache__` that Python might load must be exactly what this
    Python builds from the checked source next to it."""
    folder = root / rel_dir
    parent = rel_dir.rsplit("/", 1)[0] if "/" in rel_dir else ""
    fix = ("delete the __pycache__ folders and check again (always safe: Python rebuilds "
           "them from the checked source)")
    unused = 0
    other_tags: dict[str, int] = {}  # caches from another Python, one line per version
    try:
        with os.scandir(folder) as it:
            entries = sorted(it, key=lambda e: e.name)
    except OSError:
        problems.append(f"{rel_dir}/: can't read this folder, so can't check its caches; {fix}")
        return
    for entry in entries[:MAX_FOLDER_ENTRIES]:
        rel = f"{rel_dir}/{entry.name}"
        try:
            plain = entry.is_file(follow_symlinks=False)
        except OSError:
            plain = False
        if not plain:
            problems.append(f"{rel}: not a plain file inside a Python cache folder; {fix}")
            continue
        m = CACHE_NAME_RE.match(entry.name)
        source_rel = f"{parent}/{m['stem']}.py" if (m and parent) else (
            f"{m['stem']}.py" if m else "")
        if not m or source_rel not in verified:
            unused += 1  # Python never looks this name up (or its source isn't in the release)
            continue
        if m["tag"] != sys.implementation.cache_tag:
            other_tags[m["tag"]] = other_tags.get(m["tag"], 0) + 1
            continue
        src = verified[source_rel]
        if src.get("data") is None:
            continue  # its source already failed; that problem is reported
        expected = None
        fd = None
        try:
            fd = _open_regular(root / rel)
            with os.fdopen(fd, "rb") as fh:
                fd = None
                head = fh.read(16)
                if len(head) == 16:
                    flags = int.from_bytes(head[4:8], "little")
                    expected = expected_cache(src["data"], src["path"], src["mtime"], flags,
                                              int(m["opt"] or 0))
                # Reads at most one byte past the expected length: enough to see extra data.
                ok = expected is not None and head + fh.read(len(expected)) == expected
        except OSError:
            ok = False
        finally:
            if fd is not None:
                os.close(fd)
        if not ok:
            problems.append(f"{rel}: compiled cache doesn't match the checked source; Python "
                            f"could run it instead of {source_rel}; {fix}")
    for tag, count in sorted(other_tags.items()):
        problems.append(f"{rel_dir}/: {count} cache file(s) compiled by another Python "
                        f"({tag}); this check can only compare "
                        f"{sys.implementation.cache_tag} caches; {fix}")
    if unused:
        notes.append(f"{rel_dir}/: {unused} cache file(s) Python won't load for this release "
                     "(other tools, or files no longer in the release); left alone")


def check_files(manifest: dict[str, Any], root: Path) -> tuple[list[str], list[str]]:
    """Compare the folder on disk with the manifest (`release-folder-v1`). Problems: a
    listed file missing, changed, linked or outside; anything Python could import that isn't
    listed (`.py`, `.pyc`, `.so`, `.pth`...); a link; a compiled cache that isn't exactly
    what this Python builds from the checked source; a folder that can't be read. Other
    extra files are notes (rigs keep logs and reports there)."""
    root = Path(root)
    problems: list[str] = []
    notes: list[str] = []
    resolved_root = root.resolve()
    verified: dict[str, dict[str, Any]] = {}
    for entry in manifest["files"]:
        rel = entry["path"]
        full = root / PurePosixPath(rel)
        try:
            inside = full.resolve().is_relative_to(resolved_root)
        except OSError:
            inside = False
        if full.is_symlink() or not inside:
            problems.append(f"{rel}: is a symlink or points outside the release folder")
            verified[rel] = {}
            continue
        if not full.exists():
            problems.append(f"{rel}: missing")
            verified[rel] = {}
            continue
        data = _read_regular(full, entry["size"])
        if data is None and not full.is_file():
            problems.append(f"{rel}: not a plain file (a pipe, device or folder)")
            verified[rel] = {}
            continue
        if data is None or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            problems.append(f"{rel}: contents differ from the signed release")
            verified[rel] = {}
            continue
        verified[rel] = {"data": data if rel.endswith(".py") else None,
                         "path": resolved_root / PurePosixPath(rel),
                         "mtime": full.stat().st_mtime}
    scan_problems, extras, caches = _scan_folder(root, set(verified))
    problems += scan_problems
    for rel_dir in caches:
        _check_cache_folder(root, rel_dir, verified, problems, notes)
    for rel in extras[:MAX_LISTED_NOTES]:
        notes.append(f"{rel}: extra file not in the release (not code; left alone)")
    if len(extras) > MAX_LISTED_NOTES:
        notes.append(f"... and {len(extras) - MAX_LISTED_NOTES} more extra files (not code)")
    return problems, notes


SUMS_EXTRA_BYTES = 64 * 1024  # how much past the expected length is read to describe a mismatch


def _read_sums(path: Path, limit: int) -> tuple[str, bytes]:
    """("missing" | "unsafe:<why>" | "read", bytes). Never follows a link, never blocks on a
    pipe, never reads more than `limit` bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return "missing", b""
    except OSError as exc:
        if exc.errno == errno.ELOOP or os.path.islink(path):
            return "unsafe:is a link (a link can point at any file)", b""
        return f"unsafe:can't be read ({exc.strerror or exc})", b""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "unsafe:is not a plain file", b""
        chunks, left = [], limit
        while left > 0:
            chunk = os.read(fd, min(left, 1 << 16))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return "read", b"".join(chunks)
    except OSError as exc:
        return f"unsafe:can't be read ({exc.strerror or exc})", b""
    finally:
        os.close(fd)


def check_sums(manifest: dict[str, Any], sums_path: Path) -> tuple[str, list[str], list[str]]:
    """Is the SHA256SUMS next to the release exactly the signed list (`release-files-v1`)?

    The Stay Safe page's step 1 is `sha256sum -c SHA256SUMS`, but nothing signs that file: a
    copy rewritten to match a swapped file says "OK" there. Before 0.5.134 `verify` never
    looked at it. Returns (status, problems, notes); status is "match", "missing" or
    "differs". A missing file is only a note (step 2 checks the files itself)."""
    expected = sums_text(manifest).encode("utf-8")
    how, data = _read_sums(sums_path, len(expected) + SUMS_EXTRA_BYTES)
    name = say(str(sums_path))
    if how == "missing":
        note = (f"no {SUMS_NAME} at {name}: step 1 (`sha256sum -c`) has nothing to check; "
                "the signed release.json still lists every file")
        return "missing", [], [note]
    if how.startswith("unsafe:"):
        return "differs", [f"{SUMS_NAME} at {name} {how[7:]}; don't use it for step 1"], []
    if data == expected:
        return "match", [], []
    want = {f["path"]: f["sha256"] for f in manifest["files"]}
    seen: dict[str, str] = {}
    odd = 0
    for line in data.decode("utf-8", "replace").splitlines():
        digest, sep, path = line.partition("  ")
        if not sep:
            digest, sep, path = line.partition(" *")  # sha256sum's binary-mode marker
        if not sep or not HEX64.match(digest.lower()):
            odd += 1
            continue
        seen[path] = digest.lower()
    changed = sorted(p for p in seen if p in want and seen[p] != want[p])
    extra = sorted(p for p in seen if p not in want)
    missing = sorted(p for p in want if p not in seen)

    def some(paths: list[str]) -> str:
        shown = ", ".join(say(p, 80) for p in paths[:3])
        return shown + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")

    detail = []
    if changed:
        detail.append(f"{len(changed)} listed with another hash ({some(changed)})")
    if extra:
        detail.append(f"{len(extra)} not in the signed release ({some(extra)})")
    if missing:
        detail.append(f"{len(missing)} signed files left out ({some(missing)})")
    if odd:
        detail.append(f"{odd} lines that aren't 'hash  file'")
    if len(data) > len(expected) + SUMS_EXTRA_BYTES - 1:
        detail.append("much longer than the signed list")
    if not detail:
        detail.append("same files and hashes, written differently")
    problem = (f"{SUMS_NAME} at {name} is not the signed list of files: " + "; ".join(detail)
               + ". Step 1 (`sha256sum -c`) can't be trusted with this copy: it was changed, "
               "or belongs to another release")
    return "differs", [problem], []


def _under(path: str, folder: str) -> bool:
    """True when `path` is `folder` or inside it (folders compared, not text prefixes)."""
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # different drives
        return False


def place_findings(manifest_path: Path, signers_path: Path, *,
                   root: Path | None = None) -> tuple[list[str], list[str]]:
    """(problems, notes) about *where* the signer list and the checker are (`signers-place-v1`).

    A signer list inside `root` or in the manifest's folder came with the release: a fake
    release can bring a list naming its own keys and pass with it. Both the path as given and
    where its links lead count, so a link either way doesn't hide it. The checker running from
    inside `root` is only a note: that's normal in your own checkout, and a fake checker
    wouldn't print it anyway; it's there to nudge an honest reader to use their own copy."""
    problems: list[str] = []
    notes: list[str] = []
    given = os.path.abspath(signers_path)
    places = {given, os.path.realpath(signers_path)}
    homes = {os.path.dirname(os.path.abspath(manifest_path)),
             os.path.dirname(os.path.realpath(manifest_path))}
    folders = set()
    if root is not None:
        folders = {os.path.abspath(root), os.path.realpath(root)}
    came = any(_under(p, f) for p in places for f in folders) \
        or any(os.path.dirname(p) in homes for p in places)
    if came:
        problems.append(
            f"the signer list {say(str(signers_path), 200)} came with the release (it is "
            "inside the folder being checked or next to release.json). A fake release brings "
            f"its own list naming its own keys. Use {SIGNERS_HOME} from your own copy of the "
            "GitHub repo (its top folder), never one from the download")
    checker = os.path.realpath(__file__)
    if any(_under(checker, f) for f in folders):
        notes.append(
            "this check is running from inside the folder it checks. That's fine for your own "
            "checkout; for a download, run it from your own copy of the GitHub repo, because a "
            "fake copy's checker can say OK to anything")
    return problems, notes


def verify_release(manifest_path: Path, signers_path: Path, *, sigs_path: Path | None = None,
                   root: Path | None = None, not_older_than: str | None = None,
                   sums_path: Path | None = None) -> dict[str, Any]:
    """Full check. Returns a `bnh-release-check/1` report; `ok` is True only if every check
    passed. Raises ReleaseError for unusable inputs (missing files, bad signer list)."""
    signers = load_signers(signers_path)
    manifest = _load_json(manifest_path, "release manifest")
    sigs_path = Path(sigs_path) if sigs_path else sigs_path_for(manifest_path)
    sigs = _load_json(sigs_path, "signature file")
    problems = check_manifest(manifest)
    notes: list[str] = []
    report: dict[str, Any] = {"format": CHECK_FORMAT, "rule": RULE,
                              "threshold": signers["threshold"],
                              "signers_listed": len(signers["signers"]),
                              "valid_signers": [], "ok": False}
    if problems:
        report["problems"] = problems
        report["notes"] = notes
        return report
    report.update(name=manifest["name"], version=manifest["version"],
                  source_commit=manifest["source_commit"], files=len(manifest["files"]),
                  release_sha256=manifest_sha256(manifest))
    pinned = {s["name"]: s["public_key"] for s in signers["signers"]}
    fields = signed_fields(manifest)
    valid: list[str] = []
    if not isinstance(sigs, dict) or sigs.get("format") != SIGS_FORMAT \
            or not isinstance(sigs.get("signatures"), list):
        problems.append(f"signature file is not a {SIGS_FORMAT} file")
    else:
        if sigs.get("release_sha256") != report["release_sha256"]:
            problems.append("signature file names a different release_sha256 (the release "
                            "was changed after signing, or the files were mixed up)")
        counted_keys: set[str] = set()
        for i, entry in enumerate(sigs["signatures"]):
            if not isinstance(entry, dict):
                problems.append(f"signature #{i + 1} is not an object")
                continue
            who, key, sig = entry.get("signer"), entry.get("public_key"), entry.get("signature")
            if who not in pinned:
                notes.append(f"signature #{i + 1} from {who!r}: not on your signer list; "
                             "not counted")
                continue
            if key != pinned[who]:
                problems.append(f"signature #{i + 1} claims to be {who} but uses a different "
                                "key than your signer list pins")
                continue
            if not verify_manifest(fields, sig if isinstance(sig, str) else "", key):
                problems.append(f"signature #{i + 1} from {who} does not match this release")
                continue
            if who in valid or key in counted_keys:
                notes.append(f"signature #{i + 1}: {who} signed twice; counted once")
                continue
            valid.append(who)
            counted_keys.add(key)
    report["valid_signers"] = sorted(valid)
    if len(valid) < signers["threshold"]:
        problems.append(f"only {len(valid)} of the required {signers['threshold']} different "
                        "signers signed this release")
    if not_older_than is not None:
        try:
            floor = Version(not_older_than)
        except InvalidVersion as exc:
            raise ReleaseError(f"--not-older-than {not_older_than!r} is not a version") from exc
        if Version(manifest["version"]) < floor:
            problems.append(f"version {manifest['version']} is older than {not_older_than} "
                            "(an old signed release could bring back a fixed bug)")
    place_problems, place_notes = place_findings(manifest_path, signers_path, root=root)
    problems += place_problems
    notes += place_notes
    report["place_rule"] = PLACE_RULE
    sums_path = Path(sums_path) if sums_path else Path(manifest_path).with_name(SUMS_NAME)
    sums_status, sums_problems, sums_notes = check_sums(manifest, sums_path)
    problems += sums_problems
    notes += sums_notes
    report["sha256sums"] = sums_status
    report["files_rule"] = FILES_RULE
    if root is not None:
        file_problems, file_notes = check_files(manifest, root)
        problems += file_problems
        notes += file_notes
        report["checked_root"] = True
        report["folder_rule"] = FOLDER_RULE
    else:
        report["checked_root"] = False
        notes.append("files on disk not checked (no --root given)")
    report["problems"] = problems
    report["notes"] = notes
    report["ok"] = not problems
    return report


def report_text(report: dict[str, Any]) -> str:
    # File names come from someone else's folder: print them without terminal control codes.
    lines = []
    if report.get("name"):
        lines.append(f"release {say(report['name'])} {say(report['version'])} "
                     f"(commit {report['source_commit'][:12]}, {report['files']} files)")
    lines.append(f"signers: {len(report['valid_signers'])} valid of {report['threshold']} "
                 f"required ({', '.join(report['valid_signers']) or 'none'})")
    for p in report["problems"]:
        lines.append(f"FAIL  {say(p, 600)}")
    for n in report["notes"]:
        lines.append(f"note  {say(n, 600)}")
    lines.append("OK: enough different signers signed exactly these files" if report["ok"]
                 else "NOT OK: don't run this release")
    return "\n".join(lines)


# ---- CLI --------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.release",
                                     description="Signed worker releases (several signers)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("keygen", help="make one signer's private key (outside git)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--name", required=True)
    p = sub.add_parser("make", help="list every git-tracked file with its sha256")
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--name", default="bnh-worker")
    p.add_argument("--version", required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("sign", help="add your signature to a release")
    p.add_argument("manifest", type=Path)
    p.add_argument("--key", type=Path, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--sigs", type=Path, default=None)
    p = sub.add_parser("verify", help="check signatures (and files with --root)")
    p.add_argument("manifest", type=Path)
    p.add_argument("--signers", type=Path, required=True)
    p.add_argument("--sigs", type=Path, default=None)
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--not-older-than", default=None)
    p.add_argument("--sums", type=Path, default=None,
                   help="the SHA256SUMS to compare with the signed list (default: next to "
                        "the manifest)")
    p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "keygen":
            info = keygen(args.out, args.name)
            print(f"Created {args.out} (readable by you only). Never share or commit it.")
            print(f"fingerprint {info['fingerprint']}")
            print("Add this line to the signer list:")
            print(json.dumps({"name": info["name"], "public_key": info["public_key"]}))
            return 0
        if args.cmd == "make":
            if not NAME_RE.match(args.name):
                raise ReleaseError("--name must be lowercase letters, digits, '-' or '_'")
            check_release_names(args.out)  # before hashing anything (release-files-v1)
            for line in find_git()[1]:  # copies of git passed over (release-git-v1)
                print(f"note ({GIT_RULE}): passed over {line}", file=sys.stderr)
            # Named first, so a refusal below ("not the committed one") has its reason
            # on screen (release-git-env-v1).
            note = replacement_note(replacements(args.root))
            if note:
                print(note, file=sys.stderr)
            manifest = make_manifest(args.root, args.name, args.version)
            sums = write_release(manifest, args.out)
            print(f"Wrote {args.out} and {sums}: {len(manifest['files'])} files from commit "
                  f"{manifest['source_commit'][:12]}.")
            print(f"release_sha256 {manifest_sha256(manifest)}")
            print("Next: each signer runs `python -m app.release sign` with their own key.")
            return 0
        if args.cmd == "sign":
            entry = sign_release(args.manifest, args.key, args.name, args.sigs)
            print(f"Signed as {entry['signer']} "
                  f"(key {fingerprint(entry['public_key'])}).")
            return 0
        report = verify_release(args.manifest, args.signers, sigs_path=args.sigs,
                                root=args.root, not_older_than=args.not_older_than,
                                sums_path=args.sums)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else report_text(report))
        return 0 if report["ok"] else 1
    except ReleaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
