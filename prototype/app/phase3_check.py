"""Phase 3 evidence check: which hardware-validation items do the rig's reports back up?

After running the read-only tools on the GPU machine:

    python -m app.hw_inventory --out inventory.json
    python -m app.gpu_run --card card0 --expect-file expected.txt --out run-card0.json -- <test>
    python -m app.gpu_run --card card1 --expect-file expected.txt --out run-card1.json -- <test>

run this anywhere (it only reads the JSON files):

    python -m app.phase3_check --inventory inventory.json run-card0.json run-card1.json

It walks the ten Track B items in docs/ROADMAP.md and gives each one a status:

    evidenced  the reports contain what the item asks for
    partial    some of it is there; the note says what's missing
    missing    nothing in the reports covers it yet
    problem    the reports contradict the item (wrong driver, CPU-only Vulkan, ...)

It also cross-checks the files against each other: a run only counts if it exited cleanly,
matched a known-good answer, kept the card it was aimed at busy (and no other card), and that
card's PCI slot is one the inventory saw. "Repeat on GPU 1" needs the SAME test (same program,
same files, same expected answer) passing on a second, different card.

What it can't do: the reports aren't signed, so this catches mistakes and mismatches, not a
determined forger. It never upgrades anything to proof of inference (`proves_inference` stays
false). Evidence gets strong when someone else repeats the same run and gets the same answer.

Reading the files safely (`rig-report-v1`, 0.5.56, code audit fifth pass). These reports
come from a rig: today yours, later a volunteer's, sent by chat or email. So they are
files from strangers, and are read like the other ones (`app/json_file.py`): a regular file
of at most 4 MiB, strict UTF-8, depth 32, no `NaN`/`1e400`, no key written twice. Then
`vet_inventory` / `vet_run` check every field this checker reads: if it is there, it must
have the type the recording tools write (a real `true`/`false`, not the text "false", which
Python counts as true; numbers below 1e15, not a 400-digit number that crashes `:g`; lists
of objects, at most 64 cards or devices). Names that end up in the printed checklist (OS,
kernel, slots, card and driver names) must be printable text of at most 200 characters,
so a report can't hide terminal codes or right-to-left marks in them. Missing fields are
fine, as before: the check then simply finds less evidence. Anything else is refused with
one line naming the file and the field, exit code 2.

The code check comes first (`code-before-rig-v1`, 0.5.195): when other accounts on this
machine can change the Python code it runs (`python -m app.code_files` names how), it
prints `Refusing: ...` and exits 2 before any report is read or any item is ticked. Planted code could otherwise choose
what the checklist says, and Phase 3 is ticked off from it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from app import code_files, json_file, out_file
from app.screen import say  # bare-python-v1: standard library only

SCHEMA_VERSION = "bnh-phase3-check/1"
RIG_REPORT_VERSION = "rig-report-v1"
INVENTORY_SCHEMA = "bnh-hw-inventory/1"
RUN_SCHEMA = "bnh-gpu-run/1"
RX470_PCI_DEVICE = "67df"  # Polaris 10 (Ellesmere): RX 470, and also RX 480/570/580
NOTE = ("This check reads unsigned report files. It catches mistakes and mismatches, not a "
        "determined forger, and it is not proof that a GPU ran AI inference.")

ITEMS: list[tuple[str, str]] = [
    ("os", "Record Ubuntu release"),
    ("kernel", "Record kernel"),
    ("pci_drivers", "Capture PCI IDs and bound drivers"),
    ("vulkan", "Capture Vulkan devices"),
    ("dri", "Confirm /dev/dri permissions"),
    ("two_cards", "Confirm both RX 470 cards enumerate independently"),
    ("smoke_first", "Run a minimal Vulkan compute smoke test on GPU 0"),
    ("smoke_second", "Repeat on GPU 1"),
    ("sensors", "Record temperature, power, VRAM use, throughput, errors, and stability"),
    ("versions", "Document exact working driver/runtime versions"),
]
# Items whose "evidenced" status lets the check exit 0. The last two are never more than
# partial here: stability and the runtime's own version need a person to judge or write down.
REQUIRED_FOR_PASS = {"os", "kernel", "pci_drivers", "vulkan", "dri", "two_cards",
                     "smoke_first", "smoke_second"}
STATUS_MARK = {"evidenced": "[x]", "partial": "[~]", "missing": "[ ]", "problem": "[!]"}


class InputError(ValueError):
    """A file couldn't be read or isn't the kind of report it should be."""


def normalize_slot(slot: str | None) -> str | None:
    """'0000:01:00.0' (sysfs) and '01:00.0' (lspci) name the same slot."""
    if not slot:
        return None
    s = slot.strip().lower()
    parts = s.split(":")
    if len(parts) == 3 and parts[0] == "0000":
        s = ":".join(parts[1:])
    return s


# --- reading the rig's files safely (`rig-report-v1`) ----------------------------------------
# A spec says what type each field the checker reads must have, when present. Fields not
# listed are never read here, so they aren't checked either.
TEXT, BOOL, INT, NUM = "text", "bool", "int", "num"
MAX_TEXT = 200          # longest name/version/slot an honest report holds is ~60 characters
MAX_ITEMS = 64          # cards, devices, render nodes, findings...
MAX_FILES = 256         # argument files recorded by gpu_run
MAX_NUMBER = 10 ** 15   # temperatures, watts, MiB, seconds, exit codes: far below this
MAX_REPORT_BYTES = 4 * 1024 * 1024  # honest reports are 5-100 KB (command output is capped)


class Each:
    """A dict whose keys are free (command names, sensor names), each value of `spec`."""

    def __init__(self, spec: Any) -> None:
        self.spec = spec


class ListOf:
    def __init__(self, spec: Any, max_items: int = MAX_ITEMS) -> None:
        self.spec, self.max_items = spec, max_items


_DURING = Each({"max": NUM, "readings": INT})
INVENTORY_SPEC: dict[str, Any] = {
    "os": {"pretty_name": TEXT, "id": TEXT},
    "kernel": TEXT,
    "pci_display_devices": ListOf({"slot": TEXT, "device_id": TEXT, "is_amd": BOOL,
                                   "subsystem": TEXT, "driver_in_use": TEXT}),
    "vulkan": {"devices": ListOf({"index": INT, "vendor_id": TEXT, "is_cpu": BOOL,
                                  "device_name": TEXT, "driver_info": TEXT,
                                  "driver_name": TEXT})},
    "dri_nodes": ListOf({"name": TEXT, "kind": TEXT, "user_can_open": BOOL}),
    "commands": Each({"available": BOOL, "returncode": INT}),
}
RUN_SPEC: dict[str, Any] = {
    "proves_inference": BOOL,
    "label": TEXT,
    "target_card": TEXT,
    "command": {"program_sha256": TEXT, "files": ListOf({"sha256": TEXT}, MAX_FILES)},
    "run": {"timed_out": BOOL, "stopped_early": BOOL, "exit_code": INT, "ran_as_root": BOOL,
            "duration_seconds": NUM, "started_at": TEXT},
    "expected": {"method": TEXT, "matched": BOOL, "expected_sha256": TEXT},
    "sensors": {"cards": ListOf({"card": TEXT, "pci_slot": TEXT, "is_amd": BOOL,
                                 "driver": TEXT, "vram_added_mib": NUM, "during": _DURING})},
    "evidence": {"exit_ok": BOOL, "target_card_busy": BOOL,
                 "busy_elsewhere": ListOf(TEXT)},
}


def _vet(value: Any, spec: Any, where: str, name: str) -> None:
    """Raise InputError unless `value` (not None) has the type `spec` asks for."""
    if value is None:
        return  # missing or null: the checker treats it as "no evidence"

    def bad(kind: str) -> InputError:
        return InputError(f"{name}: {say(where, 120)} must be {kind}")

    if spec == TEXT:
        if not isinstance(value, str):
            raise bad("text")
        if len(value) > MAX_TEXT:
            raise bad(f"at most {MAX_TEXT} characters")
        if not value.isprintable():
            raise bad("plain printable text (it holds a control code, line break or "
                      "invisible mark)")
    elif spec == BOOL:
        if not isinstance(value, bool):
            raise bad("true or false (not text or a number)")
    elif spec in (INT, NUM):
        ok = (int,) if spec == INT else (int, float)
        if isinstance(value, bool) or not isinstance(value, ok):
            raise bad("a whole number" if spec == INT else "a number")
        if abs(value) > MAX_NUMBER:
            raise bad(f"a number below {MAX_NUMBER:.0e}")
    elif isinstance(spec, ListOf):
        if not isinstance(value, list):
            raise bad("a list")
        if len(value) > spec.max_items:
            raise bad(f"a list of at most {spec.max_items} items")
        for i, item in enumerate(value):
            if item is None:
                raise bad("a list without null items")
            _vet(item, spec.spec, f"{where}[{i}]", name)
    elif isinstance(spec, Each):
        if not isinstance(value, dict):
            raise bad("an object")
        if len(value) > MAX_ITEMS:
            raise bad(f"an object of at most {MAX_ITEMS} entries")
        for key, item in value.items():
            _vet(item, spec.spec, f"{where}.{say(str(key), 60)}", name)
    elif isinstance(spec, dict):
        if not isinstance(value, dict):
            raise bad("an object")
        for key, sub in spec.items():
            _vet(value.get(key), sub, f"{where}.{key}" if where else key, name)
    else:  # pragma: no cover - a mistake in the specs above
        raise AssertionError(f"unknown spec {spec!r}")


def vet_inventory(data: dict[str, Any], name: str = "inventory") -> None:
    _vet(data, INVENTORY_SPEC, "", name)


def vet_run(data: dict[str, Any], name: str = "run") -> None:
    _vet(data, RUN_SPEC, "", name)


def load_report(path: Path, schema: str) -> tuple[dict[str, Any], str]:
    name = say(path.name, 80)
    try:
        raw = json_file.read_bytes(path, name, max_bytes=MAX_REPORT_BYTES)
        data = json_file.parse(raw, name)
    except FileNotFoundError:
        raise InputError(f"can't read {name}: no such file") from None
    except json_file.UnsafeJSONError as exc:
        raise InputError(f"refusing to read it: {exc}") from None
    if not isinstance(data, dict) or data.get("schema_version") != schema:
        got = data.get("schema_version") if isinstance(data, dict) else None
        raise InputError(f"{name} is not a {schema} report (schema_version: "
                         f"{say(repr(got), 60)})")
    (vet_inventory if schema == INVENTORY_SCHEMA else vet_run)(data, name)
    return data, hashlib.sha256(raw).hexdigest()


def _cmd_ok(inv: dict[str, Any], command: str) -> bool:
    c = (inv.get("commands") or {}).get(command) or {}
    return bool(c.get("available")) and c.get("returncode") == 0


def _amd_pci(inv: dict[str, Any]) -> list[dict[str, Any]]:
    return [g for g in inv.get("pci_display_devices") or [] if g.get("is_amd")]


def _amd_vulkan(inv: dict[str, Any]) -> list[dict[str, Any]]:
    return [d for d in (inv.get("vulkan") or {}).get("devices") or []
            if not d.get("is_cpu") and str(d.get("vendor_id", "")).lower() == "0x1002"]


def run_fingerprint(run: dict[str, Any]) -> str:
    """Same program, same argument files, same expected answer = the same test."""
    cmd = run.get("command") or {}
    files = sorted(str(f.get("sha256")) for f in cmd.get("files") or [])
    parts = [str(cmd.get("program_sha256")), *files,
             str((run.get("expected") or {}).get("expected_sha256"))]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def assess_run(run: dict[str, Any], inventory_slots: set[str]) -> dict[str, Any]:
    """Does this one run count as a passing smoke test? Every reason it doesn't is listed."""
    reasons: list[str] = []
    problems: list[str] = []
    ev = run.get("evidence") or {}
    rn = run.get("run") or {}
    target_name = run.get("target_card")
    cards = (run.get("sensors") or {}).get("cards") or []
    target = next((c for c in cards if c.get("card") == target_name), None)
    slot = normalize_slot(target.get("pci_slot")) if target else None

    if run.get("proves_inference") is not False:
        problems.append("says proves_inference is not false, which gpu_run never writes; the "
                        "file may have been edited")
    if not ev.get("exit_ok"):
        if rn.get("timed_out"):
            reasons.append("timed out")
        elif rn.get("stopped_early"):
            reasons.append("was stopped early")
        else:
            reasons.append(f"exited with code {rn.get('exit_code')}")
    matched = (run.get("expected") or {}).get("matched")
    if (run.get("expected") or {}).get("method") is None:
        reasons.append("had no expected answer, so nobody checked the output")
    elif matched is False:
        reasons.append("output did NOT match the expected answer")
    elif matched is not True:
        reasons.append("output wasn't compared")
    if target is None:
        reasons.append(f"has no sensor readings for {target_name}")
    else:
        if not target.get("is_amd"):
            reasons.append(f"{target_name} is not an AMD card")
        elif target.get("driver") != "amdgpu":
            reasons.append(f"{target_name} driver is {target.get('driver')!r}, not amdgpu")
        if ev.get("target_card_busy") is None:
            reasons.append(f"can't tell whether {target_name} did the work (no busy readings)")
        elif not ev.get("target_card_busy"):
            reasons.append(f"{target_name} never got busy (the test likely ran somewhere else)")
        if slot is None:
            reasons.append(f"{target_name} has no PCI slot recorded")
        elif slot not in inventory_slots:
            problems.append(f"{target_name} is in slot {slot}, which the inventory doesn't list "
                            "as an AMD card (another machine, or cards moved: re-run the "
                            "inventory)")
    elsewhere = ev.get("busy_elsewhere") or []
    if elsewhere:
        reasons.append("other card(s) got busy too: " + ", ".join(elsewhere))
    notes = []
    if rn.get("ran_as_root"):
        notes.append("ran as root (not needed; use your normal user)")

    during = (target or {}).get("during") or {}
    peaks = {k: (during.get(k) or {}).get("max") for k in
             ("temp_c", "power_w", "vram_used_mib", "busy_percent")}
    sensor_counts = {k: (during.get(k) or {}).get("readings") or 0 for k in
                     ("temp_c", "power_w", "vram_used_mib")}
    return {
        "label": run.get("label"),
        "target_card": target_name,
        "pci_slot": slot,
        "test_fingerprint": run_fingerprint(run),
        "passes": not reasons and not problems,
        "reasons": reasons,
        "problems": problems,
        "notes": notes,
        "duration_seconds": rn.get("duration_seconds"),
        "started_at": rn.get("started_at"),
        "program_sha256": (run.get("command") or {}).get("program_sha256"),
        "peaks": peaks,
        "vram_added_mib": (target or {}).get("vram_added_mib"),
        "has_core_sensors": all(n > 0 for n in sensor_counts.values()),
    }


