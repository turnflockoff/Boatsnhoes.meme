"""Queue normal work at random moments (`submit-pace-v1`).

Hidden tests and re-checks are only hidden if they look like normal work, and since 0.5.86
the coordinator has made them look like it in every field it controls: deadline, points,
settings, payload form, release time. What it can't control is *when normal work arrives*.
The last two passes showed what a submitter's script does to that:
  * one job every 2 minutes on the minute (0.5.107, `steady-work-v1`): a job between two
    beats is a test or a re-check. The coordinator now releases held jobs on the beat, but
    that second then has two jobs where normal ones have one, so a rig learns "one of these
    two was held";
  * batches that are always the same size (0.5.106, `release-with-work-v1`): a batch that
    comes out one bigger carried a held job.
Both build logs say the real fix is on the sending side. This is that sending side: a tool
that queues a file of normal jobs over HTTP, spaced out so nothing about *when* they arrive
can give a held job away.

    SUBMITTER_TOKEN=... python -m app.submit send --file jobs.jsonl \\
        --url http://127.0.0.1:8000 --mean-gap 120
    python -m app.submit send --file jobs.jsonl --mean-gap 120 --dry-run   # plan only

Two ways to space them out, both "memoryless" on purpose:
  * `--pace random` (default): one job at a time, the gap before each drawn from an
    exponential distribution with mean `--mean-gap` seconds. Arrivals then form a Poisson
    process: knowing how long it has been since the last job says nothing about when the
    next one comes, so there is no beat to fall off and a held job released at its own
    random second looks like any other arrival. The coordinator sees neither batches nor a
    schedule and leaves held jobs to its timer, which is right for this kind of work.
  * `--pace batches`: groups of jobs queued in the same second, `--mean-gap` seconds apart
    on average (exponential again). Each group's size is drawn from a geometric
    distribution with mean `--batch-mean`. Geometric sizes are the batch version of
    "memoryless": a batch with one held job added (size s+1) is as likely as a normal batch
    of that size, for every size above 1, so a bigger-than-usual batch means nothing. With a
    fixed size (or sizes up to a fixed cap) the biggest batches would give it away.
Gaps are capped at MAX_GAP_FACTOR times the mean and sizes at MAX_BATCH_FACTOR times the
mean, so a run can't stall or flood; both caps are reached about once in 20,000 draws.

What it checks before sending anything (so a bad line 50 can't leave a half-sent run):
every line is a JSON object with only the fields `POST /v1/jobs` takes (`task_type`,
`payload`, `reward_points`, `ttl_seconds`), of the right types and sizes; the file is a
regular file of at most MAX_FILE_BYTES; lines end at `\\n` only, so line numbers (and
`--start-at`) are the ones your editor shows (`jsonl-lines-v1`, 0.5.283); the token is in the environment, never on the
command line (`SUBMITTER_TOKEN`, or `OPERATOR_TOKEN`; the submitter token is the safer one
to give a script, since it can only queue jobs); the URL is https or this machine
(the same rule and reply limits as the operator tools, `operator-client-v1`).

While sending: a `429` (request limit) or `503` (paused or disk full) waits the
`Retry-After` the coordinator gives (at most MAX_RETRY_WAIT_SECONDS) and tries the same line
again, up to MAX_RETRIES times; nothing was queued for it. Any other refusal, or lost
contact, stops the run and says which line to resume from (`--start-at`); after lost
contact that line may or may not have been queued, so check before resuming. Text from the
coordinator goes through `screen.say` before it is printed.

It never chooses *what* to send, never sends hidden tests (those come from
`app.challenge_pool`, which needs the operator token) and needs nothing the coordinator
doesn't already accept. Standard library plus httpx.
"""
from __future__ import annotations

import argparse
import math
import os
import random
import secrets
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app import json_file
from app.models import MAX_PAYLOAD_CHARS
from app.operator_client import OperatorClient, check_operator_url
from app.screen import say
from app.tasks import LlmGenerateTask

