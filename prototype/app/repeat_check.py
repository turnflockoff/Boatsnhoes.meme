"""Repeat check for AI answers (`repeat-check-v1`, Phase 4 "nondeterministic-output
tolerance rules").

The coordinator decides whether two rigs' `llm:generate` answers agree with the task's own
tolerance rule (`LlmGenerateTask.results_agree`: equal after collapsing whitespace). That
rule is a guess: nobody has yet seen how much one honest RX 470 repeats itself, or how much
two honest cards differ. If honest repeats differ by more than spacing, every honest
re-check becomes a "disagreement", tie-breakers pile up and honest rigs get strikes. If the
rule is looser than it needs to be, a cheating rig has more room to fake.

This tool measures it, so the rule can be set from evidence instead of a guess:

    # on the rig, once per card (each in its own environment, as the workers will run)
    LLM_VK_DEVICE=0 python -m app.repeat_check collect --payload job.json --runs 10 \\
        --label card0 --out-dir repeat-card0
    LLM_VK_DEVICE=1 python -m app.repeat_check collect --payload job.json --runs 10 \\
        --label card1 --out-dir repeat-card1

    # anywhere, files only
    python -m app.repeat_check compare repeat-card0 repeat-card1 --out repeat-check.json

`collect` runs the job through the *worker's own* code (`LlmGenerateTask.execute`: the
pinned model file is re-hashed, the prompt goes to llama-cli in a private file, the same
fixed settings), so each answer is exactly what a worker would have sent. It writes one
`run-NNN.txt` per answer and a `repeat-runs.json` (`bnh-repeat-runs/1`) with each answer's
sha256, the job's sha256 (never its prompt; model, prompt, max_tokens and seed, so a
different `timeout_s` is still the same job), the pinned model's sha256 and the card
setting.

`compare` reads those folders (files only, no GPU needed) and reports
(`bnh-repeat-check/1`):

  * per folder: answers made, runs that failed, how many different answers byte for byte
    and how many under the current rule;
  * every different answer ("variant"), how often and in which folders it came up, and how
    it differs from the most common one: `spacing` (the current rule already accepts it),
    `letter-case` (only capitals differ), or `words`, with the word where it first differs
    and how much of the answer comes before that;
  * whether each pair of folders' most common answers agree under the current rule (are
    the two cards interchangeable as each other's re-checkers?);
  * `current_rule_holds`: every answer agreed under the current rule.

The report holds hashes, counts and positions, never answer text, so it can be shared. On
the terminal, `--show` prints a few words around each first difference (yours to look at).
Don't use a hidden test's prompt here: the answers are written to plain files.

`collect` holds the card lock (`card-lock-v2`, the worker's own rule: card N, every card
when `LLM_VK_DEVICE` is unset, nothing when `LLM_GPU_LAYERS=0`); a busy card is refused
(exit 2) before anything is run or written.

It refuses (exit code 2) folders made for different jobs or with different model files,
two folders with the same label, an answer file that doesn't match its recorded sha256
(edited or swapped), and anything `json_file` refuses. Exit code 0 = at least two answers
and every one agreed under the current rule, with no failed runs; 1 = not.

Both commands run the code check first (`code-before-repeat-v1`, 0.5.194): when other
accounts on this machine can change the Python code it runs (`python -m app.code_files`
names how), it prints `Refusing: ...` and exits 2 before any card is locked, folder made,
model hashed, job run or answer read. Planted code could otherwise choose the answers
`collect` saves or the verdict `compare` prints, and the tolerance rule is set from that.

What it can't tell: whether the card did the work (that's `gpu_run`), or whether an
answer is *right*. Same answers on one machine are evidence about repeatability on that
machine only. `proves_inference` is always false.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import card_lock, code_files, json_file, llm_runner, out_file, secret_file, tasks
from app.screen import MAX_OWN_MESSAGE_CHARS, say

RULE = "repeat-check-v1"
RUNS_SCHEMA = "bnh-repeat-runs/1"
REPORT_SCHEMA = "bnh-repeat-check/1"
MANIFEST = "repeat-runs.json"
MAX_RUNS = 100
MAX_FOLDERS = 16
MAX_PAYLOAD_BYTES = 64 * 1024
# An answer is at most LlmGenerateTask.MAX_OUTPUT_CHARS characters; 4 bytes each in UTF-8.
MAX_ANSWER_BYTES = 4 * tasks.LlmGenerateTask.MAX_OUTPUT_CHARS
TASK_TYPE = "llm:generate"
# The rule's description; the report also names it (`agree-rule-v1`: `current_rule_id`, the
# executor's `agree_rule`), so a report says exactly which rule it measured against.
CURRENT_RULE = tasks.AGREE_RULE_TEXT[tasks.LlmGenerateTask.agree_rule]
LABEL_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}")
RUN_FILE_RE = re.compile(r"run-[0-9]{3}\.txt")
HEX64_RE = re.compile(r"[0-9a-f]{64}")
CONTEXT_WORDS = 4


class Refused(ValueError):
    """The tool won't run on these inputs; the message says why in one line."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def collect_doing(out_dir: Path) -> str:
    """`code-before-repeat-v1`: what a refused `collect` stopped before."""
    where = say(out_dir.name or str(out_dir), 80)
    return f"running the AI job and saving its answers in {where}"


