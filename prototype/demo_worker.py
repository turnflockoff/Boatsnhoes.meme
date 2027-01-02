"""Local demo worker: verifies each signed job manifest, runs the deterministic CPU task,
and submits a versioned receipt. It refuses jobs whose signature, schema version, payload
hash, model pin or deadline is wrong.

Workers hold no shared secret. They check signatures with the coordinator's PUBLIC key,
pinned on the first run (or given up front with --coordinator-key / BNH_COORDINATOR_KEY).
Since 0.5.118 (`first-contact-v1`) a first run against a coordinator on ANOTHER machine needs
that key, or its fingerprint read out by the operator (--expect-fingerprint), or an explicit
--trust-first-contact: before, the worker trusted whatever key the first server served and
sent that server its one-time enrollment code.

First run (the operator gives you a one-time code; see `python -m app.workers enroll`):
    BNH_ENROLLMENT_CODE=bnhe_... python demo_worker.py --worker-id rig-gpu0
(or `--enrollment-code -` to paste it when asked). Since 0.5.167 (`cmdline-secret-v1`) the
code itself is refused on the command line, where every account on the machine can read it.
Later runs reuse the saved worker key in ./data/worker-<id>.key and the pinned coordinator
key in ./data/coordinator.pub:
    python demo_worker.py --worker-id rig-gpu0 --once

Everything the coordinator sends goes through app/worker_guard.py (`worker-input-v1`) first:
size and time limits on every reply, no compressed replies, no crashes on broken JSON,
nothing printed with terminal control codes, no worker key over plain http to another
machine (unless --allow-plain-http), and a growing wait after refused jobs.

One worker per key at a time (`worker-lock-v1`, 0.5.148): a run holds `<key file>.lock` and
a second run with the same key stops at once (exit 2) before contacting the coordinator, so
cron or a loop starting the worker while the last run is still busy never puts two AI jobs
on one card.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import app  # noqa: F401  first, so a missing package below is explained (missing-packages-v1)
import httpx
from dotenv import find_dotenv, load_dotenv

from app import (ca_file, card_lock, child_guard, code_files, gpu_files, http_deadline,
                 llm_runner, model_registry, net_route, run_files, schemas, secret_file,
                 settings_names, tasks, tmp_dir, worker_lock)
from app.key_rotation import RotationError, check_announcement, follow_chain
from app.screen import MAX_OWN_MESSAGE_CHARS
from app.security import sha256_text
from app.signing import fingerprint, parse_public_key, verify_manifest
from app.worker_guard import (CoordinatorError, CoordinatorUnreachable, Reply, check_job_id,
                              check_url, check_worker_key, is_loopback, refusal_wait,
                              request_json, say)

SIGNED_FIELDS = schemas.SIGNED_FIELDS


def supported_tasks() -> set[str]:
    """Task types this machine can actually run right now."""
    return {name for name, ex in tasks.EXECUTORS.items() if ex.available()[0]}


# The file rules whose refusal is worth a note at start-up: each means "set up for AI jobs,
# but another account could change something the job reads". Before 0.5.175 only
# `run-files-v1` was listed, so a `tmp-dir-v1` refusal switched AI jobs off silently.
FILE_RULES = (run_files.RULE, tmp_dir.RULE, gpu_files.RULE)


def run_file_notes() -> list[str]:
    """`run-files-v1`, `tmp-dir-v1`, `gpu-files-v1`: why a task this machine is set up for
    isn't offered because another account could change a file it reads (the program, the
    model, the prompt's folder, the GPU driver or shader cache), plus any GPU driver setting
    that is held back from llama-cli. Printed when the worker starts, so a rig owner isn't
    left wondering why no AI jobs arrive."""
    notes = []
    for name, ex in sorted(tasks.EXECUTORS.items()):
        ok, why = ex.available()
        if not ok and why.startswith(tuple(f"{rule}:" for rule in FILE_RULES)):
            notes.append(f"{name} is not offered: {why}")
    for setting in gpu_files.held_back():
        notes.append(f"{setting} is set but is never passed to llama-cli "
                     f"({gpu_files.held_back_rule(setting)}).")
    return notes


def local_pins() -> list[str]:
    """`rig-fit-v1`: sha256 of every model file pinned in this machine's registry, sorted.
    Empty when nothing is pinned or the registry can't be read (then this rig can't run any
    AI job, and saying so keeps the coordinator from handing it one)."""
    try:
        entries = model_registry.load().values()
    except model_registry.RegistryError:
        return []
    return sorted({e.sha256 for e in entries if e.pinned and e.sha256})


def next_job_params(worker_id: str) -> dict[str, str]:
    """What the worker sends with every "next job" request: its id and, re-read each time
    so a re-pin on this rig counts at once, the model files pinned here (`rig-fit-v1`).
    The coordinator then hands it only work it can run, and never picks it for a re-check
    it would have to refuse (a refused re-check used to count as a drop against it)."""
    return {"worker_id": worker_id, "pins": ",".join(local_pins())}


class ManifestError(Exception):
    """The job envelope failed verification; the worker must not execute it."""


def check_manifest(job: dict[str, Any], coordinator_key: str, now: float | None = None) -> None:
    """Raise ManifestError unless the job is signed by `coordinator_key` (hex Ed25519 public
    key), uses a manifest version this worker understands, its payload matches its hash,
    this machine can run it with the same pinned model the job names, and it hasn't expired.
    Anything malformed is a ManifestError too, never a crash (`worker-input-v1`)."""
    if not isinstance(job, dict):
        raise ManifestError("not a job object")
    if job.get("schema_version") != schemas.JOB_SCHEMA_VERSION:
        raise ManifestError(f"unsupported job schema_version {say(repr(job.get('schema_version')), 40)}; "
                            f"this worker understands {schemas.JOB_SCHEMA_VERSION}")
    missing = [k for k in (*SIGNED_FIELDS, "signature") if k not in job]
    if missing:
        raise ManifestError(f"missing fields: {', '.join(missing)}")
    fields = {k: job[k] for k in SIGNED_FIELDS}
    if not verify_manifest(fields, str(job["signature"]), coordinator_key):
        raise ManifestError("bad signature: job was not signed by this coordinator")
    # Signed by the coordinator from here on, but still checked for shape before use.
    if not isinstance(job["payload"], str) or not isinstance(job["task_type"], str):
        raise ManifestError("payload and task type must be text")
    try:
        check_job_id(job["job_id"])
    except CoordinatorError as exc:
        raise ManifestError(str(exc)) from exc
    if type(job["expires_at"]) is not int:
        raise ManifestError("expires_at must be a whole number")
    if sha256_text(job["payload"]) != job["payload_hash"]:
        raise ManifestError("payload hash mismatch")
    if job["task_type"] not in supported_tasks():
        raise ManifestError(f"unsupported task type {say(repr(job['task_type']), 40)}")
    local = local_model_sha256(job)
    if local != job["model_sha256"]:
        raise ManifestError(f"model pin mismatch: job wants {say(job['model_sha256'], 80)}, this "
                            f"worker's registry has {local}")
    if int(job["expires_at"]) <= int(now if now is not None else time.time()):
        raise ManifestError("job already expired")


def local_model_sha256(job: dict[str, Any]) -> str | None:
    """The pinned model hash *this worker's* registry gives for the job (None if no model).
    The executor re-hashes the model file against the same pin before every run."""
    try:
        return tasks.get(job["task_type"]).model_sha256(job["payload"])
    except tasks.TaskError as exc:
        raise ManifestError(f"can't run this job here: {say(str(exc))}") from exc


def save_key(path: Path, key: str, what: str = "pinned key") -> None:
    """Write the key readable by this user only, in a folder only this user can change
    (created owner-only if missing). Never overwrites an existing file or follows a planted
    link (`secret-file-v1`)."""
    try:
        secret_file.write_new(path, (key + "\n").encode("ascii"), what)
    except secret_file.UnsafeFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None


def replace_key_file(path: Path, key: str) -> None:
    """Swap the pinned key in one step: write a private temporary file, then rename it."""
    try:
        secret_file.replace(path, (key + "\n").encode("ascii"), "pinned key")
    except secret_file.UnsafeFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None


def read_pin(path: Path, what: str) -> str | None:
    """A pinned public key, or None if nothing is pinned yet (`secret-file-v1`). Stops if
    other users could have changed it (file or folder), if it isn't a plain small file
    (a pipe used to hang the worker here), or if it doesn't hold a key."""
    try:
        pinned = secret_file.read_text(path, what, secret=False).lower()
    except FileNotFoundError:
        return None
    except secret_file.UnsafeFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None
    try:
        parse_public_key(pinned)
    except ValueError:
        raise SystemExit(f"Stopped: {what} {say(str(path), 160)} doesn't hold a key. Check "
                         f"with the operator; delete it only if they confirm the key.") from None
    return pinned


