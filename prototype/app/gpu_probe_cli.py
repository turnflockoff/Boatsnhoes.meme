"""`python3 -m app.gpu_probe_cli`: the read-only Vulkan probe linked from /contribute.

`help-text-v1` (0.5.157): it takes no options, but until now it ignored any argument, so
`--help` ran the probe instead of explaining it. Now `--help` explains, anything else is
refused before probing, and no arguments prints the same report as before.
"""
from __future__ import annotations

import argparse
import json

from .gpu_probe import probe_vulkan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.gpu_probe_cli",
        description="Read-only Vulkan check for volunteers: runs `vulkaninfo --summary` and "
                    "prints a JSON report to paste into the tester form on /contribute. "
                    "Host names, user names, home folders and device UUIDs are replaced "
                    "with [host], [user] and [uuid] first. Changes nothing on this computer.")
    parser.parse_args(argv)
    print(json.dumps(probe_vulkan(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
