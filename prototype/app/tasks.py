"""Task executor interface, independent of any GPU backend.

Every job type plugs in by implementing `TaskExecutor`:
  - validate(payload)  -> parsed spec, or raise TaskError   (coordinator, at job creation)
  - available()        -> (bool, reason)                    (worker, before advertising it)
  - execute(payload)   -> result string                     (worker)
  - verify(payload, result) -> Verdict                      (coordinator, at submission)
  - results_agree(a, b) -> bool                             (coordinator, Phase 4 audits;
                                                             the rule named `agree_rule`,
                                                             `agree-rule-v1`)
  - model_sha256(payload) -> pinned model hash or None      (both: goes into the signed job
                                                             and is echoed in the receipt)
  - recognisable_text(payload) -> the part a rig would remember (coordinator, hidden-test
                                  reuse check; see `input_fingerprint`)
  - standard_form(payload) -> the payload as the coordinator stores and signs it
                              (`payload-form-v1`, coordinator, at job creation)
  - visible_settings(payload) -> settings a rig can read off the payload (coordinator,
                                 operator health; `test-settings-v1`)
  - visible_measures(payload) -> lengths a rig can read off the input itself (coordinator,
                                 operator health; `test-length-v1`)

`Verdict.confidence` is explicit about how much a check proves:
  "exact"          the coordinator recomputed / fully checked the answer
  "schema-only"    the result is well-formed, but correctness is NOT proven; it needs an
                   audit (independent re-run) before it should count for anything real
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import gpu_files, llm_runner, model_registry, run_files, tmp_dir


class TaskError(ValueError):
    """The payload is invalid for this task type."""


@dataclass(frozen=True)
class Verdict:
    ok: bool
    method: str
    confidence: str  # "exact" | "schema-only"
    reason: str = ""

    @property
    def needs_audit(self) -> bool:
        return self.confidence != "exact"


class TaskExecutor:
    task_type: str = ""

    def validate(self, payload: str) -> Any:
        raise NotImplementedError

    def available(self) -> tuple[bool, str]:
        return True, "ok"

    def execute(self, payload: str) -> str:
        raise NotImplementedError

    def verify(self, payload: str, result: str) -> Verdict:
        raise NotImplementedError

    # `agree-rule-v1`: the name of this task's tolerance rule, a key of AGREE_RULES. The
    # coordinator writes it next to every comparison it makes (audit, tie-breaker, hidden
    # test), so a held case can always say which rule judged it.
    agree_rule: str = "byte-exact-v1"

    def results_agree(self, a: str, b: str) -> bool:
        """Tolerance rule for comparing two independent runs: the rule `agree_rule` names."""
        return AGREE_RULES[self.agree_rule](a, b)

    def model_sha256(self, payload: str) -> str | None:
        """sha256 of the pinned model file this payload needs, or None for tasks that use
        no model. Read from *this machine's* registry, so coordinator and worker can compare."""
        return None

    def recognisable_text(self, payload: str) -> str:
        """The part of the input a rig would recognise if it saw it again. Default: all of
        it. Never raises: it is also used on old rows whose payload may not validate today."""
        return payload

    def standard_form(self, payload: str) -> str:
        """`payload-form-v1`: the payload written the one way the coordinator stores and
        signs it, so the way a submitter's tool happened to write it (spacing, key order,
        escapes, settings left out) can't tell rigs which jobs came from whom. Called after
        `validate`; raises TaskError like it. Default: unchanged, for tasks whose payload
        text *is* the input (demo:sha256 hashes it byte for byte)."""
        return payload

    def visible_settings(self, payload: str) -> dict[str, Any]:
        """`test-settings-v1`: the settings a rig can read off this payload besides the
        input itself (name -> str or int). Never raises; old or broken rows give {}."""
        return {}

    def visible_measures(self, payload: str) -> dict[str, int]:
        """`test-length-v1`: lengths a rig can read off the job's input itself (name -> int),
        which no standard form can hide without changing the question. Never raises; old or
        broken rows, and tasks with nothing to measure, give {}."""
        return {}

    def run_limit_seconds(self, payload: str) -> int:
        """`lease-fit-v1`: the longest an honest worker may spend on this job after claiming
        it (checking files, running, stopping the program), not counting the network.
        0 means the task is near-instant and the plain LEASE_SECONDS lease is enough.
        Never raises: it is also used when a stored job is handed out."""
        return 0


# `lease-fit-v1`: a lease must outlast the job's own time limit. Before this, every lease was
# LEASE_SECONDS (default 60) while an `llm:generate` job may run for up to 300 s, so an honest
# run that took longer than the lease was thrown away, counted against the rig as a lease
# timeout, and after MAX_ATTEMPTS rigs the job failed.
LEASE_RULE = "lease-fit-v1"
LEASE_GRACE_SECONDS = 30            # claim reply, signature check, submit and one retry
MODEL_CHECK_SECONDS_PER_GIB = 30    # worker re-hashes the model file (~34 MB/s, a slow disk)


