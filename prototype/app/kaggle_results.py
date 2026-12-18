"""Read a Kaggle results block and say what it shows (`kaggle-results-v1`, 0.5.214).

The Kaggle notebook (`kaggle/boatsnhoes-gpu-test.ipynb`) ends by printing one JSON block
between two `=====` lines; the owner copies it and sends it back. Until now a person read
that block by eye, and it is easy to misread: every step writes its own line, a failed step
is a `FAILED: ...` string in the middle of the others, and the line that matters most
(`device_check`: did llama-cli really use the GPU, or quietly fall back to the CPU?) sits
next to `llama_bench`, whose numbers come from a different run with Kaggle's full
environment and can say "CUDA" even when the worker's own run did not.

    python -m app.kaggle_results results.txt          # the pasted block, as saved
    python -m app.kaggle_results results-summary.json # the file from Kaggle's Output panel
    python -m app.kaggle_results -                    # paste, then Ctrl-D
    python -m app.kaggle_results results.txt --json   # the same verdict as JSON

The input may be the whole copied text (anything around the two `=====` lines is ignored)
or just the JSON. A block that has the first line but not the last was cut short while
copying, and is refused with a message saying so, rather than judged on half its steps.

Each step gets one status:

    ok       the step did what it should
    failed   the step wrote `FAILED` or an `OFF` message, or its numbers say it failed
    missing  the step's line isn't in the block (the cell didn't run)
    problem  the line is there but contradicts what it should say (wrong llama.cpp commit,
             a CUDA toolkit newer than the driver chosen, the repeat check run on the CPU)

Then four claims, each `shown` or not, and only from the steps that back it:

    tests_pass_on_kaggle   the project's own test suite passed on Kaggle's Python
    llama_builds_on_cuda   llama.cpp built from the pinned commit with CUDA
    worker_run_on_gpu      llama-cli, started exactly as the worker starts it, used the GPU
    repeats_on_gpu         the same AI job, run 10 times through the worker's code on that
                           GPU, gave answers that agree under the current tolerance rule

v2 (0.5.217, `kaggle-results-v2`, notebook v8) reads three more things honestly:

    commit       must look like `git log --oneline` (a hash, then the subject); an error
                 message from a failed clone is a `problem`, not "main at fatal: ..."
    driver_cuda  judged on the toolkit that really built llama-cli (`llama_built_with`), not
                 the first one tried: when the first fails and a toolkit newer than the
                 driver builds it, that is a `problem`; a build that doesn't say which
                 toolkit made it is one too
    model        "already here, hash matched, pinned" (a file kept from an earlier Run All
                 in the same session, hash-checked again) is as good as a fresh download

`about_rx470` is always false: Kaggle has NVIDIA cards and CUDA; the project's rig has AMD
RX 470s and Vulkan. Nothing in this block says anything about them.

What it can't do: the block is text someone pasted. This checks it for mistakes, gaps and
contradictions; it can't tell a real run from an edited block. A run means more when it
can be repeated: the notebook pins the code, the llama.cpp commit and the model file.

Reading it safely: at most 1 MiB, strict UTF-8, JSON read through `app/json_file.py`
(depth 32, no `NaN`, no key twice), every field type-checked before use (a wrong shape is
a `problem`, never a crash), and every value printed through `say`, so text in the block
can't act on the terminal. The code check comes first (`code-before-rig-v1`), as for the
other tools that judge GPU evidence. Exit 0 when every step is ok, 1 otherwise, 2 when the
input can't be read.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from app import code_files, json_file
from app.screen import say

VERSION = "kaggle-results-v2"
SCHEMA = "bnh-kaggle-results/1"
# What the current notebook writes. tests/test_kaggle_results.py keeps these equal to it.
NOTEBOOK = "boatsnhoes-gpu-test v8"
LLAMA_COMMIT = "4762ad7316dcdec20016ab5985fb46a27902204d"
MODEL_OK = "downloaded, hash matched, pinned"
MODEL_KEPT = "already here, hash matched, pinned"
START_MARK = "copy from here"
END_MARK = "copy to here"
MAX_BYTES = 1024 * 1024
DOING = "checking a Kaggle results block"
COMMIT_LINE = re.compile(r"[0-9a-f]{7,40} \S")  # `git log --oneline -1`
NOTE = ("This reads a pasted results block. It catches failed steps, gaps and contradictions, "
        "not an edited block, and it says nothing about the RX 470s (Kaggle is NVIDIA + CUDA, "
        "the rig is AMD + Vulkan).")

# (key in the block, what the step does), in notebook order.
STEPS: list[tuple[str, str]] = [
    ("notebook", "Notebook version"),
    ("gpu", "GPU switched on"),
    ("internet", "Internet switched on"),
    ("commit", "Project code downloaded"),
    ("packages", "Pinned packages installed"),
    ("tests", "Project test suite"),
    ("inventory", "Hardware report saved"),
    ("llama_build", "llama.cpp built with CUDA"),
    ("llama_commit", "llama.cpp is the pinned commit"),
    ("driver_cuda", "CUDA toolkit fits the driver"),
    ("model", "Model downloaded, hash-checked, pinned"),
    ("device_check", "Worker's llama-cli used the GPU"),
    ("repeat_check", "Same AI job repeats"),
    ("llama_bench", "Speed (llama-bench)"),
    ("finished_utc", "Notebook ran to the end"),
]
CLAIMS: list[tuple[str, str]] = [
    ("tests_pass_on_kaggle", "The project's test suite passes on Kaggle's Python"),
    ("llama_builds_on_cuda", "llama.cpp (pinned commit) builds with CUDA"),
    ("worker_run_on_gpu", "The worker's own llama-cli run used the GPU"),
    ("repeats_on_gpu", "The same AI job repeats on that GPU under the current rule"),
]


class InputError(ValueError):
    """The block can't be read; one line for the user, exit 2."""


