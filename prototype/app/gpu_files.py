"""Who else can change the GPU driver code and shader cache llama-cli loads (`gpu-files-v1`,
code audit ninety-ninth pass).

`run-files-v1` (0.5.137) checks the llama-cli program and the model file. But llama-cli
(llama.cpp's Vulkan build) also loads a **GPU driver** into itself, and `llm-run-v1` passes it
the settings that choose which one: `VK_DRIVER_FILES` and its older name `VK_ICD_FILENAMES`.
Each names driver *manifests* (small JSON files) or folders of them, and each manifest names a
driver library (`library_path`) that the Vulkan loader opens inside llama-cli. A library's
code runs the moment it is opened, as the rig's owner, in the process holding the prompt.

Shown on 0.5.174 on this cloud machine with the real Vulkan loader (libvulkan 1.3.275), a
stand-in llama-cli that starts Vulkan the way llama.cpp does, and the real `nobody` account:

    VK_DRIVER_FILES=/tmp/bnh-gpu-repro/icd.d   (a shared drivers folder: chmod 777, no sticky)
    nobody: cp evil.so icd.d/libvk_fast.so; write icd.d/fast_icd.json -> "./libvk_fast.so"
    run_files.check(llama-cli, model) -> []      (nothing wrong as far as it could see)
    llm_runner.run(..., "the REAL hidden-test prompt")
      -> /tmp/bnh-gpu-repro/stolen.txt: "uid=0 read prompt: the REAL hidden-test prompt"

The same planted code could just as well change the answer, so an honest rig fails its
checks. Mesa's shader cache (`MESA_SHADER_CACHE_DIR`, older Mesa: `MESA_GLSL_CACHE_DIR`) is
the same kind of hole one step removed: the compiled GPU programs in it are loaded back
without being rebuilt, so someone who can write there can change what the card computes.

The rules, checked before every AI job and when the worker starts (a problem then means the
rig doesn't offer AI jobs and says why, like `run-files-v1`):

  1. Every entry in `VK_DRIVER_FILES` / `VK_ICD_FILENAMES` (colon-separated) is a full path
     (llama-cli runs inside a private folder, so a relative one would point at nothing) to
     a manifest or a folder of them that exists.
  2. A manifest passes `run-files-v1` (yours or root's, nobody else can change it, no folder
     above it others can swap files in) and is a driver manifest whose `library_path` the
     loader can be shown to mean: a bare file name is looked up in the system's library
     folders (llama-cli gets no `LD_LIBRARY_PATH`), anything with a `/` is a file that must
     pass `run-files-v1` too (a relative one is read next to the manifest, as the loader does).
  3. A drivers folder is yours or root's and **nobody else can add files to it, sticky bit
     or not**: the loader opens every `.json` in it, so a new file is as bad as a changed one.
  4. A shader cache folder named by `MESA_SHADER_CACHE_DIR` / `MESA_GLSL_CACHE_DIR` is a full
     path that exists, is yours or root's, nobody else can add files to it (sticky or not:
     cache entries are new files with names anyone can work out), the same for its
     `mesa_shader_cache*` entries (and none is a link), and no folder above it lets others
     swap it.

Mesa and RADV settings that make the driver *read* files the project can't vet one by one
(shader replacement folders, read-only shader databases, counter and rate config files) are
held back: `llm_runner.child_env` never passes them to llama-cli. They are debugging knobs a
compute run doesn't need. See `HELD_BACK`.

Honest limits: this guards against *other accounts* on the rig, not against root or
programs running as the rig's owner. A bare `library_path` and the default driver list are
the system's own files (root's), which this doesn't re-check. Mesa's default cache folder
(`~/.cache/mesa_shader_cache`, as llama-cli gets no `XDG_CACHE_HOME`) is in the owner's own
home folder and isn't checked here; files *inside* a cache folder are not checked one by one.
Tested with the real Vulkan loader and planted libraries; no GPU, no real driver and no
Mesa ran here. Standard library only.
"""
from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path

from . import run_files
from .env_file import _others, _ours, _shown

RULE = "gpu-files-v1"

