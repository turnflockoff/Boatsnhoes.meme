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

v3 (0.5.219, `kaggle-results-v3`, `paste-repair-v1`) reads a block damaged on its way back.
The notebook prints plain ASCII (`json.dumps` escapes everything else), so a non-ASCII
character in the block was put there by copying. Five kinds map back to exactly one ASCII
character and are undone, counted, and named at the top of the report: non-breaking and other
unusual spaces, invisible characters (zero-width, soft hyphen, byte-order mark), curly double
and single quotes, and Unicode line breaks; also an email reply's `> ` on every line and a file
saved as UTF-16 with its byte-order mark (Windows PowerShell's `>`). Anything else (an em dash
for `--`, one-character `...`, French quotes with their added spaces, an accented letter) is
refused with its line, column and character, and a value split over two lines (a chat app
wrapping long lines) is refused as that. Both refusals point to `results-summary.json` in the
Output panel, which never passes through a clipboard. Repairs happen before `judge` sees the
data, so they can't change a verdict, only whether the block can be read. Text outside the
two ===== lines is neither repaired nor refused.

v4 (0.5.222, `kaggle-results-v4`) expects notebook v9 (`kaggle-timeouts-v1`), whose time limits
are real: a step stopped at its limit reads `FAILED: TimeoutError: stopped after N s, its time
limit, with everything it started: ...` and is shown as failed like any other.

v5 (0.5.348, `kaggle-results-v5`) checks that numbers agree and that a paste holds one block:

    repeat_check  `app/repeat_check.py` always writes answers >= different byte for byte >=
                  different under the rule (each at least 1 when there are answers, all 0
                  when there are none), and `current_rule_holds` exactly when there are at
                  least 2 answers in 1 group. Any other combination, or a count below zero,
                  is a `problem`: it was not written by the repeat check, so the flag next
                  to it can't be taken at its word. v4 trusted the flag alone.
    one block     more than one `copy from here` or `copy to here` line (an old run and a
                  new one pasted together, in either order) is refused: v4 read the first
                  block silently, which could be the run the owner didn't mean.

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

VERSION = "kaggle-results-v5"
SCHEMA = "bnh-kaggle-results/1"
# What the current notebook writes. tests/test_kaggle_results.py keeps these equal to it.
NOTEBOOK = "boatsnhoes-gpu-test v9"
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


# Copy damage the checker undoes (`paste-repair-v1`). The notebook prints its block with
# `json.dumps` and the default `ensure_ascii=True`, so every character of a real block is
# ASCII (tests/test_kaggle_paste.py checks the notebook still does). Each entry below is a
# character copying puts in place of one ASCII character, or adds where there was none, so
# undoing it gives back what the notebook printed. Anything else that isn't ASCII (a dash
# for `--`, one-character `...`, French quotes with their added spaces, an accented letter)
# can't be traced back to one character, and the block is refused naming where it is.
REPAIRS: list[tuple[str, dict[int, str]]] = [
    ("non-breaking or other unusual spaces",
     dict.fromkeys([0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000], " ")),
    ("invisible characters", dict.fromkeys([0x00AD, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF],
                                           "")),
    ("curly double quotes", dict.fromkeys([0x201C, 0x201D, 0x201E, 0x201F], '"')),
    ("curly single quotes", dict.fromkeys([0x2018, 0x2019, 0x201A, 0x201B], "'")),
]
MARK_TABLE = {**REPAIRS[0][1], **REPAIRS[1][1]}  # to find the ===== lines through damage
PLAIN_ENDINGS = ("\n", "\r\n", "\r", "")
QUOTE_PREFIX = re.compile(r"^[ \t>]+")
UTF16 = "saved as UTF-16 (as Windows PowerShell does)"
QUOTED = "email quote marks (>) at line starts"
WRAPPED = ("Unterminated string", "Invalid control character")
OUTPUT_FILE = ("download results-summary.json from the notebook's Output panel and read "
               "that file instead")