def read_worker_key(path: Path) -> str | None:
    """This worker's saved key, or None if there is none yet (`secret-file-v1`). Stops if
    other users can read it or change its folder, or if it isn't a worker key."""
    try:
        key = secret_file.read_text(path, "worker key", secret=True)
    except FileNotFoundError:
        return None
    except secret_file.UnsafeFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None
    try:
        return check_worker_key(key)
    except CoordinatorError:
        raise SystemExit(f"Stopped: {say(str(path), 160)} doesn't hold a worker key "
                         f"(bnhw_...). Is it the right file?") from None


def handover_pin_path(pin_file: Path) -> Path:
    """Where the pinned offline handover key is kept, next to the pinned coordinator key."""
    return pin_file.with_name("coordinator-handover.pub")


def load_handover_pin(pin_file: Path, given: str | None) -> str | None:
    """The offline handover key this worker trusts (`handover-key-v1`), or None.
    A key given by the operator out of band is pinned; it must agree with an earlier pin."""
    path = handover_pin_path(pin_file)
    pinned = read_pin(path, "pinned handover key")
    if not given:
        return pinned
    try:
        parse_public_key(given)
    except ValueError as exc:
        raise SystemExit(f"Bad handover key: {exc}") from exc
    given = given.strip().lower()
    if pinned is not None and pinned != given:
        raise SystemExit(f"The handover key you gave ({fingerprint(given)}) differs from the "
                         f"one pinned in {path} ({fingerprint(pinned)}). Check with the "
                         f"operator; delete {path} only if they really replaced it.")
    if pinned is None:
        save_key(path, given)
    return given


