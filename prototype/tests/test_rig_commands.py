"""`rig-commands-v1` (code audit hundred-and-twenty-seventh pass): how the rig inventory and
the volunteer probe run `uname`, `lspci` and `vulkaninfo`.

`app.hw_inventory.run_command` is the first thing you run on the RX 470 rig (Phase 3), and
`app.gpu_probe_cli` (linked from /contribute) runs it on volunteers' machines. Before 0.5.223
it was `subprocess.run(capture_output=True, text=True, timeout=20)`. Shown on 0.5.222 with
honest-but-odd stand-ins for the three system programs:

  * one byte that isn't UTF-8 in a device or driver name crashed the whole inventory
    (`UnicodeDecodeError`, no report at all);
  * at the time limit only the program itself was stopped; anything it started kept running,
    and everything it had printed was thrown away;
  * a program that *finished* but left a background child holding its output was reported as
    timed out after 20 s, its output lost, the child left running;
  * output was all kept in memory before being cut to 20,000 characters (a flood of 400 MB
    took the tool to 1.1 GB);
  * that cut kept the *end* of `lspci -nnk`, which lists the graphics cards near the *start*:
    on a board with many PCI devices the inventory said "lspci sees no AMD graphics card";
  * the program could read your terminal (stdin was not closed), and a program stuck in the
    kernel after being killed would have held the tool forever (Python waits with no limit).

Each fake program is a small shell script in a private folder put first on PATH, so
`tool-path-v1` accepts it like a real system program.
"""
from __future__ import annotations

import os
import shlex
import signal
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from app import gpu_probe
from app import hw_inventory as hw

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="process groups and /proc are Linux")

PY = shlex.quote(sys.executable)


@pytest.fixture
def bin_dir(tmp_path: Path, monkeypatch) -> Path:
    tmp_path.chmod(0o700)
    folder = tmp_path / "bin"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    return folder