def lease_needed(task_type: str, payload: str) -> int:
    """Seconds a lease on this job must last: the task's run limit plus LEASE_GRACE_SECONDS,
    or 0 for near-instant tasks (and unknown types). The coordinator leases for
    max(LEASE_SECONDS, this), and refuses a new job whose ttl_seconds is shorter."""
    executor = EXECUTORS.get(task_type)
    limit = executor.run_limit_seconds(payload) if executor is not None else 0
    return limit + LEASE_GRACE_SECONDS if limit > 0 else 0


def _sha(value: str) -> str:
    # "surrogatepass" changes nothing for real text; it only keeps a lone surrogate (which
    # `llm-payload-v2` refuses in new jobs) from raising inside the fingerprint, which is
    # documented as never raising.
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


class Sha256Task(TaskExecutor):
    """Deterministic CPU fixture used by tests and the demo. Not useful work."""
    task_type = "demo:sha256"

    def validate(self, payload: str) -> str:
        if not payload:
            raise TaskError("payload must not be empty")
        return payload

    def execute(self, payload: str) -> str:
        return _sha(payload)

    def verify(self, payload: str, result: str) -> Verdict:
        ok = result == _sha(payload)
        return Verdict(ok, "deterministic-recompute", "exact", "" if ok else "wrong answer")


PAYLOAD_RULE = "llm-payload-v2"

# `payload-form-v1` (code audit, thirty-fifth pass, threat model #11): a job's payload
# reaches every rig exactly as the coordinator signed it. It used to be signed exactly as
# the job's creator wrote it, so the creator's tool showed through: Python's json.dumps
# writes `{"model_id": "m", "prompt": ...}` with spaces and `\u00e9` escapes, `jq -c` and
# JavaScript write it compact with raw letters, a hand-written file may leave `timeout_s`
# out or put the keys in another order. Hidden tests come from the operator's private
# pool, normal work from submitters' scripts, so the form alone picked out every test
# (shown before the fix: 40 of 40 guessed right). Now every new `llm:generate` payload is
# rewritten before it is signed: all five keys in PAYLOAD_KEYS order, defaults filled in,
# no spaces, letters written as themselves (only quotes, backslashes and control
# characters escaped, the way JSON requires).
PAYLOAD_FORM_RULE = "payload-form-v1"

# `test-settings-v1`: what the standard form can't hide. Seed, max_tokens, timeout and model
# change the answer, so the coordinator can't copy them from normal work the way it copies
# a deadline window (`test-window-v1`). Operator health warns instead when an open hidden
# test uses a value normal work never does, for a setting normal work keeps to a few values.
TEST_SETTINGS_RULE = "test-settings-v1"

# `test-range-v1` (code audit, thirty-seventh pass): what `test-settings-v1` can't see. When
# normal work spreads a number setting out (a random seed for every job), every value is
# new, so "a value normal work never uses" says nothing; but a test whose seed is picked from
# another range (normal 1-1000, tests 5000+) still stands out to a rig that has seen enough
# normal jobs (shown before the fix: 10 of 10 tests spotted, no normal job flagged, no
# warning). Operator health now also warns when an open test's number setting lies well
# outside the range normal work spreads it over: more than RANGE_GAPS average gaps past the
# lowest or highest of at least RANGE_MIN_WORK normal values. With 20 normal jobs a value
# drawn the way normal work draws it is flagged about 0.6% of the time; with 200, 0.07%.
TEST_RANGE_RULE = "test-range-v1"
RANGE_MIN_WORK = 20
RANGE_GAPS = 3


def outside_work_range(work_values: list[int], value: int) -> bool:
    """`test-range-v1`: True when `value` lies more than RANGE_GAPS average gaps below the
    lowest or above the highest of `work_values`. Only for settings normal work spreads out
    (fewer than two jobs per value on average; the others are `test-settings-v1`'s) and only
    with at least RANGE_MIN_WORK values to compare. Never raises."""
    n = len(work_values)
    if n < RANGE_MIN_WORK or 2 * len(set(work_values)) <= n:
        return False
    lo, hi = min(work_values), max(work_values)
    gap = (hi - lo) / (n - 1)
    return value < lo - RANGE_GAPS * gap or value > hi + RANGE_GAPS * gap


# `test-grid-v1` (code audit, fiftieth pass): what `test-range-v1` left open. A submitter's
# script that draws `2 * randint(...)`, or rounds max_tokens to a multiple of 8 or a timeout
# to 5 seconds, puts every normal value on one grid; a hand-written test inside the range
# but off that grid (an odd seed among even ones) still stands out to a rig that has seen
# enough normal jobs (shown before the fix: 10 of 10 tests spotted, no normal job flagged,
# no warning). The grid's step is the largest whole number that divides the distance
# between every pair of normal values, so it also finds grids that don't start at 0 (odd
# seeds only: step 2). Operator health now warns when an open test's value is off a step
# of 2 or more that at least RANGE_MIN_WORK spread-out normal values share. Random normal
# values almost never share one (20 random seeds all even or all odd: about 1 in 500,000),
# so a test drawn the way normal work draws its values is practically never flagged.
TEST_GRID_RULE = "test-grid-v1"