def extract(text: str) -> str:
    """The JSON part of a pasted block: what lies between the `copy from here` and
    `copy to here` lines when they are there, otherwise the whole text."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if START_MARK in line), None)
    if start is None:
        if any(END_MARK in line for line in lines):
            raise InputError("the block has its last ===== line but not its first; copy "
                             "from the line that says 'copy from here'")
        return text
    end = next((i for i in range(start + 1, len(lines)) if END_MARK in lines[i]), None)
    if end is None:
        raise InputError("the block was cut short while copying (no 'copy to here' line); "
                         "copy everything down to that line and try again")
    return "\n".join(lines[start + 1:end])


def read_input(source: str) -> dict[str, Any]:
    """The results block from a file or `-` (standard input), read safely."""
    try:
        if source == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise InputError(f"the pasted text is too big (over {MAX_BYTES} bytes)")
        else:
            raw = json_file.read_bytes(source, "results block", max_bytes=MAX_BYTES)
    except FileNotFoundError:
        raise InputError(f"no such file: {say(source, 120)}") from None
    except json_file.UnsafeJSONError as exc:
        raise InputError(str(exc)) from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("the results block is not UTF-8 text") from None
    body = extract(text.lstrip("\ufeff"))
    try:
        data = json_file.parse(body.encode("utf-8"), "results block")
    except json_file.UnsafeJSONError as exc:
        raise InputError(str(exc)) from None
    if not isinstance(data, dict):
        raise InputError("the results block is not a JSON object ({...})")
    return data


def _failed(value: Any) -> bool:
    return isinstance(value, str) and value.lstrip().upper().startswith(("FAILED", "OFF"))


def _step(status: str, note: str) -> dict[str, str]:
    return {"status": status, "note": note}


def _shape(key: str) -> dict[str, str]:
    return _step("problem", f"`{key}` has an unexpected shape; the notebook never writes that")


def test_counts(line: str) -> dict[str, int]:
    """pytest's last line ("3 failed, 5095 passed, 21 skipped in 1294.1s") as counts."""
    counts: dict[str, int] = {}
    for number, word in re.findall(r"(\d{1,9}) (passed|failed|skipped|errors?|xfailed|"
                                   r"xpassed|deselected)\b", line):
        counts["errors" if word.startswith("error") else word] = int(number)
    return counts


def bench_rows(lines: list[str]) -> list[dict[str, str]]:
    """llama-bench's table rows: backend, test (pp512 / tg128) and tokens per second."""
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or cells[-1] in ("t/s", "") or set(cells[0]) <= set("-: "):
            continue
        rows.append({"backend": cells[3] if len(cells) >= 7 else "?",
                     "test": cells[-2], "tokens_per_s": cells[-1]})
    return rows


def judge(data: dict[str, Any]) -> dict[str, Any]:
    """Every step's status and note, the four claims, and what is never shown."""
    code_files.before_rig(DOING)  # before any step gets a status
    steps: dict[str, dict[str, str]] = {}
    for key, _title in STEPS:
        value = data.get(key)
        if key not in data and key not in ("notebook",):
            steps[key] = _step("missing", "not in the block; that cell didn't run or wasn't "
                                          "copied")
            continue
        steps[key] = _judge_step(key, value, data)
    # The repeat check means something only if the device check says where it ran.
    ok = {k for k, s in steps.items() if s["status"] == "ok"}
    device = data.get("device_check")
    verdict = device.get("verdict") if isinstance(device, dict) else None
    claims = {
        "tests_pass_on_kaggle": "tests" in ok and "packages" in ok,
        "llama_builds_on_cuda": {"llama_build", "llama_commit"} <= ok,
        "worker_run_on_gpu": "device_check" in ok and verdict == "gpu",
        "repeats_on_gpu": ({"repeat_check", "device_check"} <= ok and verdict == "gpu"
                           and data.get("repeat_check_ran_on") == "gpu"),
    }
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "all_ok": all(s["status"] == "ok" for s in steps.values()),
        "steps": steps,
        "claims": claims,
        "about_rx470": False,
        "note": NOTE,
    }