SUBMIT_PACE_VERSION = "submit-pace-v1"
PACES = ("random", "batches")
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_JOBS = 100_000
MIN_MEAN_GAP, MAX_MEAN_GAP = 1.0, 86_400.0
MIN_BATCH_MEAN, MAX_BATCH_MEAN = 1.5, 100.0
# e^-10 ≈ 1 in 22,000 gaps would be longer; capped so one unlucky draw can't stall a run.
MAX_GAP_FACTOR = 10.0
# (1 - 1/m)^(10m) ≈ e^-10 for a batch mean m: the cap on a batch's size is about as rare.
MAX_BATCH_FACTOR = 10.0
MAX_RETRIES = 5
MAX_RETRY_WAIT_SECONDS = 300
RETRY_STATUSES = (429, 503)
JOB_FIELDS = {"task_type": str, "payload": str, "reward_points": int, "ttl_seconds": int}
TASK_TYPES = ("demo:sha256", "llm:generate")


class SubmitError(Exception):
    """A one-line reason the run can't start (bad file, bad option, no token)."""


# ---- the plan -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """Wait `wait` seconds, then queue the jobs at these 0-based positions in one go."""
    wait: float
    jobs: tuple[int, ...]


def exponential_gap(rng: random.Random, mean: float) -> float:
    return min(rng.expovariate(1.0 / mean), MAX_GAP_FACTOR * mean)


def geometric_size(rng: random.Random, mean: float) -> int:
    """1, 2, 3, ... with P(size = k) = p (1 - p)^(k - 1), p = 1 / mean."""
    p = 1.0 / mean
    u = 1.0 - rng.random()  # (0, 1]
    size = 1 + math.floor(math.log(u) / math.log(1.0 - p))
    return max(1, min(size, int(MAX_BATCH_FACTOR * mean)))


def plan(count: int, pace: str = "random", mean_gap: float = 120.0, batch_mean: float = 6.0,
         rng: random.Random | None = None) -> list[Step]:
    """When to queue each of `count` jobs. The first step waits too, so a run started on
    the minute by cron doesn't put its first job on the minute."""
    if pace not in PACES:
        raise SubmitError(f"--pace must be one of {', '.join(PACES)}")
    if not MIN_MEAN_GAP <= mean_gap <= MAX_MEAN_GAP:
        raise SubmitError(f"--mean-gap must be {MIN_MEAN_GAP:g}-{MAX_MEAN_GAP:g} seconds")
    if pace == "batches" and not MIN_BATCH_MEAN <= batch_mean <= MAX_BATCH_MEAN:
        raise SubmitError(f"--batch-mean must be {MIN_BATCH_MEAN:g}-{MAX_BATCH_MEAN:g}")
    rng = rng or secrets.SystemRandom()
    steps: list[Step] = []
    i = 0
    while i < count:
        size = 1 if pace == "random" else min(geometric_size(rng, batch_mean), count - i)
        steps.append(Step(exponential_gap(rng, mean_gap), tuple(range(i, i + size))))
        i += size
    return steps


def plan_summary(steps: list[Step]) -> dict[str, Any]:
    sizes = [len(s.jobs) for s in steps]
    total = sum(s.wait for s in steps)
    return {"rule": SUBMIT_PACE_VERSION, "jobs": sum(sizes), "sends": len(steps),
            "largest_batch": max(sizes, default=0),
            "expected_hours": round(total / 3600, 2)}


# ---- the job file -------------------------------------------------------------------------

def check_job(item: Any) -> str | None:
    """Why this line isn't a body `POST /v1/jobs` takes, or None."""
    if not isinstance(item, dict):
        return "not a JSON object"
    extra = sorted(set(item) - set(JOB_FIELDS))
    if extra:
        # Hidden-test fields in a normal job file would be sent as normal work by mistake.
        return f"unknown field(s): {say(', '.join(extra), 80)}"
    if "payload" not in item:
        return "no payload"
    for name, kind in JOB_FIELDS.items():
        if name in item and (type(item[name]) is not kind):  # bool is not an int here
            return f"{name} must be {'text' if kind is str else 'a whole number'}"
    if item.get("task_type", "demo:sha256") not in TASK_TYPES:
        return f"task_type must be one of {', '.join(TASK_TYPES)}"
    if not 1 <= len(item["payload"]) <= MAX_PAYLOAD_CHARS:
        return f"payload must be 1-{MAX_PAYLOAD_CHARS} characters"
    if item.get("task_type") == "llm:generate":
        # The model and its settings are checked by the coordinator (it knows the pin);
        # here only the shape, so a typo'd key doesn't stop a run halfway.
        try:
            data = json_file.parse(item["payload"].encode("utf-8"), "payload")
        except json_file.UnsafeJSONError:
            return "an llm:generate payload must be a JSON object"
        if not isinstance(data, dict) or "prompt" not in data or "model_id" not in data:
            return "an llm:generate payload must be a JSON object with model_id and prompt"
        unknown = sorted(set(data) - set(LlmGenerateTask.PAYLOAD_KEYS))
        if unknown:
            return f"payload has unknown key(s): {say(', '.join(unknown), 80)}"
    if "reward_points" in item and not 0 <= item["reward_points"] <= 1000:
        return "reward_points must be 0-1000"
    if "ttl_seconds" in item and not 10 <= item["ttl_seconds"] <= 3600:
        return "ttl_seconds must be 10-3600"
    return None