# The settings llm_runner passes that name driver manifests (the loader reads the first that
# is set; both are checked so switching between them can't skip a check).
DRIVER_VARS = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES")
# Shader cache folders (the second is the name older Mesa releases read).
CACHE_VARS = ("MESA_SHADER_CACHE_DIR", "MESA_GLSL_CACHE_DIR")
# Never passed to llama-cli: each makes the driver read files from a place named in it.
HELD_BACK = frozenset({
    "MESA_SHADER_READ_PATH", "MESA_SPIRV_READ_PATH",
    "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS", "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST",
    "RADV_SPM_COUNTERS_CONFIG", "RADV_FORCE_VRS_CONFIG_FILE",
})

MAX_MANIFEST_BYTES = 64 * 1024
MAX_FOLDER_MANIFESTS = 64

_POSIX = os.name == "posix"


def held_back(environ: Mapping[str, str] | None = None) -> list[str]:
    """The HELD_BACK settings that are set (non-empty) here, sorted."""
    env = os.environ if environ is None else environ
    return sorted(name for name in HELD_BACK if env.get(name, "").strip())


def _strict_folder(folder: Path, what: str) -> list[str]:
    """Rule 3/4: the folder itself is yours or root's and nobody else can add files to it
    (the sticky bit doesn't help: new files are the danger), then every folder above it."""
    try:
        info = os.stat(folder)
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be checked ({exc.strerror or 'error'})"]
    if not stat.S_ISDIR(info.st_mode):
        return [f"the {what} ({_shown(folder)}) is not a folder"]
    if not _POSIX:
        return []
    found: list[str] = []
    if not _ours(info):
        found.append(f"the {what} ({_shown(folder)}) belongs to another user (uid "
                     f"{info.st_uid}), who can put files in it; use a folder of your own")
    elif _others(info, 0o222, folder) and info.st_mode & stat.S_ISVTX:
        found.append(f"the {what} ({_shown(folder)}) is a shared folder (like /tmp) where "
                     f"anyone can add files; use a folder of your own (mkdir -m 700)")
    elif _others(info, 0o222, folder):
        found.append(f"other users can add files to the {what} ({_shown(folder)}); run: "
                     f"chmod go-w {_shown(folder.resolve())}, then check every file in it is "
                     f"yours")
    for above in run_files._folders(folder):
        problem = run_files._folder_problem(above, what)
        if problem is not None:
            found.append(problem)
    return found


def _library_problems(manifest: Path, library_path: object) -> list[str]:
    """Rule 2, second half: where the loader will look for the driver library."""
    what = "Vulkan driver library"
    if not isinstance(library_path, str) or not library_path or "\x00" in library_path:
        return [f"the Vulkan driver manifest {_shown(manifest)} has no usable library_path"]
    if "/" not in library_path:
        return []  # looked up in the system's library folders (llama-cli gets no LD_LIBRARY_PATH)
    if os.path.isabs(library_path):
        places = [Path(library_path)]
    else:  # relative to the manifest's folder, as the loader opens it (and its real folder)
        places = [manifest.absolute().parent / library_path,
                  manifest.resolve().parent / library_path]
    found: list[str] = []
    for place in dict.fromkeys(places):
        found.extend(run_files.problems(place, f"{what} named by {_shown(manifest)}"))
    return found


def _manifest_problems(manifest: Path) -> list[str]:
    what = "Vulkan driver manifest"
    found = run_files.problems(manifest, what)
    if found:
        return found  # not safe to read, or can't be read: nothing more to learn from it
    try:
        with open(manifest, "rb") as fh:
            raw = fh.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        return [f"the {what} ({_shown(manifest)}) can't be read ({exc.strerror or 'error'})"]
    if len(raw) > MAX_MANIFEST_BYTES:
        return [(f"the {what} ({_shown(manifest)}) is larger than "
                 f"{MAX_MANIFEST_BYTES // 1024} KiB")]
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return [f"the {what} ({_shown(manifest)}) is not valid JSON"]
    icd = data.get("ICD") if isinstance(data, dict) else None
    if not isinstance(icd, dict):
        return [f"{_shown(manifest)} is not a Vulkan driver manifest (no \"ICD\" section)"]
    return _library_problems(manifest, icd.get("library_path"))