def maybe_pin_handover_key(info: dict[str, Any], trusted: str, pin_file: Path,
                           pinned: str | None) -> None:
    """Pin the handover key the coordinator announces, if this worker has none yet and the
    announcement is signed by the coordinator key the worker already trusts. Never replaces
    a pinned handover key: that needs a person."""
    announced = info.get("handover_key")
    if announced is None:
        return
    try:
        handover = check_announcement(announced, trusted)
    except RotationError as exc:
        print(f"Warning: ignoring the coordinator's handover key announcement "
              f"({say(str(exc))}).")
        return
    if pinned is not None:
        if handover != pinned:
            print(f"Warning: the coordinator announces handover key {fingerprint(handover)}, "
                  f"but this worker pinned {fingerprint(pinned)}. Keeping the pinned one; "
                  "ask the operator.")
        return
    save_key(handover_pin_path(pin_file), handover)
    print(f"Pinned the coordinator's offline handover key {fingerprint(handover)} in "
          f"{handover_pin_path(pin_file)}. Key changes now also need this key's signature.")


# `first-contact-v1` (0.5.118, threat model #9): how a rig with nothing pinned may meet a
# coordinator for the first time.
#   local   the coordinator is on this machine (127.0.0.1, ::1, localhost): trust on first
#           use, as before (the Quick start).
#   trust   another machine, and the rig owner passed --trust-first-contact: trust on first
#           use, with a louder note.
#   refuse  another machine, no key, no fingerprint: stop before sending anything.
FIRST_CONTACT_RULE = "first-contact-v1"
FIRST_CONTACT_LOCAL, FIRST_CONTACT_TRUST, FIRST_CONTACT_REFUSE = "local", "trust", "refuse"
FINGERPRINT_HEX_LEN = 16


def parse_fingerprint(text: str | None) -> str:
    """A fingerprint typed by a person (`0c74-ea31-24dd-92f4`, any case, with dashes, spaces
    or neither) in the form `fingerprint()` prints. Raises ValueError, never echoing the
    input (it may hold terminal control codes)."""
    compact = "".join(str(text or "").split()).replace("-", "").lower()
    if len(compact) != FINGERPRINT_HEX_LEN or any(c not in "0123456789abcdef" for c in compact):
        raise ValueError("--expect-fingerprint must be 16 hex characters, like "
                         "0c74-ea31-24dd-92f4 (as `python -m app.signing` prints it on the "
                         "coordinator)")
    return "-".join(compact[i:i + 4] for i in range(0, FINGERPRINT_HEX_LEN, 4))


def check_fingerprint(key: str, expected: str | None, whose: str) -> None:
    """Stop unless `key`'s fingerprint is `expected` (when one was given)."""
    if expected is not None and fingerprint(key) != expected:
        raise SystemExit(
            f"Stopped ({FIRST_CONTACT_RULE}): {whose} {fingerprint(key)} does NOT match the "
            f"fingerprint you gave ({expected}). Nothing was pinned and no code or key was "
            "sent. Check the address and read the fingerprint again with the operator.")


def first_contact_refused(url: str) -> SystemExit:
    host = urlsplit(url).hostname or url
    return SystemExit(
        f"Stopped ({FIRST_CONTACT_RULE}): this rig has no coordinator key pinned yet and "
        f"{say(host, 120)} is another machine, so the key it serves can't be trusted on its "
        "own: a wrong address or someone in the middle would be pinned, and would get your "
        "enrollment code. Nothing was sent. Ask the operator for the coordinator key and run "
        "again with --coordinator-key <64 hex characters> (or BNH_COORDINATOR_KEY in .env), "
        "or with --expect-fingerprint <xxxx-xxxx-xxxx-xxxx> if they read you its fingerprint. "
        "Only for a test lab you control: --trust-first-contact.")


def first_contact_mode(url: str, trust_first_contact: bool) -> str:
    """`first-contact-v1`: local, trust or refuse (see FIRST_CONTACT_RULE above)."""
    if is_loopback(urlsplit(url).hostname or ""):
        return FIRST_CONTACT_LOCAL
    return FIRST_CONTACT_TRUST if trust_first_contact else FIRST_CONTACT_REFUSE