def read_doing(path: Path) -> str:
    return f"reading the answers in {say(path.name or str(path), 80)}"


def compare_doing(count: int) -> str:
    return f"comparing the answers in {count} folder{'' if count == 1 else 's'}"


# --------------------------------------------------------------------------- collect


def collect(payload_text: str, runs: int, out_dir: Path, label: str,
            executor: tasks.TaskExecutor | None = None) -> dict[str, Any]:
    """Run the job `runs` times through the worker's own executor and write the answers and
    `repeat-runs.json` into the new folder `out_dir`. Returns the manifest."""
    code_files.before_repeat(collect_doing(out_dir))  # before the model, card or folder
    executor = executor or tasks.EXECUTORS[TASK_TYPE]
    if not LABEL_RE.fullmatch(label):
        raise Refused("--label must be 1-32 small letters, digits, '.', '_' or '-' "
                      "(e.g. card0)")
    if not 1 <= runs <= MAX_RUNS:
        raise Refused(f"--runs must be from 1 to {MAX_RUNS}")
    try:
        executor.validate(payload_text)
        standard = executor.standard_form(payload_text)
        model_sha = executor.model_sha256(standard)
    except tasks.TaskError as exc:
        raise Refused(f"the job was refused: {say(str(exc))}") from None
    ok, why = executor.available()
    if not ok:
        raise Refused(f"this machine can't run {TASK_TYPE} jobs: {say(why)}")
    try:
        config = llm_runner.config_from_env()
    except llm_runner.RunError as exc:  # available() checks this too; kept for clarity
        raise Refused(say(str(exc))) from None
    # `card-lock-v2`: the worker's own card rule (card N, every card when unset, nothing on
    # the CPU), taken before anything is made and held until the record is written, so a
    # repeat check never loads a second model copy onto a card a worker (or gpu_run) uses.
    on_gpu = config.gpu_layers != 0
    try:
        cards = card_lock.take(config.vk_device) if on_gpu else None
    except card_lock.CardBusy as exc:
        raise Refused(str(exc)) from None
    except (secret_file.UnsafeFileError, ValueError) as exc:  # own-message-v1: kept whole
        raise Refused(f"{say(str(exc), MAX_OWN_MESSAGE_CHARS)}. Nothing was run or "
                      "written.") from None
    try:
        return _collect_on_card(executor, standard, model_sha, config, runs, out_dir, label,
                                card_lock.card_name(config.vk_device) if on_gpu
                                else "none (CPU only)")
    finally:
        card_lock.release(cards)


