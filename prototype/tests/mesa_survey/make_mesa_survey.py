"""Make `mesa_survey.json`: every `MESA_*` / `RADV_*` name in the Vulkan drivers of each
Mesa release Ubuntu ships (`mesa-names-v1`, 0.5.180), and which releases hold the RADV_DEBUG
flags and file names `debug-flags-v1` (0.5.182) rests on (`evidence`).

llama-cli is given every setting that starts with `MESA_` or `RADV_` except the ones
`app.gpu_files` holds back. Which names a driver reads depends on the Mesa release a rig
runs, so this records the names in each release's driver files and `test_gpu_files.py`
checks that every one of them has been looked at. Standard library only; it reads files,
it never loads or runs them.

Get the packages and unpack them (no install, nothing runs), then point this at the folder:

    curl -sO http://archive.ubuntu.com/ubuntu/pool/main/m/mesa/<package>.deb
    dpkg-deb -x <package>.deb unpacked/<release>      # e.g. unpacked/24.0.5
    python -I tests/mesa_survey/make_mesa_survey.py <folder with the .deb files> unpacked \
        > tests/mesa_survey/mesa_survey.json
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

# A name ends at a NUL (C strings); it may start right after other binary bytes, which is
# why a plain split on NUL missed `RADV_THREAD_TRACE_PIPELINE` in 21.2.6.
NAME = re.compile(rb"(?<![A-Za-z0-9_])((?:MESA|RADV)_[A-Z0-9_]+)\0")
LIB_DIR = "usr/lib/x86_64-linux-gnu"
# The Vulkan drivers and Mesa's own Vulkan layers. The loader opens every installed driver,
# not only the one for the card, so all of them count.
LIB_GLOBS = ("libvulkan_*.so", "libVkLayer_MESA_*.so")
# debug-flags-v1: whole C strings (a NUL before and after) looked for in the RADV driver. The
# flags that write files, and the files they write.
RADV_LIB = "libvulkan_radeon.so"
EVIDENCE = (
    "hang", "pso_history", "dump_trap_handler", "dumpibs",
    "/tmp/radv_pso_history.log", "/tmp/radv_bo_history.log", "%s/radv_dumps_%d_%s",
    "%s/trap_handler.log", "%s/shader_dump.log",
    # tmp-folder-v1 (0.5.183): Mesa 26.2's shared-memory fallback. It tries memfd_create
    # first; only if that fails does it make a file in XDG_RUNTIME_DIR, or else in its own
    # folder /tmp/xdg-runtime-mesa-<uid>, which it refuses unless it is a folder owned by
    # the account running it (the two error messages below are that check).
    "memfd_create", "XDG_RUNTIME_DIR", "%s/mesa-shared-%s-XXXXXX",
    "/tmp/xdg-runtime-mesa-%ld", "%s: %s exists but has wrong owner",
    "%s: %s exists but is not a directory",
)
# Every file or folder name in /tmp the RADV driver has as a C string, so a new fixed name in
# a shared folder shows up in the next survey. Like NAME, it may start right after binary bytes
# (20.0.4's `/tmp/radv_server_%s_%u` does).
TMP_NAME = re.compile(rb"(?<![\x21-\x7e])(/tmp/[\x21-\x7e]{1,80})\0")


def names_in(lib: Path) -> set[str]:
    """Every C string in the file that looks like a setting name."""
    return {m.group(1).decode() for m in NAME.finditer(lib.read_bytes())}


def strings_in(lib: Path, wanted: tuple[str, ...] = EVIDENCE) -> set[str]:
    """Which of `wanted` are whole C strings in the file (not just part of a longer one)."""
    data = lib.read_bytes()
    return {w for w in wanted if b"\0" + w.encode() + b"\0" in data}


def tmp_names_in(lib: Path) -> set[str]:
    """Every whole C string in the file that is a name in /tmp."""
    return {m.group(1).decode() for m in TMP_NAME.finditer(lib.read_bytes())}


def _release_key(release: str) -> tuple[int, ...]:
    return tuple(int(p) for p in release.split("."))


def survey(debs: Path, unpacked: Path) -> dict:
    packages: dict[str, dict] = {}
    names: dict[str, set[str]] = {}
    evidence: dict[str, set[str]] = {w: set() for w in EVIDENCE}
    tmp_names: dict[str, set[str]] = {}
    for root in sorted((p for p in unpacked.iterdir() if p.is_dir()),
                       key=lambda p: _release_key(p.name)):
        release = root.name
        deb = [d for d in debs.glob(f"mesa-vulkan-drivers_{release}-*_amd64.deb")]
        if len(deb) != 1:
            raise SystemExit(f"need exactly one package for {release}, found {len(deb)}")
        libs = sorted(lib for g in LIB_GLOBS for lib in (root / LIB_DIR).glob(g))
        packages[release] = {
            "deb": deb[0].name,
            "sha256": hashlib.sha256(deb[0].read_bytes()).hexdigest(),
            "libraries": [lib.name for lib in libs],
        }
        for lib in libs:
            for name in names_in(lib):
                names.setdefault(name, set()).add(release)
            if lib.name == RADV_LIB:
                for found in strings_in(lib):
                    evidence[found].add(release)
                for found in tmp_names_in(lib):
                    tmp_names.setdefault(found, set()).add(release)
    return {
        "format": "bnh-mesa-survey/2",
        "source": "http://archive.ubuntu.com/ubuntu/pool/main/m/mesa/",
        "packages": packages,
        "names": {n: sorted(r, key=_release_key) for n, r in sorted(names.items())},
        "evidence": {w: sorted(r, key=_release_key) for w, r in evidence.items()},
        "radv_tmp_names": {n: sorted(r, key=_release_key) for n, r in sorted(tmp_names.items())},
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: make_mesa_survey.py <folder with the .deb files> <unpacked folder>",
              file=sys.stderr)
        return 2
    print(json.dumps(survey(Path(argv[0]), Path(argv[1])), indent=1, sort_keys=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