def extract(text: str) -> str:
    """The JSON part of a pasted block: what lies between the `copy from here` and
    `copy to here` lines when they are there, otherwise the whole text."""
    return "\n".join(line.rstrip("\r\n") for line in _body(text)[0])


def _body(text: str) -> tuple[list[str], bool]:
    """The block's lines (with their endings) and whether the ===== lines were there."""
    lines = text.splitlines(keepends=True)
    marks = [line.translate(MARK_TABLE) for line in lines]
    # v5: one block per paste. v4 took the first block and ignored the rest.
    blocks = max(sum(START_MARK in line for line in marks),
                 sum(END_MARK in line for line in marks))
    if blocks > 1:
        raise InputError(f"the text holds {blocks} results blocks (it has more than one "
                         "'copy from here' or 'copy to here' line); copy only the block "
                         f"from your latest Run All, or {OUTPUT_FILE}")
    start = next((i for i, line in enumerate(marks) if START_MARK in line), None)
    if start is None:
        if any(END_MARK in line for line in marks):
            raise InputError("the block has its last ===== line but not its first; copy "
                             "from the line that says 'copy from here'")
        return lines, False
    end = next((i for i in range(start + 1, len(lines)) if END_MARK in marks[i]), None)
    if end is None:
        raise InputError("the block was cut short while copying (no 'copy to here' line); "
                         "copy everything down to that line and try again")
    return lines[start + 1:end], True


def repair(text: str) -> tuple[str, dict[str, int], bool]:
    """The block's JSON with copy damage undone, what was undone (label: count), and
    whether the ===== lines were found. Raises InputError for anything that can't be."""
    lines, marked = _body(text)
    repaired: dict[str, int] = {}
    out: list[str] = []
    for line in lines:
        content = line.rstrip("\r\n\u2028\u2029\x85\x0b\x0c\x1c\x1d\x1e")
        if line[len(content):] not in PLAIN_ENDINGS:
            repaired["unusual line breaks"] = repaired.get("unusual line breaks", 0) + 1
        for label, table in REPAIRS:
            count = sum(1 for ch in content if ord(ch) in table)
            if count:
                repaired[label] = repaired.get(label, 0) + count
                content = content.translate(table)
        out.append(content)
    # A JSON line from the notebook never starts with `>`, so when every line does, the
    # marks came from an email reply and taking them (and the spaces) off changes nothing.
    filled = [line for line in out if line.strip()]
    if filled and all(line.lstrip().startswith(">") for line in filled):
        out = [QUOTE_PREFIX.sub("", line) for line in out]
        repaired[QUOTED] = len(filled)
    where = "of the JSON (counting from the line after 'copy from here')" if marked else ""
    for number, line in enumerate(out, 1):
        for column, ch in enumerate(line, 1):
            if not ch.isascii():
                raise InputError(
                    f"line {number}, column {column} {where} has U+{ord(ch):04X} "
                    f"{_char_name(ch)}; the notebook prints plain ASCII, so it was changed "
                    f"while copying and can't be undone safely. Copy the block again straight "
                    f"from Kaggle, or {OUTPUT_FILE}".replace("  ", " "))
    return "\n".join(out), repaired, marked


def _char_name(ch: str) -> str:
    import unicodedata
    return say(unicodedata.name(ch, "(unnamed character)"), 60)