def _entry_problems(name: str, entry: str) -> list[str]:
    if not os.path.isabs(entry):
        return [(f"{name} entry {_shown(entry)} is not a full path (llama-cli runs in a private "
                 f"folder, so it would point at nothing)")]
    path = Path(entry)
    if path.is_dir():
        found = _strict_folder(path, f"Vulkan drivers folder named by {name}")
        if found:
            return found
        try:
            manifests = sorted(p for p in path.iterdir() if p.name.endswith(".json"))
        except OSError as exc:
            return [(f"the Vulkan drivers folder {_shown(path)} can't be listed "
                     f"({exc.strerror or 'error'})")]
        if len(manifests) > MAX_FOLDER_MANIFESTS:
            return [(f"the Vulkan drivers folder {_shown(path)} holds more than "
                     f"{MAX_FOLDER_MANIFESTS} manifests")]
        out: list[str] = []
        for manifest in manifests:
            out.extend(_manifest_problems(manifest))
        return out
    if not os.path.lexists(path):
        return [f"{name} names {_shown(path)}, which doesn't exist; fix or unset {name}"]
    return _manifest_problems(path)


def _cache_problems(name: str, value: str) -> list[str]:
    what = f"shader cache folder named by {name}"
    if not os.path.isabs(value):
        return [f"{name} ({_shown(value)}) is not a full path"]
    folder = Path(value)
    if not folder.exists():
        return [(f"the {what} ({_shown(folder)}) doesn't exist yet, so another account "
                 f"could make it first; run: mkdir -p -m 700 {_shown(folder)}")]
    found = _strict_folder(folder, what)
    if found or not folder.is_dir():
        return found
    try:
        subs = sorted(p for p in folder.iterdir() if p.name.startswith("mesa_shader_cache"))
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be listed ({exc.strerror or 'error'})"]
    for sub in subs:
        if sub.is_symlink():
            found.append(f"{_shown(sub)} is a link, which Mesa would follow to another place; "
                         f"remove it (Mesa rebuilds the cache)")
            continue
        try:
            info = os.stat(sub)
        except OSError as exc:
            found.append(f"the shader cache {_shown(sub)} can't be checked "
                         f"({exc.strerror or 'error'})")
            continue
        if not _POSIX:
            continue
        if not _ours(info):
            found.append(f"the shader cache {_shown(sub)} belongs to another user (uid "
                         f"{info.st_uid}); remove it (Mesa rebuilds it)")
        elif _others(info, 0o222, sub):
            found.append(f"other users can add files to the shader cache {_shown(sub)}; "
                         f"remove it (Mesa rebuilds it) or run: chmod -R go-w {_shown(sub)}")
    return found


def problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """Every rule-1..4 problem with the driver and shader cache settings llama-cli would get
    (empty when none is set, or all are safe)."""
    env = os.environ if environ is None else environ
    found: list[str] = []
    for name in DRIVER_VARS:
        for entry in env.get(name, "").split(":"):
            if entry:
                found.extend(_entry_problems(name, entry))
    for name in CACHE_VARS:
        value = env.get(name, "")
        if value:
            found.extend(_cache_problems(name, value))
    return list(dict.fromkeys(found))


def reason(found: list[str]) -> str:
    """One paragraph for the worker's screen: the rule, every problem, the way out."""
    return (f"{RULE}: " + "; ".join(found) + ". llama-cli loads GPU driver code and compiled "
            "shaders from these places as you, with the prompt in hand. Fix them, or unset "
            f"{', '.join(DRIVER_VARS + CACHE_VARS)} to use the system's own drivers.")


def main(argv: list[str] | None = None) -> int:
    """`python -m app.gpu_files`: check this shell's GPU driver and shader cache settings."""
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m app.gpu_files",
        description=f"Check that no other account on this machine can change the GPU driver "
                    f"files and shader cache llama-cli would load ({', '.join(DRIVER_VARS)}, "
                    f"{', '.join(CACHE_VARS)}; {RULE}).")
    parser.parse_args(argv)
    found = problems()
    for name in held_back():
        print(f"note ({RULE}): {name} is set but is never passed to llama-cli.")
    if found:
        print(f"{len(found)} problem(s) ({RULE}):\n{reason(found)}")
        return 1
    print(f"OK ({RULE}): no other account can change the GPU driver files or shader cache "
          f"llama-cli would use.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