def work_step(work_values: list[int]) -> int:
    """`test-grid-v1`: the largest whole number dividing the distance between every pair of
    `work_values` (1: no grid), or 0 when there are fewer than two different values."""
    if not work_values:
        return 0
    lo = min(work_values)
    step = 0
    for v in work_values:
        step = math.gcd(step, v - lo)
    return step


def off_work_grid(work_values: list[int], value: int) -> bool:
    """`test-grid-v1`: True when every one of `work_values` sits on one step of 2 or more
    (`work_step`) and `value` doesn't. Same conditions as `outside_work_range`: only for
    settings normal work spreads out and with at least RANGE_MIN_WORK values. Never raises."""
    n = len(work_values)
    if n < RANGE_MIN_WORK or 2 * len(set(work_values)) <= n:
        return False
    step = work_step(work_values)
    return step >= 2 and (value - min(work_values)) % step != 0


# `test-length-v1` (code audit, thirty-eighth pass): what neither the standard form nor the
# settings warnings can hide: the question itself reaches the rig as typed, so its length is
# on show. Normal questions are often one short line; a hand-written test pool easily runs to
# a paragraph (shown before the fix: 30 normal questions of 20-90 characters and 10 tests of
# 300-600, a rig splitting the lengths it saw at the biggest gap picked out 10 of 10 tests,
# no normal job flagged, no warning). Operator health now warns when an open test's question
# length (characters, lines) lies more than RANGE_GAPS average gaps outside the lengths the
# newest normal jobs use. The gap is measured between the *different* lengths seen: lengths
# repeat a lot (200 questions of 20-90 characters use each length about three times), and
# counting repeats would shrink the gap until a 91-character test looked odd. One length only
# (every normal question on one line) is the narrowest range: any other value stands out.
TEST_LENGTH_RULE = "test-length-v1"


def unlike_work_length(work_values: list[int], value: int) -> bool:
    """`test-length-v1`: True when `value` lies more than RANGE_GAPS average gaps below the
    lowest or above the highest of `work_values`, the gap being the average step between the
    different values seen; with a single different value, True for anything else. Needs at
    least RANGE_MIN_WORK values. Never raises."""
    if len(work_values) < RANGE_MIN_WORK:
        return False
    seen = sorted(set(work_values))
    if len(seen) == 1:
        return value != seen[0]
    lo, hi = seen[0], seen[-1]
    gap = (hi - lo) / (len(seen) - 1)
    return value < lo - RANGE_GAPS * gap or value > hi + RANGE_GAPS * gap


# `test-frame-v1` (code audit, fifty-first pass): what the length warning can't see. The
# question reaches the rig as typed, and a submitter's script wraps every question the same
# way: the same opening ("Answer in one short line: "), the same ending ("?" or "\nAnswer:"),
# plain ASCII only, no digits. A test written by hand that leaves the wrapper out stands out
# to a rig that has seen enough normal jobs, however long it is (shown before the fix: 30
# templated normal questions and 10 tests without the opening, "no opening = test" picked
# out 10 of 10, no normal job flagged, no warning). Operator health now warns when every one
# of at least RANGE_MIN_WORK newest normal questions shares an opening or an ending and an
# open test doesn't, or when they all agree on a yes/no trait (TEXT_TRAITS) and the test
# doesn't. Normal questions that vary there (half with digits, endings of all kinds) give
# no frame, so nothing is compared.
TEST_FRAME_RULE = "test-frame-v1"
TEXT_TRAITS: dict[str, Callable[[str], bool]] = {
    # Any letter or sign outside plain ASCII (accents, other alphabets, emoji, curly quotes).
    "text_non_ascii": lambda text: any(ord(c) > 127 for c in text),
    "text_digits": lambda text: any(c.isdigit() for c in text),
    # Starts or ends with a space, tab or line break.
    "text_outer_space": lambda text: text != text.strip(),
}


def work_frame(texts: list[str]) -> dict[str, Any]:
    """`test-frame-v1`: what every one of `texts` (normal questions) shares: `start` (the
    longest opening all of them have), `end` (the longest ending) and `traits` (each
    TEXT_TRAITS name all of them agree on -> that value). {} with fewer than RANGE_MIN_WORK
    texts. Never raises."""
    if len(texts) < RANGE_MIN_WORK:
        return {}
    traits = {}
    for name, has in TEXT_TRAITS.items():
        values = {has(text) for text in texts}
        if len(values) == 1:
            traits[name] = values.pop()
    return {"start": os.path.commonprefix(texts),
            "end": os.path.commonprefix([text[::-1] for text in texts])[::-1],
            "traits": traits}