def _judge_step(key: str, value: Any, data: dict[str, Any]) -> dict[str, str]:
    if key == "notebook":
        if value == NOTEBOOK:
            if data.get("note"):
                return _step("problem", f"the block says: {say(data['note'], 120)}")
            return _step("ok", say(value))
        if isinstance(value, str):
            return _step("problem", f"{say(value, 60)}; the current notebook is {NOTEBOOK}. "
                                    "Import it again and Run All")
        return _step("missing", f"no notebook name; the current notebook is {NOTEBOOK}")
    if key == "device_check":  # before the plain FAILED line: it has its own advice
        return _judge_device(value)
    if key == "repeat_check":
        return _judge_repeat(value, data)
    if _failed(value):
        return _step("failed", say(value, 300))
    if key == "gpu":
        if not (isinstance(value, list) and value and all(isinstance(v, str) for v in value)):
            return _shape(key)
        return _step("ok", f"{len(value)} card(s): " + "; ".join(say(v, 80) for v in value[:4]))
    if key == "internet":
        return _step("ok", "on") if value == "on" else _shape(key)
    if key == "commit":
        if not isinstance(value, str) or not value.strip():
            return _shape(key)
        if not COMMIT_LINE.match(value.strip()):
            return _step("problem", f"not a commit line: {say(value.strip(), 100)}; the "
                                    "project code may not have downloaded")
        return _step("ok", f"main at {say(value.strip(), 100)}")
    if key == "packages":
        return _step("ok", "ok") if value == "ok" else _shape(key)
    if key == "tests":
        if not isinstance(value, str):
            return _shape(key)
        counts = test_counts(value)
        if not counts.get("passed"):
            return _step("failed", f"no passing tests in: {say(value, 200)}")
        if counts.get("failed") or counts.get("errors"):
            return _step("failed", say(value, 200))
        return _step("ok", say(value, 200))
    if key == "inventory":
        return _step("ok", "saved") if value == "saved" else _shape(key)
    if key == "llama_build":
        if isinstance(value, dict):
            return _step("failed", "build failed; see `llama_build` in the block for the "
                                   "CMake errors")
        if isinstance(value, str) and value.startswith("ok"):
            return _step("ok", say(value, 80))
        return _shape(key)
    if key == "llama_commit":
        if not isinstance(value, str):
            return _shape(key)
        if value and LLAMA_COMMIT.startswith(value) and len(value) >= 12:
            return _step("ok", f"{say(value)} (b6000)")
        return _step("problem", f"{say(value, 60) or 'nothing'} is not the pinned commit "
                                f"{LLAMA_COMMIT[:12]}")
    if key == "driver_cuda":
        tools = data.get("cuda_toolkits")
        if not isinstance(value, str) or not (tools is None or (
                isinstance(tools, list) and all(isinstance(t, str) for t in tools))):
            return _shape(key)
        return _judge_toolkit(value, tools or [], data)
    if key == "model":
        return _step("ok", value) if value in (MODEL_OK, MODEL_KEPT) else _shape(key)
    if key == "llama_bench":
        if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            return _shape(key) if not isinstance(value, str) else _step(
                "failed", f"no table: {say(value, 200)}")
        rows = bench_rows(value)
        if not rows:
            return _step("failed", "no speed rows in the table")
        speeds = ", ".join(f"{say(r['test'], 20)} {say(r['tokens_per_s'], 30)} t/s on "
                           f"{say(r['backend'], 20)}" for r in rows[:4])
        return _step("ok", speeds + " (llama-bench uses Kaggle's full environment, so it "
                                    "doesn't speak for the worker; device_check does)")
    if key == "finished_utc":
        return _step("ok", say(value, 40)) if isinstance(value, str) else _shape(key)
    return _shape(key)  # pragma: no cover - every key in STEPS is handled above