def _collect_on_card(executor: tasks.TaskExecutor, standard: str, model_sha: str | None,
                     config: llm_runner.RunnerConfig, runs: int, out_dir: Path, label: str,
                     cards: str) -> dict[str, Any]:
    try:
        out_dir.mkdir(mode=0o700)
    except FileExistsError:
        raise Refused(f"{say(str(out_dir), 120)} already exists; pick a new folder") from None
    except OSError as exc:
        raise Refused(f"can't make {say(str(out_dir), 120)} ({exc.strerror})") from None

    started = _now()
    records: list[dict[str, Any]] = []
    for n in range(1, runs + 1):
        name = f"run-{n:03d}.txt"
        t0 = time.monotonic()
        try:
            answer = executor.execute(standard)
        except tasks.TaskError as exc:
            records.append({"n": n, "ok": False, "file": None, "sha256": None,
                            "seconds": round(time.monotonic() - t0, 3),
                            "error": say(str(exc))})
            continue
        data = answer.encode("utf-8", "surrogateescape")
        _write_new(out_dir / name, data)
        records.append({"n": n, "ok": True, "file": name, "sha256": _sha(data),
                        "seconds": round(time.monotonic() - t0, 3), "error": None})
    manifest = {
        "schema": RUNS_SCHEMA,
        "rule": RULE,
        "label": label,
        "task_type": executor.task_type,
        "payload_sha256": job_sha256(executor, standard),
        "model_sha256": model_sha,
        "runner_rule": llm_runner.RULE,
        "card_setting": {"LLM_VK_DEVICE": config.vk_device,
                         "LLM_GPU_LAYERS": config.gpu_layers,
                         "LLM_THREADS": config.threads},
        "card_lock": {"rule": card_lock.RULE, "cards": cards},
        "started_at": started,
        "finished_at": _now(),
        "runs": records,
        "proves_inference": False,
    }
    _write_new(out_dir / MANIFEST, (json.dumps(manifest, indent=2) + "\n").encode())
    return manifest


def job_sha256(executor: tasks.TaskExecutor, payload: str) -> str:
    """sha256 of what decides the answer: model, prompt, max_tokens and seed, written one
    fixed way. `timeout_s` is left out (it doesn't change the answer), so runs with a
    different time limit still count as the same job."""
    spec = executor.validate(payload)
    fixed = json.dumps({"model_id": spec.model_id, "prompt": spec.prompt,
                        "max_tokens": spec.max_tokens, "seed": spec.seed},
                       ensure_ascii=False, separators=(",", ":"))
    return _sha(fixed.encode("utf-8", "surrogateescape"))


def _write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


# --------------------------------------------------------------------------- compare


@dataclass
class Folder:
    label: str
    path: Path
    task_type: str
    payload_sha256: str
    model_sha256: str | None
    card_setting: Any
    answers: list[str] = field(default_factory=list)
    failed: int = 0


def _fail(where: str, why: str) -> Refused:
    return Refused(f"{where}: {why}")