def load_or_pin_coordinator_key(client: httpx.Client, pin_file: Path,
                                given: str | None = None,
                                handover_given: str | None = None,
                                expect_fingerprint: str | None = None,
                                first_contact: str = FIRST_CONTACT_LOCAL,
                                url: str = "") -> str:
    """Return the coordinator public key this worker trusts.

    - `given` (from the operator, out of band) is the strongest option: used, and pinned
      (see below).
    - Otherwise a key pinned on an earlier run is used. If the coordinator now serves a
      different key, the worker only moves to it when the coordinator also shows a chain of
      handovers from the pinned key to the new one, each signed by both keys (a planned
      rotation, see app/key_rotation.py). If this worker has pinned the coordinator's
      offline handover key, every step must ALSO be signed by that key, so a stolen
      coordinator key file alone can't move the worker. Anything else and the worker stops:
      a person has to decide whether this is still the real coordinator.
    - A key given by the operator (--coordinator-key / BNH_COORDINATOR_KEY) is pinned if
      nothing is pinned yet, and must match the pin otherwise (`given-key-pin-v1`).
    - First run with neither: trust on first use. Fetch, print the fingerprint so the owner
      can compare it with the operator's, and save it (readable by this user only). Since
      `first-contact-v1` only when `first_contact` allows it (a coordinator on this machine,
      or --trust-first-contact); otherwise the worker stops before any request.
    - `expect_fingerprint` (already parsed, from --expect-fingerprint): the key the worker
      ends up trusting (given, served on first contact, or reached by a signed handover)
      must have that fingerprint, or the worker stops before pinning or sending anything.
      It also counts as "from the operator" for a first contact with another machine.
    - Either way, once the worker trusts the served key, it pins the offline handover key
      the coordinator announces (signed by that key), if it has none yet.
    """
    if given:
        try:
            parse_public_key(given)
        except ValueError as exc:
            raise SystemExit(f"Bad coordinator key: {exc}") from exc
        given = given.strip().lower()
        check_fingerprint(given, expect_fingerprint, "the coordinator key you gave")
        # `given-key-pin-v1`: the operator's key is pinned, so later runs without
        # --coordinator-key keep trusting it instead of whatever a server sends first.
        # Before 0.5.109 it was used for this run only and a later run fell back to
        # trust on first use. A --handover-key given alongside is pinned too.
        load_handover_pin(pin_file, handover_given)
        pinned = read_pin(pin_file, "pinned coordinator key")
        if pinned is None:
            save_key(pin_file, given)
            print(f"Pinned the coordinator key you gave ({fingerprint(given)}) in {pin_file}. "
                  "Later runs use it without --coordinator-key.")
        elif pinned != given:
            raise SystemExit(
                f"The coordinator key you gave ({fingerprint(given)}) differs from the one "
                f"pinned in {pin_file} ({fingerprint(pinned)}). Check with the operator. If "
                f"they rotated the key, run without --coordinator-key: the worker follows a "
                f"signed handover by itself. Delete {pin_file} only if they really replaced "
                f"the key without one.")
        return given
    handover = load_handover_pin(pin_file, handover_given)
    if (first_contact == FIRST_CONTACT_REFUSE and expect_fingerprint is None
            and read_pin(pin_file, "pinned coordinator key") is None):
        raise first_contact_refused(url)
    try:
        response = request_json(client, "GET", "/v1/coordinator/key")
    except CoordinatorError as exc:
        raise SystemExit(f"Could not fetch the coordinator key: {exc}.") from exc
    if response.status_code != 200:
        # `browser-guard-v1`: 421 = the coordinator doesn't answer to the name in --url.
        raise SystemExit(f"Could not fetch the coordinator key ({response.status_code}): "
                         f"{response.detail()}")
    info = response.json()
    served = str(info.get("public_key", "")).strip().lower()
    try:
        parse_public_key(served)
    except ValueError as exc:
        raise SystemExit(f"Coordinator served a bad key: {say(str(exc))}") from exc
    pinned = read_pin(pin_file, "pinned coordinator key")
    if pinned is not None:
        if served != pinned:
            try:
                path = follow_chain(info.get("rotations") or [], pinned, served, handover)
            except (RotationError, AttributeError, TypeError, KeyError) as exc:
                raise SystemExit(
                    f"Coordinator key CHANGED (pinned {fingerprint(pinned)}, now serving "
                    f"{fingerprint(served)}) without a valid signed handover "
                    f"({say(str(exc))}). "
                    f"Refusing to run jobs. If the operator really replaced the key, confirm "
                    f"the new fingerprint with them and delete {pin_file}.") from exc
            check_fingerprint(served, expect_fingerprint, "the coordinator's current key")
            replace_key_file(pin_file, served)
            signed_by = "both keys" + (" and the offline handover key" if handover else "")
            print(f"Coordinator key rotated: {' -> '.join(fingerprint(k) for k in path)} "
                  f"(each step signed by {signed_by}). Pin updated in {pin_file}.")
        else:
            check_fingerprint(pinned, expect_fingerprint, "the coordinator key pinned here")
        maybe_pin_handover_key(info, served, pin_file, handover)
        return served
    check_fingerprint(served, expect_fingerprint, "the coordinator's key")
    save_key(pin_file, served)
    if expect_fingerprint is not None:
        print(f"First contact: the coordinator's key {fingerprint(served)} matches the "
              f"fingerprint you gave; pinned in {pin_file}.")
    elif first_contact == FIRST_CONTACT_TRUST:
        print(f"First contact: pinned coordinator key {fingerprint(served)} in {pin_file} "
              f"because you passed --trust-first-contact ({FIRST_CONTACT_RULE}). Compare this "
              "fingerprint with the operator's before relying on it.")
    else:
        print(f"First contact: pinned coordinator key {fingerprint(served)} in {pin_file}. "
              "Check this fingerprint with the operator.")
    maybe_pin_handover_key(info, served, pin_file, handover)
    return served


