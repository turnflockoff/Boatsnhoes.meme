"""`code-before-rig-v1` (code audit hundred-and-nineteenth pass, 0.5.195): the code check
(`code-files-v1`, app/code_files.py) comes before the Phase 3 rig tools make or judge
evidence, not only before keys (0.5.190), the ledger (0.5.191), the hidden-test pool
(0.5.192), the model pin (0.5.193) and the repeat check (0.5.194).

Phase 3 (RX 470 hardware validation) is ticked off from what these four tools write and
say. Shown before the fix, on a copy of the prototype with `app/__pycache__` open to other
accounts (`python -m app.code_files` named it): `hw_inventory --out`, `gpu_sensors --out`
and `gpu_run --out ... -- /bin/echo hi` each saved a report (exit 0; `gpu_run` ran the
command), and `phase3_check` read them and ticked "Record Ubuntu release" and "Record
kernel". Planted code could choose what any of those files or the checklist say.

Each test replays one of those with a fake problem list, so nothing depends on this
machine's folders. Fake sysfs trees stand in for the cards; no GPU is used."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from app import card_lock, code_files, json_file
from app import gpu_run as gr
from app import gpu_sensors as gs
from app import hw_inventory as hw
from app import phase3_check as p3
from tests.test_gpu_run import FAST, work_on
from tests.test_gpu_sensors import make_card
from tests.test_hw_inventory import collect as collect_inventory

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")


def _shut(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


def _open(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


def _snapshot(folder: Path) -> dict[str, str]:
    """Every file under the folder and its sha256: what a refused command must leave alone
    (the fake cards' sensor files included, so a test command that ran shows up here)."""
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()}


@pytest.fixture
def made(tmp_path, monkeypatch):
    """Two fake cards, an inventory and a run report on each card, all made with the door
    shut; then the door is opened. Returns (tmp_path, drm)."""
    _shut(monkeypatch)
    root = tmp_path / "sys"
    make_card(root, 0, slot="0000:01:00.0", busy=0)
    drm = make_card(root, 1, slot="0000:02:00.0", busy=0)
    inv_dir = tmp_path / "inv"
    inv_dir.mkdir()
    (tmp_path / "inventory.json").write_text(json.dumps(collect_inventory(inv_dir)[0]))
    for card in ("card0", "card1"):
        report = gr.run(work_on(drm, card, seconds=0.3), card=card, sysfs_root=drm,
                        interval=FAST, expect_text="hello world\n")
        (tmp_path / f"run-{card}.json").write_text(json.dumps(report))
    _open(monkeypatch)
    return tmp_path, drm


@pytest.fixture
def watched(monkeypatch):
    """Record anything a refused tool must not do: lock a card, start a program, read a
    sensor or a report."""
    seen: list[str] = []
    monkeypatch.setattr(card_lock, "take", lambda *a, **k: seen.append("card lock"))
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: seen.append(f"started {a[0]!r}") or None)
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: seen.append(f"ran {a[0]!r}") or None)
    monkeypatch.setattr(gs, "list_cards", lambda *a, **k: seen.append("sensors") or [])
    monkeypatch.setattr(gs, "read_card", lambda *a, **k: seen.append("sensors") or {})
    monkeypatch.setattr(json_file, "read_bytes",
                        lambda path, *a, **k: seen.append(f"read {path}"))
    monkeypatch.setattr(json_file, "load", lambda path, *a, **k: seen.append(f"read {path}"))
    return seen


def _commands(base: Path) -> list[tuple[str, list[str]]]:
    inv, r0, r1 = (str(base / n) for n in ("inventory.json", "run-card0.json",
                                           "run-card1.json"))
    new = str(base / "new.json")
    return [
        ("hw_inventory", ["--out", new]),
        ("hw_inventory", []),
        ("gpu_sensors", ["--out", new]),
        ("gpu_sensors", ["--card", "card1", "--samples", "3", "--interval", "1"]),
        ("gpu_run", ["--card", "card1", "--out", new, "--", "/bin/echo", "hi"]),
        ("phase3_check", ["--inventory", inv, r0, r1, "--out", new]),
        ("phase3_check", ["--inventory", inv]),
        ("phase3_check", ["--inventory", inv, r0]),
    ]


def _main(tool: str, argv: list[str], drm: Path) -> int:
    if tool == "hw_inventory":
        return hw.main(argv)
    if tool == "gpu_sensors":
        return gs.main(argv, sysfs_root=drm, sleep=lambda s: None)
    if tool == "gpu_run":
        return gr.main(argv, sysfs_root=drm, min_interval=FAST, min_timeout=FAST)
    return p3.main(argv)


# --- every command ---------------------------------------------------------------------

@pytest.mark.parametrize("index", range(8))
def test_each_command_stops_with_a_plain_error_and_changes_nothing(made, watched, index,
                                                                   capsys) -> None:
    base, drm = made
    tool, argv = _commands(base)[index]
    before = _snapshot(base)
    code = _main(tool, argv, drm)
    out, err = capsys.readouterr()
    assert code == 2, (tool, argv, out, err)
    assert err.startswith("Refusing: other users on this machine"), err
    assert "code-files-v1" in err and "so it stopped before" in err and "chmod go-w" in err
    assert "Traceback" not in err and out == ""  # no report, no "saved", no checklist
    assert _snapshot(base) == before  # nothing saved, no test command ran
    assert not (base / "new.json").exists()
    assert watched == []  # no card lock, no program, no sensor, no report read


def test_the_list_covers_every_tool(made) -> None:
    assert {tool for tool, _ in _commands(made[0])} == {
        "hw_inventory", "gpu_sensors", "gpu_run", "phase3_check"}