def unlike_work_frame(frame: dict[str, Any], text: str) -> set[str]:
    """`test-frame-v1`: names of what `text` (one hidden test's question) doesn't share
    with every normal question in `frame` (`work_frame`): `text_start`, `text_end`, or a
    TEXT_TRAITS name. Empty when it fits, or when `frame` is {}. Names only, never text."""
    if not frame:
        return set()
    odd = set()
    if frame["start"] and not text.startswith(frame["start"]):
        odd.add("text_start")
    if frame["end"] and not text.endswith(frame["end"]):
        odd.add("text_end")
    for name, value in frame["traits"].items():
        if TEXT_TRAITS[name](text) != value:
            odd.add(name)
    return odd


# `blend-check-v1` (code audit, thirty-ninth pass): the three warnings above only fire once a
# test is already queued, i.e. once rigs can already see it; and the pool tool sent tests
# without asking, so a test that stood out went out anyway (shown before the fix: a
# paragraph-long test among one-line normal questions was queued, and only then did health
# warn). `POST /v1/challenges` with `blend_check: true` now runs the same checks first and
# refuses (409, nothing queued) a test that would stand out; `challenge_pool issue` asks
# for it by default and keeps such tests in the pool for later.
BLEND_CHECK_RULE = "blend-check-v1"
BLEND_CHECK_STANDS_OUT = "this hidden test would stand out"

# `answer-model-v1` (0.5.96): a hidden test's known answer comes from one model *file*.
# After `model_registry pin --replace` (same model id, another file), the pool tool still
# sent answers made with the old file, the coordinator signed the test with the new file's
# hash, and an honest rig running the new file failed it and got a strike (shown in-process
# before the fix). The pool now records the file each answer came from and sends it as
# `answer_model_sha256`; the coordinator refuses (409, nothing queued) one that isn't the
# file pinned now, and operator health counts open jobs carrying another model hash.
ANSWER_MODEL_RULE = "answer-model-v1"
ANSWER_MODEL_STALE = "its answer was made with another model file"

# `aim-fit-v1` (0.5.99, code audit, forty-fifth pass): since `rig-fit-v1` (0.5.98) a rig is
# only handed work it said it can run, but an *aimed* hidden test was still queued when none
# of the rigs it was aimed at could run it (shown before the fix, in-process with the real
# pool tool: an AI test aimed at a rig without llama-cli was reported "Issued 1", waited
# unseen until its deadline and expired; the pool had crossed it off, so one real model
# answer was lost and the operator believed that rig had been tested). `POST /v1/challenges`
# now refuses (409, nothing queued) an aimed test that none of its rigs can run, by task
# type or by the model files they last reported; the pool tool puts it back and tries
# another task type. A rig whose files aren't known yet still counts as able.
AIM_FIT_RULE = "aim-fit-v1"
AIM_FIT_NONE = "none of the rigs this test is aimed at can run it"


class _RepeatedKey(ValueError):
    pass


def _no_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`json.loads` hook: a key written twice is refused. Python keeps the last copy, other
    readers may keep the first, so `{"prompt": "a", "prompt": "b"}` could be one question
    to the coordinator and another to whoever reads the job (same rule as `json_file`)."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _RepeatedKey(_short(key))
        out[key] = value
    return out


def _short(text: str, limit: int = 40) -> str:
    """A key named in an error message: printable ASCII only, cut to `limit`. The message
    goes back to the submitter and into the operator's logs."""
    clean = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)
    return clean if len(clean) <= limit else clean[:limit] + "..."