def read_jobs(path: Path) -> list[dict[str, Any]]:
    """Every job in a JSON-lines file, or SubmitError naming every bad line (up to 10)."""
    try:
        raw = json_file.read_bytes(path, "job file", MAX_FILE_BYTES)
    except FileNotFoundError:
        raise SubmitError(f"no such file: {say(str(path), 120)}") from None
    except json_file.UnsafeJSONError as exc:
        raise SubmitError(str(exc)) from None
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SubmitError("the job file is not UTF-8 text") from None
    jobs: list[dict[str, Any]] = []
    problems: list[str] = []
    # `jsonl-lines-v1`: lines end at `\n` only, as in jq, `wc -l` and the editor the file was
    # written in. `str.splitlines()` also cut at U+2028, U+0085, form feed and others, so an
    # honest prompt holding one could never be sent, the line numbers printed (and taken by
    # --start-at) drifted from the file's, and one line with two objects joined by such a
    # character, a broken line to every other reader, was sent as two jobs.
    for number, line in json_file.jsonl_lines(raw):
        if not line.strip():
            continue
        try:
            item = json_file.parse(line, f"line {number}")
        except json_file.UnsafeJSONError as exc:
            problems.append(str(exc))
            continue
        reason = check_job(item)
        if reason:
            problems.append(f"line {number}: {reason}")
        else:
            jobs.append({"line": number, "body": item})
        if len(jobs) > MAX_JOBS:
            raise SubmitError(f"more than {MAX_JOBS} jobs in one file; split it")
    if problems:
        more = f" (and {len(problems) - 10} more)" if len(problems) > 10 else ""
        raise SubmitError("nothing sent; fix these first: " + "; ".join(problems[:10]) + more)
    if not jobs:
        raise SubmitError("the job file has no jobs")
    return jobs


# ---- sending ------------------------------------------------------------------------------

def token_header() -> dict[str, str]:
    """The submitter token (preferred) or the operator token, from the environment only."""
    submitter = os.getenv("SUBMITTER_TOKEN") or ""
    if submitter:
        return {"X-Submitter-Token": submitter}
    operator = os.getenv("OPERATOR_TOKEN") or ""
    if operator:
        return {"X-Operator-Token": operator}
    raise SubmitError("set SUBMITTER_TOKEN (or OPERATOR_TOKEN) in the environment, not on the "
                      "command line")


def _retry_after(response: httpx.Response) -> int:
    try:
        wait = int(response.headers.get("Retry-After", "5"))
    except ValueError:
        wait = 5
    return max(1, min(wait, MAX_RETRY_WAIT_SECONDS))