def _vet_manifest(data: Any, where: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise _fail(where, "is not a repeat-runs record")
    if data.get("schema") != RUNS_SCHEMA:
        raise _fail(where, f"is not a {RUNS_SCHEMA} record")
    label = data.get("label")
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
        raise _fail(where, "has no valid label")
    if data.get("task_type") not in tasks.EXECUTORS:
        raise _fail(where, "names an unknown task type")
    if not isinstance(data.get("payload_sha256"), str) \
            or not HEX64_RE.fullmatch(data["payload_sha256"]):
        raise _fail(where, "has no valid payload_sha256")
    model = data.get("model_sha256")
    if model is not None and (not isinstance(model, str) or not HEX64_RE.fullmatch(model)):
        raise _fail(where, "has an invalid model_sha256")
    if data.get("proves_inference") is not False:
        raise _fail(where, "says proves_inference is not false (edited?)")
    runs = data.get("runs")
    if not isinstance(runs, list) or not 1 <= len(runs) <= MAX_RUNS:
        raise _fail(where, f"must list 1 to {MAX_RUNS} runs")
    seen: set[str] = set()
    for i, run in enumerate(runs):
        spot = f"{where} run {i + 1}"
        if not isinstance(run, dict) or not isinstance(run.get("ok"), bool):
            raise _fail(spot, "needs ok: true or false")
        if run["ok"]:
            name, sha = run.get("file"), run.get("sha256")
            if not isinstance(name, str) or not RUN_FILE_RE.fullmatch(name):
                raise _fail(spot, "has no valid answer file name (run-NNN.txt)")
            if name in seen:
                raise _fail(spot, f"names {name} twice")
            seen.add(name)
            if not isinstance(sha, str) or not HEX64_RE.fullmatch(sha):
                raise _fail(spot, "has no valid sha256")
    return data


def load_folder(path: Path) -> Folder:
    code_files.before_repeat(read_doing(path))  # before any answer is read or re-hashed
    where = say(str(path), 120)
    if not path.is_dir():
        raise _fail(where, "is not a folder")
    try:
        data = json_file.load(path / MANIFEST, "repeat-runs record")
    except FileNotFoundError:
        raise _fail(where, f"has no {MANIFEST} (made with `collect`?)") from None
    except json_file.UnsafeJSONError as exc:
        raise Refused(str(exc)) from None
    data = _vet_manifest(data, where)
    folder = Folder(label=data["label"], path=path, task_type=data["task_type"],
                    payload_sha256=data["payload_sha256"], model_sha256=data.get("model_sha256"),
                    card_setting=data.get("card_setting"))
    for run in data["runs"]:
        if not run["ok"]:
            folder.failed += 1
            continue
        name = run["file"]
        try:
            raw = json_file.read_bytes(path / name, "answer file", MAX_ANSWER_BYTES)
        except FileNotFoundError:
            raise _fail(where, f"{name} is missing") from None
        except json_file.UnsafeJSONError as exc:
            raise Refused(str(exc)) from None
        if _sha(raw) != run["sha256"]:
            raise _fail(where, f"{name} doesn't match its recorded sha256 (edited or swapped)")
        try:
            folder.answers.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            raise _fail(where, f"{name} is not UTF-8 text") from None
    return folder


def _norm(text: str) -> str:
    return " ".join(text.split())


def classify(a: str, b: str) -> dict[str, Any]:
    """How answer `b` differs from answer `a`."""
    if a == b:
        return {"kind": "exact"}
    if _norm(a) == _norm(b):
        return {"kind": "spacing"}
    if _norm(a).casefold() == _norm(b).casefold():
        return {"kind": "letter-case"}
    wa, wb = a.split(), b.split()
    first = next((i for i, (x, y) in enumerate(zip(wa, wb)) if x != y), min(len(wa), len(wb)))
    longest = max(len(wa), len(wb))
    # first_diff_word counts from 1, as people do ("word 6"), on screen and in the report
    return {"kind": "words", "first_diff_word": first + 1, "words": [len(wa), len(wb)],
            "same_before": round(first / longest, 3) if longest else 0.0}


def compare(folders: list[Folder],
            executor: tasks.TaskExecutor | None = None) -> dict[str, Any]:
    code_files.before_repeat(compare_doing(len(folders)))  # before any verdict
    if not folders:
        raise Refused("give at least one folder made with `collect`")
    if len(folders) > MAX_FOLDERS:
        raise Refused(f"at most {MAX_FOLDERS} folders at a time")
    labels = Counter(f.label for f in folders)
    twice = sorted(name for name, count in labels.items() if count > 1)
    if twice:
        raise Refused(f"label {say(twice[0])} is used by two folders; each folder needs its "
                      "own label")
    first = folders[0]
    for f in folders[1:]:
        if f.task_type != first.task_type:
            raise Refused(f"{f.label} and {first.label} ran different task types")
        if f.payload_sha256 != first.payload_sha256:
            raise Refused(f"{f.label} and {first.label} ran different jobs (payload sha256 "
                          "differs); compare answers to the same job only")
        if f.model_sha256 != first.model_sha256:
            raise Refused(f"{f.label} and {first.label} used different model files; pin the "
                          "same file on both before comparing")
    executor = executor or tasks.EXECUTORS[first.task_type]
    agree = executor.results_agree
    rule_id = executor.agree_rule
    rule_text = tasks.AGREE_RULE_TEXT.get(rule_id, rule_id)

    # Variants: exact-byte answers, most common first, ties by first appearance.
    order: list[str] = []
    where: dict[str, Counter[str]] = {}
    for f in folders:
        for answer in f.answers:
            if answer not in where:
                order.append(answer)
                where[answer] = Counter()
            where[answer][f.label] += 1
    order.sort(key=lambda a: -sum(where[a].values()))  # stable: ties keep first appearance
    total = sum(len(f.answers) for f in folders)
    variants: list[dict[str, Any]] = []
    top = order[0] if order else None
    for i, answer in enumerate(order):
        v: dict[str, Any] = {
            "variant": i + 1,
            "sha256": _sha(answer.encode("utf-8", "surrogateescape")),
            "count": sum(where[answer].values()),
            "folders": dict(sorted(where[answer].items())),
            "words": len(answer.split()),
        }
        if i > 0 and top is not None:
            v["vs_variant_1"] = classify(top, answer)
            v["agrees_with_variant_1"] = agree(top, answer)
        variants.append(v)

    def groups_under_rule(answers: list[str]) -> int:
        reps: list[str] = []
        for a in answers:
            if not any(agree(r, a) for r in reps):
                reps.append(a)
        return len(reps)

    per_folder = []
    for f in folders:
        per_folder.append({
            "label": f.label,
            "answers": len(f.answers),
            "failed_runs": f.failed,
            "distinct_exact": len(set(f.answers)),
            "distinct_under_rule": groups_under_rule(f.answers),
            "card_setting": f.card_setting,
        })

    def most_common(f: Folder) -> str | None:
        return Counter(f.answers).most_common(1)[0][0] if f.answers else None

    pairs = []
    for i, a in enumerate(folders):
        for b in folders[i + 1:]:
            ma, mb = most_common(a), most_common(b)
            entry: dict[str, Any] = {"folders": [a.label, b.label]}
            if ma is None or mb is None:
                entry["agree"] = None
                entry["why"] = "a folder has no answers"
            else:
                entry["agree"] = agree(ma, mb)
                entry["vs"] = classify(ma, mb)
            pairs.append(entry)

    distinct_rule = groups_under_rule([a for f in folders for a in f.answers])
    failed = sum(f.failed for f in folders)
    kinds = Counter(v["vs_variant_1"]["kind"] for v in variants[1:])
    holds = total >= 2 and distinct_rule == 1
    findings: list[str] = []
    if total < 2:
        findings.append(f"only {total} answer(s): need at least 2 to say anything about "
                        "repeats")
    elif holds and len(variants) == 1:
        findings.append(f"all {total} answers are identical byte for byte")
    elif holds:
        findings.append(f"all {total} answers agree under the current rule ({rule_text}); "
                        f"{len(variants)} differ only in spacing")
    else:
        findings.append(
            f"{distinct_rule} different answers under the current rule ({rule_text}): "
            "honest re-checks of this job would count as disagreements")
        if kinds.get("letter-case"):
            findings.append(f"{kinds['letter-case']} variant(s) differ only in capital "
                            "letters")
        if kinds.get("words"):
            findings.append(f"{kinds['words']} variant(s) differ in words")
    for f in per_folder:
        if f["answers"] >= 2 and f["distinct_under_rule"] > 1:
            findings.append(f"{f['label']} doesn't repeat itself: {f['distinct_under_rule']} "
                            f"different answers in {f['answers']} runs")
    for p in pairs:
        if p.get("agree") is False:
            findings.append(f"{p['folders'][0]} and {p['folders'][1]} usually give different "
                            "answers, so one can't re-check the other under the current rule")
    if failed:
        findings.append(f"{failed} run(s) failed; see the error in each folder's {MANIFEST}")
    return {
        "schema": REPORT_SCHEMA,
        "rule": RULE,
        "task_type": first.task_type,
        "payload_sha256": first.payload_sha256,
        "model_sha256": first.model_sha256,
        "current_rule": rule_text,
        "current_rule_id": rule_id,
        "answers": total,
        "failed_runs": failed,
        "distinct_exact": len(variants),
        "distinct_under_rule": distinct_rule,
        "current_rule_holds": holds,
        "folders": per_folder,
        "folder_pairs": pairs,
        "variants": variants,
        "findings": findings,
        "proves_inference": False,
    }


def show_differences(folders: list[Folder]) -> list[str]:
    """Terminal-only lines: a few words around each variant's first difference from the most
    common answer. Never written to the report."""
    counts: Counter[str] = Counter(a for f in folders for a in f.answers)
    ranked = [a for a, _ in counts.most_common()]
    if len(ranked) < 2:
        return []
    top = ranked[0]
    lines = []
    for i, other in enumerate(ranked[1:], start=2):
        c = classify(top, other)
        if c["kind"] != "words":
            lines.append(f"variant {i}: differs from variant 1 only in {c['kind']}")
            continue
        at = c["first_diff_word"] - 1
        lo = max(0, at - CONTEXT_WORDS)
        a = " ".join(top.split()[lo:at + CONTEXT_WORDS])
        b = " ".join(other.split()[lo:at + CONTEXT_WORDS])
        lines.append(f"variant {i}, from word {at + 1}:")
        lines.append(f"  1: ...{say(a, 160)}")
        lines.append(f"  {i}: ...{say(b, 160)}")
    return lines


# --------------------------------------------------------------------------- CLI


def _write_report(path: Path, report: dict[str, Any]) -> bool:
    """Whole or not at all, never over or through anything, owner-only as before
    (`rig-out-v1`); printed instead if it can't be saved. True when saved."""
    return out_file.save_or_show(path, (json.dumps(report, indent=2) + "\n").encode(),
                                 mode=0o600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.repeat_check",
        description="Run one AI job several times per card and check how much honest "
                    "answers differ (repeat-check-v1).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="run one llm:generate job N times on this machine")
    c.add_argument("--payload", required=True, type=Path,
                   help="file with the job's payload (JSON, as you'd queue it)")
    c.add_argument("--runs", type=int, default=10, help=f"1-{MAX_RUNS} (default 10)")
    c.add_argument("--label", required=True, help="name for this card/run set, e.g. card0")
    c.add_argument("--out-dir", required=True, type=Path, help="new folder for the answers")
    k = sub.add_parser("compare", help="compare folders made with collect (files only)")
    k.add_argument("folders", nargs="+", type=Path)
    k.add_argument("--out", type=Path, help="write the JSON report here (new file)")
    k.add_argument("--show", action="store_true",
                   help="print a few words around each first difference (terminal only)")
    args = parser.parse_args(argv)
    # `code-before-repeat-v1`: both commands check first, before the payload, the folders,
    # the card lock, the model file or any answer is touched.
    refusal = code_files.repeat_refusal(collect_doing(args.out_dir) if args.cmd == "collect"
                                        else compare_doing(len(args.folders)))
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    try:
        if args.cmd == "collect":
            if os.path.lexists(args.out_dir):  # a link to nothing counts (`rig-out-v1`)
                raise Refused(f"{say(str(args.out_dir), 120)} already exists; pick a new "
                              "folder")
            if not args.out_dir.parent.is_dir():
                raise Refused(f"folder {say(str(args.out_dir.parent), 120)} does not exist; "
                              "make it first. Nothing was run or written.")
            try:
                raw = json_file.read_bytes(args.payload, "payload file", MAX_PAYLOAD_BYTES)
                text = raw.decode("utf-8")
            except FileNotFoundError:
                raise Refused(f"no payload file {say(str(args.payload), 120)}") from None
            except json_file.UnsafeJSONError as exc:
                raise Refused(str(exc)) from None
            except UnicodeDecodeError:
                raise Refused("the payload file is not UTF-8 text") from None
            manifest = collect(text, args.runs, args.out_dir, args.label)
            ok = sum(1 for r in manifest["runs"] if r["ok"])
            print(f"{ok} of {len(manifest['runs'])} runs answered; saved in "
                  f"{say(str(args.out_dir), 120)}")
            for r in manifest["runs"]:
                if not r["ok"]:
                    print(f"run {r['n']} failed: {r['error']}")
            print("Next: run `compare` on this folder and the other card's folder.")
            return 0 if ok == len(manifest["runs"]) else 1
        if args.out:  # `rig-out-v1`: the name and its folder, before reading anything
            try:
                out_file.check_new(args.out, out_file.CHECKED_NOTHING)
            except out_file.OutFileError as exc:
                raise Refused(str(exc)) from None
        folders = [load_folder(p) for p in args.folders]
        report = compare(folders)
        if args.out and not _write_report(args.out, report):
            return 2
        print(f"{report['answers']} answers from {len(folders)} folder(s); "
              f"{report['distinct_exact']} different byte for byte, "
              f"{report['distinct_under_rule']} under the current rule "
              f"({report['current_rule']}, {report['current_rule_id']}).")
        for line in report["findings"]:
            print(f"- {say(line, 300)}")
        if args.show:
            for line in show_differences(folders):
                print(line)
        print("Current rule holds." if report["current_rule_holds"] and not
              report["failed_runs"] else "Current rule does not hold yet (see above).")
        return 0 if report["current_rule_holds"] and not report["failed_runs"] else 1
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