def _judge_toolkit(driver: str, tools: list[str], data: dict[str, Any]) -> dict[str, str]:
    """The CUDA toolkit that really built llama-cli, against what the driver supports.

    The notebook tries toolkits in order; when the first fails, a later one (maybe newer
    than the driver) builds it. So the one to judge is `llama_built_with`, not `tools[0]`.
    Before a build (or when it failed) only the order can be judged: the first one tried."""
    built = isinstance(data.get("llama_build"), str) and data["llama_build"].startswith("ok")
    used = data.get("llama_built_with")
    if not built:
        if tools and "newer than the driver" in tools[0]:
            return _step("problem", f"driver supports CUDA {say(driver, 20)} but the first "
                                    f"toolkit tried is newer ({say(tools[0], 80)}); llama.cpp "
                                    "may run on the CPU")
        return _step("ok", f"driver supports CUDA {say(driver, 20)}; nothing built to judge")
    if not isinstance(used, str) or used in ("", "unknown"):
        return _step("problem", "llama-cli was built but the block doesn't say which CUDA "
                                "toolkit built it")
    entry = next((t for t in tools if t.startswith(used + " (")), None)
    if entry is None:
        return _step("problem", f"llama-cli was built with {say(used, 80)}, which is not in "
                                "this machine's toolkit list")
    if "newer than the driver" in entry:
        return _step("problem", f"driver supports CUDA {say(driver, 20)} but llama-cli was "
                                f"built with a newer toolkit ({say(entry, 80)}); llama.cpp "
                                "may run on the CPU")
    return _step("ok", f"driver supports CUDA {say(driver, 20)}; built with {say(entry, 80)}")


def _judge_device(value: Any) -> dict[str, str]:
    if isinstance(value, str):
        if "No module named" in value and "llm_device_check" in value:
            return _step("failed", "the code downloaded from `main` has no device check yet "
                                   "(it is in the drafts pull request); merge it and run again")
        return _step("failed", say(value, 300))
    if not isinstance(value, dict) or not isinstance(value.get("verdict"), str):
        return _shape("device_check")
    verdict, reason = value["verdict"], say(value.get("reason", ""), 200)
    if verdict == "gpu":
        return _step("ok", f"gpu: {reason}")
    if verdict in ("cpu", "partial"):
        hint = f" Hint: {say(value['hint'], 200)}" if isinstance(value.get("hint"), str) else ""
        return _step("problem", f"{verdict}: {reason}.{hint}")
    return _shape("device_check")


def _judge_repeat(value: Any, data: dict[str, Any]) -> dict[str, str]:
    if isinstance(value, str):
        return _step("failed", say(value, 300))
    fields = ("answers", "failed_runs", "distinct_exact", "distinct_under_rule")
    if not (isinstance(value, dict) and all(type(value.get(f)) is int for f in fields)
            and isinstance(value.get("current_rule_holds"), bool)):
        return _shape("repeat_check")
    ran_on = data.get("repeat_check_ran_on")
    summary = (f"{value['answers']} answers, {value['failed_runs']} failed runs, "
               f"{value['distinct_exact']} different byte for byte, "
               f"{value['distinct_under_rule']} under the current rule")
    if value["answers"] < 2 or value["failed_runs"] or not value["current_rule_holds"]:
        return _step("failed", summary)
    if ran_on != "gpu":
        return _step("problem", f"{summary}, but it ran on {say(ran_on or 'unknown', 20)}, not "
                                "the GPU (see device_check)")
    return _step("ok", f"{summary}, on the GPU")


def render(result: dict[str, Any]) -> str:
    width = max(len(title) for _key, title in STEPS)
    lines = [f"Kaggle results check ({VERSION})", ""]
    for key, title in STEPS:
        step = result["steps"][key]
        lines.append(f"  {step['status']:<8} {title:<{width}}  {step['note']}")
    lines += ["", "What this run shows:"]
    for key, title in CLAIMS:
        lines.append(f"  [{'x' if result['claims'][key] else ' '}] {title}")
    lines += ["  [ ] Anything about the RX 470s, AMD drivers or Vulkan (never, from Kaggle)",
              "", result["note"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.kaggle_results",
        description="Read the results block the Kaggle notebook prints and say, step by step, "
                    "what it shows and what it doesn't (GPU or quietly CPU, pinned commit, "
                    "tests, repeat check). Reads only; runs nothing. Never says anything "
                    f"about the RX 470s ({VERSION}).")
    parser.add_argument("block", help="the pasted block or results-summary.json; - reads "
                                      "standard input")
    parser.add_argument("--json", action="store_true", help="print the verdict as JSON")
    args = parser.parse_args(argv)
    refusal = code_files.rig_refusal(DOING)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    try:
        result = judge(read_input(args.block))
    except InputError as exc:
        print(f"Can't read it: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1) if args.json else render(result), end="" if not
          args.json else "\n")
    return 0 if result["all_ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