PRACTICE_GUARD_RULE = "practice-guard-v1"


def note_practice(body: Any) -> None:
    """`practice-guard-v1`: say so, in the worker's own words, when the coordinator answers
    that it runs a practice ledger (for rehearsals): nothing earned there is ever signed or
    published. Only a JSON `true` counts, and nothing the coordinator wrote is printed."""
    if isinstance(body, dict) and body.get("practice_ledger") is True:
        print("WARNING: this is a PRACTICE coordinator (a rehearsal ledger). Points this rig "
              "earns here are never signed or published. If you expected real points, stop "
              f"the worker and ask the operator to check their DATABASE_PATH "
              f"({PRACTICE_GUARD_RULE}).")


CMDLINE_SECRET_RULE = "cmdline-secret-v1"
# The coordinator accepts codes up to 200 characters (models.WorkerRegistration).
MAX_CODE_CHARS = 200


def cmdline_code_refused() -> SystemExit:
    """`cmdline-secret-v1`: the code itself was typed after --enrollment-code. Every account
    on the machine can read a program's command line (`ps`, /proc/<pid>/cmdline) for as long
    as it runs, and a code works once: whoever sends it first gets the rig's place."""
    return SystemExit(
        f"Stopped ({CMDLINE_SECRET_RULE}): the one-time enrollment code was typed on the "
        "command line, where every account on this machine can read it (ps). Nothing was "
        "sent. Run again with the code in front of the command instead: "
        "BNH_ENROLLMENT_CODE=<code> python demo_worker.py ... (or put it in .env, or use "
        "--enrollment-code - and paste it when asked). A code works once, so using it now "
        "means nobody else can; if registration then says the code was already used, tell "
        "the operator.")


def check_code_option(value: str | None) -> None:
    """Only `-` (read the code from standard input) may follow --enrollment-code."""
    if value is not None and value != "-":
        raise cmdline_code_refused()


def read_enrollment_code(option: str | None, environ: Any = None,
                         stdin: Any = None) -> str | None:
    """The one-time code, from standard input (`--enrollment-code -`) or from
    BNH_ENROLLMENT_CODE (the environment or .env: only this account and root can read a
    process's environment). Read only when the rig has no key yet."""
    check_code_option(option)
    if option is None:
        value = (os.environ if environ is None else environ).get("BNH_ENROLLMENT_CODE")
        return value.strip() or None if value else None
    stream = sys.stdin if stdin is None else stdin
    if stream is None:
        raise SystemExit("Stopped: --enrollment-code - reads the code from standard input, "
                         "and there is none.")
    if stream.isatty():
        import getpass
        text = getpass.getpass("One-time enrollment code (not shown): ")
    else:
        text = stream.readline(MAX_CODE_CHARS + 2)
    text = text.strip()
    if not text:
        raise SystemExit("Stopped: --enrollment-code - got no code on standard input.")
    if len(text) > MAX_CODE_CHARS:
        raise SystemExit(f"Stopped: the code on standard input is longer than "
                         f"{MAX_CODE_CHARS} characters.")
    return text


def load_or_enroll(client: httpx.Client, worker_id: str, key_file: Path,
                   enrollment_code: Any, capabilities: list[str]) -> str:
    """Return this worker's key. With a saved key, update capabilities using it.
    Without one, use the operator's one-time code to register and save the new key.
    `enrollment_code` is the code, None, or a function that reads it (called only when
    there is no saved key, so `--enrollment-code -` never asks a rig that has one)."""
    key = read_worker_key(key_file)
    if key is not None:
        response = coordinator_call(client, "POST", "/v1/workers/register", json={
            "worker_id": worker_id, "capabilities": capabilities},
            headers={"Authorization": f"Bearer {key}"})
        if response.status_code != 200:
            raise SystemExit(f"Saved key refused ({response.status_code}): "
                             f"{response.detail()}")
        note_practice(response.json())
        return key
    if callable(enrollment_code):
        enrollment_code = enrollment_code()
    if not enrollment_code:
        raise SystemExit(f"No key at {key_file}. Ask the operator for a one-time enrollment "
                         "code and run again with BNH_ENROLLMENT_CODE=<code> in front of "
                         "the command (or in .env), or with --enrollment-code - to paste "
                         "it when asked.")
    response = coordinator_call(client, "POST", "/v1/workers/register", json={
        "worker_id": worker_id, "capabilities": capabilities,
        "enrollment_code": enrollment_code})
    if response.status_code != 200:
        raise SystemExit(f"Registration refused ({response.status_code}): "
                         f"{response.detail()}")
    try:
        key = check_worker_key(response.json().get("worker_key"))
    except CoordinatorError as exc:
        raise SystemExit(f"Registration failed: {exc}. Nothing was saved.") from exc
    save_key(key_file, key, "worker key")
    note_practice(response.json())
    return key


MAX_BACKOFF_SECONDS = 60


def pause(seconds: float) -> None:
    """Every wait the worker does goes through here (tests replace it)."""
    time.sleep(seconds)