def _decode(raw: bytes) -> tuple[str, bool]:
    """Text from UTF-8 (a leading byte-order mark allowed) or from UTF-16 with its
    byte-order mark; the flag says it was UTF-16."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16"), True
        except UnicodeDecodeError:
            raise InputError("the results block is not UTF-8 text") from None
    try:
        return raw.decode("utf-8").lstrip("\ufeff"), False
    except UnicodeDecodeError:
        raise InputError("the results block is not UTF-8 text") from None


def read_block(source: str) -> tuple[dict[str, Any], dict[str, int]]:
    """The results block from a file or `-` (standard input), read safely, and the copy
    damage undone on the way (label: count; empty when there was none)."""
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
    text, utf16 = _decode(raw)
    try:
        body, repaired, marked = repair(text)
    except InputError:
        if utf16:  # UTF-16 that isn't the notebook's ASCII text: most likely not UTF-16 at all
            raise InputError("the results block is not UTF-8 text (and read as UTF-16 it "
                             "isn't the notebook's plain text either)") from None
        raise
    if utf16:
        repaired = {UTF16: 1, **repaired}
    try:
        data = json_file.parse(body.encode("utf-8"), "results block")
    except json_file.UnsafeJSONError as exc:
        raise InputError(_where(str(exc), body, marked)) from None
    if not isinstance(data, dict):
        raise InputError("the results block is not a JSON object ({...})")
    return data, repaired


def _where(message: str, body: str, marked: bool) -> str:
    """Bad JSON's message with the line and column, and what to do about it."""
    try:
        json.loads(body)
    except json.JSONDecodeError as exc:
        where = (f"line {exc.lineno}, column {exc.colno}"
                 + (" of the JSON (counting from the line after 'copy from here')"
                    if marked else ""))
        if exc.msg.startswith(WRAPPED):
            return (f"a value is split in two at {where}, as email and chat apps do to long "
                    f"lines; {OUTPUT_FILE}")
        return f"{message} at {where}; {OUTPUT_FILE}"
    except (ValueError, RecursionError):
        pass
    return message


def read_input(source: str) -> dict[str, Any]:
    """The results block from a file or `-` (standard input), read safely."""
    return read_block(source)[0]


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
    contradiction = _repeat_contradiction(value)
    if contradiction:
        return _step("problem", contradiction)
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


def _repeat_contradiction(value: dict[str, Any]) -> str | None:
    """Why these counts can't have come from `app/repeat_check.py`, or None (v5).

    Its report always has answers >= distinct_exact >= distinct_under_rule (different byte
    for byte can't outnumber answers, and the rule only merges answers, never splits them),
    all of them at least 1 when there are answers and 0 when there are none, and
    `current_rule_holds` = at least 2 answers and 1 group under the rule."""
    answers, failed = value["answers"], value["failed_runs"]
    exact, rule, holds = value["distinct_exact"], value["distinct_under_rule"], \
        value["current_rule_holds"]
    why = "the repeat check's numbers contradict each other: "
    if min(answers, failed, exact, rule) < 0:
        return ("a repeat check count is below zero; the repeat check never writes that, so "
                "the block was changed after it ran")
    if exact > answers:
        return why + f"{exact} different answers byte for byte out of only {answers}"
    if rule > exact:
        return why + (f"{rule} different under the current rule but only {exact} byte for "
                      "byte (the rule only ever merges answers)")
    if answers and not rule:
        return why + f"{answers} answers but {rule} different under the current rule"
    expected = answers >= 2 and rule == 1
    if holds != expected:
        return why + (f"says the current rule {'holds' if holds else 'does not hold'}, but "
                      f"{answers} answer(s) with {rule} different under the current rule "
                      f"means it {'holds' if expected else 'does not'}")
    return None


def render(result: dict[str, Any]) -> str:
    width = max(len(title) for _key, title in STEPS)
    lines = [f"Kaggle results check ({VERSION})", ""]
    if result.get("repaired"):
        lines += ["Fixed copy damage before reading (the notebook prints plain ASCII, so each "
                  "maps back to one character): "
                  + ", ".join(f"{count} {label}" for label, count in result["repaired"].items()),
                  ""]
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
        data, repaired = read_block(args.block)
        result = judge(data)
    except InputError as exc:
        print(f"Can't read it: {exc}", file=sys.stderr)
        return 2
    result["repaired"] = repaired
    print(json.dumps(result, indent=1) if args.json else render(result), end="" if not
          args.json else "\n")
    return 0 if result["all_ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