def _reason(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return say(detail if detail is not None else response.text or "no reason given", 160)


def send_jobs(client: httpx.Client, jobs: list[dict[str, Any]], headers: dict[str, str],
              steps: list[Step], *, start_at: int = 0,
              sleep: Callable[[float], None] = time.sleep,
              out: Callable[[str], None] = print) -> dict[str, Any]:
    """Queue `jobs` following `steps`, skipping the first `start_at` jobs. Returns what
    happened: queued job ids, and where it stopped and why if it did."""
    result: dict[str, Any] = {"rule": SUBMIT_PACE_VERSION, "queued": [], "stopped_at": None,
                              "reason": None, "maybe_queued": False, "retries": 0}
    for step in steps:
        todo = [i for i in step.jobs if i >= start_at]
        if not todo:
            continue
        sleep(step.wait)
        for i in todo:
            line = jobs[i]["line"]
            tries = 0
            while True:
                try:
                    response = client.post("/v1/jobs", json=jobs[i]["body"], headers=headers)
                except httpx.HTTPError as exc:
                    result.update(stopped_at=line, maybe_queued=True,
                                  reason=f"lost contact ({say(type(exc).__name__, 40)})")
                    return result
                if response.status_code in RETRY_STATUSES and tries < MAX_RETRIES:
                    tries += 1
                    result["retries"] += 1
                    wait = _retry_after(response)
                    out(f"line {line}: coordinator said {response.status_code}, waiting {wait} s")
                    sleep(wait)
                    continue
                break
            if response.status_code != 200:
                result.update(stopped_at=line,
                              reason=f"{response.status_code}: {_reason(response)}")
                return result
            try:
                job_id = response.json().get("job_id")
            except (ValueError, AttributeError):
                job_id = None
            if not isinstance(job_id, str):
                result.update(stopped_at=line, maybe_queued=True,
                              reason="the reply had no job id")
                return result
            result["queued"].append({"line": line, "job_id": job_id})
            out(f"line {line}: queued {say(job_id, 80)}")
    return result


def result_text(result: dict[str, Any], total: int) -> str:
    done = len(result["queued"])
    if result["stopped_at"] is None:
        return f"Queued {done} job(s) ({SUBMIT_PACE_VERSION})."
    after = (" That line may or may not have been queued: check the coordinator before "
             "resuming." if result["maybe_queued"] else " That line was not queued.")
    return (f"Stopped at line {result['stopped_at']} after queuing {done} of {total} "
            f"job(s): {result['reason']}.{after} Resume with --start-at "
            f"{result['stopped_at']}.")


# ---- command line -------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.submit",
        description=f"Queue normal jobs at random moments ({SUBMIT_PACE_VERSION})")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("send", help="queue the jobs in a JSON-lines file")
    p.add_argument("--file", type=Path, required=True,
                   help='one JSON object per line: {"task_type", "payload"} and optionally '
                        '"reward_points", "ttl_seconds" (the body of POST /v1/jobs)')
    p.add_argument("--url", help="coordinator: https://..., or http://127.0.0.1:8000 on "
                                 "this machine (not needed with --dry-run)")
    p.add_argument("--allow-plain-http", action="store_true",
                   help="allow http:// to another machine (a test lab you control); the "
                        "token then travels unencrypted")
    p.add_argument("--pace", choices=PACES, default="random",
                   help="random: one job at a time at random moments (default); batches: "
                        "groups of random size at random moments")
    p.add_argument("--mean-gap", type=float, required=True,
                   help="average seconds between sends")
    p.add_argument("--batch-mean", type=float, default=6.0,
                   help="average jobs per batch with --pace batches (default 6)")
    p.add_argument("--start-at", type=int, default=1,
                   help="first line to send (to resume a stopped run); earlier lines are "
                        "skipped")
    p.add_argument("--dry-run", action="store_true",
                   help="check the file and show the plan; send nothing")
    args = parser.parse_args(argv)
    try:
        jobs = read_jobs(args.file)
        steps = plan(len(jobs), args.pace, args.mean_gap, args.batch_mean)
        if args.start_at < 1:
            raise SubmitError("--start-at is a line number, 1 or more")
        start = next((i for i, j in enumerate(jobs) if j["line"] >= args.start_at), len(jobs))
        summary = plan_summary(steps)
        print(f"{summary['jobs']} job(s) in {summary['sends']} send(s), largest batch "
              f"{summary['largest_batch']}, about {summary['expected_hours']} h "
              f"({args.pace}, mean gap {args.mean_gap:g} s)"
              + (f"; starting at line {jobs[start]['line']}" if 0 < start < len(jobs) else ""))
        if start >= len(jobs):
            raise SubmitError("--start-at is past the last job")
        if args.dry_run:
            print("Dry run: nothing sent.")
            return 0
        if not args.url:
            raise SubmitError("--url is required unless --dry-run")
        headers = token_header()
        try:
            check_operator_url(args.url, args.allow_plain_http)
        except ValueError as exc:
            raise SubmitError(str(exc).replace("operator token (and any hidden-test answers)",
                                               "token")) from None
        with OperatorClient(args.url, allow_plain_http=args.allow_plain_http) as client:
            result = send_jobs(client, jobs, headers, steps, start_at=start)
        print(result_text(result, len(jobs)))
        return 0 if result["stopped_at"] is None else 1
    except SubmitError as exc:
        print(f"Refusing: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
