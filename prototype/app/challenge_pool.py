"""A private pool of ready-made hidden tests, handed out a few at a time (`test-pool-v1`).

Threat model #1 and #8 leave one gap: aimed hidden tests (0.5.21) only exist if the operator
writes them, one HTTP request at a time, and #11 says each one should be fresh. This tool
keeps a stock of prepared tests (input + known answer) in one private file and issues them
to the coordinator in small batches, each one used once and then crossed off.

    python -m app.challenge_pool init   --pool ~/bnh-private/tests.json
    python -m app.challenge_pool add    --pool ~/bnh-private/tests.json --file new-tests.jsonl
    python -m app.challenge_pool make-demo --pool ~/bnh-private/tests.json --count 20
    python -m app.challenge_pool status --pool ~/bnh-private/tests.json
    OPERATOR_TOKEN=... python -m app.challenge_pool issue --pool ~/bnh-private/tests.json \\
        --url http://127.0.0.1:8000 --count 3 --tier new   (or --owner pat, or --worker wk-a)
    OPERATOR_TOKEN=... python -m app.challenge_pool issue-leads --pool ~/bnh-private/tests.json \\
        --url http://127.0.0.1:8000 [--dry-run]

Rules it keeps:
- The pool file holds the answers, so it is created owner-only (0600), never inside a git
  folder, and refused if anyone else can read it. Nothing it prints contains an input or
  an answer.
- `add` checks every test the way the coordinator will: known task type, same size limits,
  the task's own payload check, and the answer passes the task's own verifier. An input
  that is already in the pool, or was used before, is skipped, and so is a near copy of
  one (same words once case, spacing, punctuation and settings like the seed are ignored;
  `tasks.input_fingerprint`, since 0.5.39; look-alike letters from other alphabets, such
  as a Cyrillic "a", count as the Latin letter since 0.5.103, `input-fingerprint-v2`).
- `issue` uses each test at most once. A test is crossed off *before* it is sent, so a crash
  or a lost connection can never send it twice; it is put back only when the coordinator
  clearly refused it without creating anything. A test the coordinator refuses because a
  ledger copy already revealed that input or a near copy of it (`409`, `test-reuse-v2`) is
  retired, not retried.
- Only one command at a time changes a pool file (`pool-lock-v1`, since 0.5.122): `add`,
  `make-demo`, `stamp-model`, `issue`, `issue-leads` and `reclaim` hold `<pool>.lock` from
  reading the file to their last write, and a second one stops at once ("another
  challenge_pool command is using this pool file", with its process number). Before, two
  `issue` runs at once sent the same tests twice, and an `add` during an `issue` was written
  away by the `issue`'s next save. `status` only reads and isn't stopped. See app/pool_lock.py.
- It stops at the first sign of trouble (paused coordinator, wrong token, unknown rig,
  network error) instead of burning through the pool.
- `issue-leads` (`lead-tests-v1`, since 0.5.44) follows up the vouch check (threat model #3):
  it reads `GET /v1/operator/vouches` and aims one test at each rig in `leads_to_test` (it
  agreed with a rig that was later caught, has never passed a hidden test, isn't revoked and
  has no aimed test waiting), of a task type that rig agreed on. Because rigs that already
  have one waiting are left out, running it again doesn't pile tests onto the same rig.
  At most `--max` rigs per run (most agreements with caught rigs first); `--dry-run` reads
  the list and the pool and sends nothing.
- Since 0.5.95 (`lead-owner-v1`) `issue-leads` aims at a lead's *owner* (`target_owner`)
  when the vouch check says they run other active cards, so none of those cards sees itself
  passed over (0.5.93/0.5.94); one test per person per run. `--by-name` keeps the old aim.
- Since 0.5.96 (`answer-model-v1`) every model test records which model file its answer
  came from (the file pinned here when it was added). `issue` never sends a test whose
  file isn't the one pinned now (after `model_registry pin --replace`, say): an honest rig
  running the new file would fail it and get a strike. It also sends the hash, so the
  coordinator refuses the test (409) if *its* pin differs. `stamp-model` records the pinned
  file for tests added before 0.5.96, if that is the file that made their answers.

- Since 0.5.100 (`reclaim-unseen-v1`) a test that expired before any rig took it can go
  back in the pool. `issue` keeps a copy of each issued test in the private pool file until
  `reclaim` learns its fate from the coordinator's public job page: expired with no lease
  ever (`attempts` 0, no `job_leased`) means no rig ever saw it, so it is put back, still
  fresh; any other end (taken, answered, failed) drops the copy for good. Before this, a
  test aimed at a rig that later lost llama-cli or moved to another model file, or that
  nobody asked for in time, expired and was gone from the pool for nothing.

    python -m app.challenge_pool reclaim --pool ~/bnh-private/tests.json \
        --url http://127.0.0.1:8000 [--dry-run]

What it does not do: write good tests for you. For `llm:generate` the known answer has to
come from running the pinned model yourself (on the rig, Phase 3); nothing here has been run
with real model output yet. `make-demo` makes SHA-256 practice tests, which are only useful
for rehearsing the flow: the coordinator already recomputes every SHA-256 answer.
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import re
import secrets
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app import code_files, durable, json_file, pool_lock, secret_file, tasks
from app.input_limits import MAX_JSON_DEPTH, json_depth
from app.operator_client import OperatorClient, ReplyRefused, check_operator_url
from app.security import sha256_text
from app.worker_guard import JOB_ID_PATTERN, finite_float, say

POOL_FORMAT = "bnh-test-pool/1"
POOL_POLICY = "test-pool-v1"
TIERS = ("new", "suspect", "established")
# `owner-aim-v1`: the shape of an owner label (same as the coordinator's enrollment rule).
OWNER_LABEL = re.compile(r"[A-Za-z0-9._-]{1,64}")
# Same limits as ChallengeCreate in app/models.py, so `add` refuses what the coordinator would.
MAX_PAYLOAD = 4096
MAX_EXPECTED = 8192
# `test-file-v1` (0.5.225, code audit hundred-and-twenty-ninth pass): how `add --file` reads
# the file of new tests (see `read_jsonl`). A test is at most ~12 KB of text, ~75 KB with
# every character written as a \u escape; 64 MiB is several hundred of the largest ones.
TEST_FILE_RULE = "test-file-v1"
MAX_TEST_FILE_BYTES = 64 * 1024 * 1024
MAX_ISSUE = 50
LEADS_POLICY = "lead-tests-v1"
# `lead-owner-v1` (0.5.95): issue-leads aims at a lead's owner when they run other cards.
LEAD_AIM_RULE = "lead-owner-v1"
MAX_LEADS = 20
RETIRED_RETRIES = 3
# `blend-check-v1`: a run stops trying after this many tests that would stand out.
MAX_STOOD_OUT = 20
# `answer-model-v1` (0.5.96): each test records the model file its answer came from.
ANSWER_MODEL_RULE = tasks.ANSWER_MODEL_RULE
SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")
# `reclaim-unseen-v1` (0.5.100): an issued test that expired before any rig took it goes back.
RECLAIM_RULE = "reclaim-unseen-v1"
KEPT_COPY = "kept_until_seen"  # the issued test's copy, in its used record, until its fate is known
MAX_RECLAIM_CHECKS = 200
JOB_STATES = ("queued", "leased", "accepted", "rejected", "failed", "expired")


class PoolError(Exception):
    """The pool file can't be used (missing, readable by others, damaged, in a git folder)."""


def _now_iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def input_hash(task_type: str, payload: str) -> str:
    """Fingerprint of one test input, kept after the test is used so it is never re-added."""
    return sha256_text(f"{task_type}\n{payload}")


def inside_git_folder(path: Path) -> Path | None:
    for parent in path.resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


# ---- the file ---------------------------------------------------------------------------