def _item(status: str, note: str) -> dict[str, str]:
    return {"status": status, "note": note}


def _model_note(amd: list[dict[str, Any]], vk: list[dict[str, Any]]) -> tuple[bool, str]:
    not_polaris = [g.get("slot") or "?" for g in amd
                   if g.get("device_id") != RX470_PCI_DEVICE]
    if not_polaris:
        return False, (f"slot(s) {', '.join(not_polaris)} are not PCI device 1002:{RX470_PCI_DEVICE}, "
                       "so they are not RX 470s")
    says_470 = sum(1 for g in amd if "470" in (g.get("subsystem") or ""))
    vk_470 = sum(1 for d in vk if "470" in (d.get("device_name") or ""))
    if says_470 >= len(amd) or vk_470 >= len(amd):
        return True, "the card names say RX 470"
    return True, (f"PCI device 1002:{RX470_PCI_DEVICE} is the Polaris 10 chip, shared by RX "
                  "470/480/570/580; the names don't say which, so check the sticker")


def check_doing(runs: int) -> str:
    """`code-before-rig-v1`: what a refused check stopped before."""
    return (f"checking the inventory and {runs} run report{'' if runs == 1 else 's'} "
            "against the Phase 3 checklist")


def check(inventory: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    code_files.before_rig(check_doing(len(runs)))  # before any item gets a status
    items: dict[str, dict[str, str]] = {}
    amd = _amd_pci(inventory)
    vk_all = (inventory.get("vulkan") or {}).get("devices") or []
    vk = _amd_vulkan(inventory)
    slots = {normalize_slot(g.get("slot")) for g in amd} - {None}

    os_info = inventory.get("os") or {}
    if os_info.get("pretty_name"):
        note = f"{os_info['pretty_name']}"
        if (os_info.get("id") or "").lower() != "ubuntu":
            note += " (not Ubuntu; the plan assumes Ubuntu)"
        items["os"] = _item("evidenced", note)
    else:
        items["os"] = _item("missing", "the inventory has no OS release (/etc/os-release unreadable)")

    kernel = inventory.get("kernel")
    items["kernel"] = (_item("evidenced", f"kernel {kernel}") if kernel
                       else _item("missing", "`uname -r` gave nothing"))

    if not _cmd_ok(inventory, "lspci -nnk"):
        items["pci_drivers"] = _item("missing", "`lspci -nnk` didn't run (package pciutils)")
    elif not amd:
        items["pci_drivers"] = _item("problem", "lspci ran but saw no AMD graphics card")
    else:
        wrong = [f"{g.get('slot') or '?'} ({g.get('driver_in_use') or 'no driver'})" for g in amd
                 if g.get("driver_in_use") != "amdgpu"]
        listed = ", ".join(f"{g.get('slot') or '?'} [1002:{g.get('device_id')}]" for g in amd)
        if wrong:
            items["pci_drivers"] = _item("problem", f"{listed}; not on amdgpu: {', '.join(wrong)}")
        else:
            items["pci_drivers"] = _item("evidenced", f"{listed}, all on amdgpu")

    if not _cmd_ok(inventory, "vulkaninfo --summary"):
        items["vulkan"] = _item("missing", "`vulkaninfo --summary` didn't run (package vulkan-tools)")
    elif not vk_all:
        items["vulkan"] = _item("missing", "vulkaninfo ran but listed no devices")
    elif not vk:
        items["vulkan"] = _item("problem", "Vulkan sees no AMD GPU (only a CPU/software renderer "
                                           "or another vendor)")
    else:
        names = "; ".join(f"GPU{d.get('index')}: {d.get('device_name', '?')} "
                          f"({d.get('driver_info') or d.get('driver_name') or '?'})" for d in vk)
        items["vulkan"] = _item("evidenced", names)

    renders = [n for n in inventory.get("dri_nodes") or [] if n.get("kind") == "render"]
    blocked = [n.get("name") or "?" for n in renders if not n.get("user_can_open")]
    if not renders:
        items["dri"] = _item("missing", "no /dev/dri/renderD* nodes in the inventory")
    elif blocked:
        items["dri"] = _item("problem", f"your user can't open {', '.join(blocked)} (usually: not "
                                        "in the 'render' group; changing groups is your call)")
    else:
        items["dri"] = _item("evidenced", f"your user can open {len(renders)} render node(s)")

    counts = (len(amd), len(vk), len(renders))
    if min(counts) >= 2:
        is_polaris, model = _model_note(amd, vk)
        items["two_cards"] = (_item("evidenced", f"2+ AMD cards on PCI, in Vulkan and as render "
                                                 f"nodes; {model}") if is_polaris
                              else _item("partial", f"two cards enumerate, but {model}"))
    elif max(counts) >= 2:
        items["two_cards"] = _item("problem", f"counts disagree: {counts[0]} AMD on PCI, {counts[1]} "
                                              f"in Vulkan, {counts[2]} render node(s); each card "
                                              "must show up everywhere")
    else:
        items["two_cards"] = _item("missing", "only 1 AMD card found" if max(counts) == 1
                                   else "no AMD card found")

    assessed = [assess_run(r, slots) for r in runs]
    passing = [a for a in assessed if a["passes"]]
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for a in passing:
        by_slot.setdefault(a["pci_slot"], []).append(a)
    pass_slots = sorted(by_slot)

    if not passing:
        why = ("no gpu_run reports given" if not runs
               else "no run passed (see `runs` for the reasons)")
        items["smoke_first"] = _item("missing", why)
        items["smoke_second"] = _item("missing", "needs a passing run on a first card first")
    else:
        first = pass_slots[0]
        items["smoke_first"] = _item("evidenced", f"passing run on slot {first} "
                                                  f"({by_slot[first][0]['target_card']})")
        if len(pass_slots) < 2:
            others = sorted(slots - {first})
            items["smoke_second"] = _item("missing", "no passing run on a second card yet"
                                          + (f" (slot {', '.join(others)})" if others else ""))
        else:
            pairs = [(s1, s2) for i, s1 in enumerate(pass_slots) for s2 in pass_slots[i + 1:]
                     if {a["test_fingerprint"] for a in by_slot[s1]}
                     & {a["test_fingerprint"] for a in by_slot[s2]}]
            if pairs:
                s1, s2 = pairs[0]
                items["smoke_second"] = _item("evidenced", f"the same test passed on slot {s1} "
                                                           f"and slot {s2}")
            else:
                items["smoke_second"] = _item("partial", "two cards passed, but with different "
                                                         "tests (program, files or expected answer "
                                                         "differ); run the same test on both")

    if not passing:
        items["sensors"] = _item("missing", "needs at least one passing run")
    elif not all(a["has_core_sensors"] for a in passing):
        items["sensors"] = _item("partial", "some passing runs lack temperature, power or VRAM "
                                            "readings; stability isn't judged here")
    else:
        parts = []
        for s in pass_slots:
            rs = by_slot[s]
            mins = sum(a["duration_seconds"] or 0 for a in rs) / 60
            temp = max((a["peaks"]["temp_c"] or 0) for a in rs)
            power = max((a["peaks"]["power_w"] or 0) for a in rs)
            parts.append(f"slot {s}: {len(rs)} run(s), {mins:.1f} min, peak {temp:g} °C, "
                         f"{power:g} W")
        items["sensors"] = _item("partial", "; ".join(parts) + ". Temperature, power and VRAM "
                                 "are recorded; throughput comes from the test's own output, and "
                                 "stability needs longer or repeated runs, judged by you")

    drivers = sorted({d.get("driver_info") for d in vk if d.get("driver_info")})
    if not drivers or not kernel:
        items["versions"] = _item("missing", "the inventory lacks the Vulkan driver version or "
                                             "the kernel")
    else:
        progs = sorted({a["program_sha256"][:12] for a in passing if a["program_sha256"]})
        tail = (f"; test program fingerprint(s) {', '.join(progs)}: also write down its "
                "version or build (for llama.cpp, the commit)" if progs
                else "; no passing run yet, so nothing is shown working")
        items["versions"] = _item("partial", f"kernel {kernel}, {', '.join(drivers)}{tail}")

    out_items = [{"id": key, "roadmap_item": title, **items[key]} for key, title in ITEMS]
    evidenced = [i["id"] for i in out_items if i["status"] == "evidenced"]
    return {
        "schema_version": SCHEMA_VERSION,
        "proves_inference": False,
        "note": NOTE,
        "items": out_items,
        "runs": assessed,
        "evidenced": evidenced,
        "all_required_evidenced": REQUIRED_FOR_PASS <= set(evidenced),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.phase3_check",
        description="Check the rig's inventory and gpu_run reports against the Phase 3 "
                    "checklist. Reads files only.")
    parser.add_argument("--inventory", required=True, help="inventory.json from app.hw_inventory")
    parser.add_argument("runs", nargs="*", help="report files from app.gpu_run")
    parser.add_argument("--out", help="also save the JSON result here (refuses to overwrite)")
    args = parser.parse_args(argv)
    # `code-before-rig-v1`: checked first, before the --out name or any report is read.
    refusal = code_files.rig_refusal(check_doing(len(args.runs)))
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    if args.out:  # `rig-out-v1`: a used or impossible name is refused before checking
        try:
            out_file.check_new(Path(args.out), out_file.CHECKED_NOTHING)
        except out_file.OutFileError as exc:
            print(f"refusing: {exc}", file=sys.stderr)
            return 2

    try:
        inventory, inv_sha = load_report(Path(args.inventory), INVENTORY_SCHEMA)
        runs, seen = [], {inv_sha}
        inputs = [{"file": say(Path(args.inventory).name, 80), "sha256": inv_sha}]
        for p in args.runs:
            data, sha = load_report(Path(p), RUN_SCHEMA)
            if sha in seen:
                print(f"note: {say(Path(p).name, 80)} is a copy of a file already given; "
                      "counted once", file=sys.stderr)
                continue
            seen.add(sha)
            runs.append(data)
            inputs.append({"file": say(Path(p).name, 80), "sha256": sha})
    except InputError as exc:
        print(f"error: {say(str(exc), 400)}", file=sys.stderr)
        return 2
    result = check(inventory, runs)
    result["inputs"] = inputs
    if args.out:
        data = (json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        if not out_file.save_or_show(Path(args.out), data.encode("utf-8"), what="result"):
            return 2

    for i in result["items"]:
        # say(): a second layer; the names in these notes were already vetted as printable.
        print(say(f"{STATUS_MARK[i['status']]} {i['roadmap_item']}: {i['note']}", 2000))
    for r, inp in zip(result["runs"], inputs[1:]):
        verdict = "passes" if r["passes"] else "doesn't count: " + "; ".join(
            r["problems"] + r["reasons"])
        print(say(f"  run {inp['file']} ({r['target_card']}): {verdict}", 2000))
    print("Not proof of inference: these files are unsigned; a repeat by someone else is what "
          "makes them evidence.")
    if args.out:
        print(f"saved {say(args.out, 120)}")
    return 0 if result["all_required_evidenced"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