def is_text(value: str) -> bool:
    """True if `value` can be written as UTF-8: no lone surrogates (U+D800-U+DFFF), which
    JSON escapes can produce but no file, database or socket text can hold."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class InferenceSpec:
    model_id: str
    prompt: str
    max_tokens: int
    seed: int
    timeout_s: int


class LlmGenerateTask(TaskExecutor):
    """Small text generation on a pinned GGUF model via llama.cpp.

    Payload (JSON): {"model_id", "prompt", "max_tokens" (1-256), "seed", "timeout_s" (5-300)},
    no other keys, each at most once, prompt valid text (`llm-payload-v2`).
    Greedy decoding (temperature 0) with a fixed seed, so honest re-runs on the same
    model + runtime should usually match; Phase 4 audits will rely on that.
    Worker config: LLAMA_CLI (path to llama-cli binary) and MODEL_DIR (folder of model files);
    LLM_VK_DEVICE, LLM_GPU_LAYERS and LLM_THREADS (see app/llm_runner.py).
    """
    task_type = "llm:generate"
    MAX_OUTPUT_CHARS = 4000
    MIN_TIMEOUT_S, DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S = 5, 60, 300
    DEFAULT_MAX_TOKENS, DEFAULT_SEED = 64, 0

    def __init__(self, registry: dict[str, model_registry.ModelEntry] | None = None):
        self._registry = registry

    @property
    def registry(self) -> dict[str, model_registry.ModelEntry]:
        if self._registry is not None:
            return self._registry
        try:
            return model_registry.load()
        except model_registry.RegistryError as exc:
            # A damaged registry refuses jobs with a reason instead of crashing (model-fetch-v1).
            raise TaskError(f"model registry refused: {exc}") from None

    # `llm-payload-v2`: the only keys a payload may have. Anything else used to be ignored
    # without a word, so a typo (`"max_token": 200`) or a setting this task doesn't have
    # (`"temperature": 0.8`) ran with the defaults while the job looked like it asked for more.
    PAYLOAD_KEYS = ("model_id", "prompt", "max_tokens", "seed", "timeout_s")

    def validate(self, payload: str) -> InferenceSpec:
        """Parse and check a payload (`llm-payload-v2`). Raises only TaskError, whatever the
        payload: the worker runs this first, so anything else here would stop the worker."""
        try:
            data = json.loads(payload, object_pairs_hook=_no_repeated_keys)
        except _RepeatedKey as exc:
            raise TaskError(f"payload has the key {exc.args[0]!r} twice") from None
        except (ValueError, TypeError, RecursionError):
            # JSONDecodeError is a ValueError; so is a 5,000-digit number. RecursionError: a
            # payload nested thousands of brackets deep.
            raise TaskError("payload must be JSON") from None
        if not isinstance(data, dict):
            raise TaskError("payload must be a JSON object")
        unknown = sorted(set(data) - set(self.PAYLOAD_KEYS))
        if unknown:
            raise TaskError(f"payload has unknown key {_short(unknown[0])!r} "
                            f"(allowed: {', '.join(self.PAYLOAD_KEYS)})")
        model_id = data.get("model_id")
        entry = self.registry.get(model_id) if isinstance(model_id, str) else None
        if entry is None:
            raise TaskError("unknown model_id (must be listed in models/registry.json)")
        if not entry.pinned:
            raise TaskError(f"model {model_id} is not pinned; run model_registry pin first")
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 2000:
            raise TaskError("prompt must be 1-2000 characters")
        if not is_text(prompt):
            # JSON's "\ud800" escape decodes to half of a character pair, which can't be
            # written as UTF-8. The coordinator used to accept it and sign the job, and every
            # worker that took it crashed writing the prompt file (UnicodeEncodeError).
            raise TaskError("prompt must be valid text (it has half of a character pair, "
                            "a \\ud800-\\udfff escape on its own)")
        max_tokens = data.get("max_tokens", self.DEFAULT_MAX_TOKENS)
        seed = data.get("seed", self.DEFAULT_SEED)
        timeout_s = data.get("timeout_s", self.DEFAULT_TIMEOUT_S)
        for name, value, low, high in (("max_tokens", max_tokens, 1, 256), ("seed", seed, 0, 2**31 - 1),
                                       ("timeout_s", timeout_s, self.MIN_TIMEOUT_S,
                                        self.MAX_TIMEOUT_S)):
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise TaskError(f"{name} must be an integer between {low} and {high}")
        return InferenceSpec(model_id, prompt, max_tokens, seed, timeout_s)

    def model_sha256(self, payload: str) -> str | None:
        spec = self.validate(payload)  # raises TaskError if the model isn't pinned here
        return self.registry[spec.model_id].sha256

    def standard_form(self, payload: str) -> str:
        """`payload-form-v1`: every key, in PAYLOAD_KEYS order, defaults filled in, compact,
        letters as themselves. Same meaning as the payload it came from: `validate` of the
        result gives the same InferenceSpec (the prompt is kept character for character)."""
        spec = self.validate(payload)
        return json.dumps({"model_id": spec.model_id, "prompt": spec.prompt,
                           "max_tokens": spec.max_tokens, "seed": spec.seed,
                           "timeout_s": spec.timeout_s},
                          ensure_ascii=False, separators=(",", ":"))

    def visible_settings(self, payload: str) -> dict[str, Any]:
        """`test-settings-v1`: model_id, max_tokens, seed and timeout_s as a rig would run
        them (defaults filled in). Parsed without the model registry; never raises."""
        try:
            data = json.loads(payload)
        except (ValueError, TypeError, RecursionError):
            return {}
        if not isinstance(data, dict):
            return {}
        found = {"model_id": data.get("model_id"),
                 "max_tokens": data.get("max_tokens", self.DEFAULT_MAX_TOKENS),
                 "seed": data.get("seed", self.DEFAULT_SEED),
                 "timeout_s": data.get("timeout_s", self.DEFAULT_TIMEOUT_S)}
        return {k: v for k, v in found.items()
                if isinstance(v, (str, int)) and not isinstance(v, bool)}

    def visible_measures(self, payload: str) -> dict[str, int]:
        """`test-length-v1`: the prompt's length in characters (as Python counts them: one
        per code point, the way a rig's JSON reader hands it over) and its number of lines
        (line breaks + 1). Parsed without the model registry; never raises."""
        try:
            data = json.loads(payload)
        except (ValueError, TypeError, RecursionError):
            return {}
        prompt = data.get("prompt") if isinstance(data, dict) else None
        if not isinstance(prompt, str):
            return {}
        return {"prompt_chars": len(prompt), "prompt_lines": prompt.count("\n") + 1}

    def recognisable_text(self, payload: str) -> str:
        """Only the prompt: the same question with another seed, max_tokens, timeout or
        model is still the same question to a rig that has answered it before. Parsed
        without the model registry, so it works on any stored payload."""
        try:
            data = json.loads(payload)
        except (ValueError, TypeError, RecursionError):
            return payload
        prompt = data.get("prompt") if isinstance(data, dict) else None
        return prompt if isinstance(prompt, str) else payload

    def run_limit_seconds(self, payload: str) -> int:
        """`lease-fit-v1`: the job's own `timeout_s` (llama-cli is stopped after it) plus time
        for the worker to re-hash the pinned model file before running it
        (MODEL_CHECK_SECONDS_PER_GIB of its pinned size, rounded up). A payload that doesn't
        parse gets the longest timeout, so a doubt makes the lease longer, never shorter."""
        try:
            data = json.loads(payload)
        except (ValueError, TypeError, RecursionError):
            data = None
        if not isinstance(data, dict):
            return self.MAX_TIMEOUT_S
        timeout_s = data.get("timeout_s", self.DEFAULT_TIMEOUT_S)
        if not isinstance(timeout_s, int) or isinstance(timeout_s, bool) \
                or not self.MIN_TIMEOUT_S <= timeout_s <= self.MAX_TIMEOUT_S:
            timeout_s = self.MAX_TIMEOUT_S
        size = 0
        model_id = data.get("model_id")
        if isinstance(model_id, str):
            try:
                entry = self.registry.get(model_id)
            except TaskError:  # a damaged registry: the job can't run anyway
                entry = None
            size = (entry.size_bytes or 0) if entry is not None else 0
        check = -(-size * MODEL_CHECK_SECONDS_PER_GIB // 2**30)  # ceiling division
        return timeout_s + check

    # `run-paths-v1` (code audit eighty-ninth pass): both paths are made full paths from the
    # worker's own folder, *without* following links (`run-link-v1` keeps the written name).
    # llama-cli runs inside a private temporary folder, so before 0.5.163 a relative
    # `MODEL_DIR=./models` (the documented setting) or `LLAMA_CLI=bin/llama-cli` pointed at
    # nothing there and every AI job failed; and a bare `LLAMA_CLI=llama-cli` was checked in
    # the worker's folder but then looked up on PATH, so the file checked by `run_files` was not
    # always the file that ran. Now the checked, hashed and run file is the same full path.
    def _binary(self) -> str | None:
        configured = os.getenv("LLAMA_CLI")
        found = configured if configured and Path(configured).is_file() else shutil.which("llama-cli")
        return os.path.abspath(found) if found else None

    def _model_path(self, entry: model_registry.ModelEntry) -> Path:
        return Path(os.path.abspath(Path(os.getenv("MODEL_DIR", "./models")) / entry.file_name))

    def available(self) -> tuple[bool, str]:
        if not self._binary():
            return False, "llama-cli not found (set LLAMA_CLI)"
        try:
            llm_runner.config_from_env()
        except llm_runner.RunError as exc:
            return False, str(exc)
        try:
            pinned = [m for m in self.registry.values() if m.pinned]
        except TaskError as exc:
            return False, str(exc)
        if not pinned:
            return False, "no pinned models in the registry"
        present = [m for m in pinned if self._model_path(m).is_file()]
        if not present:
            return False, "no pinned model files in MODEL_DIR"
        # `run-files-v1`: a program or model file other accounts can change is not offered.
        binary = self._binary()
        safe = [m for m in present if not run_files.check(binary, self._model_path(m))]
        if not safe:
            first = present[0]
            return False, run_files.reason(run_files.check(binary, self._model_path(first)))
        # `tmp-dir-v1`: every prompt goes through a private folder in the temporary folder;
        # if other accounts could swap files there, no AI job is offered.
        found = tmp_dir.problems()
        if found:
            return False, tmp_dir.reason(found)
        # `gpu-files-v1`: the GPU driver files and shader cache llama-cli would load must be
        # ones no other account can change (checked on the settings llama-cli actually gets).
        try:
            found = gpu_files.problems(llm_runner.child_env(llm_runner.config_from_env()))
        except llm_runner.RunError as exc:  # checked above; kept so a race can't crash this
            return False, str(exc)
        if found:
            return False, gpu_files.reason(found)
        return True, f"{len(safe)} model(s) ready"

    def execute(self, payload: str) -> str:
        """Run the job through `llm_runner` (rule `llm-run-v1`): prompt in a private file,
        a short allow-list environment, one card via LLM_VK_DEVICE, fixed context size,
        bounded output and time. Raises TaskError with a reason that never holds the prompt."""
        spec = self.validate(payload)
        entry = self.registry[spec.model_id]
        path = self._model_path(entry)
        binary = self._binary()
        # `run-files-v1`: checked before the hash and before every run, so a file another
        # account could change (or swap in the gap after the hash) is never run.
        found = run_files.check(binary, path) if binary and path.exists() else []
        if found:
            raise TaskError(run_files.reason(found))
        ok, why = model_registry.verify_file(entry, path)
        if not ok:
            raise TaskError(why)
        if not binary:
            raise TaskError("llama-cli not available")
        try:
            config = llm_runner.config_from_env()
            out = llm_runner.run(binary, path, spec.prompt, max_tokens=spec.max_tokens,
                                 seed=spec.seed, timeout_s=spec.timeout_s, config=config)
        except llm_runner.RunError as exc:
            raise TaskError(str(exc)) from None
        return out.strip()[: self.MAX_OUTPUT_CHARS]

    def verify(self, payload: str, result: str) -> Verdict:
        if not result.strip():
            return Verdict(False, "schema-check", "schema-only", "empty output")
        if len(result) > self.MAX_OUTPUT_CHARS:
            return Verdict(False, "schema-check", "schema-only", "output too long")
        # Well-formed, but this does NOT prove the model ran. Phase 4 re-run audits do that.
        return Verdict(True, "schema-check", "schema-only")

    # Greedy decoding with a fixed seed should repeat token-for-token, but runtimes can
    # differ in spacing/newlines. Tolerance: equal after collapsing whitespace. Any other
    # difference (a single word or letter case) is a disagreement. A guess until
    # `python -m app.repeat_check` has measured the real cards (threat model #13).
    agree_rule = "collapse-whitespace-v1"


# `agree-rule-v1`: every tolerance rule a task has ever used, by name. A name always means the
# same comparison: to change how answers are compared, add a rule with a new name and point
# the task at it, never edit one in place. Then a comparison recorded under an old name can
# still be re-run exactly, and the review queue can say "this case was judged under a rule
# that has since changed" instead of silently re-judging it under today's rule.
# `tests/test_agree_rule.py` pins each rule's answers on fixed pairs, so an in-place edit fails.
AGREE_RULES: dict[str, Callable[[str, str], bool]] = {
    "byte-exact-v1": lambda a, b: a == b,
    "collapse-whitespace-v1": lambda a, b: " ".join(a.split()) == " ".join(b.split()),
}
AGREE_RULE_TEXT: dict[str, str] = {
    "byte-exact-v1": "byte for byte",
    "collapse-whitespace-v1": "equal after collapsing whitespace",
}


def agree_by_rule(rule: str | None, a: str, b: str) -> bool | None:
    """Compare two answers under the rule called `rule`; None when this build doesn't know
    that rule (or none was recorded), so the caller can say so instead of guessing."""
    compare = AGREE_RULES.get(rule) if rule else None
    return None if compare is None else compare(a, b)


EXECUTORS: dict[str, TaskExecutor] = {t.task_type: t for t in (Sha256Task(), LlmGenerateTask())}


def agree_rules_in_force() -> dict[str, str]:
    """`live-rule-v1`: each task type's tolerance rule name, sorted by task type. Read from
    the executors every time, so `GET /v1/ledger` always says what this build applies."""
    return {name: EXECUTORS[name].agree_rule for name in sorted(EXECUTORS)}


# Input fingerprint (`input-fingerprint-v1`/`-v2`, threat model #11). Used to tell whether a new
# hidden test is a near copy of one the rigs have already seen as a test. Two inputs get the
# same fingerprint when their recognisable text differs only in letter case, spacing,
# punctuation or symbols, invisible characters, or Unicode look-alike forms that NFKC folds
# (full-width letters, ligatures). It is deliberately broad: refusing a test that merely
# looks like an old one costs the operator a rewrite, while letting a recognisable one
# through tells a cheating rig which job to answer honestly. It does not catch rewording
# ("Name a ship" vs "Give a ship's name").
# `input-fingerprint-v2` (0.5.103): also folds letters from other alphabets that look like
# Latin ones (Cyrillic small a U+0430 for "a", Greek capital omicron for "O", Latin dotless
# i for "i") to that Latin letter. Before, "SECRET-CHALLENGE-name-a-ship" with two Cyrillic
# a's in it was a "new" input although it reads as the revealed test. The fold runs *after*
# case folding, so every letter folds the same way in capitals and small letters, and a
# Greek or Russian question still matches itself in capitals. Latin letters are never
# folded into each other and digits stay digits (corn/com, lid/iid, 10/lO are different
# questions), and accented letters are other letters (n with tilde is not n). v1 is kept
# only to compare with old pool records, which store a fingerprint without its input.
FINGERPRINT_RULE = "input-fingerprint-v2"
FINGERPRINT_RULES = ("input-fingerprint-v1", FINGERPRINT_RULE)

# Small (case-folded, NFKC) letters of other alphabets -> the Latin letter they look like.
# Where a letter's capital and small forms look like different Latin letters (Greek nu:
# N and v; Cyrillic en: H and a small-caps H), the capital wins, because capitals of these
# alphabets are exact twins of Latin capitals. Only clear look-alikes are listed; any other
# letter is compared as it is.
LOOKALIKE_LETTERS: dict[str, str] = {
    # Cyrillic
    "\u0430": "a", "\u0432": "b", "\u0441": "c", "\u0501": "d", "\u0435": "e",
    "\u04bb": "h", "\u043d": "h", "\u0456": "i", "\u0458": "j", "\u043a": "k",
    "\u04cf": "l", "\u043c": "m", "\u043e": "o", "\u0440": "p", "\u051b": "q",
    "\u0455": "s", "\u0442": "t", "\u0443": "y", "\u051d": "w", "\u0445": "x",
    "\u0475": "v",
    # Greek
    "\u03b1": "a", "\u03b2": "b", "\u03b5": "e", "\u03b7": "h",
    "\u03b9": "i", "\u03f3": "j", "\u03ba": "k", "\u03bc": "m", "\u03bd": "n",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t", "\u03c5": "y", "\u03c7": "x",
    "\u03b6": "z",
    # Latin letters outside ASCII that are drawn like an ASCII one
    "\u0131": "i", "\u0237": "j", "\u0251": "a", "\u0261": "g", "\u0269": "i",
    "\u028b": "v",
    # Armenian
    "\u0585": "o", "\u057d": "u", "\u0570": "h", "\u0578": "n", "\u0566": "q",
}
_LOOKALIKE_TABLE = str.maketrans(LOOKALIKE_LETTERS)


def normalise_text(text: str, rule: str = FINGERPRINT_RULE) -> str:
    """Letters and digits only, after NFKC and case folding (and, from v2, look-alike
    letters of other alphabets as their Latin twin). Spaces go too, so "2+2", "2 + 2" and
    "don't"/"dont" fold together; zero-width and other invisible characters are not
    letters, so they can't split a word into a "new" input."""
    if rule not in FINGERPRINT_RULES:
        raise ValueError(f"unknown fingerprint rule {rule!r}")
    folded = unicodedata.normalize("NFKC", text).casefold()
    if rule != "input-fingerprint-v1":
        folded = folded.translate(_LOOKALIKE_TABLE)
    return "".join(ch for ch in folded if ch.isalnum())