def coordinator_call(client: httpx.Client, method: str, url: str,
                     raise_unreachable: bool = False, **kwargs: Any) -> Reply:
    """One request through the worker's guards; a reply the worker won't use stops it with
    a plain message instead of a stack trace. With `raise_unreachable` a coordinator that
    couldn't be reached raises CoordinatorUnreachable instead, for the caller to retry."""
    try:
        return request_json(client, method, url, **kwargs)
    except CoordinatorError as exc:
        if raise_unreachable and isinstance(exc, CoordinatorUnreachable):
            raise
        raise SystemExit(f"Stopped: {exc}.") from exc


def retry_after_seconds(response: httpx.Response | Reply) -> int:
    """How long the coordinator asked us to wait after a 429 or 503 (1 to 60 s)."""
    try:
        wait = int(response.headers.get("Retry-After", "5"))
    except ValueError:
        wait = 5
    return max(1, min(wait, MAX_BACKOFF_SECONDS))


def post_with_backoff(client: httpx.Client, url: str, tries: int = 5,
                      sleep: Any = None, retry_on: tuple[int, ...] = (429,),
                      raise_unreachable: bool = False, **kwargs: Any) -> Reply:
    """POST, and if the coordinator says "too many requests" (429), wait as long as it asks
    and try again, a few times. Safe for claims and for submits (submits are idempotent).
    Submits also pass 503 in `retry_on` (`storage-full-v1`): a coordinator whose disk was
    full for a moment asks the rig to come back, and the finished result is worth keeping."""
    for attempt in range(tries):
        response = coordinator_call(client, "POST", url, raise_unreachable, **kwargs)
        if response.status_code not in retry_on or attempt == tries - 1:
            return response
        wait = retry_after_seconds(response)
        what = "slow down" if response.status_code == 429 else "try again later"
        print(f"Coordinator says {what} ({response.detail()}); waiting {wait} s.")
        (sleep or pause)(wait)
    return response


# `submit-retry-v1` (code audit, eighty-sixth pass): how long a finished result is kept and
# sent again while the coordinator can't be reached (a restart, a network blip): waits of
# 2, 4, 8, 16 and then 30 s, at most 300 s in all, and never past the job's own deadline.
SUBMIT_OUTAGE_SECONDS = 300
SUBMIT_OUTAGE_WAITS = (2, 4, 8, 16, 30)


def submit_waits() -> list[int]:
    """The waits between tries: SUBMIT_OUTAGE_WAITS, the last one repeated, as long as the
    total stays within SUBMIT_OUTAGE_SECONDS."""
    plan: list[int] = []
    for wait in SUBMIT_OUTAGE_WAITS[:-1]:
        if sum(plan) + wait <= SUBMIT_OUTAGE_SECONDS:
            plan.append(wait)
    while sum(plan) + SUBMIT_OUTAGE_WAITS[-1] <= SUBMIT_OUTAGE_SECONDS:
        plan.append(SUBMIT_OUTAGE_WAITS[-1])
    return plan


def submit_result(client: httpx.Client, job: dict[str, Any], body: dict[str, Any],
                  sleep: Any = None, clock: Any = None) -> Reply:
    """Send a finished result. If the coordinator can't be reached or the reply is cut off,
    keep the result and send it again after a wait, so a coordinator restart doesn't throw
    away work the rig already did. Safe: the same rig sending the same answer again is a
    replay to the coordinator (paid once), which also covers a submit that arrived but
    whose reply was lost. Replies that break the worker's limits are not retried, and any
    answer the coordinator does give (accepted, 409, 422, ...) ends it."""
    url = f"/v1/jobs/{job['job_id']}/submit"
    waits, waited = iter(submit_waits()), 0
    clock = clock or time.time
    first = int(clock())
    while True:
        try:
            return post_with_backoff(client, url, retry_on=(429, 503),
                                     raise_unreachable=True, json=body)
        except CoordinatorUnreachable as exc:
            wait = next(waits, None)
            # The time after this wait, counted from both the clock and the waits done, so
            # a clock that is stopped or set back can't stretch it past the deadline.
            after = max(int(clock()), first + waited) + (wait or 0)
            if wait is None or after >= int(job["expires_at"]):
                raise SystemExit(
                    f"Stopped: {exc}. The finished result for job "
                    f"{say(job.get('job_id'), 80)} was not delivered (kept trying for "
                    f"{waited} s); the coordinator gives the job to a rig again once this "
                    "rig's lease runs out.") from exc
            print(f"Couldn't send the result: {exc}. Keeping it and trying again in "
                  f"{wait} s.", flush=True)
            (sleep or pause)(wait)
            waited += wait


def execute(job: dict[str, Any]) -> str:
    return tasks.get(job["task_type"]).execute(job["payload"])


def run_job(job: dict[str, Any]) -> str | None:
    """Run the job, or return None (after saying why) if it can't be run here: a timeout,
    llama-cli failing, a bad LLM_* setting or a model file that no longer matches its pin.
    Nothing is submitted then; the lease runs out and the coordinator hands the job to
    another worker. The reason never contains the prompt."""
    try:
        return execute(job)
    except tasks.TaskError as exc:
        print(f"Could not run job {say(job.get('job_id'), 80)}: {say(str(exc))}")
        return None