@pytest.mark.parametrize("index, words", [
    (0, "so it stopped before reading the rig's inventory;"),
    (2, "so it stopped before reading the cards' sensors;"),
    (4, ("so it stopped before running the test command on card1 and saving its report in "
         "new.json;")),
    (5, ("so it stopped before checking the inventory and 2 run reports against the Phase 3 "
         "checklist;")),
    (6, "so it stopped before checking the inventory and 0 run reports against"),
    (7, "so it stopped before checking the inventory and 1 run report against"),
])
def test_the_message_says_what_was_not_done(made, index, words, capsys) -> None:
    base, drm = made
    tool, argv = _commands(base)[index]
    assert _main(tool, argv, drm) == 2
    assert words in capsys.readouterr().err


@pytest.mark.parametrize("tool", ["hw_inventory", "gpu_sensors", "gpu_run", "phase3_check"])
def test_help_still_works_with_the_door_open(made, tool, capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        _main(tool, ["--help"], made[1])
    assert exc.value.code == 0 and "usage:" in capsys.readouterr().out


# --- the library calls (the backstop) --------------------------------------------------

def test_library_run_is_refused_before_the_card_or_the_command(made, watched) -> None:
    base, drm = made
    before = _snapshot(base)
    with pytest.raises(code_files.CodeFilesError) as exc:
        gr.run(work_on(drm, "card0", seconds=0.1), card="card0", sysfs_root=drm,
               interval=FAST)
    assert "so it stopped before running the test command on card0;" in str(exc.value)
    assert watched == [] and _snapshot(base) == before


def test_library_inventory_runs_no_command(made, monkeypatch) -> None:
    calls: list[list[str]] = []
    with pytest.raises(code_files.CodeFilesError) as exc:
        hw.collect_inventory(runner=lambda argv: calls.append(argv), dri_dir=made[0])
    assert "so it stopped before reading the rig's inventory" in str(exc.value)
    assert calls == []


def test_library_sensors_read_nothing(made, watched) -> None:
    with pytest.raises(code_files.CodeFilesError) as exc:
        gs.collect(sysfs_root=made[1])
    assert "so it stopped before reading the cards' sensors" in str(exc.value)
    assert watched == []


def test_library_check_gives_no_verdict(made, monkeypatch) -> None:
    # Reports loaded while the door was shut; a later check with it open is refused.
    base, _ = made
    _shut(monkeypatch)
    inv, _ = p3.load_report(base / "inventory.json", p3.INVENTORY_SCHEMA)
    runs = [p3.load_report(base / f"run-card{n}.json", p3.RUN_SCHEMA)[0] for n in (0, 1)]
    _open(monkeypatch)
    with pytest.raises(code_files.CodeFilesError) as exc:
        p3.check(inv, runs)
    assert "so it stopped before checking the inventory and 2 run reports" in str(exc.value)


# --- once fixed, everything works, and the check isn't paid for twice ------------------

def test_with_the_door_shut_every_tool_works_and_checks_once(made, monkeypatch,
                                                             capsys) -> None:
    base, drm = made
    calls = _shut(monkeypatch)
    inv, r0, r1 = (str(base / n) for n in ("inventory.json", "run-card0.json",
                                           "run-card1.json"))
    assert gs.main(["--out", str(base / "sensors.json")], sysfs_root=drm) == 0
    assert gr.main(["--card", "card0", "--out", str(base / "run.json"), "--interval", "0.05",
                    "--", *work_on(drm, "card0", seconds=0.2)],
                   sysfs_root=drm, min_interval=FAST, min_timeout=FAST) == 0
    assert p3.main(["--inventory", inv, r0, r1, "--out", str(base / "check.json")]) == 0
    printed = capsys.readouterr().out
    assert "[x] Repeat on GPU 1" in printed
    for name in ("sensors.json", "run.json", "check.json"):
        assert (base / name).is_file()
    assert calls == [1]
    assert code_files.rig_refusal("anything") is None


def test_the_check_is_asked_again_after_a_refusal(made, monkeypatch, capsys) -> None:
    base, drm = made
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    argv = ["--out", str(base / "sensors.json")]
    assert gs.main(argv, sysfs_root=drm) == 2
    assert not (base / "sensors.json").exists()
    assert gs.main(argv, sysfs_root=drm) == 0  # fixed: no restart needed
    assert (base / "sensors.json").is_file()


def test_a_refusal_is_never_remembered_as_a_pass(made, capsys) -> None:
    base, drm = made
    for _ in range(3):
        assert p3.main(["--inventory", str(base / "inventory.json")]) == 2
        with pytest.raises(code_files.CodeFilesError):
            gs.collect(sysfs_root=drm)
    assert code_files.rig_refusal("x") is not None


def test_rig_refusal_is_one_printable_line_plus_the_problems(monkeypatch) -> None:
    _open(monkeypatch)
    text = code_files.rig_refusal("reading the cards' sensors")
    assert text is not None and text.startswith("Refusing: other users on this machine")
    assert "so it stopped before reading the cards' sensors" in text
    assert code_files.RIG_RULE == "code-before-rig-v1"
    assert text.endswith(f"  - {OPEN}")


def test_a_hostile_card_or_report_name_is_shown_safely(made, capsys) -> None:
    base, drm = made
    odd = base / "bad\x1b[2Jname.json"
    assert gr.main(["--card", "card\x1b[2J", "--out", str(odd), "--", "/bin/echo"],
                   sysfs_root=drm) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err and not odd.exists()