def load_pool(path: Path) -> dict[str, Any]:
    code_files.before_pool(path)  # `code-before-pool-v1`: before any byte is read
    if not path.is_file():
        raise PoolError(f"{path} doesn't exist; make one with `init` first")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise PoolError(f"{path} can be read by other users; it holds hidden-test answers. "
                        f"Run `chmod 600 {path}` and check nobody copied it")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise PoolError(f"{path} isn't a readable pool file ({exc.__class__.__name__})") from None
    try:
        # `test-file-v1`: also no traceback for a 4,300-digit number or deep nesting, and a
        # key written twice (a hand edit) is refused instead of quietly read as the last one.
        pool = json_file.parse(raw, f"{path}")
    except json_file.UnsafeJSONError as exc:
        raise PoolError(f"{path} isn't a readable pool file: {exc}") from None
    if not isinstance(pool, dict) or pool.get("format") != POOL_FORMAT \
            or not isinstance(pool.get("entries"), list) or not isinstance(pool.get("used"), list):
        raise PoolError(f"{path} isn't a {POOL_FORMAT} pool file")
    return pool


def save_pool(path: Path, pool: dict[str, Any]) -> None:
    """Write a new copy owner-only, then swap it in, so a crash leaves the old or new file
    whole, never half of one.

    `pool-lock-v1`: under the pool lock (taken here if the caller doesn't hold it), and
    through a temporary file of its own. Before 0.5.122 every save used `<pool>.tmp`, so a
    second process deleted and re-created it while the first was still writing, and the first
    then swapped the *second's* half-written file in and crashed."""
    code_files.before_pool(path)  # `code-before-pool-v1`
    with pool_lock.hold(path):
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(pool, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            durable.replace(tmp, path)  # `durable-v1`
        finally:
            tmp.unlink(missing_ok=True)  # gone already after a successful swap


def _holds_pool_lock(func: Callable[..., Any]) -> Callable[..., Any]:
    """`pool-lock-v1`: run `func(path, ...)` holding the pool's lock, from reading the pool
    file to the last write, so no other challenge_pool command can change it in between."""
    @functools.wraps(func)
    def locked(path: Path, *args: Any, **kwargs: Any) -> Any:
        with locked_pool(path):
            return func(path, *args, **kwargs)
    return locked


def locked_pool(path: Path) -> Any:
    """`pool-lock-v1`: the pool's lock, for a pool file that exists (a missing one gets the
    usual message, and no lock file is left beside nothing)."""
    code_files.before_pool(path)  # `code-before-pool-v1`: before the lock file is made
    if not path.is_file():
        raise PoolError(f"{path} doesn't exist; make one with `init` first")
    return pool_lock.hold(path)


def init_pool(path: Path, now: float) -> None:
    code_files.before_pool(path)  # `code-before-pool-v1`
    if path.exists():
        raise PoolError(f"{path} already exists; refusing to overwrite it")
    repo = inside_git_folder(path)
    if repo is not None:
        raise PoolError(f"{path} is inside the git folder {repo}; hidden-test answers must "
                        "never be committed. Keep the pool somewhere private outside the repo")
    if not path.parent.is_dir():
        raise PoolError(f"folder {path.parent} doesn't exist")
    with pool_lock.hold(path):  # `pool-lock-v1`: two `init`s at once can't both write
        if path.exists():
            raise PoolError(f"{path} already exists; refusing to overwrite it")
        save_pool(path, {"format": POOL_FORMAT, "policy": POOL_POLICY,
                         "created_at": _now_iso(now), "entries": [], "used": []})


# ---- adding tests -----------------------------------------------------------------------

def check_test(task_type: Any, payload: Any, expected: Any) -> str | None:
    """None if the coordinator would accept this hidden test, else the reason it wouldn't."""
    if task_type not in tasks.EXECUTORS:
        return f"unknown task_type (use one of {', '.join(sorted(tasks.EXECUTORS))})"
    if not isinstance(payload, str) or not 1 <= len(payload) <= MAX_PAYLOAD:
        return f"payload must be text, 1-{MAX_PAYLOAD} characters"
    if not isinstance(expected, str) or not 1 <= len(expected) <= MAX_EXPECTED:
        return f"expected_result must be text, 1-{MAX_EXPECTED} characters"
    for name, value in (("payload", payload), ("expected_result", expected)):
        if not tasks.is_text(value):
            # `llm-payload-v2`: the coordinator refuses these (422), but `issue` crosses a
            # test off before sending it, so the test would be used up for nothing.
            return f"{name} must be valid text (it has a lone \\ud800-\\udfff surrogate)"
    executor = tasks.get(task_type)
    try:
        executor.validate(payload)
    except tasks.TaskError as exc:
        return f"payload refused by {task_type}: {exc}"
    if not executor.verify(payload, expected).ok:
        return "expected_result fails this task's own verifier"
    return None


def answer_model_state(entry: dict[str, Any]) -> str:
    """`answer-model-v1`: "none" (the task runs no model), "matches" (the answer came from
    the file pinned in this machine's registry now), "other" (another file, or the model
    isn't pinned here any more) or "no_record" (added before 0.5.96: nobody wrote down
    which file made the answer). Only "none" and "matches" may be sent."""
    try:
        pin = tasks.get(entry["task_type"]).model_sha256(entry["payload"])
    except tasks.TaskError:
        pin = None
        uses_model = True  # listed model no longer pinned (or registry unreadable)
    else:
        uses_model = pin is not None
    if not uses_model:
        return "none"
    recorded = entry.get("answer_model_sha256")
    if not isinstance(recorded, str):
        return "no_record"
    return "matches" if pin is not None and recorded == pin else "other"


def usable_now(entry: dict[str, Any]) -> bool:
    return answer_model_state(entry) in ("none", "matches")


def known_inputs(pool: dict[str, Any]) -> set[str]:
    """Exact input hashes and near-copy fingerprints (`tasks.input_fingerprint`) of every
    test in the pool or used before. Used tests recorded before 0.5.39 have no fingerprint,
    so only their exact input is known; those recorded before 0.5.103 hold a v1 fingerprint
    (no look-alike letters folded), which `add_tests` still compares under v1."""
    known = set()
    for e in pool["entries"]:
        known |= {input_hash(e["task_type"], e["payload"])}
        known |= tasks.input_fingerprints(e["task_type"], e["payload"])
    for u in pool["used"]:
        known |= {u["input_sha256"]} | ({u["input_fingerprint"]}
                                        if isinstance(u.get("input_fingerprint"), str) else set())
    return known


def add_tests(pool: dict[str, Any], items: Iterable[tuple[str, Any]], source: str,
              now: float) -> tuple[int, list[str]]:
    """Add (label, item) pairs, each item a dict with task_type, payload, expected_result
    and, optionally, answer_model_sha256 (the sha256 of the model file the answer was made
    with; it must be the file pinned here). Each model test records the file pinned here
    as the one its answer came from (`answer-model-v1`), so make answers with that file.
    Returns how many were added and one line per skipped item (never the input itself)."""
    seen = known_inputs(pool)
    added, skipped = 0, []
    for label, item in items:
        if isinstance(item, BadLine):
            skipped.append(f"{label}: {item.reason}")
            continue
        if not isinstance(item, dict):
            skipped.append(f"{label}: not a JSON object")
            continue
        task_type = item.get("task_type", "llm:generate")
        payload, expected = item.get("payload"), item.get("expected_result")
        reason = check_test(task_type, payload, expected)
        pin = tasks.get(task_type).model_sha256(payload) if reason is None else None
        if reason is None and item.get("answer_model_sha256") is not None:
            claimed = item["answer_model_sha256"]
            if pin is None:
                reason = f"{task_type} runs no model; leave answer_model_sha256 out"
            elif not (isinstance(claimed, str) and SHA256_HEX.fullmatch(claimed)):
                reason = "answer_model_sha256 must be a sha256: 64 hex characters"
            elif claimed.lower() != pin:
                reason = (f"{tasks.ANSWER_MODEL_STALE} than the one pinned here; an honest "
                          "rig running the pinned file would fail it. Make the answer with "
                          f"the pinned file ({ANSWER_MODEL_RULE})")
        if reason is None and input_hash(task_type, payload) in seen:
            reason = "this input is already in the pool or was used before"
        # `input-fingerprint-v2`: compared under every rule, because old used records keep
        # a v1 fingerprint without the input it came from.
        prints = tasks.input_fingerprints(task_type, payload) if reason is None else set()
        if reason is None and prints & seen:
            reason = ("a near copy of this input (same words, ignoring case, spacing, "
                      "punctuation, look-alike letters from other alphabets and settings "
                      "like the seed) is already in the pool or was used before")
        if reason is not None:
            skipped.append(f"{label}: {reason}")
            continue
        seen |= {input_hash(task_type, payload)} | prints
        pool["entries"].append({"id": secrets.token_hex(6), "task_type": task_type,
                                "payload": payload, "expected_result": expected,
                                "answer_model_sha256": pin,
                                "added_at": _now_iso(now), "source": source})
        added += 1
    return added, skipped


class BadLine:
    """A line of the tests file that isn't one plain JSON object. `reason` says why without
    repeating the line, which may hold an answer."""

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason


def _parse_line(line: bytes) -> Any:
    """One line as JSON, or a BadLine saying why not (`test-file-v1`)."""
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        return BadLine(f"not UTF-8 text (byte {exc.start + 1} of the line); save the file "
                       "as UTF-8")
    if json_depth(line) > MAX_JSON_DEPTH:
        return BadLine(f"nested deeper than {MAX_JSON_DEPTH} levels")
    try:
        return json.loads(text, parse_constant=json_file._no_constants,
                          parse_float=finite_float,
                          object_pairs_hook=json_file._no_duplicate_keys)
    except RecursionError:
        return BadLine("nested too deeply")
    except json.JSONDecodeError as exc:
        return BadLine(f"broken JSON at column {exc.colno} ({exc.msg})")
    except ValueError as exc:
        reason = str(exc)
        if "appears twice" in reason:
            # Python keeps the last copy, other readers the first: say which to fix.
            return BadLine(f"{reason}; keep only the one you mean")
        if "integer string conversion" in reason:
            return BadLine("a number with 4,300 or more digits")
        return BadLine(f"not plain JSON ({say(reason, 80)})")


def read_jsonl(path: Path) -> list[tuple[str, Any]]:
    """The tests file for `add`: one JSON object per line, as (label, item) pairs. A line
    that isn't one plain JSON object becomes a BadLine, so `add` skips it and says why.

    `test-file-v1` (0.5.225, code audit hundred-and-twenty-ninth pass). This file is where
    the answers of hidden tests come from, and an answer stored wrong marks honest rigs as
    cheaters. Before, it was `read_text().splitlines()` and a plain `json.loads` per line:

      * a key written twice (`"expected_result": "old answer", ..., "expected_result":
        "new answer"`) was quietly stored as the last one. An `llm:generate` answer passes
        its verifier whatever it says, so nothing caught it;
      * `splitlines()` also splits at U+2028, U+2029, U+0085 and a few other characters
        that JSON allows inside text, and that `json.dumps(ensure_ascii=False)`, `jq` and
        JavaScript write as they are. A prompt pasted from a web page with one of them was
        cut into two halves, both skipped as "not a JSON object", and the line numbers after
        it no longer matched the file;
      * a file that isn't UTF-8 (saved as Latin-1 or Windows-1252), a number with 4,300+
        digits or a line nested thousands deep ended `add` with a traceback;
      * a file saved with a byte-order mark (old Windows Notepad) lost its first test as
        "not a JSON object", and so did every line with a typo, with no hint where;
      * a named pipe was called a file that "doesn't exist", and the file had no size limit.

    Now: a regular file of at most MAX_TEST_FILE_BYTES, read once; split only at newlines
    (a `\r` before one is dropped); a leading byte-order mark is ignored; and each line is
    parsed with the same rules as `json_file` (no key twice, no NaN/Infinity, no number
    that turns into infinity or has 4,300+ digits, at most MAX_JSON_DEPTH levels deep). A
    line that breaks a rule is skipped with the reason (and the column, for a typo)."""
    try:
        raw = json_file.read_bytes(path, "tests file", max_bytes=MAX_TEST_FILE_BYTES)
    except FileNotFoundError:
        raise PoolError(f"{say(str(path), 200)} doesn't exist") from None
    except json_file.UnsafeJSONError as exc:
        raise PoolError(str(exc)) from None
    items: list[tuple[str, Any]] = []
    # Since 0.5.283 the same splitter as `submit send` (`jsonl-lines-v1`), so the two
    # JSON-lines readers can't drift apart again.
    for number, line in json_file.jsonl_lines(raw):
        if not line.strip():
            continue
        items.append((f"line {number}", _parse_line(line)))
    return items


def make_demo_tests(count: int) -> list[tuple[str, dict[str, str]]]:
    """Practice tests for `demo:sha256`. The answer is computed here, so they're free."""
    out = []
    for i in range(count):
        payload = secrets.token_hex(16)
        out.append((f"demo {i + 1}", {"task_type": "demo:sha256", "payload": payload,
                                      "expected_result": sha256_text(payload)}))
    return out


# ---- status -----------------------------------------------------------------------------

def pool_status(pool: dict[str, Any]) -> dict[str, Any]:
    """Counts only: no inputs, answers or input hashes."""
    ready = Counter(e["task_type"] for e in pool["entries"])
    # `reclaim-unseen-v1`: a test put back is ready again, not used.
    used = Counter(u["outcome"] for u in pool["used"] if u.get("outcome") != "reclaimed")
    states = Counter(answer_model_state(e) for e in pool["entries"])
    return {"format": POOL_FORMAT, "policy": POOL_POLICY, "ready": dict(sorted(ready.items())),
            "ready_total": sum(ready.values()), "used": dict(sorted(used.items())),
            "used_total": sum(used.values()),
            "reclaim": {"rule": RECLAIM_RULE,
                        "put_back": sum(u.get("outcome") == "reclaimed" for u in pool["used"]),
                        "fate_unknown": sum(_has_copy(u) for u in pool["used"])},
            "answer_model": {"rule": ANSWER_MODEL_RULE, "matches_pin": states["matches"],
                             "other_model": states["other"],
                             "no_record": states["no_record"]}}


def status_text(status: dict[str, Any]) -> str:
    lines = [f"Hidden-test pool ({POOL_POLICY}): {status['ready_total']} ready to use."]
    for task_type, n in status["ready"].items():
        lines.append(f"  {task_type}: {n}")
    if status["used_total"]:
        parts = ", ".join(f"{n} {k}" for k, n in status["used"].items())
        lines.append(f"Used so far: {status['used_total']} ({parts}).")
    model = status.get("answer_model") or {}
    if model.get("other_model"):
        lines.append(f"{model['other_model']} test(s) were answered with another model file "
                     "than the one pinned here (re-pinned since they were added?); `issue` "
                     "keeps them back, because an honest rig running the pinned file would "
                     "fail them. Pin that file again, or add new answers made with the "
                     f"pinned file ({ANSWER_MODEL_RULE}).")
    if model.get("no_record"):
        lines.append(f"{model['no_record']} test(s) have no record of which model file made "
                     "their answer (added before 0.5.96); `issue` keeps them back. If you "
                     "made those answers with the file pinned now, `stamp-model` records it.")
    reclaim = status.get("reclaim") or {}
    if reclaim.get("put_back"):
        lines.append(f"Put back so far: {reclaim['put_back']} test(s) that expired before any "
                     f"rig took them ({RECLAIM_RULE}).")
    if reclaim.get("fate_unknown"):
        lines.append(f"{reclaim['fate_unknown']} issued test(s) not known to be taken yet; "
                     "`reclaim` puts back any that expire before a rig takes them.")
    if status["ready_total"] - model.get("other_model", 0) - model.get("no_record", 0) < 5:
        lines.append("Running low: add fresh tests before the next batch.")
    return "\n".join(lines)


def stamp_model(pool: dict[str, Any]) -> int:
    """`answer-model-v1`: record the file pinned here as the answer's file for every model
    test with no record (added before 0.5.96). Only true if you made those answers with
    that file; returns how many were stamped."""
    stamped = 0
    for entry in pool["entries"]:
        if answer_model_state(entry) == "no_record":
            try:
                pin = tasks.get(entry["task_type"]).model_sha256(entry["payload"])
            except tasks.TaskError:
                continue  # not pinned here: nothing to record
            if pin is not None:
                entry["answer_model_sha256"] = pin
                stamped += 1
    return stamped


# ---- issuing ----------------------------------------------------------------------------

# Rig names as the coordinator accepts them (models.WORKER_ID_PATTERN).
RIG_NAME = re.compile(r"[A-Za-z0-9._:-]{3,80}")


def _detail(response: httpx.Response) -> str:
    """The coordinator's error message, safe to print (`operator-client-v1`: control codes
    become `?`, cut to 200 characters)."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict) or "detail" not in body:
        return ""
    value = body["detail"]
    return say(value if isinstance(value, str) else json.dumps(value))


def _lost(exc: httpx.HTTPError) -> str:
    why = say(str(exc)) if isinstance(exc, ReplyRefused) else exc.__class__.__name__
    return f"lost contact with the coordinator ({why})"


@_holds_pool_lock
def issue_tests(path: Path, client: httpx.Client, operator_token: str, count: int, *,
                task_type: str | None = None, target_worker: str | None = None,
                target_tier: str | None = None, target_owner: str | None = None,
                ttl_seconds: int | None = None,
                blend_check: bool = True,
                now: Callable[[], float] = time.time,
                wait: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Send up to `count` tests from the pool to the coordinator as hidden tests.

    The pool file is re-saved after every step, so whatever happens it always says which
    tests were used. The result lists job ids and outcomes only.

    `ttl_seconds` None (the default, `test-window-v1`) sends no window, so the coordinator
    copies one from recent normal work of the same type; a fixed number here made every
    test from the pool stand out (normal jobs default to 300 s, the pool sent 600 s).

    `blend_check` (`blend-check-v1`, on by default) asks the coordinator to refuse a test
    that would stand out from recent normal work (its settings, numbers or question
    length). Such a test goes back in the pool, is listed in `stood_out` with what gave it
    away, and the next one is tried instead, up to MAX_STOOD_OUT per run."""
    if not 1 <= count <= MAX_ISSUE:
        raise PoolError(f"--count must be 1-{MAX_ISSUE}")
    if sum(a is not None for a in (target_worker, target_tier, target_owner)) > 1:
        raise PoolError("aim at one rig (--worker), one person (--owner) or one tier "
                        "(--tier), not more than one")
    if target_owner is not None:
        if not OWNER_LABEL.fullmatch(target_owner):
            raise PoolError("--owner must be an owner label: 1-64 letters, digits, . _ -")
        target_owner = target_owner.lower()  # how owner labels are saved
    if target_tier is not None and target_tier not in TIERS:
        raise PoolError(f"--tier must be one of {', '.join(TIERS)}")
    pool = load_pool(path)
    candidates = [e for e in pool["entries"] if task_type is None or e["task_type"] == task_type]
    if not candidates:
        raise PoolError("no unused tests in the pool" + (f" for {task_type}" if task_type else ""))
    # `answer-model-v1`: a test whose answer came from another model file than the one
    # pinned now would fail an honest rig; keep it in the pool, never send it.
    states = Counter(answer_model_state(e) for e in candidates)
    candidates = [e for e in candidates if usable_now(e)]
    if not candidates:
        raise PoolError(
            "no usable tests in the pool" + (f" for {task_type}" if task_type else "") +
            f": {states['other']} answered with another model file than the one pinned "
            f"here, {states['no_record']} with no record of which model file "
            f"(added before 0.5.96); see `status` ({ANSWER_MODEL_RULE})")
    picker = secrets.SystemRandom()
    order = picker.sample(candidates, len(candidates))  # every candidate, random order
    target = ({"target_worker": target_worker} if target_worker else
              {"target_owner": target_owner} if target_owner else
              {"target_tier": target_tier} if target_tier else {})
    target_label = (f"worker:{target_worker}" if target_worker else
                    f"owner:{target_owner}" if target_owner else
                    f"tier:{target_tier}" if target_tier else None)
    headers = {"X-Operator-Token": operator_token}
    result: dict[str, Any] = {"policy": POOL_POLICY, "asked": count, "target": target_label,
                              "issued": [], "retired": 0, "unknown": 0, "stopped": None,
                              "blend_check": blend_check, "stood_out": [],
                              "not_confirmed": 0, "aim_not_confirmed": 0,
                              "other_model": states["other"],
                              "no_model_record": states["no_record"],
                              "model_not_confirmed": 0, "no_fit": []}
    tried = 0  # tests used up or retired; one that stood out goes back and doesn't count

    for entry in order:
        if tried >= count or len(result["stood_out"]) >= MAX_STOOD_OUT:
            break
        if entry["task_type"] in result["no_fit"]:
            continue  # `aim-fit-v1`: none of the aimed rigs can run this type; don't send
        # Cross it off first: if anything below goes wrong, the test is never sent twice.
        pool["entries"] = [e for e in pool["entries"] if e["id"] != entry["id"]]
        record = {"id": entry["id"], "task_type": entry["task_type"],
                  "input_sha256": input_hash(entry["task_type"], entry["payload"]),
                  "input_fingerprint": tasks.input_fingerprint(entry["task_type"],
                                                               entry["payload"]),
                  "outcome": "sending", "job_id": None, "target": target_label,
                  "at": _now_iso(now())}
        pool["used"].append(record)
        save_pool(path, pool)

        body = {"task_type": entry["task_type"], "payload": entry["payload"],
                "expected_result": entry["expected_result"], **target}
        if blend_check:
            body["blend_check"] = True
        if ttl_seconds is not None:
            body["ttl_seconds"] = ttl_seconds
        if entry.get("answer_model_sha256"):
            body["answer_model_sha256"] = entry["answer_model_sha256"]
        response = None
        try:
            for _ in range(5):
                response = client.post("/v1/challenges", headers=headers, json=body)
                if response.status_code != 429:
                    break
                try:
                    pause = int(response.headers.get("Retry-After", "5"))
                except ValueError:
                    pause = 5
                wait(max(1, min(pause, 60)))
        except httpx.HTTPError as exc:
            response = None
            result["stopped"] = (f"{_lost(exc)}; this test may or may not have been "
                                 "queued, so it stays used")
        status = response.status_code if response is not None else None
        detail = _detail(response) if response is not None else ""

        job_id = None
        confirmed = False
        if status == 200:
            try:
                reply = response.json()
                job_id = reply.get("job_id")
                confirmed = (reply.get("blend_check") or {}).get("checked") is True
            except (ValueError, AttributeError):
                job_id = None
            if not (isinstance(job_id, str) and JOB_ID_PATTERN.fullmatch(job_id)):
                # `operator-client-v1`: a 200 without a job id we can use is not "issued".
                status, job_id = None, None
                result["stopped"] = ("the coordinator said yes but sent no usable job id; this "
                                     "test may or may not have been queued, so it stays used")
        if status == 200:
            record["outcome"], record["job_id"] = "issued", job_id
            # `reclaim-unseen-v1`: kept until `reclaim` learns whether a rig ever took it.
            record[KEPT_COPY] = dict(entry)
            result["issued"].append({"job_id": record["job_id"], "task_type": entry["task_type"]})
            siblings = reply.get("siblings") if isinstance(reply, dict) else None
            siblings = siblings if isinstance(siblings, dict) else {}
            if type(siblings.get("other_active_rigs_of_owner")) is int \
                    and siblings["other_active_rigs_of_owner"] > 0:
                # `sibling-share-v1`: the owner's other rigs can spot a test aimed by name.
                result["spottable"] = result.get("spottable", 0) + 1
            if target_label is not None and isinstance(reply, dict) \
                    and reply.get("target") != target_label:
                # An older coordinator ignores a kind of aim it doesn't know (`target_owner`
                # before 0.5.94) and queues the test first-come instead.
                result["aim_not_confirmed"] += 1
            if blend_check and not confirmed:
                # An older coordinator ignores `blend_check`: the test is queued unchecked.
                result["not_confirmed"] += 1
            if "answer_model_sha256" in body and not (
                    isinstance(reply, dict) and isinstance(reply.get("answer_model"), dict)
                    and reply["answer_model"].get("checked") is True):
                # An older coordinator (before 0.5.96) ignores `answer_model_sha256`.
                result["model_not_confirmed"] += 1
        elif status == 409 and tasks.BLEND_CHECK_STANDS_OUT in detail:
            # `blend-check-v1`: nothing was queued. Back in the pool; try the next one.
            pool["used"].remove(record)
            pool["entries"].append(entry)
            why = detail.split(" by: ", 1)[-1].split(";", 1)[0] if " by: " in detail else ""
            result["stood_out"].append({"id": entry["id"], "task_type": entry["task_type"],
                                        "by": why})
            save_pool(path, pool)
            continue
        elif status == 409 and tasks.AIM_FIT_NONE in detail:
            # `aim-fit-v1`: nothing was queued; no rig it's aimed at can run this task type
            # (or this model file) now. Back in the pool; skip this type, try the others.
            pool["used"].remove(record)
            pool["entries"].append(entry)
            result["no_fit"].append(entry["task_type"])
            save_pool(path, pool)
            continue
        elif status == 409 and tasks.ANSWER_MODEL_STALE in detail:
            # `answer-model-v1`: this machine's registry and the coordinator's disagree on
            # the pinned file; every other test for that model would be refused too.
            pool["used"].remove(record)
            pool["entries"].append(entry)
            result["stopped"] = ("409: the model file pinned on the coordinator isn't the one "
                                 "this test's answer was made with (this machine's registry "
                                 "pins another file); nothing was queued and the test is "
                                 "back in the pool. Use the same pinned file on both "
                                 f"({ANSWER_MODEL_RULE})")
        elif status == 409 and "already a hidden test" in detail:
            record["outcome"] = "retired"  # revealed by a ledger copy (test-reuse-v2)
            result["retired"] += 1
        elif status is not None and (status in (401, 403, 404, 409, 422, 429, 503)):
            # Clearly refused and nothing was created: put the test back for later.
            pool["used"].remove(record)
            pool["entries"].append(entry)
            reasons = {401: "operator token missing", 403: "wrong operator token",
                       404: "no such rig", 409: "refused", 422: "the coordinator refused this test",
                       429: "still rate-limited after 5 tries",
                       503: "the coordinator is paused or down"}
            result["stopped"] = f"{status}: {reasons[status]}" + (f" ({detail})" if detail else "")
        else:
            record["outcome"] = "unknown"
            result["unknown"] += 1
            if result["stopped"] is None:
                result["stopped"] = (f"unexpected answer {status}; this test may or may not "
                                     "have been queued, so it stays used")
        save_pool(path, pool)
        tried += 1
        if result["stopped"]:
            break

    result["ready_left"] = len(pool["entries"])
    return result


def issue_text(result: dict[str, Any]) -> str:
    aim = f" aimed at {result['target']}" if result["target"] else " (first-come)"
    lines = [f"Issued {len(result['issued'])} of {result['asked']} hidden tests{aim}."]
    for item in result["issued"]:
        lines.append(f"  {item['job_id']}  {item['task_type']}")
    if result["retired"]:
        lines.append(f"Retired {result['retired']} test(s) a ledger copy had already revealed.")
    if result["unknown"]:
        lines.append(f"{result['unknown']} test(s) may or may not have been queued; they are "
                     "crossed off so they can't be sent twice.")
    if result.get("stood_out"):
        lines.append(f"Kept {len(result['stood_out'])} test(s) in the pool because they would "
                     "stand out from recent normal work (blend-check-v1):")
        for item in result["stood_out"]:
            lines.append(f"  {item['id']}  {item['task_type']}  by: {item['by'] or '?'}")
    if result.get("no_fit"):
        lines.append(f"Kept the {' and '.join(result['no_fit'])} test(s) in the pool: none of "
                     f"the rigs {result['target']} reaches can run that now (task type not "
                     "registered, or another model file pinned there), so it would only "
                     f"have waited and expired ({tasks.AIM_FIT_RULE}).")
    if result.get("spottable"):
        lines.append(f"{result['spottable']} test(s) aimed at a rig whose owner runs other "
                     "active rigs: those rigs can see themselves passed over while it waits "
                     "and tell it's a test (sibling-share-v1). Aim at the person "
                     "(--owner), a tier, or send it first-come, to avoid that.")
    if result.get("aim_not_confirmed"):
        lines.append(f"{result['aim_not_confirmed']} test(s) were queued but the coordinator "
                     f"didn't confirm the aim {result['target']} (older coordinator?); they "
                     "may go to any rig.")
    if result.get("not_confirmed"):
        lines.append(f"{result['not_confirmed']} test(s) were queued but the coordinator didn't "
                     "say it checked them (older coordinator?); see operator health.")
    if result.get("other_model"):
        lines.append(f"Kept {result['other_model']} test(s) in the pool: their answer was made "
                     "with another model file than the one pinned here, so an honest rig "
                     f"would fail them ({ANSWER_MODEL_RULE}).")
    if result.get("no_model_record"):
        lines.append(f"Kept {result['no_model_record']} test(s) in the pool: no record of "
                     "which model file made their answer (added before 0.5.96); see "
                     "`stamp-model`.")
    if result.get("model_not_confirmed"):
        lines.append(f"{result['model_not_confirmed']} test(s) were queued but the coordinator "
                     "didn't confirm the model file their answer came from (older "
                     "coordinator?); check it pins the same file as this machine.")
    if result["stopped"]:
        lines.append(f"Stopped: {result['stopped']}")
    if len(result["issued"]) < result["asked"] and not result["stopped"]:
        if result.get("no_fit") and not result.get("stood_out"):
            lines.append("No other ready test is of a task type those rigs can run.")
        elif result.get("stood_out"):
            lines.append("No other ready test blends in; add tests that look like normal work "
                         "(same settings, numbers and question lengths), or wait for more "
                         "normal work.")
        elif result.get("other_model") or result.get("no_model_record"):
            lines.append("No other ready test was answered with the model file pinned here.")
        else:
            lines.append("The pool ran out; add fresh tests.")
    lines.append(f"{result['ready_left']} test(s) left in the pool.")
    return "\n".join(lines)


# ---- putting back tests nobody took (`reclaim-unseen-v1`) -------------------------------

def _has_copy(record: Any) -> bool:
    return (isinstance(record, dict) and record.get("outcome") == "issued"
            and isinstance(record.get(KEPT_COPY), dict))


def job_fate(reply: Any) -> str:
    """What the coordinator's public job page says happened to an issued test:
    "unseen" (expired, never leased: no rig ever saw it), "seen" (a rig took it at some
    point, or it ended another way), "waiting" (still queued or leased), or "unclear"
    (a reply this tool won't trust; nothing is changed for it)."""
    if not isinstance(reply, dict):
        return "unclear"
    status, attempts, events = reply.get("status"), reply.get("attempts"), reply.get("events")
    if status not in JOB_STATES or type(attempts) is not int \
            or not isinstance(events, list):
        return "unclear"
    if status in ("queued", "leased"):
        return "waiting"
    leased = any(isinstance(e, dict) and e.get("event") == "job_leased" for e in events)
    if status == "expired" and attempts == 0 and not leased \
            and reply.get("worker_id") is None:
        total = reply.get("events_total")
        if type(total) is int and total > len(events):
            return "unclear"  # some events weren't shown; a lease could be among them
        return "unseen"
    return "seen"


@_holds_pool_lock
def reclaim_tests(path: Path, client: httpx.Client, *, dry_run: bool = False,
                  now: Callable[[], float] = time.time,
                  wait: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Ask the coordinator what happened to each issued test whose fate isn't known yet, and
    put back in the pool the ones that expired before any rig took them.

    Reads only the public `GET /v1/jobs/{id}` page, so the operator token is never sent.
    A test is put back only when that page says it expired with no lease ever; any other end
    drops the kept copy, and anything unclear (an odd reply, a job the coordinator doesn't
    show, still waiting) leaves the record as it is for a later run. The pool file is
    re-saved after every change. The result has counts and job ids only."""
    pool = load_pool(path)
    result: dict[str, Any] = {"rule": RECLAIM_RULE, "dry_run": dry_run, "checked": 0,
                              "put_back": [], "seen": 0, "waiting": 0, "not_shown": 0,
                              "unclear": 0, "stopped": None,
                              "no_copy": sum(u.get("outcome") == "issued"
                                             and not _has_copy(u) for u in pool["used"]),
                              "left_for_later": 0}
    todo = [u for u in pool["used"] if _has_copy(u)]
    result["left_for_later"] = max(0, len(todo) - MAX_RECLAIM_CHECKS)
    for record in todo[:MAX_RECLAIM_CHECKS]:
        job_id = record.get("job_id")
        if not (isinstance(job_id, str) and JOB_ID_PATTERN.fullmatch(job_id)):
            result["unclear"] += 1
            continue
        response = None
        try:
            for _ in range(5):
                response = client.get(f"/v1/jobs/{job_id}")
                if response.status_code != 429:
                    break
                try:
                    pause = int(response.headers.get("Retry-After", "5"))
                except ValueError:
                    pause = 5
                wait(max(1, min(pause, 60)))
        except httpx.HTTPError as exc:
            result["stopped"] = f"{_lost(exc)}; the tests not checked yet are left as they are"
            break
        result["checked"] += 1
        if response.status_code == 404:
            # Held back until its own second (`test-spread-v1`), or a coordinator that has
            # never heard of it (a new ledger?): leave it; nothing is learned.
            result["not_shown"] += 1
            continue
        if response.status_code != 200:
            result["stopped"] = (f"{response.status_code} from the coordinator"
                                 + (f" ({_detail(response)})" if _detail(response) else "")
                                 + "; the tests not checked yet are left as they are")
            break
        try:
            fate = job_fate(response.json())
        except ValueError:
            fate = "unclear"
        if fate in ("waiting", "unclear"):
            result[fate] += 1
            continue
        if fate == "seen":
            result["seen"] += 1
            if not dry_run:
                record.pop(KEPT_COPY, None)  # a rig had it: never send it again
                save_pool(path, pool)
            continue
        copy = record[KEPT_COPY]
        result["put_back"].append({"job_id": job_id, "task_type": record.get("task_type")})
        if dry_run:
            continue
        record.pop(KEPT_COPY, None)
        record["outcome"], record["reclaimed_at"] = "reclaimed", _now_iso(now())
        if not any(e.get("id") == copy.get("id") for e in pool["entries"]):
            pool["entries"].append(copy)
        save_pool(path, pool)
    result["ready"] = len(pool["entries"])
    return result


def reclaim_text(result: dict[str, Any]) -> str:
    verb = "Would put back" if result["dry_run"] else "Put back"
    lines = [(f"{verb} {len(result['put_back'])} test(s) that expired before any rig took "
              f"them ({RECLAIM_RULE}); checked {result['checked']}.")]
    for item in result["put_back"]:
        lines.append(f"  {item['job_id']}  {item['task_type']}")
    if result["seen"]:
        lines.append(f"{result['seen']} test(s) were taken by a rig (or ended another way); "
                     "they stay used" + ("." if result["dry_run"] else
                                         " and their kept copy is deleted."))
    if result["waiting"]:
        lines.append(f"{result['waiting']} test(s) are still waiting or being run; check "
                     "again after their deadline.")
    if result["not_shown"]:
        lines.append(f"{result['not_shown']} test(s) aren't shown by the coordinator yet "
                     "(held until their own second, or a coordinator with another ledger); "
                     "left as they are.")
    if result["unclear"]:
        lines.append(f"{result['unclear']} reply(s) didn't clearly say no rig took the test; "
                     "left as they are (a test is only put back when that's certain).")
    if result["no_copy"]:
        lines.append(f"{result['no_copy']} test(s) were issued before 0.5.100 with no kept "
                     "copy; they can't be put back.")
    if result["left_for_later"]:
        lines.append(f"{result['left_for_later']} more to check; run it again.")
    if result["stopped"]:
        lines.append(f"Stopped: {result['stopped']}")
    lines.append(f"{result['ready']} test(s) ready in the pool.")
    return "\n".join(lines)


# ---- following up the vouch check (`lead-tests-v1`) -------------------------------------

def _ready_by_type(path: Path) -> Counter[str]:
    """Tests that may be sent now (`answer-model-v1`: answered with the pinned file)."""
    return Counter(e["task_type"] for e in load_pool(path)["entries"] if usable_now(e))


@_holds_pool_lock
def issue_to_leads(path: Path, client: httpx.Client, operator_token: str, *,
                   task_type: str | None = None, max_leads: int = 10,
                   ttl_seconds: int | None = None, dry_run: bool = False,
                   blend_check: bool = True, by_name: bool = False,
                   now: Callable[[], float] = time.time,
                   wait: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Aim one hidden test from the pool at each rig the vouch check lists in
    `leads_to_test`. Each test goes through `issue_tests`, so every pool rule (crossed off
    before sending, put back only on a clear refusal, revealed tests retired) still holds.
    The result names rigs, owner labels and job ids only.

    `lead-owner-v1` (0.5.95): when the coordinator's vouch check says a lead's owner runs
    other active cards (`aim` = `owner:<label>`), the test is aimed at the owner, so none of
    their cards sees itself passed over; one test per person per run (their other leads are
    listed in `covered`). `by_name` keeps the old aim at each rig by name. A coordinator
    whose vouch check doesn't count owner-aimed tests (before 0.5.95) always gets the
    by-name aim: it would list the lead again on every run and pile tests onto the person."""
    if not 1 <= max_leads <= MAX_LEADS:
        raise PoolError(f"--max must be 1-{MAX_LEADS}")
    if task_type is not None and task_type not in tasks.EXECUTORS:
        raise PoolError(f"unknown task type {task_type!r}")
    ready = _ready_by_type(path)  # checks the pool file before asking the coordinator
    try:
        response = client.get("/v1/operator/vouches",
                              headers={"X-Operator-Token": operator_token})
    except httpx.HTTPError as exc:
        why = say(str(exc)) if isinstance(exc, ReplyRefused) else exc.__class__.__name__
        raise PoolError(f"couldn't reach the coordinator ({why}); nothing was sent") from None
    if response.status_code != 200:
        detail = _detail(response)
        raise PoolError(f"the coordinator wouldn't show the vouch check ({response.status_code}"
                        f"{': ' + detail if detail else ''}); nothing was sent")
    try:
        report = response.json()
        leads = {x["worker_id"]: x for x in report["leads"]}
        to_test, unchecked = list(report["leads_to_test"]), list(report["unchecked_leads"])
        owner_aim_known = report.get("lead_aim") == LEAD_AIM_RULE
    except (ValueError, KeyError, TypeError, AttributeError):
        raise PoolError("the coordinator's vouch check has no `leads_to_test` list; update "
                        f"it to {LEADS_POLICY} or later first, otherwise a rig that already "
                        "has a test waiting would get another one. Nothing was sent") from None
    leads = _vet_leads(leads, to_test, unchecked)
    use_owner = owner_aim_known and not by_name

    def aim_of(worker: str) -> tuple[str, str | None]:
        """("owner", label) or ("worker", None) for this lead."""
        lead = leads.get(worker) or {}
        if use_owner and lead.get("owner") and lead.get("other_active", 0) > 0:
            return "owner", lead["owner"]
        return "worker", None

    result: dict[str, Any] = {
        "policy": LEADS_POLICY, "aim_policy": LEAD_AIM_RULE if use_owner else None,
        "dry_run": dry_run, "unchecked_leads": len(unchecked),
        "already_waiting": [w for w in unchecked if w not in to_test],
        "aimed": [], "covered": [], "skipped": [], "not_reached": [], "retired": 0,
        "unknown": 0, "stopped": None, "stood_out": 0, "aim_not_confirmed": 0,
        "spottable": 0}
    owners_done: set[str] = set()
    attempted = 0
    for position, worker in enumerate(to_test):
        _, owner = aim_of(worker)
        if owner is not None and owner in owners_done:
            # `lead-owner-v1`: this person already got a test this run.
            result["covered"].append({"worker_id": worker, "owner": owner})
            continue
        if attempted >= max_leads:
            for rest in to_test[position:]:
                _, rest_owner = aim_of(rest)
                if rest_owner is not None and rest_owner in owners_done:
                    result["covered"].append({"worker_id": rest, "owner": rest_owner})
                else:
                    result["not_reached"].append(rest)
            break
        attempted += 1
        lead = leads.get(worker)
        if lead is None:  # listed to test but missing from leads: don't guess
            result["skipped"].append({"worker_id": worker, "reason": "not in the leads list"})
            continue
        target = {"target_owner": owner} if owner else {"target_worker": worker}
        aim_label = f"owner:{owner}" if owner else f"worker:{worker}"
        types = [task_type] if task_type else sorted(lead.get("task_types") or [])
        aimed = None
        stood_out = 0
        no_fit: list[str] = []  # `aim-fit-v1`: types the coordinator says it can't run
        for _ in range(1 + RETIRED_RETRIES + len(types)):
            pick = next((t for t in types if ready[t] > 0 and t not in no_fit), None)
            if pick is None:
                break
            if dry_run:
                ready[pick] -= 1
                aimed = {"worker_id": worker, "task_type": pick, "job_id": None,
                         "aim": aim_label}
                break
            one = issue_tests(path, client, operator_token, 1, task_type=pick,
                              ttl_seconds=ttl_seconds, blend_check=blend_check,
                              now=now, wait=wait, **target)
            ready = _ready_by_type(path)
            stood_out += len(one["stood_out"])
            result["retired"] += one["retired"]
            result["unknown"] += one["unknown"]
            result["aim_not_confirmed"] += one.get("aim_not_confirmed", 0)
            result["spottable"] += one.get("spottable", 0)
            if one["issued"]:
                aimed = {"worker_id": worker, "task_type": pick,
                         "job_id": one["issued"][0]["job_id"], "aim": aim_label}
            if one["stopped"]:
                result["stopped"] = one["stopped"]
            if one.get("no_fit") and not (aimed or one["stopped"] or one["retired"]):
                no_fit.extend(t for t in one["no_fit"] if t not in no_fit)
                continue  # nothing was queued; try the lead's next task type, if any
            if aimed or one["stopped"] or not one["retired"]:
                break
            # The test picked had been revealed by a ledger copy and was retired: try another.
        result["stood_out"] += stood_out
        if aimed:
            result["aimed"].append(aimed)
            if owner is not None:
                owners_done.add(owner)
        elif result["stopped"] is None:
            reason = (f"none of its rigs can run {' or '.join(no_fit)} now (task type not "
                      f"registered, or another model file pinned there; {tasks.AIM_FIT_RULE})"
                      if no_fit and not stood_out else
                      f"no ready {' or '.join(types)} test blends in with recent normal work "
                      "(blend-check-v1)" if types and stood_out else
                      f"no ready {' or '.join(types)} test left in the pool" if types
                      else "no task type to test it on")
            result["skipped"].append({"worker_id": worker, "reason": reason})
        if result["stopped"]:
            result["not_reached"] = to_test[position + 1:]
            break
    result["ready_left"] = sum(ready.values())
    return result


def _vet_leads(leads: dict[Any, Any], to_test: list[Any],
               unchecked: list[Any]) -> dict[str, dict[str, Any]]:
    """`operator-client-v1`: every rig name the tool will aim a test at or print must be a
    real rig name, and each lead's task types a list of names. Unknown task types are
    dropped (there are no tests for them). Anything else: refuse, nothing sent.

    `lead-owner-v1`: a lead's `other_active_rigs_of_owner` must be a whole number 0-10,000
    when present. Its `owner` is used only when it is an owner label (1-64 letters, digits,
    `. _ -`; saved in lower case); any other value means "aim at the rig by name", so an
    odd label from the coordinator is never sent or printed."""
    def bad(what: str) -> PoolError:
        return PoolError(f"the coordinator's vouch check has {what}; nothing was sent")

    if len(to_test) > 10_000 or len(unchecked) > 10_000 or len(leads) > 10_000:
        raise bad("more leads than any coordinator could have")
    for name in [*leads, *to_test, *unchecked]:
        if not (isinstance(name, str) and RIG_NAME.fullmatch(name)):
            raise bad("a rig name in the wrong shape")
    if len(set(to_test)) != len(to_test):
        raise bad("a rig listed twice to test")
    vetted: dict[str, dict[str, Any]] = {}
    for name, lead in leads.items():
        types = lead.get("task_types") if isinstance(lead, dict) else None
        if types is None:
            types = []
        if not isinstance(types, list) or len(types) > 64 or \
                not all(isinstance(t, str) for t in types):
            raise bad(f"task types in the wrong shape for {name}")
        others = lead.get("other_active_rigs_of_owner", 0) if isinstance(lead, dict) else 0
        if type(others) is not int or not 0 <= others <= 10_000:
            raise bad(f"a card count in the wrong shape for {name}")
        owner = lead.get("owner") if isinstance(lead, dict) else None
        owner = owner.lower() if isinstance(owner, str) and OWNER_LABEL.fullmatch(owner) \
            else None
        vetted[name] = {"task_types": sorted({t for t in types if t in tasks.EXECUTORS}),
                        "owner": owner, "other_active": others}
    return vetted


def leads_text(result: dict[str, Any]) -> str:
    verb = "Would aim" if result["dry_run"] else "Aimed"
    lines = [(f"Vouch-check follow-up ({result['policy']}): {result['unchecked_leads']} "
              f"unchecked lead(s). {verb} a hidden test at {len(result['aimed'])} lead(s).")]
    for item in result["aimed"]:
        job = f"  job {item['job_id']}" if item["job_id"] else ""
        aim = item.get("aim") or ""
        via = (f"  via its owner {aim.removeprefix('owner:')} (any of their cards may take "
               "it)" if aim.startswith("owner:") else "")
        lines.append(f"  {item['worker_id']}  {item['task_type']}{via}{job}")
    if result.get("covered"):
        names = ", ".join(f"{c['worker_id']} ({c['owner']})" for c in result["covered"])
        lines.append(f"Same person as a lead above, so their one test covers them this run: "
                     f"{names}.")
    if result["already_waiting"]:
        lines.append(f"Already have an aimed test waiting (left alone): "
                     f"{', '.join(result['already_waiting'])}.")
    for item in result["skipped"]:
        lines.append(f"Skipped {item['worker_id']}: {item['reason']}.")
    if result["retired"]:
        lines.append(f"Retired {result['retired']} test(s) a ledger copy had already revealed.")
    if result.get("stood_out"):
        lines.append(f"Kept {result['stood_out']} test(s) in the pool because they would stand "
                     "out from recent normal work (blend-check-v1).")
    if result.get("spottable"):
        lines.append(f"{result['spottable']} test(s) aimed by name at a rig whose owner runs "
                     "other active cards: those cards can see themselves passed over while "
                     "it waits and tell it's a test. Leave out --by-name to aim at the owner.")
    if result.get("aim_not_confirmed"):
        lines.append(f"{result['aim_not_confirmed']} test(s) were queued but the coordinator "
                     "didn't confirm the aim (older coordinator?); they may go to any rig.")
    if result["unknown"]:
        lines.append(f"{result['unknown']} test(s) may or may not have been queued; they are "
                     "crossed off so they can't be sent twice.")
    if result["stopped"]:
        lines.append(f"Stopped: {result['stopped']}")
    if result["not_reached"]:
        lines.append(f"Not reached this run: {', '.join(result['not_reached'])}.")
    if not result["unchecked_leads"]:
        lines.append("Nothing to follow up: no rig that agreed with a caught rig is unchecked.")
    lines.append(f"{result['ready_left']} test(s) left in the pool."
                 + (" Nothing was sent (dry run)." if result["dry_run"] else ""))
    return "\n".join(lines)


# ---- command line -----------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.challenge_pool",
        description="Private pool of hidden tests, issued a few at a time (test-pool-v1)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("init", "create an empty pool file (owner-only, outside git)"),
                       ("add", "add tests from a JSON-lines file"),
                       ("make-demo", "add SHA-256 practice tests"),
                       ("status", "how many tests are ready and used (no answers shown)"),
                       ("stamp-model", ("record the model file pinned here as the one that "
                                        "made the answers of tests added before 0.5.96 "
                                        "(only if it did)")),
                       ("issue", "send tests to a coordinator as hidden tests"),
                       ("reclaim", ("put back tests that expired before any rig took them "
                                    f"({RECLAIM_RULE})")),
                       ("issue-leads", ("aim one test at each unchecked rig the vouch "
                                        "check lists (lead-tests-v1)"))):
        p = sub.add_parser(name, help=text)
        p.add_argument("--pool", type=Path, required=True, help="the private pool file")
        if name == "add":
            p.add_argument("--file", type=Path, required=True,
                           help='one JSON object per line: {"task_type", "payload", '
                                '"expected_result"} and optionally "answer_model_sha256" (the '
                                'model file the answer came from; must be the pinned one)')
        if name == "make-demo":
            p.add_argument("--count", type=int, required=True)
        if name == "status":
            p.add_argument("--json", action="store_true")
        if name == "issue":
            p.add_argument("--url", required=True,
                           help="coordinator: https://..., or http://127.0.0.1:8000 on this "
                                "machine")
            p.add_argument("--allow-plain-http", action="store_true",
                           help="allow http:// to another machine (a test lab you control); "
                                "the operator token and answers then travel unencrypted")
            p.add_argument("--count", type=int, required=True, help=f"1-{MAX_ISSUE}")
            p.add_argument("--task", choices=sorted(tasks.EXECUTORS))
            aim = p.add_mutually_exclusive_group()
            aim.add_argument("--worker", help="only this rig can take them")
            aim.add_argument("--owner",
                             help="a random active rig of this person (owner label); any "
                                  "of their rigs may take it, so none is passed over")
            aim.add_argument("--tier", choices=TIERS, help="a random active rig in this tier")
            p.add_argument("--ttl", type=int, default=None,
                           help="seconds, 10-3600; leave out to copy the deadline window of "
                                "recent normal work, so the window can't give tests away")
        if name == "reclaim":
            p.add_argument("--url", required=True,
                           help="coordinator: https://..., or http://127.0.0.1:8000 on this "
                                "machine")
            p.add_argument("--allow-plain-http", action="store_true",
                           help="allow http:// to another machine (a test lab you control); "
                                "anyone on the way then sees which jobs are tests")
            p.add_argument("--dry-run", action="store_true",
                           help="say what would be put back; change nothing")
        if name in ("issue", "issue-leads"):
            p.add_argument("--no-blend-check", action="store_true",
                           help="send tests even if they would stand out from recent normal "
                                "work (blend-check-v1 is on by default)")
        if name == "issue-leads":
            p.add_argument("--url", required=True,
                           help="coordinator: https://..., or http://127.0.0.1:8000 on this "
                                "machine")
            p.add_argument("--allow-plain-http", action="store_true",
                           help="allow http:// to another machine (a test lab you control); "
                                "the operator token and answers then travel unencrypted")
            p.add_argument("--task", choices=sorted(tasks.EXECUTORS),
                           help="test type to use (default: one the lead agreed on)")
            p.add_argument("--max", type=int, default=10, help=f"rigs per run, 1-{MAX_LEADS}")
            p.add_argument("--ttl", type=int, default=None,
                           help="seconds, 10-3600; leave out to copy the deadline window of "
                                "recent normal work, so the window can't give tests away")
            p.add_argument("--dry-run", action="store_true",
                           help="show who would get a test; send nothing")
            p.add_argument("--by-name", action="store_true",
                           help="aim at each lead rig by name even when its owner runs other "
                                "cards (those cards can then spot the test); default: aim at "
                                "the owner (lead-owner-v1)")
    args = parser.parse_args(argv)
    # `code-before-pool-v1` (0.5.192): before the pool, its lock or an answers file is
    # touched, and before `make-demo` computes answers with this code.
    refusal = code_files.pool_refusal(args.pool)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2

    try:
        if args.command == "init":
            init_pool(args.pool, time.time())
            print(f"Created {args.pool} (readable by you only). Keep it out of git and backups "
                  "other people can open: it holds the answers.")
            return 0
        if args.command == "status":
            status = pool_status(load_pool(args.pool))
            print(json.dumps(status, indent=2) if args.json else status_text(status))
            return 0
        if args.command == "stamp-model":
            with locked_pool(args.pool):  # `pool-lock-v1`: from reading to writing
                pool = load_pool(args.pool)
                stamped = stamp_model(pool)
                save_pool(args.pool, pool)
            print(f"Recorded the pinned model file for {stamped} test(s) ({ANSWER_MODEL_RULE}).")
            return 0
        if args.command in ("add", "make-demo"):
            if args.command == "add":
                items, source = read_jsonl(args.file), f"file:{args.file.name}"
            else:
                if not 1 <= args.count <= 1000:
                    raise PoolError("--count must be 1-1000")
                items, source = make_demo_tests(args.count), "make-demo"
            with locked_pool(args.pool):  # `pool-lock-v1`: from reading to writing
                pool = load_pool(args.pool)
                added, skipped = add_tests(pool, items, source, time.time())
                save_pool(args.pool, pool)
            print(f"Added {added} test(s); {len(pool['entries'])} ready in the pool.")
            for line in skipped:
                print(f"  skipped {line}")
            if args.command == "add" and added:
                print(f"The pool has its own copy now; delete {args.file} if nobody else "
                      "should see those answers.")
            return 0 if not skipped else 1
        if args.command == "reclaim":
            # No operator token: it reads public job pages only. The job ids still say
            # which jobs were tests, so the same URL rule as `issue` applies.
            try:
                check_operator_url(args.url, args.allow_plain_http)
            except ValueError as exc:
                raise PoolError(str(exc)) from None
            with OperatorClient(args.url, allow_plain_http=args.allow_plain_http) as client:
                back = reclaim_tests(args.pool, client, dry_run=args.dry_run)
            print(reclaim_text(back))
            return 0 if not back["stopped"] else 1
        # issue / issue-leads
        if args.ttl is not None and not 10 <= args.ttl <= 3600:
            raise PoolError("--ttl must be 10-3600 seconds")
        token = os.getenv("OPERATOR_TOKEN") or ""
        if not token:
            print("Refusing: set OPERATOR_TOKEN in the environment (not on the command line).",
                  file=sys.stderr)
            return 2
        try:
            check_operator_url(args.url, args.allow_plain_http)
        except ValueError as exc:
            raise PoolError(str(exc)) from None
        if args.command == "issue-leads":
            with OperatorClient(args.url, allow_plain_http=args.allow_plain_http) as client:
                leads = issue_to_leads(args.pool, client, token, task_type=args.task,
                                       max_leads=args.max, ttl_seconds=args.ttl,
                                       dry_run=args.dry_run,
                                       blend_check=not args.no_blend_check,
                                       by_name=args.by_name)
            print(leads_text(leads))
            clean = not (leads["stopped"] or leads["unknown"] or leads["skipped"]
                         or leads["not_reached"])
            return 0 if clean else 1
        with OperatorClient(args.url, allow_plain_http=args.allow_plain_http) as client:
            result = issue_tests(args.pool, client, token, args.count, task_type=args.task,
                                 target_worker=args.worker, target_tier=args.tier,
                                 target_owner=args.owner,
                                 ttl_seconds=args.ttl, blend_check=not args.no_blend_check)
        print(issue_text(result))
        return 0 if not result["stopped"] and not result["unknown"] else 1
    except (PoolError, pool_lock.PoolBusy, secret_file.UnsafeFileError) as exc:
        print(f"Refusing: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