def main(argv: list[str] | None = None) -> None:
    """Run the worker. Ctrl-C, SIGTERM (`kill`) and SIGHUP (a closed terminal or dropped SSH
    session, unless started with nohup) all stop it the same clean way: a running llama-cli
    is stopped and its prompt file deleted (`child-stop-v1`). Nothing is submitted for a job
    cut short; its lease runs out and the coordinator hands it to another worker."""
    with child_guard.stop_signals():
        try:
            _main(argv)
        except KeyboardInterrupt as exc:
            name = exc.signal_name if isinstance(exc, child_guard.Stopped) else "Ctrl-C"
            print(f"Stopped ({name}). Any job in progress was dropped; its lease will run out "
                  "and another worker gets it.", flush=True)
            raise SystemExit(child_guard.exit_code(exc)) from None


def load_settings_file(environ: dict[str, str] | None = None) -> None:
    """Load `.env` like before, then check its names (`settings-names-v1`): a typo like
    `BNH_COORDINATOR_KY` used to be ignored, so the worker trusted whatever coordinator key
    it was shown first. Problems stop the worker; softer findings are printed as notes."""
    path = find_dotenv()  # searched upward from this file's folder, as load_dotenv() did
    load_dotenv(path)
    try:
        notes = settings_names.enforce(path, os.environ if environ is None else environ)
    except settings_names.SettingsNameError as exc:
        raise SystemExit(f"Stopped: {exc}") from exc
    for note in notes:
        print(f"Note ({settings_names.RULE}): {note}", file=sys.stderr, flush=True)


def check_code_files() -> None:
    """`code-files-v1`: stop before reading keys or taking work when other accounts on
    this machine can change the code this worker runs (its own files, the packages it
    imports, the Python program)."""
    try:
        code_files.enforce("worker")
    except code_files.CodeFilesError as exc:
        raise SystemExit(f"Stopped: {exc}") from None