def input_fingerprint(task_type: str, payload: str, rule: str = FINGERPRINT_RULE) -> str:
    """sha256 of the rule, the task type and the normalised recognisable text. Unknown
    task types and text with no letters or digits fall back to the raw text, so they only
    ever match themselves exactly. An unknown rule raises ValueError (`normalise_text`)."""
    executor = EXECUTORS.get(task_type)
    text = executor.recognisable_text(payload) if executor is not None else payload
    normal = normalise_text(text, rule)
    key = f"n:{normal}" if normal else f"r:{text}"
    return _sha(f"{rule}\n{task_type}\n{key}")


def input_fingerprints(task_type: str, payload: str) -> set[str]:
    """The input's fingerprint under every rule, to compare with fingerprints that were
    stored without their input (old `challenge_pool` used records hold a v1 one)."""
    return {input_fingerprint(task_type, payload, rule) for rule in FINGERPRINT_RULES}


def get(task_type: str) -> TaskExecutor:
    try:
        return EXECUTORS[task_type]
    except KeyError as exc:
        raise TaskError(f"unsupported task type {task_type!r}") from exc


def stale_model_checker() -> Callable[[str, str, str | None], bool]:
    """`answer-model-v1` / `stale-model-v1`: a checker that says whether an open job was made
    for a model file other than the one pinned on *this machine* now (re-pinned with
    `--replace`, or un-pinned, since the job was made). Unknown task types and payloads that
    no longer validate count as stale: no rig on the current registry can run them either.
    Remembers each model's pin for the life of the checker only, so make one per pass:
    the registry file can change between passes (`model_registry pin`)."""
    pins: dict[tuple[str, Any], str | None] = {}

    def is_stale(task_type: str, payload: str, model_sha256: str | None) -> bool:
        executor = EXECUTORS.get(task_type)
        if executor is None:
            return True
        model_id = executor.visible_settings(payload).get("model_id")
        key = (task_type, model_id if isinstance(model_id, str) else payload)
        if key not in pins:
            try:
                pins[key] = executor.model_sha256(payload)
            except TaskError:
                # Not remembered: it may be this one payload, not the model, that fails.
                return True  # model no longer listed or pinned, or a broken registry
        return pins[key] != model_sha256

    return is_stale
