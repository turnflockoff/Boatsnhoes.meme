"""`help-text-v1`: every command's `--help` says how to run it and what it really does.

`--help` is the first thing an operator or a volunteer types, often on a rig with nothing
else to read. Found on 0.5.156:

  * `python -m app.practice_ledger --help` said `make` would "create a new practice ledger
    (or mark an empty one)". Since 0.5.154 `make` refuses every file that already exists,
    empty or not (an empty file may be the real ledger on day one), so the help described
    the exact mix-up the tool was built to stop.
  * `python -m app.rehearsal --help` never said the coordinator behind `--url` must be a
    practice ledger, the one thing that decides whether it runs at all.
  * Six tools printed `usage: challenge_pool.py ...` (likewise `code_files.py`,
    `key_rotation.py`, `rehearsal.py`, `signing.py`, `submit.py`). Copying that line
    fails: the tools use package imports, so `python app/challenge_pool.py` stops with an
    ImportError. Every other tool already printed `usage: python -m app.<name>`.
  * `python3 -m app.gpu_probe_cli --help`, the probe linked from /contribute for
    volunteers, ignored `--help` and ran the probe instead (any argument did).

The rule: every `python -m app.<name>` command, and each of its subcommands, answers
`--help` with exit 0, a usage line that starts with the exact command to type, and no
other work done.
"""
from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

PROTO = Path(__file__).resolve().parents[1]
APP = PROTO / "app"


def _cli_modules() -> list[str]:
    return sorted(p.stem for p in APP.glob("*.py")
                  if '__name__ == "__main__"' in p.read_text(encoding="utf-8"))


CLIS = _cli_modules()


def _help(name: str, argv: list[str], capsys) -> str:
    mod = importlib.import_module(f"app.{name}")
    try:  # argparse exits; the site checkers catch that and return the code instead
        code = mod.main(argv)
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    assert code in (0, None), f"{name} {argv}: exit {code}: {out.err}"
    return out.out


def _subcommands(text: str) -> list[str]:
    found = re.search(r"^\s*\{([a-z0-9_,-]+)\}", text, re.MULTILINE)
    return found.group(1).split(",") if found else []


def test_the_list_of_commands_is_the_one_the_docs_know():
    # A guard against the discovery above quietly finding nothing.
    assert len(CLIS) >= 25
    assert {"practice_ledger", "rehearsal", "workers", "gpu_probe_cli"} <= set(CLIS)


@pytest.mark.parametrize("name", [n for n in CLIS if n != "gpu_probe_cli"])
def test_help_names_the_command_to_type_for_every_tool_and_subcommand(name, capsys):
    text = _help(name, ["--help"], capsys)
    assert text.startswith(f"usage: python -m app.{name}"), text.splitlines()[0]
    for sub in _subcommands(text):
        # (key_rotation's {rotate,show,...} is a plain choice, so its help is the main one)
        sub_text = _help(name, [sub, "--help"], capsys)
        assert sub_text.startswith(f"usage: python -m app.{name} "), sub_text.splitlines()[0]


def test_practice_ledger_help_matches_what_make_does(capsys):
    text = _help("practice_ledger", ["--help"], capsys)
    assert "mark an empty" not in text
    make_line = next(line for line in text.splitlines() if line.strip().startswith("make "))
    assert "new file" in make_line
    make_text = _help("practice_ledger", ["make", "--help"], capsys)
    assert "never an existing file" in " ".join(make_text.split())


def test_rehearsal_help_says_the_coordinator_must_be_a_practice_ledger(capsys):
    text = " ".join(_help("rehearsal", ["--help"], capsys).split())
    assert "practice ledger" in text
    assert "python -m app.practice_ledger make" in text


def _probe(args: list[str]) -> subprocess.CompletedProcess:
    # No vulkaninfo on PATH: if the probe runs, it prints its JSON report anyway.
    return subprocess.run([sys.executable, "-m", "app.gpu_probe_cli", *args], cwd=PROTO,
                          env={"PATH": "/nonexistent"}, capture_output=True, text=True,
                          timeout=60, check=False)


def test_volunteer_probe_answers_help_instead_of_running():
    done = _probe(["--help"])
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("usage: python3 -m app.gpu_probe_cli")
    assert "{" not in done.stdout  # no JSON report: nothing was probed


def test_volunteer_probe_refuses_unknown_arguments_without_running():
    done = _probe(["--summary"])
    assert done.returncode == 2
    assert done.stdout == ""


def test_volunteer_probe_without_arguments_still_prints_its_report():
    import json
    done = _probe([])
    assert done.returncode == 0, done.stderr
    assert isinstance(json.loads(done.stdout), dict)