def _main(argv: list[str] | None = None) -> None:
    load_settings_file()
    check_code_files()
    parser = argparse.ArgumentParser(
        description="Prototype worker: takes signed jobs from a coordinator, runs them "
                    "(demo hashing; AI jobs need llama-cli and a pinned model) and sends "
                    "the results back. Stops when the queue is empty.")
    parser.add_argument("--url", default="http://127.0.0.1:8000",
                        help="coordinator address (default: http://127.0.0.1:8000, "
                             "a coordinator on this machine)")
    parser.add_argument("--worker-id", default="demo-worker-01",
                        help="this rig's name, as registered with the coordinator "
                             "(default: demo-worker-01)")
    parser.add_argument("--once", action="store_true", help="claim at most one job")
    parser.add_argument("--enrollment-code", default=None, metavar="-",
                        help="first run only: '-' reads the operator's one-time code from "
                             "standard input (asked for, not shown). Never the code itself: "
                             "every account on the machine can read a command line, so it "
                             "is refused (cmdline-secret-v1). Or put BNH_ENROLLMENT_CODE="
                             "<code> in front of the command or in .env")
    parser.add_argument("--key-file", type=Path, default=None,
                        help="where this worker's key is kept (default ./data/worker-<id>.key)")
    parser.add_argument("--coordinator-key", default=os.getenv("BNH_COORDINATOR_KEY"),
                        help="coordinator public key (hex) from the operator; without it "
                             "the first run pins the served key on first contact only with "
                             "a coordinator on this machine (127.0.0.1/localhost); one on "
                             "another machine needs this, --expect-fingerprint or "
                             "--trust-first-contact")
    parser.add_argument("--handover-key", default=os.getenv("BNH_HANDOVER_KEY"),
                        help="coordinator's offline handover public key (hex) from the "
                             "operator; default: pin the one the coordinator announces")
    parser.add_argument("--expect-fingerprint", default=None,
                        help="the coordinator key's fingerprint as the operator read it to "
                             "you (xxxx-xxxx-xxxx-xxxx); the first run pins the served key "
                             "only if it matches")
    parser.add_argument("--trust-first-contact", action="store_true",
                        help="test labs only: pin whatever key a coordinator on another "
                             "machine serves first (first-contact-v1 refuses that by default)")
    parser.add_argument("--allow-plain-http", action="store_true",
                        help="allow http:// to another machine (test labs only: the worker "
                             "key travels unencrypted)")
    parser.add_argument("--coordinator-key-file", type=Path,
                        default=Path("data") / "coordinator.pub",
                        help="where the pinned coordinator key is kept")
    args = parser.parse_args(argv)
    check_code_option(args.enrollment_code)  # `cmdline-secret-v1`: before anything is sent
    key_file = args.key_file or Path("data") / f"worker-{args.worker_id}.key"
    try:
        check_url(args.url, args.allow_plain_http)
    except CoordinatorError as exc:
        raise SystemExit(f"Stopped: {exc}") from exc
    try:
        ca_file.check(args.url)  # `ca-file-v1`: before anything is sent
    except ca_file.CertFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None
    # `proxy-env-v1` and `keylog-v1`: before anything is sent
    for note in (net_route.proxy_note(args.url), ca_file.keylog_note(args.url)):
        if note:
            print(note, file=sys.stderr, flush=True)
    expect = None
    if args.expect_fingerprint is not None:
        try:
            expect = parse_fingerprint(args.expect_fingerprint)
        except ValueError as exc:
            raise SystemExit(f"Stopped: {exc}") from None
    first_contact = first_contact_mode(args.url, args.trust_first_contact)
    try:
        lock = worker_lock.take(key_file)
    except worker_lock.WorkerBusy as exc:
        print(f"Stopped: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(worker_lock.BUSY_EXIT) from None
    except secret_file.UnsafeFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None
    try:
        # Decided once, under the lock: what this run offers is exactly what it locked for.
        capabilities = sorted(supported_tasks())
        cards = take_card_lock(capabilities)
        try:
            _run(args, key_file, expect, first_contact, capabilities)
        finally:
            card_lock.release(cards)
    finally:
        worker_lock.release(lock)


def take_card_lock(capabilities: list[str]) -> list[int] | None:
    """`card-lock-v1`: a run that will offer AI jobs on a GPU holds its card (see
    `app.card_lock`), so two rigs with different keys can't both put a job on one card.
    Nothing to lock when it can't run AI jobs or runs them on the CPU (LLM_GPU_LAYERS=0).
    A busy card stops this run (exit 2) before it contacts the coordinator."""
    if "llm:generate" not in capabilities:
        return None
    try:
        config = llm_runner.config_from_env()
        if config.gpu_layers == 0:
            return None
        return card_lock.take(config.vk_device)
    except card_lock.CardBusy as exc:
        print(f"Stopped: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(card_lock.BUSY_EXIT) from None
    except (secret_file.UnsafeFileError, ValueError) as exc:  # our own words: kept whole
        raise SystemExit(f"Stopped: {say(str(exc), MAX_OWN_MESSAGE_CHARS)}") from None


def _run(args: argparse.Namespace, key_file: Path, expect: str | None,
         first_contact: str, capabilities: list[str]) -> None:
    """Everything that talks to the coordinator; only ever runs under the worker lock (and
    the card lock when it offers AI jobs on a GPU)."""
    # `ca-file-v1`: https trusts exactly the certificate list checked (see app/ca_file.py);
    # checked again here, after any wait for the locks.
    try:
        verify = ca_file.tls_context(args.url)
    except ca_file.CertFileError as exc:
        raise SystemExit(f"Stopped: {exc}") from None
    # `proxy-env-v1`: this machine, and plain http, never go through a proxy from the
    # environment (see app/net_route.py).
    with httpx.Client(base_url=args.url, timeout=10, verify=verify,
                      mounts=net_route.direct_mounts(args.url)) as client:
        # `reply-deadline-v1`: each reply's deadline covers connecting and the headers too,
        # so a coordinator (or anything on the way) sending headers a byte at a time can't
        # hold the worker for hours (see app/http_deadline.py).
        try:
            http_deadline.guard(client)
        except http_deadline.DeadlineUnavailable as exc:
            raise SystemExit(f"Stopped: {exc}") from None
        coordinator_key = load_or_pin_coordinator_key(client, args.coordinator_key_file,
                                                      args.coordinator_key, args.handover_key,
                                                      expect, first_contact, args.url)
        for note in run_file_notes():
            print(f"Note: {say(note, 2000)}", file=sys.stderr, flush=True)
        key = load_or_enroll(client, args.worker_id, key_file,
                             lambda: read_enrollment_code(args.enrollment_code), capabilities)
        client.headers["Authorization"] = f"Bearer {key}"
        refusals = 0
        while True:
            response = post_with_backoff(client, "/v1/jobs/next",
                                         params=next_job_params(args.worker_id))
            if response.status_code == 404:
                print("No queued jobs.")
                return
            if response.status_code == 503:
                # `pause-v1`: the operator paused the coordinator (an incident or upkeep),
                # or `storage-full-v1`: it couldn't save right now. Not an error; a
                # long-running worker would wait Retry-After and ask again.
                print(f"Coordinator isn't handing out work right now ({response.detail()}); "
                      f"try again in {retry_after_seconds(response)} s.")
                return
            if response.status_code != 200:
                raise SystemExit(f"Coordinator answered {response.status_code}: "
                                 f"{response.detail()}")
            job = response.json()
            try:
                check_manifest(job, coordinator_key)
            except ManifestError as exc:
                # Do not run it. The lease will time out and the coordinator will requeue it.
                print(f"Refused job {say(job.get('job_id'), 80)}: {say(str(exc))}")
                if args.once:
                    return
                refusals += 1
                wait = refusal_wait(refusals)
                print(f"Waiting {wait} s before asking again.")
                pause(wait)
                continue
            started = int(time.time())
            result = run_job(job)
            if result is None:
                if args.once:
                    return
                refusals += 1
                pause(refusal_wait(refusals))
                continue
            refusals = 0
            completed = int(time.time())
            accepted = submit_result(client, job, {
                "worker_id": args.worker_id, "result": result, "result_hash": sha256_text(result),
                "started_at": started, "completed_at": completed,
                **schemas.receipt_fields(job, local_model_sha256(job)),
            })
            print(accepted.status_code, say(json.dumps(accepted.json()), 300))
            if args.once:
                return


if __name__ == "__main__":
    main()