@pytest.fixture
def marker():
    """A unique word put on a sleeper's command line, so the test can see whether it's
    still running (and kill it afterwards whatever happens)."""
    word = f"bnh-rig-{uuid.uuid4().hex}"
    yield word
    for pid in _running(word):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _running(word: str) -> list[int]:
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            cmdline = Path(f"/proc/{entry}/cmdline").read_bytes()
            state = Path(f"/proc/{entry}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            continue
        if word.encode() in cmdline and state != "Z":
            found.append(int(entry))
    return found


def _gone(word: str, within: float = 3.0) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not _running(word):
            return True
        time.sleep(0.05)
    return not _running(word)


def _sleeper(word: str, seconds: int = 300) -> str:
    return f"{PY} -c 'import time; time.sleep({seconds})' {word}"


def _tool(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return path


def _run(argv=("vulkaninfo", "--summary"), timeout: float = 5.0):
    start = time.monotonic()
    result = hw.run_command(list(argv), timeout=timeout)
    return result, time.monotonic() - start


# --- odd bytes ---------------------------------------------------------------------------------

def test_a_byte_that_is_not_utf8_does_not_crash_the_inventory(bin_dir):
    _tool(bin_dir, "vulkaninfo", r"printf 'GPU0: AMD Radeon \377 RX 470\n'")
    result, _ = _run()
    assert result.returncode == 0 and result.error is None
    assert "RX 470" in result.stdout and "\ufffd" in result.stdout


def test_odd_bytes_in_stderr_are_kept_readable_too(bin_dir):
    _tool(bin_dir, "vulkaninfo", r"printf 'ok\n'; printf 'loader \376\377 warning\n' >&2")
    result, _ = _run()
    assert result.returncode == 0
    assert "warning" in result.stderr and "\ufffd" in result.stderr


def test_the_volunteer_probe_survives_odd_bytes(bin_dir):
    _tool(bin_dir, "vulkaninfo", r"printf 'deviceName = AMD \377\n'")
    report = gpu_probe.probe_vulkan(hostname="h", usernames=["u"])
    assert report["available"] is True and "\ufffd" in report["summary"]


# --- time limits stop everything ---------------------------------------------------------------

def test_a_timed_out_command_is_stopped_with_everything_it_started(bin_dir, marker):
    _tool(bin_dir, "vulkaninfo", f"echo started\n{_sleeper(marker)} &\n{_sleeper(marker)}")
    result, took = _run(timeout=1.0)
    assert took < 1.0 + hw.STOP_GRACE
    assert result.available and result.returncode is None
    assert "time limit" in result.error and "1 s" in result.error
    assert "started" in result.stdout  # what it printed before the limit is kept
    assert _gone(marker), "something the command started is still running"


def test_a_finished_command_is_not_held_by_a_child_it_left_behind(bin_dir, marker):
    _tool(bin_dir, "vulkaninfo", f"echo ok\n{_sleeper(marker)} &\nexit 0")
    result, took = _run(timeout=5.0)
    assert took < 2.0, f"took {took:.1f} s: waited for a background child's output"
    assert result.returncode == 0 and result.error is None
    assert result.stdout.strip() == "ok"
    assert _gone(marker), "the child it left behind is still running"


def test_a_process_that_left_the_group_cannot_hold_the_tool(bin_dir, marker, monkeypatch):
    monkeypatch.setattr(hw, "STOP_GRACE", 1.0)
    _tool(bin_dir, "vulkaninfo", f"echo ok\nsetsid {_sleeper(marker)} &\nsleep 0.5\nexit 0")  # time to leave the group
    result, took = _run(timeout=5.0)
    assert took < 4.0
    # Its output may be cut short, so it isn't trusted as a clean run.
    assert result.returncode is None and "still open" in result.error
    assert "ok" in result.stdout


def test_a_command_that_will_not_die_cannot_hold_the_tool(bin_dir, marker, monkeypatch):
    # A program stuck in the kernel (a hung GPU driver) ignores even SIGKILL; stand in for
    # that by making the kill do nothing. Before, Python then waited with no limit.
    monkeypatch.setattr(hw, "STOP_GRACE", 1.0)
    monkeypatch.setattr(hw, "_kill_group", lambda proc: None)
    _tool(bin_dir, "vulkaninfo", f"exec {_sleeper(marker)}")
    result, took = _run(timeout=1.0)
    assert took < 1.0 + 3 * 1.0 + 1.0
    assert result.returncode is None
    assert "did not stop" in result.error


def test_ctrl_c_while_waiting_still_stops_the_whole_group(bin_dir, marker):
    _tool(bin_dir, "vulkaninfo", f"{_sleeper(marker)} &\n{_sleeper(marker)}")
    # Ctrl-C in a terminal reaches Python's own handler. A test run started with SIGINT
    # ignored (`pytest ... &` from a script) would otherwise ignore this one too, and the
    # wait ran to its 30 s limit: "DID NOT RAISE" (`kaggle-stop-v1`, 0.5.296).
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    timer = threading.Timer(0.7, lambda: os.kill(os.getpid(), signal.SIGINT))
    timer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            hw.run_command(["vulkaninfo", "--summary"], timeout=30)
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, before)
    assert _gone(marker)


# --- output size -------------------------------------------------------------------------------

def test_a_flood_of_output_is_stopped_at_the_cap(bin_dir, monkeypatch, marker):
    monkeypatch.setattr(hw, "MAX_READ", 64 * 1024)
    _tool(bin_dir, "vulkaninfo",
          f"{PY} -c 'import sys\nwhile True: sys.stdout.write(\"x\" * 65536)' {marker}")
    result, took = _run(timeout=10.0)
    assert took < 5.0
    assert result.returncode is None and "64 KiB" in result.error
    assert len(result.stdout) <= 64 * 1024
    assert _gone(marker)


def test_output_exactly_at_the_cap_is_fine(bin_dir, monkeypatch):
    monkeypatch.setattr(hw, "MAX_READ", 4096)
    _tool(bin_dir, "vulkaninfo", f"{PY} -c 'import sys; sys.stdout.write(\"y\" * 4096)'")
    result, _ = _run()
    assert result.returncode == 0 and result.error is None
    assert result.stdout == "y" * 4096


def test_one_byte_over_the_cap_is_stopped(bin_dir, monkeypatch):
    monkeypatch.setattr(hw, "MAX_READ", 4096)
    _tool(bin_dir, "vulkaninfo", f"{PY} -c 'import sys; sys.stdout.write(\"y\" * 4097)'")
    result, _ = _run()
    assert result.returncode is None and "4 KiB" in result.error


def test_a_flood_on_stderr_is_capped_too(bin_dir, monkeypatch, marker):
    monkeypatch.setattr(hw, "MAX_READ", 64 * 1024)
    _tool(bin_dir, "vulkaninfo",
          f"{PY} -c 'import sys\nwhile True: sys.stderr.write(\"e\" * 65536)' {marker}")
    result, took = _run(timeout=10.0)
    assert took < 5.0 and result.returncode is None
    assert _gone(marker)


AMD_FIRST = ("01:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] "
             "Ellesmere [Radeon RX 470/480/570/570X/580/580X/590] [1002:67df] (rev cf)\n"
             "\tSubsystem: Sapphire Technology Limited Nitro+ Radeon RX 470 [1da2:e366]\n"
             "\tKernel driver in use: amdgpu\n\tKernel modules: amdgpu\n")


def _many_devices(count: int) -> str:
    lines = []
    for i in range(count):
        lines.append(f"{0x10 + i // 8:02x}:{i % 8:02x}.0 PCI bridge [0604]: Intel Corporation "
                     f"Sunrise Point-H PCI Express Root Port #{i} [8086:a110] (rev f1)\n"
                     "\tSubsystem: ASUSTeK Computer Inc. Device [1043:8694]\n"
                     "\tKernel driver in use: pcieport\n")
    return "".join(lines)


def test_a_long_lspci_listing_still_shows_the_cards_listed_first(bin_dir, tmp_path):
    listing = AMD_FIRST + _many_devices(200)  # about 37,000 characters
    assert len(listing) > hw.MAX_OUTPUT
    (tmp_path / "lspci.txt").write_text(listing)
    _tool(bin_dir, "lspci", f"cat {shlex.quote(str(tmp_path / 'lspci.txt'))}")
    _tool(bin_dir, "uname", "echo 6.8.0-45-generic")
    _tool(bin_dir, "vulkaninfo", "echo none")
    dri = tmp_path / "dri"
    dri.mkdir()
    osr = tmp_path / "os-release"
    osr.write_text('PRETTY_NAME="Ubuntu 24.04.1 LTS"\nID=ubuntu\n')
    report = hw.collect_inventory(dri_dir=dri, os_release_path=osr, access=lambda p: True,
                                  hostname="h", username="u")
    assert report["summary"]["amd_gpus_on_pci"] == 1
    msgs = [f["msg"] for f in report["findings"]]
    assert not any("sees no AMD graphics card" in m for m in msgs)
    # The saved copy is still trimmed, from the start, and says so.
    saved = report["commands"]["lspci -nnk"]["stdout"]
    assert len(saved) == hw.MAX_OUTPUT and saved.startswith("01:00.0")
    assert any("lspci -nnk" in m and "first" in m and str(len(listing)) in m for m in msgs)


# --- the rest of the start-up -----------------------------------------------------------------

def test_the_program_cannot_read_your_terminal(bin_dir):
    # Stand in for a terminal with something typed in it (pytest's own stdin is empty).
    _tool(bin_dir, "vulkaninfo", "read line; echo \"got:$line\"")
    read_end, write_end = os.pipe()
    os.write(write_end, b"typed-secret\n")
    os.close(write_end)
    saved = os.dup(0)
    os.dup2(read_end, 0)
    os.close(read_end)
    try:
        result, took = _run(timeout=5.0)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    assert took < 2.0 and result.returncode == 0
    assert result.stdout.strip() == "got:"


def test_a_program_that_cannot_start_gets_a_plain_line(bin_dir):
    _tool(bin_dir, "vulkaninfo", "true").write_text("#!/nonexistent/interpreter\n")
    result, _ = _run()
    assert result.returncode is None
    assert result.error.startswith("could not start it")


def test_a_timed_out_command_reads_as_not_finished_in_the_findings(bin_dir, tmp_path, marker):
    _tool(bin_dir, "lspci", "echo")
    _tool(bin_dir, "uname", "echo 6.8.0")
    _tool(bin_dir, "vulkaninfo", f"exec {_sleeper(marker)}")
    real = hw.run_command
    dri = tmp_path / "dri"
    dri.mkdir()
    osr = tmp_path / "os-release"
    osr.write_text("ID=ubuntu\n")
    report = hw.collect_inventory(runner=lambda argv: real(argv, timeout=1.0), dri_dir=dri,
                                  os_release_path=osr, access=lambda p: True,
                                  hostname="h", username="u")
    msgs = [f["msg"] for f in report["findings"]]
    assert any(m.startswith("`vulkaninfo --summary` didn't finish:") and "time limit" in m
               for m in msgs), msgs
    assert not any("exit None" in m for m in msgs)


def test_normal_commands_are_unchanged(bin_dir):
    _tool(bin_dir, "uname", "echo 6.8.0-45-generic")
    result, _ = _run(("uname", "-r"))
    assert (result.available, result.returncode, result.stdout, result.error) == \
        (True, 0, "6.8.0-45-generic\n", None)
    assert result.program == str(bin_dir / "uname")


def test_a_failing_command_keeps_its_exit_code_and_stderr(bin_dir):
    _tool(bin_dir, "vulkaninfo", "echo 'ERROR: no ICD' >&2; exit 1")
    result, _ = _run()
    assert result.returncode == 1 and result.error is None
    assert "no ICD" in result.stderr
