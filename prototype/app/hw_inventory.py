"""Read-only hardware inventory for the GPU rig (Phase 3 preparation).

Run it on the Ubuntu machine that holds the cards:

    python -m app.hw_inventory --out inventory.json

What it does: reads /etc/os-release, runs three read-only commands (`uname -r`,
`lspci -nnk`, `vulkaninfo --summary`), lists /dev/dri, and turns the results into a
JSON report with plain-language findings. Hostname, username, home folder names and device
UUIDs are redacted before anything is printed or saved.

What it never does: use sudo, install packages, change drivers or groups, download
anything, or touch the GPUs beyond asking the system what it can see.

An inventory is not proof that inference works. It only says what the operating
system and the Vulkan loader report.

The code check comes first (`code-before-rig-v1`, 0.5.195): when other accounts on this
machine can change the Python code it runs (`python -m app.code_files` names how), it
prints `Refusing: ...` and exits 2 before any command runs or any file is read. Planted code could otherwise choose
what the inventory says, and Phase 3 is ticked off from it.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app import code_files, out_file

SCHEMA_VERSION = "bnh-hw-inventory/1"
NOTE = ("This is an inventory of what the system reports. It is not proof that a GPU can run "
        "AI inference; that needs a real, reproducible run on each card.")

# The only commands this tool may run, exactly as written. No shell, no sudo.
ALLOWED_COMMANDS: set[tuple[str, ...]] = {
    ("uname", "-r"),
    ("lspci", "-nnk"),
    ("vulkaninfo", "--summary"),
}
INSTALL_HINTS = {"lspci": "pciutils", "vulkaninfo": "vulkan-tools", "uname": "coreutils"}
MAX_OUTPUT = 20_000
AMD_VENDOR_PCI = "1002"
AMD_VENDOR_VK = "0x1002"


@dataclass
class CommandResult:
    argv: list[str]
    available: bool
    returncode: int | None
    stdout: str
    stderr: str
    error: str | None
    # `tool-path-v1`: the file that ran (None when nothing ran) and every copy passed over.
    program: str | None = None
    skipped: list[str] = field(default_factory=list)


# `tool-path-v1` (code audit ninetieth pass). Before 0.5.164 the three commands were looked
# up on the caller's PATH as-is. Shown on 0.5.163: with a `.` in PATH, or an empty entry
# (`PATH=/usr/bin:/bin:`, which `PATH=$PATH:$EXTRA` makes when EXTRA is empty), a planted
# `vulkaninfo` in the folder the tool was started from ran; with a folder on PATH that other
# accounts can write, their `lspci` ran. Both ran as the person running the inventory (on a
# rig, the account that holds the worker key). Now only absolute PATH entries are searched,
# and a copy is used only when `run-files-v1` finds nothing wrong with it.
TOOL_PATH_RULE = "tool-path-v1"
DEFAULT_PATH = "/usr/bin:/bin"


def _absolute_entries(path_value: str) -> list[str]:
    return [e for e in path_value.split(os.pathsep) if e and os.path.isabs(e)]


def find_program(name: str, path_value: str | None = None) -> tuple[str | None, list[str]]:
    """The first safe copy of `name` on PATH, and a line for every copy passed over."""
    from app import run_files  # standard library only; imported here to keep startup light

    if path_value is None:
        path_value = os.environ.get("PATH", DEFAULT_PATH)
    skipped: list[str] = []
    for entry in path_value.split(os.pathsep):
        candidate = os.path.join(entry, name)
        if not (os.path.isfile(candidate) and os.access(candidate, os.X_OK)):
            continue
        if not os.path.isabs(entry):
            where = "is empty" if not entry else f"{run_files._shown(entry)!r} is relative"
            skipped.append(f"{run_files._shown(candidate)}: PATH entry {where}; a relative or "
                           "empty entry means the folder this was started from, so remove "
                           "it from PATH")
            continue
        found = run_files.problems(candidate, f"{name} program")
        if found:
            skipped.append(f"{run_files._shown(candidate)}: " + "; ".join(found))
            continue
        return candidate, skipped
    return None, skipped


def run_command(argv: list[str], timeout: float = 20.0) -> CommandResult:
    """Run one allowlisted, read-only command without a shell."""
    if tuple(argv) not in ALLOWED_COMMANDS:
        raise ValueError(f"command not allowed: {argv!r}")
    path_value = os.environ.get("PATH", DEFAULT_PATH)
    exe, skipped = find_program(argv[0], path_value)
    if not exe:
        error = (f"{TOOL_PATH_RULE}: no safe copy found" if skipped else "not installed")
        return CommandResult(argv, False, None, "", "", error, None, skipped)
    env = {"PATH": os.pathsep.join(_absolute_entries(path_value)) or DEFAULT_PATH,
           "LC_ALL": "C"}
    returncode, out, err, error = _run_capped([exe, *argv[1:]], env, timeout)
    # `rig-commands-v1`: decoded with replacement characters, never refused, and the whole
    # stdout (up to MAX_READ) is kept so `lspci -nnk`'s first lines (the cards) are parsed;
    # the saved report trims its copy (`collect_inventory`).
    return CommandResult(argv, True, returncode, out.decode("utf-8", errors="replace"),
                         err.decode("utf-8", errors="replace")[-4000:], error, exe, skipped)


# `rig-commands-v1` (code audit hundred-and-twenty-seventh pass, 0.5.223). Before, the three
# commands ran through `subprocess.run(capture_output=True, text=True, timeout=20)`. Shown on
# 0.5.222 with stand-in programs: one byte that isn't UTF-8 crashed the inventory (no report);
# at the time limit only the program itself was stopped, its children kept running and its
# output was thrown away; a program that finished but left a child holding its output was
# reported as timed out; all output was held in memory before being cut (400 MB printed took
# the tool to 1.1 GB); the cut kept the *end* of `lspci -nnk`, where the cards aren't; stdin
# was the terminal; and a program stuck in the kernel after SIGKILL would have held the tool
# forever. Now: its own process group, stdin closed, each stream read up to MAX_READ bytes
# (more stops the program), the whole group stopped when the program ends or at the limit,
# and every wait after that has a limit too.
RIG_COMMANDS_RULE = "rig-commands-v1"
MAX_READ = 1 << 20  # bytes per stream; real `lspci -nnk` on a big board is well under 100 KB
STOP_GRACE = 5.0  # seconds to wait for a killed program, and for its output to close


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run_capped(cmd: list[str], env: dict[str, str], timeout: float,
                max_read: int | None = None) -> tuple[int | None, bytes, bytes, str | None]:
    """Run `cmd` in its own process group: (exit code or None, stdout, stderr, error line).
    `max_read`: bytes kept per stream before the program is stopped (default MAX_READ)."""
    from app import child_guard  # standard library only

    limit = MAX_READ if max_read is None else max_read
    lock = threading.Lock()
    bufs = (bytearray(), bytearray())
    too_much = threading.Event()

    def pump(fd: int, buf: bytearray) -> None:
        try:
            while chunk := os.read(fd, 65536):
                with lock:
                    room = limit - len(buf)
                    buf += chunk[:room]
                if len(chunk) > room:
                    too_much.set()
                    _kill_group(proc)
                    return
        except OSError:
            return

    proc: subprocess.Popen | None = None
    readers: list[threading.Thread] = []
    timed_out = stuck = False
    # `start-gap-v1`: the program is started inside the `try` that stops its group, and a stop
    # landing inside `Popen` (the program started, `proc` not yet set) is held until `proc`
    # is set. Before 0.5.298 such a stop, or one while the reader threads were being made,
    # skipped the clean-up and the program kept running.
    try:
        with child_guard.held_stops():
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, env=env, start_new_session=True,
                                        preexec_fn=child_guard.die_with_parent())  # noqa: PLW1509 (see child_guard)
            except OSError as exc:
                start_error = f"could not start it ({exc.strerror or type(exc).__name__})"
        if proc is None:
            return None, b"", b"", start_error
        assert proc.stdout is not None and proc.stderr is not None
        readers = [threading.Thread(target=pump, args=(s.fileno(), b), daemon=True)
                   for s, b in ((proc.stdout, bufs[0]), (proc.stderr, bufs[1]))]
        for r in readers:
            r.start()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
    finally:  # also on Ctrl-C: nothing it started outlives the tool
        if proc is not None:
            _kill_group(proc)  # anything it started and left behind goes too
            try:
                proc.wait(timeout=STOP_GRACE)
            except subprocess.TimeoutExpired:
                stuck = True
            end = time.monotonic() + STOP_GRACE
            for r in readers:
                if r.ident is not None:  # a stop can come before a reader was started
                    r.join(max(0.0, end - time.monotonic()))
    still_open = any(r.is_alive() for r in readers)
    if not still_open:  # a reader still blocked keeps its pipe; closing it under it is unsafe
        proc.stdout.close()
        proc.stderr.close()
    with lock:
        out, err = bytes(bufs[0]), bytes(bufs[1])
    if stuck:
        return None, out, err, ("did not stop when killed (stuck in the kernel or the GPU "
                                "driver?), so it may still be running")
    if timed_out:
        return None, out, err, (f"stopped after {timeout:g} s, its time limit, with "
                                "everything it started")
    if too_much.is_set():
        return None, out, err, f"printed more than {limit // 1024} KiB, so it was stopped"
    if still_open:
        return None, out, err, (f"its output was still open {STOP_GRACE:g} s after it ended "
                                "(something it started left its process group), so what it "
                                "printed may be cut short")
    return proc.returncode, out, err, None


# --- parsers -------------------------------------------------------------------------------

_PCI_HEAD = re.compile(
    r"^(?P<slot>[0-9a-fA-F:.]+)\s+(?P<cls>[^\[]+?)\s*\[(?P<clsid>[0-9a-fA-F]{4})\]:\s*"
    r"(?P<name>.*?)\s*\[(?P<vid>[0-9a-fA-F]{4}):(?P<did>[0-9a-fA-F]{4})\]")
_DISPLAY_CLASS_PREFIX = "03"  # PCI base class 0x03 = display controllers (VGA, 3D, other)


def parse_lspci_nnk(text: str) -> list[dict[str, Any]]:
    """Display devices from `lspci -nnk`, with IDs and the bound kernel driver."""
    devices: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        if line and not line[0].isspace():
            current = None
            m = _PCI_HEAD.match(line)
            if m and m["clsid"].startswith(_DISPLAY_CLASS_PREFIX):
                current = {
                    "slot": m["slot"], "class": m["cls"].strip(), "name": m["name"].strip(),
                    "vendor_id": m["vid"].lower(), "device_id": m["did"].lower(),
                    "is_amd": m["vid"].lower() == AMD_VENDOR_PCI,
                    "subsystem": None, "driver_in_use": None, "kernel_modules": [],
                }
                devices.append(current)
        elif current is not None:
            key, _, value = line.strip().partition(":")
            value = value.strip()
            if key == "Kernel driver in use":
                current["driver_in_use"] = value or None
            elif key == "Kernel modules":
                current["kernel_modules"] = [v.strip() for v in value.split(",") if v.strip()]
            elif key == "Subsystem":
                current["subsystem"] = value
    return devices


_VK_FIELDS = {
    "apiVersion": "api_version", "driverVersion": "driver_version", "vendorID": "vendor_id",
    "deviceID": "device_id", "deviceType": "device_type", "deviceName": "device_name",
    "driverID": "driver_id", "driverName": "driver_name", "driverInfo": "driver_info",
}
_PAREN_VERSION = re.compile(r"\((\d+\.\d+\.\d+)\)")


def parse_vulkaninfo_summary(text: str) -> dict[str, Any]:
    """Instance version and per-device fields from `vulkaninfo --summary`.

    Device UUIDs are deliberately dropped: they identify one machine and aren't needed.
    """
    instance = None
    devices: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Vulkan Instance Version:"):
            instance = line.split(":", 1)[1].strip()
        elif re.fullmatch(r"GPU\d+:", line):
            current = {"index": int(line[3:-1])}
            devices.append(current)
        elif current is not None and "=" in line:
            key, _, value = (p.strip() for p in line.partition("="))
            if key in _VK_FIELDS:
                if key in ("apiVersion", "driverVersion"):
                    m = _PAREN_VERSION.search(value)
                    value = m.group(1) if m else value
                current[_VK_FIELDS[key]] = value
    for d in devices:
        d["is_cpu"] = d.get("device_type", "").endswith("_CPU")
    return {"instance_version": instance, "devices": devices}


def parse_os_release(text: str) -> dict[str, str | None]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip().strip('"')
    return {"pretty_name": values.get("PRETTY_NAME"), "id": values.get("ID"),
            "version_id": values.get("VERSION_ID")}


# --- redaction -----------------------------------------------------------------------------

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{12}\b")


# A home folder names its owner even when the tool runs under another account (sudo) or the
# folder's name differs from the login name, so the folder part is replaced on its own.
_HOME_PATH = re.compile(r"(?<![\w.-])(/home/|/Users/|/var/home/)(?!\[user\])[^/\\\s\"'`:;,)\]]+")
# Windows folder names often hold a space ("C:\Users\Jane Doe"), so up to the next separator.
_WIN_HOME_PATH = re.compile(r"(?<![\w.-])([A-Za-z]:\\Users\\)(?!\[user\])[^\\/\"'\r\n]+")


def _redactor(hostname: str | None, username: str | None) -> Callable[[Any], Any]:
    rules: list[tuple[re.Pattern[str], str]] = [
        (_UUID, "[uuid]"), (_HOME_PATH, r"\1[user]"), (_WIN_HOME_PATH, r"\1[user]")]
    for value, label in ((hostname, "[host]"), (username, "[user]")):
        if value:
            rules.append((re.compile(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])"), label))

    def redact(obj: Any) -> Any:
        if isinstance(obj, str):
            for pattern, label in rules:
                obj = pattern.sub(label, obj)
            return obj
        if isinstance(obj, dict):
            return {redact(k): redact(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [redact(v) for v in obj]
        return obj

    return redact


# --- report --------------------------------------------------------------------------------

def _default_access(path: str) -> bool:
    return os.access(path, os.R_OK | os.W_OK)


def _list_dri(dri_dir: Path, access: Callable[[str], bool]) -> list[dict[str, Any]]:
    if not dri_dir.is_dir():
        return []
    nodes = []
    for p in sorted(dri_dir.iterdir()):
        if p.name.startswith(("card", "renderD")):
            nodes.append({"name": p.name, "kind": "render" if p.name.startswith("renderD")
                          else "card", "user_can_open": bool(access(str(p)))})
    return nodes


def _findings(results: dict[tuple[str, ...], CommandResult], pci: list[dict[str, Any]],
              vk: dict[str, Any], dri: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def add(level: str, msg: str) -> None:
        out.append({"level": level, "msg": msg})

    for argv, res in results.items():
        for line in res.skipped:
            add("warn", f"`{argv[0]}`: passed over {line} ({TOOL_PATH_RULE}).")
        if not res.available and res.skipped:
            add("warn", f"`{argv[0]}` was not run: every copy on PATH was passed over (see "
                        "above). Fix PATH or the permissions, then run this again.")
        elif not res.available:
            pkg = INSTALL_HINTS.get(argv[0], "?")
            add("warn", f"`{argv[0]}` isn't installed (Ubuntu package: {pkg}). Installing it is "
                        "your call; this tool never installs anything.")
        elif res.returncode is None:  # `rig-commands-v1`: stopped, or never started
            add("warn", f"`{' '.join(argv)}` didn't finish: {res.error or 'no exit code'}.")
        elif res.returncode != 0:
            add("warn", f"`{' '.join(argv)}` failed (exit {res.returncode}, {res.error or 'see stderr'}).")
        if len(res.stdout) > MAX_OUTPUT:
            add("info", f"`{' '.join(argv)}` printed {len(res.stdout)} characters; all of it was "
                        f"read, and the report keeps the first {MAX_OUTPUT} ({RIG_COMMANDS_RULE}).")

    lspci_ok = results[("lspci", "-nnk")].returncode == 0
    vk_ok = results[("vulkaninfo", "--summary")].returncode == 0
    amd = [g for g in pci if g["is_amd"]]
    if lspci_ok:
        if amd:
            add("info", f"lspci sees {len(amd)} AMD graphics card(s): "
                        + ", ".join(f"{g['slot']} [{g['vendor_id']}:{g['device_id']}]" for g in amd))
        else:
            add("warn", "lspci sees no AMD graphics card.")
    for g in amd:
        drv = g["driver_in_use"]
        if drv == "amdgpu":
            add("ok", f"{g['slot']}: kernel driver is amdgpu.")
        elif drv is None:
            add("warn", f"{g['slot']}: no kernel driver is bound to this card.")
        else:
            add("warn", f"{g['slot']}: kernel driver is '{drv}', not amdgpu. Vulkan on AMD (RADV) "
                        "needs amdgpu. Changing drivers is your decision; don't do it blindly.")

    if vk_ok:
        real = [d for d in vk["devices"] if not d["is_cpu"]]
        amd_vk = [d for d in real if d.get("vendor_id", "").lower() == AMD_VENDOR_VK]
        if not real:
            add("warn", "Vulkan only sees a software (CPU) renderer such as llvmpipe, not a real "
                        "GPU. Work 'on Vulkan' here would run on the CPU.")
        for d in real:
            add("info", f"Vulkan GPU{d['index']}: {d.get('device_name', '?')} via "
                        f"{d.get('driver_name', '?')} ({d.get('driver_info', '?')}), "
                        f"API {d.get('api_version', '?')}.")
        if lspci_ok and len(amd) != len(amd_vk):
            add("warn", f"lspci sees {len(amd)} AMD card(s) but Vulkan sees {len(amd_vk)}. "
                        "Each card must show up in Vulkan before it can be tested on its own.")

    renders = [n for n in dri if n["kind"] == "render"]
    if not renders:
        add("warn", "No /dev/dri/renderD* nodes found, so no GPU is available for compute.")
    for n in renders:
        if not n["user_can_open"]:
            add("warn", f"Your user can't open /dev/dri/{n['name']}. This usually means the user "
                        "isn't in the 'render' group. Changing groups is your call.")
    return out


INVENTORY_DOING = "reading the rig's inventory"  # `code-before-rig-v1`


def collect_inventory(*, runner: Callable[[list[str]], CommandResult] = run_command,
                      dri_dir: Path = Path("/dev/dri"),
                      os_release_path: Path = Path("/etc/os-release"),
                      access: Callable[[str], bool] = _default_access,
                      hostname: str | None = None, username: str | None = None) -> dict[str, Any]:
    code_files.before_rig(INVENTORY_DOING)  # before any command runs or file is read
    if hostname is None:
        hostname = socket.gethostname()
    if username is None:
        try:
            username = getpass.getuser()
        except Exception:  # noqa: BLE001 - no user name available is fine
            username = None

    results = {argv: runner(list(argv)) for argv in sorted(ALLOWED_COMMANDS)}
    try:
        os_info = parse_os_release(Path(os_release_path).read_text())
    except OSError:
        os_info = {"pretty_name": None, "id": None, "version_id": None}

    uname = results[("uname", "-r")]
    pci = parse_lspci_nnk(results[("lspci", "-nnk")].stdout)
    vk = parse_vulkaninfo_summary(results[("vulkaninfo", "--summary")].stdout)
    dri = _list_dri(Path(dri_dir), access)
    amd_vk = [d for d in vk["devices"]
              if not d["is_cpu"] and d.get("vendor_id", "").lower() == AMD_VENDOR_VK]

    report = {
        "schema_version": SCHEMA_VERSION,
        "proves_inference": False,
        "note": NOTE,
        "os": os_info,
        "kernel": uname.stdout.strip() or None,
        "pci_display_devices": pci,
        "vulkan": vk,
        "dri_nodes": dri,
        "summary": {
            "amd_gpus_on_pci": sum(1 for g in pci if g["is_amd"]),
            "amd_gpus_in_vulkan": len(amd_vk),
            "render_nodes": sum(1 for n in dri if n["kind"] == "render"),
        },
        "findings": _findings(results, pci, vk, dri),
        "commands": {" ".join(argv): {"available": r.available, "returncode": r.returncode,
                                      "error": r.error, "stdout": r.stdout[:MAX_OUTPUT],
                                      "stderr": r.stderr,
                                      "program": r.program, "skipped": list(r.skipped)}
                     for argv, r in results.items()},
    }
    return _redactor(hostname, username)(report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.hw_inventory",
                                     description="Read-only GPU rig inventory (no sudo, no installs).")
    parser.add_argument("--out", help="write the JSON report here (refuses to overwrite)")
    args = parser.parse_args(argv)
    # `code-before-rig-v1`: checked first, before the --out name, any command or any file.
    refusal = code_files.rig_refusal(INVENTORY_DOING)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    if args.out:  # `rig-out-v1`: a used or impossible name is refused before reading anything
        try:
            out_file.check_new(Path(args.out), "Nothing was read or written.")
        except out_file.OutFileError as exc:
            print(f"refusing: {exc}", file=sys.stderr)
            return 2
    report = collect_inventory()
    text = json.dumps(report, indent=2, sort_keys=True)
    if not args.out:
        print(text)
        return 0
    if not out_file.save_or_show(Path(args.out), (text + "\n").encode("utf-8"),
                                 what="inventory"):
        return 2
    for f in report.get("findings", []):
        print(f"[{f['level']}] {f['msg']}")
    print(f"saved {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
