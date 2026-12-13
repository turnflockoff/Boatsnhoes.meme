"""Make `mesa_survey.json`: every `MESA_*` / `RADV_*` name in the Vulkan drivers of each
Mesa release Ubuntu ships (`mesa-names-v1`, 0.5.180).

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


def names_in(lib: Path) -> set[str]:
    """Every C string in the file that looks like a setting name."""
    return {m.group(1).decode() for m in NAME.finditer(lib.read_bytes())}


def _release_key(release: str) -> tuple[int, ...]:
    return tuple(int(p) for p in release.split("."))


def survey(debs: Path, unpacked: Path) -> dict:
    packages: dict[str, dict] = {}
    names: dict[str, set[str]] = {}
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
    return {
        "format": "bnh-mesa-survey/1",
        "source": "http://archive.ubuntu.com/ubuntu/pool/main/m/mesa/",
        "packages": packages,
        "names": {n: sorted(r, key=_release_key) for n, r in sorted(names.items())},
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
