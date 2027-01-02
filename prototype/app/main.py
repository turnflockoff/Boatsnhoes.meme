from __future__ import annotations

import hmac
import json
import logging
import random
import re
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from . import (audit_policy, body_framing, browser_guard, client_address, code_files, coordinator_lock,
               expect_auth, expect_close, head_size, head_too, input_limits, key_lock, key_rotation, length_only, log_budget, model_registry, no_framework_pages, no_get_body, no_upgrade, observability, owners, plain_coding, plain_expect, plain_head, plain_path, plain_query, plain_type, points,
               public_counts,
               rate_limit, reply_headers, request_line, review, rewards, schemas, secret_file, slow_client, storage,
               tasks, vouches,
               whole_body, workers)
from .ledger import (MAX_JOB_EVENTS, MAX_PAGE, PAUSE_VERSION, PUBLIC_EVENTS_RULE,
                     MAX_PINS, RELEASE_OVERDUE_SECONDS, SIBLING_SHARE_RULE, SIBLING_SPOT_NOTE,
                     STALE_MODEL_RULE, TEST_POINTS_RULE, WITHDRAWN_EVENTS, TEST_SPREAD_RULE, TEST_WINDOW_RULE,
                     CoordinatorPaused, HiddenTestRevealed, Ledger, parse_pins)
from .models import (MAX_PAYLOAD_CHARS, ChallengeCreate, EnrollmentCreate, JobCreate,
                     JobEnvelope, PauseRequest, ResultSubmission, WorkerRegistration)
from .ledger_clock import LedgerClock, default_steady
from .tasks import (AIM_FIT_NONE, AIM_FIT_RULE, ANSWER_MODEL_RULE, ANSWER_MODEL_STALE,
                    BLEND_CHECK_RULE, BLEND_CHECK_STANDS_OUT)
from .security import sha256_text
from .signing import ManifestSigner, SigningKeyError, fingerprint, verify_manifest

log = logging.getLogger("bnh.coordinator")
access_log = logging.getLogger("bnh.access")

# Fields covered by the coordinator's Ed25519 signature (versioned; see app/schemas.py).
SIGNED_FIELDS = schemas.SIGNED_FIELDS
# `test-window-v1`: the window a normal job gets when its creator sends none, and the
# longest a hidden test may have (the API's own limits on `ttl_seconds`).
DEFAULT_JOB_TTL = int(JobCreate.model_fields["ttl_seconds"].default)
MAX_CHALLENGE_TTL = 3600

# Audit-trail events that would tell a worker which jobs are audits or challenges.
# They stay in the database for the operator but are hidden from the public job view.
PRIVATE_EVENTS = {"audit_scheduled", "audit_match", "audit_mismatch", "audit_not_run",
                  "passed_challenge", "failed_challenge", "tiebreak_scheduled",
                  "tiebreak_majority", "tiebreak_unresolved", "tiebreak_not_run",
                  "tiebreak_held_for_review",
                  "auditor_assigned", "auditor_unassigned", "audit_assignment_expired",
                  "test_assigned", "test_unassigned", "test_assignment_expired",
                  # `recheck-release-v1`: a re-check exists and is waiting to come out.
                  "recheck_held",
                  # `test-spread-v1`: the same for a hidden test.
                  "test_held",
                  # `stale-model-v1`: a pick taken back after a re-pin.
                  *WITHDRAWN_EVENTS.values()}

# `refusal-log-v1`: operator health warns about a rig that has repeated refused
# submissions this many times since start. One or two repeats are a worker retrying after a
# dropped reply; hundreds are a broken loop or someone probing.
REFUSAL_REPEAT_WARN = 100
REFUSAL_LOG_RULE = "refusal-log-v1"

# How long a worker is asked to wait while the coordinator is paused (`pause-v1`).
PAUSED_RETRY_AFTER = 60


# Headers that carry a token a person chose or typed (24+ characters), so worth guessing.
# Worker keys and enrollment codes are 256-bit random values and don't take guess slots.
GUESSABLE_HEADERS = ("x-operator-token", "x-submitter-token")

LIMITED_DETAIL = {
    "locked_out": "too many failed logins from this address; try again later",
    "too_many_at_once": "too many login attempts at once from this address; try again "
                        "in a moment",
}


def carries_guessable_token(request: Request) -> bool:
    """True if the request sends an operator or submitter token (even an empty one)."""
    return any(name in request.headers for name in GUESSABLE_HEADERS)


class AuthRefused(HTTPException):
    """A credential was sent and it was wrong (bad worker key, operator or submitter token,
    or enrollment code). Counted per client by app/rate_limit.py; enough of them in a row
    and the client is locked out for a while. A *missing* credential is a plain
    HTTPException and isn't counted."""


# `ledger-pages-v1`: GET /v1/ledger pages. A cursor is "<accepted_at>:<job_id>", exactly as
# the previous reply's `next_after` gave it.
LEDGER_PAGES_RULE = "ledger-pages-v1"
# `live-rule-v1`: rows name their tolerance rule in the operator's view only.
LIVE_RULE_RULE = "live-rule-v1"
DEFAULT_PAGE = 100
LEDGER_CURSOR = re.compile(r"(\d{1,16}):([A-Za-z0-9_-]{1,80})")


def create_app(settings: Settings | None = None,
               clock: Callable[[], float] = time.time,
               rng: random.Random | None = None,
               limiter_clock: Callable[[], float] = time.monotonic,
               steady_clock: Callable[[], float] | None = None,
               disk_free: Callable[[Path], int | None] = storage.free_bytes) -> FastAPI:
    """Build the coordinator. `clock` and `rng` are injectable so tests are deterministic.
    `clock` is the server clock; the coordinator never writes a time earlier than one it
    already wrote and refuses to start far behind the ledger (`ledger-clock-v1`,
    app/ledger_clock.py). `steady_clock` (default: time.monotonic for the real clock, the
    injected clock itself in tests) is only used to notice clock steps.
    The default `rng` uses the OS's secure randomness, so workers can't predict audits.
    `limiter_clock` drives the request limits (app/rate_limit.py), which measure real
    elapsed time rather than the coordinator's job clock. `disk_free` reads the free space
    on the ledger's disk (`storage-full-v1`, app/storage.py); tests pass a fake."""
    rng = rng or random.SystemRandom()
    settings = settings or get_settings()
    if settings.points_table and dict(settings.points_table).keys() != tasks.EXECUTORS.keys():
        raise ValueError("points_table must list every task type exactly once")
    # `code-before-keys-v1`: the code check comes before the key is loaded or made (before
    # 0.5.190 it ran only when serving began, after this line had already opened the key).
    try:
        code_files.enforce("coordinator", "loading or making its signing key")
    except code_files.CodeFilesError as exc:
        log.error("coordinator not started", extra={"reason": str(exc),
                                                    "rule": code_files.RULE})
        raise
    # Threat model #9: only the coordinator holds the private key; workers get the public one.
    signer = ManifestSigner.load_or_create(settings.resolved_signing_key_path())
    # Planned rotations (app/key_rotation.py): the public handover chain must end on the key
    # just loaded. Jobs signed by a retired key of this coordinator are re-signed on claim.
    rotations = key_rotation.check_current_key(settings.resolved_signing_key_path(),
                                               signer.public_key_hex)
    retired = key_rotation.retired_keys(rotations)
    # `handover-key-v1`: the offline key's PUBLIC half, announced so workers can pin it.
    handover_key = (settings.handover_public_key or "").strip().lower() or None
    if handover_key and handover_key in retired | {signer.public_key_hex}:
        raise SigningKeyError("COORDINATOR_HANDOVER_PUBLIC_KEY must be a separate offline key, "
                              "not a coordinator signing key")
    if settings.reward_scoring not in rewards.SCORING_RULES:  # fail at start, not mid-report
        raise ValueError(f"unknown reward scoring rule {settings.reward_scoring!r}")
    handover_announcement = (key_rotation.announcement(signer, handover_key)
                             if handover_key else None)
    log.info("manifest signing key loaded", extra={"fingerprint": signer.fingerprint,
                                                   "rotations": len(rotations)})
    ledger = Ledger(settings.database_path, rng=rng,
                    active_seconds=settings.auditor_active_seconds,
                    assign_seconds=settings.audit_assign_seconds,
                    # Hidden tests aimed at a trust tier use the same rule as the audit rate.
                    tier_of=lambda h: audit_policy.decide_for(h, settings).tier,
                    # `auditor-pick-v1`: who may be picked to audit or break a tie.
                    auditor_pick=settings.auditor_pick,
                    # `tiebreak-trust-v1`: whether a tie-breaker's majority needs trusted rigs.
                    tiebreak_decides=settings.tiebreak_decides,
                    # `stale-model-v1`: jobs made for a model file that isn't pinned here
                    # now are held back instead of handed to rigs that must refuse them.
                    stale_checker=tasks.stale_model_checker,
                    # `release-with-work-v1`: held jobs come out with batched normal work.
                    release_with_work_max=settings.release_with_work_max_seconds,
                    # `audit-tier-v2`: only recent checks count towards leaving "new".
                    trust_window_seconds=audit_policy.trust_days(settings) * 86400)
    # `practice-guard-v1`: read once. A ledger can only become a practice ledger while it is
    # a new file (app/practice_ledger.py), and this one exists now, so this can't change.
    practice = ledger.is_practice()
    if practice:
        # `practice-ledger-v1`: right for a rehearsal coordinator, wrong for the real one
        # (nothing earned here can ever be signed or published).
        log.warning("serving a practice ledger: its points are never signed or published; "
                    "if this should be the real coordinator, check DATABASE_PATH",
                    extra={"database_path": str(settings.database_path)})
    # `storage-full-v1`: refuse new work under DISK_RESERVE_MB, warn under DISK_WARN_MB.
    disk = storage.StorageGuard(settings.database_path, settings.disk_reserve_mb,
                                settings.disk_warn_mb, disk_free)
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        """`recheck-release-v1`: while the coordinator runs, a small timer thread releases
        held re-checks at their own (random) second, not at the moment some rig happens to
        call: a release inside a rig's request would share that request's second with its
        lease or accepted result, a new tell. Errors are logged and retried next tick.
        `public-counts-timer-v1`: the same thread takes each window's public readings at
        its first tick in the window (app/public_counts.py).
        `one-coordinator-v1` (app/coordinator_lock.py): first, take the ledger's
        coordinator lock, so a second serving process on the same ledger (uvicorn
        `--workers 4`, a second `uvicorn`) refuses to start instead of multiplying the
        limits, lock-outs and timer that live in this process's memory.
        `code-files-v1` (app/code_files.py) comes before all of it: when other accounts
        can change the code this coordinator runs, it doesn't start."""
        try:
            code_files.enforce("coordinator")
        except code_files.CodeFilesError as exc:
            log.error("coordinator not started", extra={"reason": str(exc),
                                                        "rule": code_files.RULE})
            raise
        # `plain-path-v1`: httptools drops an `http://host` part and a `#` fragment before
        # the app sees the path, so say so when uvicorn was started without --http h11.
        note = plain_path.parser_note(sys.argv, plain_path.httptools_installed())
        if note is not None:
            log.warning("request parser hides part of the target",
                        extra={"reason": note, "rule": plain_path.RULE})
        # `slow-client-v1`: uvicorn's own command can't add the connection limits.
        app.state.slow_client_note = slow_client.start_note(sys.argv)
        if app.state.slow_client_note is not None:
            log.warning("slow clients aren't cut off",
                        extra={"reason": app.state.slow_client_note,
                               "rule": slow_client.RULE})
        try:
            held = coordinator_lock.take(settings.database_path)
        except (coordinator_lock.CoordinatorRunning, secret_file.UnsafeFileError) as exc:
            log.error("coordinator not started", extra={"reason": str(exc),
                                                        "rule": coordinator_lock.RULE})
            raise
        app.state.coordinator_lock = held
        # `key-lock-v1` (app/key_lock.py): a shared lock on the signing key while serving,
        # so `key_rotation rotate` refuses until this coordinator stops (it would go on
        # serving and signing with the retired key in memory). A rotation that ran between
        # loading the key above and this point is caught by comparing the file again.
        try:
            key_held = key_lock.serving(settings.resolved_signing_key_path())
        except (key_lock.KeyBusy, secret_file.UnsafeFileError) as exc:
            held.release()
            log.error("coordinator not started", extra={"reason": str(exc),
                                                        "rule": key_lock.RULE})
            raise
        try:
            on_disk = ManifestSigner.load(settings.resolved_signing_key_path())
            if (on_disk.public_key_hex != signer.public_key_hex
                    or len(key_rotation.check_current_key(
                        settings.resolved_signing_key_path(), signer.public_key_hex))
                    != len(rotations)):
                raise key_lock.KeyBusy(
                    "the signing key changed while the coordinator was starting (a key "
                    "rotation ran in between); start the coordinator again to load the new "
                    "key")
        except (SigningKeyError, OSError, ValueError) as exc:
            key_held.release()
            held.release()
            log.error("coordinator not started", extra={"reason": str(exc),
                                                        "rule": key_lock.RULE})
            raise
        app.state.signing_key_lock = key_held
        stop = threading.Event()
        tick = settings.recheck_release_tick_seconds

        def run() -> None:
            # `public-counts-timer-v1`: the same timer takes each window's public readings
            # (first thing, then on every tick; a no-op inside a window). Each step has its
            # own guard, so a failing read never stops the releases, nor the other way round.
            while True:
                try:
                    app.state.refresh_public_counts()
                except Exception as exc:  # noqa: BLE001 - keep the timer alive
                    log.error("public counts reading failed",
                              extra={"error_type": type(exc).__name__,
                                     "rule": public_counts.TIMER_RULE})
                if stop.wait(tick):
                    return
                try:
                    app.state.release_held()
                except Exception as exc:  # noqa: BLE001 - keep the timer alive
                    log.error("re-check release failed",
                              extra={"error_type": type(exc).__name__})
        thread = None
        if tick > 0:
            thread = threading.Thread(target=run, name="bnh-recheck-release", daemon=True)
            thread.start()
        try:
            yield
        finally:
            stop.set()
            if thread is not None:
                thread.join(timeout=max(5.0, 2 * tick))
            key_held.release()
            held.release()

    # `no-get-body-v1`: no trailing-slash redirect. A 307 built from the request's Host (and
    # X-Forwarded-Proto) was followed by `curl -L`, which sent the token again, over http
    # behind an https proxy that sets no X-Forwarded-Proto. A trailing slash is a plain 404.
    # `no-framework-pages-v1` (app/no_framework_pages.py): none of FastAPI's own pages
    # (/docs, /redoc, /openapi.json). Swagger UI loaded its code from a CDN into the
    # coordinator's own origin, past the browser guard, with a form for the operator token.
    app = FastAPI(title="Boats N Hoes Useful-Compute MVP", version="0.5.0", lifespan=lifespan,
                  redirect_slashes=False, **no_framework_pages.OPTIONS)
    app.state.ledger = ledger
    app.state.storage = disk
    app.state.settings = settings
    app.state.signer = signer
    limiter = rate_limit.RateLimiter(settings.rate_limit_per_minute, settings.auth_failure_limit,
                                     settings.auth_failure_window_seconds, limiter_clock,
                                     ipv6_prefix=settings.ipv6_client_prefix,
                                     max_clients=settings.rate_limit_max_clients)
    app.state.limiter = limiter
    browser_refusals = browser_guard.Refusals()
    app.state.browser_refusals = browser_refusals
    # `log-budget-v1` (app/log_budget.py): request log lines per client and in all, so a
    # flood (refused or not, `/health` included) can't fill the disk through the log.
    line_budget = log_budget.LogBudget(settings.log_lines_per_client_per_minute,
                                       settings.log_lines_per_minute, limiter_clock,
                                       max_clients=settings.rate_limit_max_clients)
    app.state.line_budget = line_budget
    # `input-limits-v1` (app/input_limits.py): body size and nesting limits. Added before the
    # request logger below, so it runs inside it: refused bodies are still logged and counted.
    app.add_middleware(input_limits.BodyLimit, max_bytes=settings.max_body_bytes)
    app.add_exception_handler(RequestValidationError, input_limits.validation_error)
    # `public-counts-v1` (threat model #14): public job counts are batched per window.
    batched_counts = public_counts.BatchedCounts(settings.public_counts_interval_seconds,
                                                 ledger.status_counts)
    # `ledger-pages-v1`: the public ledger's consistency check reads the whole ledger, so
    # the public sees it taken once per window too (same windows); the operator, live.
    def ledger_summary(cutoff: int | None) -> dict[str, Any]:
        """The parts of the ledger reply that read the whole ledger: point totals (results
        accepted after `cutoff` count as pending) and the consistency check."""
        return {"total_simulated_points": ledger.total_points(),
                "points_by_status": ledger.points_by_status(cutoff),
                "consistency_problems": ledger.check_consistency()}

    # `ledger-pages-v1`: the public gets that summary taken once per counts window, with
    # the public settle delay as of the moment it was taken; the operator, live.
    batched_summary = public_counts.BatchedCounts(
        settings.public_counts_interval_seconds,
        lambda: ledger_summary(now() - settings.public_settle_delay_seconds
                               if settings.public_settle_delay_seconds else None))
    app.state.public_snapshots = (batched_counts, batched_summary)

    def refresh_public_counts() -> None:
        """`public-counts-timer-v1` (app/public_counts.py): the timer takes each window's
        public readings when the window starts, so no rig chooses their moment by being the
        first to ask. Tests call it directly."""
        t = now()
        batched_counts.refresh(t)
        batched_summary.refresh(t)
    app.state.refresh_public_counts = refresh_public_counts
    # Threat model #17 follow-up: behind a listed proxy, limits apply to the real client.
    resolver = client_address.ClientResolver(
        client_address.parse_trusted_proxies(settings.trusted_proxies))
    app.state.client_resolver = resolver
    if resolver.trusted:
        log.info("trusted proxies configured", extra={"trusted_proxies": len(resolver.trusted)})

    def client_of(request: Request) -> str:
        """The client's address, worked out once per request (it is counted for the
        operator health page) and kept in the request scope for later lookups."""
        cached = request.scope.get("bnh_client")
        if cached is None:
            peer = request.client.host if request.client else "unknown"
            cached = resolver.resolve(peer, request.headers.getlist("x-forwarded-for"))
            request.scope["bnh_client"] = cached
        return cached

    # `ledger-clock-v1`: max(server clock, newest time written), never decreasing; raises
    # ClockBehindError here if the clock is far behind the ledger.
    ledger_clock = LedgerClock(clock, steady_clock or default_steady(clock),
                               ledger.latest_time(), settings.clock_behind_limit_seconds,
                               settings.clock_step_warn_seconds)
    app.state.ledger_clock = ledger_clock

    def now() -> int:
        return ledger_clock()
    app.state.now = now
    started_at = now()

    @app.middleware("http")
    async def log_requests(request: Request, call_next: Callable[..., Any]) -> Any:
        """One structured line per request: path only (no query, headers or body), status
        and duration. The request id is echoed back so a worker's error can be matched
        to the coordinator's log line."""
        request_id = (observability.safe_request_id(request.headers.get("x-request-id"))
                      or uuid.uuid4().hex)
        # `request-line-v1`: an unknown method or an overlong path is logged cut short, so
        # no request can make the log line longer than a few hundred bytes.
        fields = {"request_id": request_id,
                  "method": request_line.logged_method(request.method),
                  "path": request_line.logged_path(request.url.path)}
        started = time.perf_counter()
        # `head-size-v1`: more header lines or a bigger head than any client of ours sends
        # (100 lines, 8,192 bytes) is refused first of all, before any other guard reads the
        # header list, with the connection closed: 431, whichever reader took it in.
        oversize = head_size.problem(request.scope)
        # `log-budget-v1`: this request's log lines are paid for out of its client's budget
        # and the shared one; with none left it is answered as usual but not logged (a 5xx
        # or an exception always is). A head too large is counted under the address that
        # connected, so its thousands of header lines are never walked for X-Forwarded-For.
        budget_key = (limiter.key(request.client.host if request.client else "unknown")
                      if oversize is not None else limiter.key(client_of(request)))
        if line_budget.allow(budget_key):
            req_log, req_access = log, access_log
        else:
            req_log = req_access = log_budget.SILENT
        skipped = line_budget.summary_due()
        if skipped is not None:
            log.warning("log lines skipped", extra=skipped | {"rule": log_budget.RULE})
        if oversize is not None:
            req_log.warning("request head too large", extra={"rule": head_size.RULE})
            response = JSONResponse(status_code=431,
                                    content={"detail": f"request header fields too large: "
                                                       f"{oversize[1]}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `one-frame-v1`: a body whose length is given two ways (Content-Length and
        # Transfer-Encoding, or a coding we don't apply) is refused first, before it is
        # counted or any token is looked at, and the connection is closed, so bytes a proxy
        # in front passed on as body can never be read here as a second request.
        framing = body_framing.problem(request.scope)
        if framing is not None:
            req_log.warning("ambiguous body framing refused", extra={"rule": body_framing.RULE})
            response = JSONResponse(status_code=400,
                                    content={"detail": f"ambiguous request: {framing}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `length-only-v1`: a chunked body can end with header lines sent after it (a
        # trailer). httptools adds them to the request's own headers before any of our code
        # runs, so a token sent after the body got in while a proxy checking the headers
        # never saw it. No client of ours sends one, so any Transfer-Encoding gets 411 and
        # the connection is closed, before it is counted or any token is looked at.
        unframed = length_only.problem(request.scope)
        if unframed is not None:
            req_log.warning("chunked body refused", extra={"rule": length_only.RULE})
            response = JSONResponse(status_code=411,
                                    content={"detail": f"length required: {unframed}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-head-v1`: a request head uvicorn's two parsers read differently (a version
        # but HTTP/1.0 or 1.1, no Host or two, a control character in a header value, a
        # Content-Length not written one plain way) is refused next, with the connection
        # closed, before it is counted or any token is looked at.
        head = plain_head.problem(request.scope)
        if head is not None:
            status, why = head
            req_log.warning("ambiguous request head refused", extra={"rule": plain_head.RULE})
            prefix = "http version not supported" if status == 505 else "ambiguous request"
            response = JSONResponse(status_code=status,
                                    content={"detail": f"{prefix}: {why}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `request-line-v1`: a method that isn't one of the standard nine in capitals (`get`,
        # `FOO`, 14,000 `X`s) gets 501, and a path over 256 bytes or a query over 2,048 gets
        # 414, next, with the connection closed, before it is counted or any token is looked
        # at: no client of ours sends either, and both used to be written whole to the log.
        line = request_line.problem(request.scope)
        if line is not None:
            status, why = line
            req_log.warning("request line refused", extra={"rule": request_line.RULE,
                                                       "status": status})
            prefix = "not implemented" if status == 501 else "uri too long"
            response = JSONResponse(status_code=status,
                                    content={"detail": f"{prefix}: {why}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `no-upgrade-v1`: a request asking to switch protocols (an `Upgrade` header, or
        # `upgrade` in `Connection`) is refused next, with the connection closed: the
        # coordinator speaks only HTTP/1, and a reader in front that thinks the connection
        # switched would pass on what follows unread while the coordinator reads it as HTTP.
        switch = no_upgrade.problem(request.scope)
        if switch is not None:
            req_log.warning("protocol switch refused", extra={"rule": no_upgrade.RULE})
            response = JSONResponse(status_code=400,
                                    content={"detail": f"ambiguous request: {switch}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `no-get-body-v1`: a GET (or any method but POST, PUT and PATCH) that declares a body
        # is refused next, with the connection closed: a reader in front may take the request
        # to end at its head and pass the body on as the next request, while the coordinator
        # would read the start of the next request as this one's body (RFC 9110 9.3.1).
        bodiless = no_get_body.problem(request.scope)
        if bodiless is not None:
            req_log.warning("body on a bodiless request refused", extra={"rule": no_get_body.RULE})
            response = JSONResponse(status_code=400,
                                    content={"detail": f"ambiguous request: {bodiless}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-path-v1`: a path two readers could route differently (`%2F` that uvicorn
        # decodes and a proxy may not, `http://host/...`, a fragment, `..`) is refused next,
        # before it is counted or any token is looked at.
        target = plain_path.problem(request.scope)
        if target is not None:
            req_log.warning("ambiguous request path refused", extra={"rule": plain_path.RULE})
            response = JSONResponse(status_code=400,
                                    content={"detail": f"ambiguous request: {target}"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-query-v1`: a query string written any way but the one plain way (`sign=1` or
        # `sign=on` for `sign=true`, `si%67n`, `until=1_0` or `+10` or `010`, `+`, `;`) is
        # refused next, before it is counted or any token is looked at: the framework reads
        # all of those as the plain spelling, a reader in front may not.
        unplain = plain_query.problem(request.scope)
        if unplain is not None:
            status, why = unplain
            req_log.warning("ambiguous query refused", extra={"rule": plain_query.RULE})
            prefix = "ambiguous request" if status == 400 else "invalid query"
            response = JSONResponse(status_code=status, content={"detail": f"{prefix}: {why}"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-type-v1`: a body not declared as plain `application/json` (another charset,
        # a `+json` type, an extra parameter, another spelling) is refused next, with the
        # connection closed and the body unread, before it is counted or any token is
        # looked at: the coordinator reads every body as UTF-8 JSON, a reader in front may not.
        mistyped = plain_type.problem(request.scope)
        if mistyped is not None:
            req_log.warning("body type refused", extra={"rule": plain_type.RULE})
            response = JSONResponse(status_code=415,
                                    content={"detail": f"unsupported media type: {mistyped}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-coding-v1`: a request that says its body is coded (`Content-Encoding`: gzip,
        # br, an unknown coding, even `identity`) is refused next, with the connection closed
        # and the body unread: the coordinator never unpacks a body, a reader in front may.
        coded = plain_coding.problem(request.scope)
        if coded is not None:
            req_log.warning("body coding refused", extra={"rule": plain_coding.RULE})
            response = JSONResponse(status_code=415,
                                    content={"detail": f"unsupported media type: {coded}"},
                                    headers={"Connection": "close",
                                             "Accept-Encoding": plain_coding.ACCEPTED})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `whole-body-v1`: a request that says its body is only part of something bigger
        # (`Content-Range`) or carries a body checksum the coordinator never checks
        # (`Content-MD5`, `Digest`, `Content-Digest`, `Repr-Digest`) is refused next, with the
        # connection closed and the body unread: a reader in front may join the parts or
        # check the sum, the coordinator would take the body as whole and unchanged.
        unwhole = whole_body.problem(request.scope)
        if unwhole is not None:
            req_log.warning("partial or checksummed body refused", extra={"rule": whole_body.RULE})
            response = JSONResponse(status_code=400,
                                    content={"detail": f"ambiguous request: {unwhole}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `plain-expect-v1`: an `Expect` header other than one plain `100-continue` (an
        # unknown expectation, an empty value, a list, the header twice) gets 417 next, with
        # the connection closed and the body unread: uvicorn's two readers act on those
        # differently, a proxy in front may refuse them, and the coordinator used to ignore them.
        unmet = plain_expect.problem(request.scope)
        if unmet is not None:
            req_log.warning("expectation refused", extra={"rule": plain_expect.RULE})
            response = JSONResponse(status_code=417,
                                    content={"detail": f"expectation failed: {unmet}"},
                                    headers={"Connection": "close"})
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        # `browser-guard-v1`: a request from a web page (address trick or another site) is
        # refused before it is counted, so a page can't use up or lock out this address.
        refused = browser_guard.check(request.headers, request.url.path, settings.allowed_hosts)
        if refused:
            browser_refusals.record(refused)
            req_log.warning("browser request refused", extra={
                "reason": refused, "rule": browser_guard.RULE,
                "host": browser_guard.shown_host(request.headers)})
            response = browser_guard.refusal(refused)
            response.headers["X-Request-ID"] = request_id
            req_access.info("request", extra=fields | {
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            return response
        blocked = limiter.check(client_of(request), request.url.path)
        # `guess-slot-v1`: a guessable token takes a slot before it is checked, so a burst
        # of wrong tokens sent at the same moment can't all be checked before the first
        # failure is counted. Freed only after the failure (if any) was recorded.
        guess = (not blocked and request.url.path not in rate_limit.EXEMPT_PATHS
                 and carries_guessable_token(request))
        if guess:
            blocked = limiter.start_guess(client_of(request))
            guess = blocked is None
            # `guess-slot-v2`: the AuthRefused handler sees this (same request scope), turns
            # the slot into the failure in one step and clears it, so it is given back once.
            request.state.guess_slot = guess
        try:
            if blocked:
                reason, retry_after = blocked
                # The client's address is never logged, only a tag that groups its lines.
                req_log.warning("request limited", extra={
                    "reason": reason, "retry_after": retry_after,
                    "client_tag": limiter.tag(client_of(request))})
                detail = LIMITED_DETAIL.get(reason, "too many requests; slow down")
                response = JSONResponse(status_code=429, content={"detail": detail},
                                        headers={"Retry-After": str(retry_after)})
            elif (early := expect_auth.problem(request.scope)) is not None:
                # `expect-auth-v1`: the body is held back behind `Expect` and the route needs
                # a credential the head doesn't carry, so the route's own "missing" answer
                # goes out before anything asks for the body: no `100 Continue`, no body
                # sent, and `expect-close-v1` closes the connection. Not a failed login.
                response = missing_credential_reply(early)
            else:
                response = await call_next(request)
        except Exception:
            access_log.exception("request failed", extra=fields | {"status": 500})
            raise
        finally:
            if guess and getattr(request.state, "guess_slot", False):
                limiter.finish_guess(client_of(request))
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        level = logging.WARNING if response.status_code >= 500 else logging.INFO
        # `log-budget-v1`: a fault in the coordinator (5xx) is always logged.
        writer = access_log if response.status_code >= 500 else req_access
        writer.log(level, "request", extra=fields | {"status": response.status_code,
                                                     "duration_ms": duration_ms})
        return response

    def missing_credential_reply(kind: str) -> JSONResponse:
        """`expect-auth-v1`: what the route itself answers when its credential is missing,
        made by the route's own check so the early and the late answer can't differ."""
        check: dict[str, Callable[[], object]] = {
            expect_auth.OPERATOR: lambda: require_operator(None),
            expect_auth.JOB_CREATOR: lambda: require_job_creator(None, None),
            expect_auth.WORKER: lambda: authenticate_worker(None, None),
        }
        try:
            check[kind]()
        except AuthRefused:  # pragma: no cover - nothing was sent, so nothing can be wrong
            raise
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail},
                                headers=exc.headers)
        raise AssertionError(f"{expect_auth.RULE}: {kind} check let a missing credential in")

    @app.exception_handler(AuthRefused)
    async def count_auth_failure(request: Request, exc: AuthRefused) -> JSONResponse:
        slot_taken = bool(getattr(request.state, "guess_slot", False))
        request.state.guess_slot = False  # given back below, never again by the middleware
        if limiter.record_auth_failure(client_of(request), slot_taken=slot_taken):
            log.warning("client locked out", extra={
                "reason": "too many failed logins",
                "window_seconds": settings.auth_failure_window_seconds,
                "client_tag": limiter.tag(client_of(request))})
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail},
                            headers=exc.headers)

    @app.exception_handler(CoordinatorPaused)
    async def coordinator_paused(request: Request, exc: CoordinatorPaused) -> JSONResponse:
        """`pause-v1`: a polite "not now", not an error. The reason stays operator-only."""
        return JSONResponse(status_code=503, headers={"Retry-After": str(PAUSED_RETRY_AFTER)},
                            content={"detail": "coordinator is paused by its operator; "
                                     "try again later", "paused_since": exc.since})

    @app.exception_handler(storage.StorageLow)
    async def storage_low(request: Request, exc: storage.StorageLow) -> JSONResponse:
        """`storage-full-v1`: new work refused to keep room for results. How full the disk
        is stays operator-only (it would tell a stranger whether filling it is working)."""
        log.warning("new work refused: storage low", extra={
            "path": request.url.path, "free_mb": exc.free_mb,
            "reserve_mb": settings.disk_reserve_mb})
        return JSONResponse(status_code=503, content={"detail": storage.LOW_STORAGE_DETAIL},
                            headers={"Retry-After": str(storage.LOW_STORAGE_RETRY_AFTER)})

    @app.exception_handler(sqlite3.OperationalError)
    async def storage_failed(request: Request, exc: sqlite3.OperationalError) -> JSONResponse:
        """`storage-full-v1`: a write that failed because the disk is full or failing is a
        polite "try again later" (the transaction was undone, nothing changed), not a 500
        and a dropped connection. Any other database error is still a real error."""
        if not storage.is_storage_error(exc):
            raise exc
        disk.record_failed_write()
        # The error text can contain file paths: log its type and code, not the text.
        log.error("storage write failed", extra={
            "path": request.url.path, "error_type": type(exc).__name__,
            "sqlite_code": getattr(exc, "sqlite_errorcode", None),
            "free_mb": disk.free_mb()})
        return JSONResponse(status_code=503, content={"detail": storage.WRITE_FAILED_DETAIL},
                            headers={"Retry-After": str(storage.WRITE_FAILED_RETRY_AFTER)})

    def envelope(job: dict[str, Any]) -> JobEnvelope:
        return JobEnvelope(**{k: job[k] for k in JobEnvelope.model_fields})

    def new_job_fields(task_type: str, payload: str, reward_points: int, expires_at: int,
                       model_sha256: str | None) -> tuple[dict[str, Any], str]:
        fields = {
            "job_id": str(uuid.uuid4()),
            "task_type": task_type,
            "payload": payload,
            "payload_hash": sha256_text(payload),
            "reward_points": reward_points,
            "expires_at": expires_at,
            "schema_version": schemas.JOB_SCHEMA_VERSION,
            "model_sha256": model_sha256,
        }
        assert set(fields) == set(SIGNED_FIELDS)
        return fields, signer.sign(fields)

    def aimed_siblings(target_worker: str | None, t: int) -> dict[str, Any] | None:
        """`sibling-share-v1`: a test aimed at one named rig waits only for that rig, so the
        owner's other active rigs can see themselves passed over and tell it's a test.
        Re-checks and tier-aimed tests are shared with those rigs; a named aim can't be."""
        if target_worker is None:
            return None
        n = ledger.same_owner_active(target_worker, t)
        return {"rule": SIBLING_SHARE_RULE, "other_active_rigs_of_owner": n,
                "note": (SIBLING_SPOT_NOTE if n else None)}

    def jobs_on_other_model() -> dict[str, Any]:
        """`answer-model-v1`: open jobs whose signed model hash isn't the file pinned now
        (re-pinned or un-pinned since they were made), by kind. Operator-only."""
        counts = {"work": 0, "re_check": 0, "hidden_test": 0}
        stale = tasks.stale_model_checker()  # the same check that holds them back
        for job in ledger.open_model_jobs():
            if stale(job["task_type"], job["payload"], job["model_sha256"]):
                kind = {"work": "work", "challenge": "hidden_test"}.get(job["job_kind"],
                                                                       "re_check")
                counts[kind] += 1
        return {"rule": ANSWER_MODEL_RULE, "held_back_by": STALE_MODEL_RULE,
                "total": sum(counts.values()), **counts}

    def coordinator_pins() -> frozenset[str]:
        """`rig-fit-v1`: the model files pinned on the coordinator now (none if its registry
        can't be read; the held-back count already warns about that)."""
        try:
            return frozenset(e.sha256 for e in model_registry.load().values()
                             if e.pinned and e.sha256)
        except model_registry.RegistryError:
            return frozenset()

    def job_points(task_type: str, requested: int | None) -> int:
        """app/points.py: the table's number when POINTS_TABLE is set, else the request's."""
        try:
            return points.resolve(settings.points_table, task_type, requested)
        except points.PointsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def recheck_release_time(t: int) -> int:
        """`recheck-release-v1`: when a re-check made now comes out. A random whole second
        between RECHECK_DELAY_MIN_SECONDS and RECHECK_DELAY_MAX_SECONDS from now (the
        secure rng, so a rig can't predict it); `t` itself when the hold is off."""
        if settings.recheck_delay_max_seconds <= 0:
            return t
        return t + rng.randint(settings.recheck_delay_min_seconds,
                               settings.recheck_delay_max_seconds)

    def test_release_time(t: int) -> int:
        """`test-spread-v1` (code audit, thirty-sixth pass): when a hidden test sent now
        comes out. A random whole second between TEST_DELAY_MIN_SECONDS and
        TEST_DELAY_MAX_SECONDS from now, picked separately for every test, so a batch sent
        together doesn't appear in one second; `t` itself when the hold is off."""
        if settings.test_delay_max_seconds <= 0:
            return t
        return t + rng.randint(settings.test_delay_min_seconds,
                               settings.test_delay_max_seconds)

    def prepare_release(job: dict[str, Any], t: int) -> tuple[int, str]:
        """A held re-check coming out at `t`: same window as it was made with, counted from
        `t`, signed again with the current key over the new deadline."""
        window = int(job["expires_at"]) - int(job["release_at"])
        fields = {k: job[k] for k in SIGNED_FIELDS} | {"expires_at": t + window}
        return fields["expires_at"], signer.sign(fields)

    def release_held() -> int:
        """Release every held re-check that is due (`recheck-release-v1`). The release timer
        calls this every RECHECK_RELEASE_TICK_SECONDS; tests call it directly."""
        due = ledger.next_release()
        if due is None:
            return 0
        t = now()
        if due > t:
            return 0
        released = ledger.release_due(t, prepare_release)
        if released:
            log.info("re-checks released", extra={"count": released})
        return released
    app.state.release_held = release_held

    def current_signature(job: dict[str, Any]) -> dict[str, Any]:
        """Return the job with a signature from the current key. A job queued before a
        planned rotation still carries the retired key's signature; re-sign it, but only if
        that old signature really checks out against a key this coordinator handed over
        from. A signature that matches no key of ours (e.g. a row edited by hand) is sent
        unchanged, so the worker refuses it."""
        fields = {k: job[k] for k in SIGNED_FIELDS}
        if verify_manifest(fields, job["signature"], signer.public_key_hex):
            return job
        for old_key in retired:
            if verify_manifest(fields, job["signature"], old_key):
                new_signature = signer.sign(fields)
                ledger.replace_signature(job["job_id"], job["signature"], new_signature, now(),
                                         f"{fingerprint(old_key)} -> {signer.fingerprint}")
                log.info("job re-signed after key rotation",
                         extra={"job_id": job["job_id"], "old_fingerprint": fingerprint(old_key),
                                "fingerprint": signer.fingerprint})
                return job | {"signature": new_signature}
        log.warning("job signature matches no coordinator key", extra={"job_id": job["job_id"]})
        return job

    def validated_model_hash(task_type: str, payload: str) -> str | None:
        """Validate a new job's payload and return the pinned model hash it will carry."""
        executor = tasks.get(task_type)
        try:
            executor.validate(payload)
            return executor.model_sha256(payload)
        except tasks.TaskError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def standard_payload(task_type: str, payload: str) -> str:
        """`payload-form-v1` (code audit, thirty-fifth pass, threat model #11): a new job's
        payload as it will be stored, signed and handed to rigs. Before, it was signed the
        way its creator wrote it, so the private pool's hidden tests (written by the
        operator's tools) stood out from normal work (written by submitters' scripts) by
        spacing, key order, escapes or settings left out. Normal jobs and hidden tests go
        through the same rewrite, so the form says nothing about who made a job."""
        try:
            form = tasks.get(task_type).standard_form(payload)
        except tasks.TaskError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if len(form) > MAX_PAYLOAD_CHARS:
            raise HTTPException(status_code=422, detail=(
                f"payload is {len(form)} characters once written in the standard form "
                f"({tasks.PAYLOAD_FORM_RULE}: every setting filled in); the limit is "
                f"{MAX_PAYLOAD_CHARS}. Shorten the prompt"))
        return form

    def check_ttl_fits(task_type: str, payload: str, ttl_seconds: int) -> None:
        """`lease-fit-v1`: a job whose deadline comes before its own run limit can't be
        finished honestly; refuse it instead of letting rigs run it for nothing."""
        needed = tasks.lease_needed(task_type, payload)
        if ttl_seconds < needed:
            raise HTTPException(status_code=422, detail=(
                f"ttl_seconds must be at least {needed} for this job: its time limit plus "
                f"model check, plus {tasks.LEASE_GRACE_SECONDS} s for the network "
                f"({tasks.LEASE_RULE})"))

    def challenge_window(task_type: str, payload: str, asked: int | None) -> tuple[int, str]:
        """`test-window-v1` (code audit, thirty-fourth pass): a hidden test's deadline
        window (seconds from creation to `expires_at`). The window is in the signed job and
        on the public job page, so a test sent with its own fixed number (the private pool
        always sent 600 s) stood out from normal work queued with another (300 s by
        default). Left out, it is copied from a random one of the newest normal jobs of the
        same type that is long enough for this test (repeats kept, so common windows are
        picked as often as normal work uses them); with no such job, the window a normal
        job gets by default, or the shortest that fits. A number the operator sends is used
        as is, after the same `lease-fit-v1` check as normal work."""
        if asked is not None:
            check_ttl_fits(task_type, payload, asked)
            return asked, "as-asked"
        needed = tasks.lease_needed(task_type, payload)
        fits = [w for w in ledger.work_windows(task_type)
                if needed <= w <= MAX_CHALLENGE_TTL]
        if fits:
            return int(rng.choice(fits)), "copied-from-normal-work"
        return max(DEFAULT_JOB_TTL, needed), "default-no-normal-work"

    def challenge_points(task_type: str, asked: int | None) -> tuple[int, str]:
        """`test-points-v1` (code audit, fortieth pass): a hidden test's simulated points.
        They are in the signed job every rig gets, before it runs anything. With
        POINTS_TABLE set, the table's number (as for normal work; any other number is
        refused). Without a table, whoever queues a job picks its points, and the private
        pool never sent any, so every test paid the default 1 while normal work paid what
        the submitter sent: a rig could pick out every test by its points. Left out, they
        are now copied from a random one of the newest normal jobs of the same type
        (repeats kept, so common numbers are picked as often as normal work pays them);
        with no such job, the default. A number the operator sends is used as is."""
        if settings.points_table:
            return job_points(task_type, asked), "points-table"
        if asked is not None:
            return job_points(task_type, asked), "as-asked"
        paid = ledger.work_points(task_type)
        if paid:
            return int(rng.choice(paid)), "copied-from-normal-work"
        return job_points(task_type, None), "default-no-normal-work"

    def require_operator(token: str | None) -> None:
        expected = settings.operator_token
        if not expected:
            log.warning("operator auth refused", extra={"reason": "operator endpoints disabled"})
            raise HTTPException(status_code=403, detail="operator endpoints are disabled "
                                "(set OPERATOR_TOKEN)")
        if not token:
            log.warning("operator auth refused", extra={"reason": "operator token required"})
            raise HTTPException(status_code=403, detail="operator token required")
        if not hmac.compare_digest(token.encode(), expected.encode()):
            log.warning("operator auth refused", extra={"reason": "wrong operator token"})
            raise AuthRefused(status_code=403, detail="operator token required")

    def require_job_creator(operator: str | None, submitter: str | None) -> str:
        """POST /v1/jobs: the operator token or the submitter token. Returns which one.
        Without this anyone who can reach the coordinator could queue a job with up to
        1000 points and then claim it with their own rig (minting simulated points)."""
        if not settings.operator_token and not settings.submitter_token:
            log.warning("job creation refused", extra={"reason": "job creation disabled"})
            raise HTTPException(status_code=403, detail="job creation is disabled "
                                "(set OPERATOR_TOKEN or SUBMITTER_TOKEN)")
        if not operator and not submitter:
            log.warning("job creation refused", extra={"reason": "token required"})
            raise HTTPException(status_code=403, detail="X-Submitter-Token or "
                                "X-Operator-Token required to queue jobs")
        for sent, expected, role in ((operator, settings.operator_token, "operator"),
                                     (submitter, settings.submitter_token, "submitter")):
            if sent and expected and hmac.compare_digest(sent.encode(), expected.encode()):
                return role
        log.warning("job creation refused", extra={"reason": "wrong token"})
        raise AuthRefused(status_code=403, detail="X-Submitter-Token or X-Operator-Token "
                          "required to queue jobs")

    def authenticate_worker(authorization: str | None, claimed_id: str | None) -> str:
        """Return the worker id that owns the bearer key, or raise 401/403.
        If the request also names a worker id, it must be the key's own worker."""
        def refuse(code: int, reason: str, worker_id: str | None = None,
                   counted: bool = True) -> HTTPException:
            # Never log the key itself: only why it was refused and whose it was.
            log.warning("worker auth refused", extra={"reason": reason, "worker_id": worker_id,
                                                      "claimed_worker_id": claimed_id})
            headers = {"WWW-Authenticate": "Bearer"} if code == 401 else None
            # A wrong, revoked or someone else's key counts toward the lock-out; no key at
            # all is a setup mistake and doesn't.
            kind = AuthRefused if counted else HTTPException
            return kind(status_code=code, detail=reason, headers=headers)

        scheme, _, key = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not key.strip():
            raise refuse(401, "worker key required", counted=False)
        worker = ledger.worker_for_key(sha256_text(key.strip()))
        if worker is None:
            raise refuse(401, "unknown worker key")
        if worker["revoked_at"] is not None:
            raise refuse(403, "worker key revoked", worker["worker_id"])
        if claimed_id is not None and claimed_id != worker["worker_id"]:
            raise refuse(403, "key belongs to a different worker", worker["worker_id"])
        return str(worker["worker_id"])

    @app.get("/health")
    def health() -> Any:
        """Public liveness check for a monitor or load balancer: 200 if the coordinator can
        read its database, 503 if not. Deliberately says nothing about workers or audits."""
        body: dict[str, Any] = {"mode": "local-prototype",
                                "uptime_seconds": now() - started_at,
                                "job_schema": schemas.JOB_SCHEMA_VERSION,
                                "receipt_schema": schemas.RECEIPT_SCHEMA_VERSION}
        try:
            ledger.ping()
            counts = batched_counts.view(now())
            pause = ledger.pause_state()
        except Exception as exc:  # noqa: BLE001 - any database failure means "down"
            # The error text can contain file paths: log its type, don't return it.
            log.error("health check failed", extra={"check": "database",
                                                    "error_type": type(exc).__name__})
            return JSONResponse(status_code=503, content=body | {
                "status": "down", "checks": {"database": "error", "signing_key": "loaded"}})
        # `pause-v1`: public, so rigs and a status page can tell "paused" from "down".
        # Still 200: results for jobs leased before the pause are accepted. No reason here.
        return body | {"status": "paused" if pause else "ok", "accepting_work": pause is None,
                       "paused_since": pause["since"] if pause else None, **counts,
                       "checks": {"database": "ok", "signing_key": "loaded"}}

    @app.get("/v1/operator/health")
    def operator_health(x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only: workers, queue, audits waiting for someone eligible, recent events
        and the ledger's self-checks, plus plain-language warnings. Read-only."""
        require_operator(x_operator_token)
        t = now()
        snap = ledger.health_snapshot(t)
        problems = ledger.check_consistency()
        warnings: list[str] = []
        if getattr(app.state, "slow_client_note", None):
            warnings.append(app.state.slow_client_note)
        pause = ledger.pause_state()
        if pause:
            warnings.append(f"coordinator PAUSED since {pause['since']} ({t - pause['since']} s, "
                            f"by {pause['by']}): no jobs handed out or created, no new rigs. "
                            f"Reason: {pause['reason']}. Resume on the server with "
                            "`python -m app.incident resume`")
        if snap["workers"]["active"] == 0:
            warnings.append(f"no active workers in the last {settings.auditor_active_seconds} "
                            "seconds")
        waiting = snap["audits"]["waiting_for_auditor"]
        if waiting:
            warnings.append(f"{waiting} audit/tie-breaker job(s) waiting for an eligible "
                            "auditor: needs an active worker with a different owner")
        aimed_waiting = snap["aimed_tests"]["waiting_for_rig"]
        if aimed_waiting:
            warnings.append(f"{aimed_waiting} aimed hidden test(s) waiting for a rig: no "
                            "active rig in that trust tier, the named rig is revoked, or no "
                            "rig it is aimed at can run it now (task type or model file; "
                            "see rig_fit)")
        if snap["queue"]["overdue_leases"]:
            warnings.append(f"{snap['queue']['overdue_leases']} lease(s) past due; they are "
                            "requeued on the next worker request")
        if snap["audits"]["release_overdue"]:
            warnings.append(f"{snap['audits']['release_overdue']} re-check(s) more than "
                            f"{RELEASE_OVERDUE_SECONDS} s past their release time: the "
                            "coordinator's release timer isn't running "
                            "(RECHECK_RELEASE_TICK_SECONDS), so they can't be handed out")
        if snap["hidden_tests"]["release_overdue"]:
            warnings.append(f"{snap['hidden_tests']['release_overdue']} hidden test(s) more "
                            f"than {RELEASE_OVERDUE_SECONDS} s past their release time: the "
                            "coordinator's release timer isn't running "
                            "(RECHECK_RELEASE_TICK_SECONDS), so they can't be handed out")
        if snap["queue"]["past_deadline"]:
            warnings.append(f"{snap['queue']['past_deadline']} job(s) past their deadline; "
                            "they expire on the next worker request")
        struck = sorted(w for w, h in ledger.audit_history().items() if h["strikes"])
        if struck:
            warnings.append(f"{len(struck)} worker(s) with a strike (failed hidden test or "
                            f"outvoted): {', '.join(struck)}. Their results are now re-checked "
                            "more often; look at /v1/workers/<id>/trust and decide whether to "
                            "revoke")
            if settings.auditor_pick == "uniform":
                # Threat model #4/#6: a caught rig still has the same chance to audit
                # others, or to be the deciding vote in a tie-breaker.
                warnings.append("rigs with a strike can still be picked to audit others or "
                                "break ties (AUDITOR_PICK=uniform); AUDITOR_PICK=trusted-first "
                                "uses them only when nobody else is eligible")
        # Threat model #4 follow-up: a rig that keeps letting its audits go.
        follow = ledger.audit_follow_through()
        droppers = sorted(w for w, f in follow.items() if f["dropped"] >= settings.audit_drop_warn)
        if droppers:
            warnings.append(f"{len(droppers)} worker(s) dropped {settings.audit_drop_warn} or more "
                            f"assigned audit/tie-breaker job(s): {', '.join(droppers)}. Often just "
                            "a rig that went offline, but a rig skipping checks it doesn't like "
                            "looks the same; see audit_follow_through in /v1/workers/<id>/trust "
                            "(rigs busy with older jobs are not counted: not_reached)")
        # Threat model #7: held results the software can't settle on its own.
        queue = review.review_queue(ledger, t)
        if queue["counts"]["needs_review"]:
            warnings.append(f"{queue['counts']['needs_review']} held case(s) need a person "
                            "(stuck dispute, three different answers, or a failed hidden "
                            "test): see /v1/operator/review")
        # `agree-rule-v1`: held cases judged under a tolerance rule this build no longer uses.
        if queue["rule_changed"]:
            warnings.append(f"{queue['rule_changed']} held case(s) were judged under a "
                            "tolerance rule that has since changed, so their status may not "
                            "match today's rule: see rule_changed in /v1/operator/review and "
                            "re-judge them by hand")
        # Threat model #3 (`vouch-check-v1`): rigs that agreed with a rig later caught and
        # that nothing has checked independently yet.
        vouch = vouches.vouch_report(ledger, t)
        if vouch["unchecked_leads"]:
            waiting = len(vouch["unchecked_leads"]) - len(vouch["leads_to_test"])
            warnings.append(f"{len(vouch['unchecked_leads'])} rig(s) agreed with a rig that "
                            f"was later caught and never passed a hidden test of their own: "
                            f"{', '.join(vouch['unchecked_leads'])}. Could be honest, could "
                            "be a friend confirming fakes; aim a hidden test at each "
                            "(target_worker, or target_owner when its owner runs other "
                            "cards, or `python -m app.challenge_pool issue-leads`)"
                            + (f"; {waiting} already have one waiting" if waiting else "")
                            + ". See /v1/operator/vouches")
        # app/rate_limit.py: someone keeps sending wrong keys/tokens/codes.
        limits = limiter.snapshot() | {"proxies": resolver.snapshot()}
        warnings.extend(resolver.warnings())
        warnings.extend(browser_guard.warnings(browser_refusals))  # `browser-guard-v1`
        warnings.extend(line_budget.warnings())  # `log-budget-v1`
        if limits["locked_out_clients"]:
            warnings.append(f"{len(limits['locked_out_clients'])} client address(es) locked out "
                            "after repeated wrong keys, tokens or enrollment codes: see "
                            "rate_limits. Could be a misconfigured rig or someone guessing")
        # `client-prefix-v1`: the client table filled up with clients it couldn't forget.
        if limits["since_start"]["overflow_requests"]:
            warnings.append(f"{limits['since_start']['overflow_requests']} request(s) came from "
                            f"new clients while the limiter already held "
                            f"{limits['max_tracked_clients']} clients it couldn't forget, so "
                            "they shared one overflow bucket and lock-out (slower for "
                            "newcomers). Usually many addresses sending wrong keys or tokens: "
                            "see locked_out_clients, or raise RATE_LIMIT_MAX_CLIENTS")
        # Threat model #16 follow-up: a submitter token without a points table can queue
        # jobs worth up to 1000 points for a friend's rig to claim.
        if settings.submitter_token and not settings.points_table:
            warnings.append("SUBMITTER_TOKEN is set but POINTS_TABLE isn't, so whoever holds "
                            f"the submitter token picks each job's points (up to "
                            f"{points.MAX_POINTS}); set POINTS_TABLE to fix points per task type")
        # `settings-names-v1`: unknown or overridden setting names found at start.
        warnings.extend(f"setting name: {w}" for w in settings.settings_warnings)
        # `test-reuse-v2`: hidden tests that share an input (or a near copy of one) with
        # another hidden test.
        reuse = ledger.test_reuse()
        if reuse["open_sharing_input"]:
            warnings.append(f"{reuse['open_sharing_input']} open hidden test(s) use the same "
                            "input as another hidden test (ignoring case, spacing, "
                            "punctuation and settings like the seed); rigs that compare "
                            "notes could spot them. Prefer a fresh input for each test")
        # `test-window-v1`: hidden tests whose deadline window gives them away.
        windows = ledger.test_windows()
        if windows["unlike_work"]:
            warnings.append(f"{windows['unlike_work']} open hidden test(s) have a deadline "
                            "window (seconds from creation to deadline) that none of the "
                            f"newest {windows['work_jobs_compared']} normal jobs of the same "
                            "type has, so a rig can pick them out by it (threat model #11). "
                            "Leave ttl_seconds out (challenge_pool: leave --ttl out) to copy "
                            "one from normal work")
        # `test-points-v1`: hidden tests whose points give them away.
        test_points = ledger.test_points()
        if test_points["unlike_work"]:
            warnings.append(f"{test_points['unlike_work']} open hidden test(s) pay a number of "
                            "points that none of the newest "
                            f"{test_points['work_jobs_compared']} normal jobs of the same type "
                            "pays, so a rig can pick them out by it (threat model #11). Leave "
                            "reward_points out to copy them from normal work, or set "
                            "POINTS_TABLE")
        # `test-settings-v1`: hidden tests whose settings normal work never uses.
        test_settings = ledger.test_settings()
        if test_settings["unlike_work"]:
            warnings.append(f"{test_settings['unlike_work']} open hidden test(s) use a value "
                            f"for {', '.join(test_settings['settings'])} that none of the "
                            f"newest {test_settings['work_jobs_compared']} normal jobs of the "
                            "same type uses, while normal work keeps to a few values, so a "
                            "rig can pick them out by it (threat model #11). Write tests with "
                            "the settings normal work uses; see hidden_test_settings")
        # `test-range-v1`: hidden tests whose number settings lie outside normal work's spread.
        test_ranges = ledger.test_ranges()
        if test_ranges["outside_work_range"]:
            warnings.append(f"{test_ranges['outside_work_range']} open hidden test(s) use a "
                            f"value for {', '.join(test_ranges['settings'])} well outside the "
                            f"range the newest {test_ranges['work_jobs_compared']} normal jobs "
                            "of the same type spread it over, so a rig can pick them out by it "
                            "(threat model #11). Pick test values from the same range normal "
                            "work uses; see hidden_test_ranges")
        # `test-grid-v1`: hidden tests whose number settings are off the step normal work uses.
        test_grids = ledger.test_grids()
        if test_grids["off_work_grid"]:
            warnings.append(f"{test_grids['off_work_grid']} open hidden test(s) use a value "
                            f"for {', '.join(test_grids['settings'])} that is off the step "
                            f"every one of the newest {test_grids['work_jobs_compared']} "
                            "normal jobs of the same type sits on, so a rig can pick them out "
                            "by it (threat model #11). Pick test values the way normal work "
                            "does; see hidden_test_grids")
        # `test-length-v1`: hidden tests whose question is much longer or shorter than normal work's.
        test_lengths = ledger.test_lengths()
        if test_lengths["unlike_work"]:
            warnings.append(f"{test_lengths['unlike_work']} open hidden test(s) have a question "
                            f"length ({', '.join(test_lengths['measures'])}) well outside the "
                            f"lengths the newest {test_lengths['work_jobs_compared']} normal "
                            "jobs of the same type use, so a rig can pick them out by it "
                            "(threat model #11). Write test questions about as long as normal "
                            "work's, on as many lines; see hidden_test_lengths")
        # `test-frame-v1`: hidden tests whose question isn't wrapped like normal work's.
        test_frames = ledger.test_frames()
        if test_frames["unlike_work"]:
            warnings.append(f"{test_frames['unlike_work']} open hidden test(s) differ by "
                            f"{', '.join(test_frames['traits'])} from what every one of the "
                            f"newest {test_frames['work_jobs_compared']} normal questions of "
                            "the same type shares (the same opening or ending words, or all "
                            "with or all without other alphabets, digits or outer spaces), so "
                            "a rig can pick them out by it (threat model #11). Write test "
                            "questions the way normal work's are written; see "
                            "hidden_test_frames")
        # `release-with-work-v1`: held jobs that waited for batched normal work in vain.
        held_release = ledger.held_release(t)
        if held_release["released_alone_recently"]:
            warnings.append(f"{held_release['released_alone_recently']} held re-check(s) or "
                            "hidden test(s) came out in the last hour without normal work, "
                            f"after waiting {held_release['max_wait_seconds']} s for the next "
                            "normal job of their type: normal work of that type arrives in "
                            "batches or on a schedule, so a job made alone between them "
                            "stands out (threat model #5, #11). Send normal work more often "
                            "or raise RELEASE_WITH_WORK_MAX_SECONDS, or queue it with "
                            "`python -m app.submit` (random moments, submit-pace-v1); see "
                            "held_release")
        # `steady-work-v1`: held jobs that shared a scheduled normal job's second.
        if held_release["released_on_beat_recently"]:
            beats = ", ".join(f"{t} every ~{g} s" for t, g in
                              held_release["scheduled_task_types"].items()) or "a schedule"
            warnings.append(f"{held_release['released_on_beat_recently']} held re-check(s) or "
                            "hidden test(s) came out in the last hour in the same second as "
                            "a normal job, because normal work arrives one at a time on a "
                            f"schedule ({beats}). That keeps them on the beat, but those "
                            "seconds have two jobs where normal ones have one, so a rig can "
                            "tell one of the two was held, though not which (threat model "
                            "#5, #11). To hide tests fully, queue normal work at random "
                            "moments or in batches of random size: `python -m app.submit` "
                            "does that (submit-pace-v1); see held_release")
        # `answer-model-v1`: jobs made for a model file that isn't pinned any more.
        other_model = jobs_on_other_model()
        if other_model["total"]:
            warnings.append(f"{other_model['total']} open job(s) carry a model file hash that "
                            "isn't the one pinned now (the model was re-pinned or un-pinned "
                            f"after they were made): {other_model['work']} normal, "
                            f"{other_model['re_check']} re-check, {other_model['hidden_test']} "
                            "hidden test. Queued ones are held back (not handed out, so no "
                            "rig is marked for refusing them) until they expire; a re-check "
                            "that expires leaves its original unchecked, and a hidden test's "
                            "answer came from the old file. If the re-pin was a mistake, pin "
                            "the old file back and they go out again; see "
                            "open_jobs_other_model")
        # `rig-fit-v1`: active rigs that get no AI work made now.
        fit = ledger.rig_fit(t, coordinator_pins())
        if fit["on_other_model_file"]:
            warnings.append(f"{len(fit['on_other_model_file'])} active rig(s) report another "
                            "model file than the one pinned on the coordinator, so they get no "
                            "AI jobs or AI re-checks made for it (nothing is held against "
                            "them). Pin the same file on those rigs; see rig_fit")
        # `owner-name-v2`: look-alike owners or rig ids an older ledger already holds.
        lookalikes = ledger.lookalike_names()
        owner_groups = lookalikes.get("owners_total", len(lookalikes["owners"]))
        worker_groups = lookalikes.get("workers_total", len(lookalikes["workers"]))
        if owner_groups or worker_groups:
            warnings.append(f"{owner_groups} group(s) of owner labels and {worker_groups} "
                            "group(s) of rig ids read as each other (letter case, . _ - : or "
                            "look-alike characters like 0/o, 1/l/I, rn/m), written before "
                            "this was refused. Look-alike owners still count as different "
                            "people, so one person's rigs could re-check each other "
                            "(threat model #2). If they are one person, revoke and re-enroll "
                            "under one label; see lookalike_names")
        if windows["no_work_to_compare"]:
            warnings.append(f"{windows['no_work_to_compare']} open hidden test(s) are of a "
                            "task type with no normal work queued yet, so every job of that "
                            "type a rig sees is a test; queue normal work of that type too")
        if settings.public_settle_delay_seconds == 0:
            warnings.append("PUBLIC_SETTLE_DELAY_SECONDS is 0, so the public ledger shows "
                            "each result's bucket the moment it is accepted: a rig can tell "
                            "its hidden tests from normal work (threat model #14). Set it "
                            "longer than an audit and tie-breaker take, e.g. 3600.")
        if settings.public_counts_interval_seconds == 0:
            warnings.append("PUBLIC_COUNTS_INTERVAL_SECONDS is 0, so the public job counts "
                            "are live: right after a rig submits, `queued` going up by one "
                            "tells it that result is being re-checked (threat model #14). "
                            "Set it to batch the counts, e.g. 900.")
        # `refusal-log-v1`: repeats of a refused submission are no longer written to the
        # audit trail, so this is the only place they show up.
        repeats = ledger.repeated_refusals()
        loud = sorted(w for w, n in repeats.items() if n >= REFUSAL_REPEAT_WARN)
        if loud:
            warnings.append(f"{len(loud)} rig(s) re-sent a submission that was already refused "
                            f"{REFUSAL_REPEAT_WARN} or more times since the coordinator started: "
                            f"{', '.join(loud)}. Usually a worker stuck in a retry loop; could "
                            "be someone probing. See repeated_refusals; revoke if it keeps on")
        # `ledger-clock-v1`: the server clock was set back, or jumped, while running.
        warnings.extend(ledger_clock.warnings())
        # `storage-full-v1`: free space on the ledger's disk.
        disk_state = disk.snapshot()
        warnings.extend(disk.warnings(disk_state))
        if problems:
            warnings.append(f"{len(problems)} consistency problem(s): see "
                            "consistency_problems")
        return {"status": "attention" if warnings else "ok", "checked_at": t,
                "uptime_seconds": t - started_at, "signing_key_fingerprint": signer.fingerprint,
                "signing_key_rotations": len(rotations),
                "handover_key": {"rule": key_rotation.HANDOVER_RULE,
                                 "fingerprint": fingerprint(handover_key)} if handover_key
                else None,
                **snap, "audit_dropouts": {w: f["dropped"] for w, f in follow.items()
                                           if f["dropped"]},
                "review": queue["counts"] | {"points_held": queue["points_held"],
                                             "rule_changed": queue["rule_changed"]},
                "vouches": {"rule": vouches.VOUCH_RULE,
                            "caught_rigs": len(vouch["caught_rigs"]),
                            "leads": len(vouch["leads"]),
                            "unchecked_leads": vouch["unchecked_leads"],
                            "leads_to_test": vouch["leads_to_test"],
                            "weak_confirmations": vouch["weak_confirmations"]},
                "rate_limits": limits,
                "browser_guard": browser_guard.describe(settings.allowed_hosts, browser_refusals),
                "points": points.describe(settings.points_table),
                "auditor_pick": settings.auditor_pick,
                "tiebreak_decides": settings.tiebreak_decides, "hidden_test_reuse": reuse,
                "hidden_test_windows": windows,
                "hidden_test_points": test_points,
                "hidden_test_settings": test_settings,
                "hidden_test_ranges": test_ranges,
                "hidden_test_grids": test_grids,
                "hidden_test_lengths": test_lengths,
                "hidden_test_frames": test_frames,
                "held_release": held_release,
                "open_jobs_other_model": other_model,
                "rig_fit": fit,
                "lookalike_names": lookalikes,
                "reward_scoring": settings.reward_scoring,
                "public_settle_delay_seconds": settings.public_settle_delay_seconds,
                "public_counts_interval_seconds": settings.public_counts_interval_seconds,
                "pause": {"rule": PAUSE_VERSION, "paused": pause is not None} | (pause or {}),
                "repeated_refusals": {"rule": REFUSAL_LOG_RULE, "since_start": repeats,
                                      "warn_at": REFUSAL_REPEAT_WARN},
                "clock": ledger_clock.status(), "storage": disk_state,
                # `one-coordinator-v1`: is this the only coordinator serving this ledger?
                "one_coordinator": (app.state.coordinator_lock.describe()
                                    if getattr(app.state, "coordinator_lock", None)
                                    else coordinator_lock.not_started()),
                # `slow-client-v1`: connection limits (on with `python -m app.serve`).
                "slow_clients": slow_client.snapshot(),
                # `log-budget-v1`: requests answered but not logged, so a flood can't fill
                # the disk through the log.
                "log_budget": line_budget.snapshot(),
                "signing_key_lock": (app.state.signing_key_lock.describe()
                                     if getattr(app.state, "signing_key_lock", None)
                                     else key_lock.not_started()),
                "consistency_problems": problems, "warnings": warnings}

    @app.get("/v1/operator/review")
    def operator_review(needs_person_only: bool = False,
                        x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only review queue (threat model #7): every case with points held, the
        answers side by side, and whether a person needs to look. Read-only: it shows
        answers and hidden tests' expected answers, so it never goes in a log line."""
        require_operator(x_operator_token)
        queue = review.review_queue(ledger, now())
        if needs_person_only:
            queue["cases"] = [c for c in queue["cases"] if c["needs_person"]]
        return queue

    @app.get("/v1/operator/vouches")
    def operator_vouches(x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only vouch check (`vouch-check-v1`, threat model #3): rigs whose answer
        agreed with a rig that was later caught, and confirmations that rest only on a
        caught rig. Read-only; no prompts or answers, but it names who audited whom."""
        require_operator(x_operator_token)
        return vouches.vouch_report(ledger, now())

    @app.post("/v1/operator/pause")
    def operator_pause(body: PauseRequest,
                       x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only emergency stop (`pause-v1`, app/incident.py): stop handing out and
        creating work and enrolling rigs, at once, across restarts. There is deliberately
        no resume endpoint: resuming needs `python -m app.incident resume` on the server,
        so a leaked operator token can stop the coordinator but can't restart it."""
        require_operator(x_operator_token)
        try:
            newly, since = ledger.pause(now(), body.reason, by="api")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # The reason can describe the incident: never logged.
        log.warning("coordinator paused", extra={"by": "api", "already_paused": not newly})
        return {"status": "paused", "since": since, "already_paused": not newly,
                "resume": "on the server: python -m app.incident resume --note '...'"}

    @app.get("/v1/coordinator/key")
    def coordinator_key() -> dict[str, Any]:
        """Public: the key workers use to check job signatures. Safe to publish.
        Workers should pin it once (compare the fingerprint with the operator) and refuse
        any later change, so a fake coordinator can't just serve its own key."""
        return {"algorithm": "ed25519", "public_key": signer.public_key_hex,
                "fingerprint": signer.fingerprint, "rotations": rotations,
                "handover_key": handover_announcement}

    @app.post("/v1/enrollments")
    def create_enrollment(body: EnrollmentCreate,
                          x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only: a one-time code that lets one new worker register.
        Only its hash is stored, so this response is the only time it is shown."""
        require_operator(x_operator_token)
        # `practice-guard-v2`: the CLI's rule (app/workers.py), before anything is made. On a
        # practice ledger the request must say `practice: true` (the rehearsal does); on a
        # real ledger it must not, so the flag can't be sent out of habit.
        if practice and not body.practice:
            raise HTTPException(status_code=409, detail=workers.practice_refusal("api"))
        if body.practice and not practice:
            raise HTTPException(status_code=409, detail=workers.not_practice_refusal("api"))
        disk.check_new_work()
        # `owner-near-v1`: labels this one is close to, looked up before the code exists.
        near, near_total = ledger.near_owners(body.owner)
        try:
            code, expires_at = workers.issue_code(ledger, body.owner, body.ttl_seconds, now())
        except owners.OwnerLookalike as exc:  # `owner-name-v1`
            raise HTTPException(status_code=422, detail=str(exc)) from None
        out: dict[str, Any] = {"enrollment_code": code, "owner": owners.canonical(body.owner),
                               "expires_at": expires_at,
                               "notice": "Single use. Give it to the rig owner privately.",
                               "near_rule": owners.NEAR_RULE, "near_owners": near}
        if near_total > len(near):
            out["near_owners_total"] = near_total
        if near:
            out["near_notice"] = owners.near_notice(body.owner, near, near_total)
        if practice:  # `practice-guard-v1`: only here, so real replies keep their shape
            out["practice_ledger"] = True
            out["practice_notice"] = workers.PRACTICE_NOTICE + " Test rigs only."
        return out

    @app.post("/v1/workers/register")
    def register_worker(body: WorkerRegistration,
                        authorization: str | None = Header(default=None)) -> dict[str, Any]:
        capabilities = json.dumps(body.capabilities)
        if authorization:  # an existing worker updating what it can run
            worker_id = authenticate_worker(authorization, body.worker_id)
            ledger.update_capabilities(worker_id, capabilities, now())
            return practice_note({"worker_id": worker_id, "status": "updated"})
        if not body.enrollment_code:
            raise HTTPException(status_code=401, detail="enrollment code required "
                                "(the operator creates one with POST /v1/enrollments)")
        key = workers.new_worker_key()
        try:
            outcome, owner = ledger.enroll_worker(body.worker_id, capabilities,
                                                  sha256_text(body.enrollment_code),
                                                  sha256_text(key), now())
        except owners.OwnerLookalike as exc:  # `owner-name-v1`; the code stays unused
            raise HTTPException(status_code=409, detail=str(exc)) from None
        if outcome == "bad_code":
            raise AuthRefused(status_code=403,
                                detail="enrollment code is invalid, used or expired")
        if outcome == "taken":
            raise HTTPException(status_code=409, detail="worker id is already registered; "
                                "send its key to update it")
        if outcome == "revoked":
            raise HTTPException(status_code=403, detail="worker is revoked")
        log.info("worker enrolled", extra={"worker_id": body.worker_id})
        return practice_note({
            "worker_id": body.worker_id, "status": "registered", "owner": owner,
            "worker_key": key,
            "notice": "Shown once. Keep it private; the coordinator stores only its hash."})

    def practice_note(reply: dict[str, Any]) -> dict[str, Any]:
        """`practice-guard-v1`: a rig registering on a practice ledger is told so (the worker
        prints it on every start). Real ledgers' replies keep their exact shape."""
        if practice:
            reply["practice_ledger"] = True
            reply["practice_notice"] = workers.PRACTICE_NOTICE
        return reply

    @app.post("/v1/workers/{worker_id}/revoke")
    def revoke_worker(worker_id: str,
                      x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only: block a worker's key and take back any job it is holding."""
        require_operator(x_operator_token)
        if not ledger.has_worker(worker_id):
            raise HTTPException(status_code=404, detail="unknown worker")
        changed = ledger.revoke_worker(worker_id, now())
        log.info("worker revoked", extra={"worker_id": worker_id, "already_revoked": not changed})
        return {"worker_id": worker_id, "status": "revoked", "already_revoked": not changed}

    @app.post("/v1/jobs", response_model=JobEnvelope)
    def create_job(body: JobCreate,
                   x_operator_token: str | None = Header(default=None),
                   x_submitter_token: str | None = Header(default=None)) -> JobEnvelope:
        require_job_creator(x_operator_token, x_submitter_token)
        disk.check_new_work()
        reward_points = job_points(body.task_type, body.reward_points)
        model_sha256 = validated_model_hash(body.task_type, body.payload)
        payload = standard_payload(body.task_type, body.payload)  # `payload-form-v1`
        check_ttl_fits(body.task_type, payload, body.ttl_seconds)
        t = now()
        fields, signature = new_job_fields(body.task_type, payload, reward_points,
                                           t + body.ttl_seconds, model_sha256)
        # `release-with-work-v1`: a held re-check or hidden test of this type may come out
        # in this same second, so it isn't the only job made between batches.
        ledger.create_job(fields, signature, settings.max_attempts, t,
                          release_with=prepare_release)
        log.info("job created", extra={"job_id": fields["job_id"], "task_type": body.task_type})
        return JobEnvelope(**fields, signature=signature)

    @app.post("/v1/challenges")
    def create_challenge(body: ChallengeCreate,
                         x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only: queue a hidden known-answer job. Workers can't tell it apart.
        `target_worker` / `target_owner` / `target_tier` aim it at one rig, one person's
        rigs (`owner-aim-v1`) or a trust tier (see models)."""
        require_operator(x_operator_token)
        disk.check_new_work()
        if body.target_worker is not None:
            aimed = ledger.get_worker(body.target_worker)
            if aimed is None:
                raise HTTPException(status_code=404, detail="no such worker")
            if aimed.get("revoked_at") is not None:
                raise HTTPException(status_code=409, detail="that worker is revoked")
        if body.target_owner is not None:
            # `owner-aim-v1`: the person must have a rig that could take it some day.
            person = ledger.owner_rigs(body.target_owner)
            if not person["rigs"]:
                hint = (f"; did you mean '{owners.lookalike_name(person['lookalike'])}'?"
                        if person["lookalike"] else "")
                raise HTTPException(status_code=404,
                                    detail=f"no rig has that owner label{hint}")
            if not person["unrevoked"]:
                raise HTTPException(status_code=409,
                                    detail="every rig with that owner label is revoked")
        # Same points as normal work of this type, so a test can't be spotted by them:
        # the table's number, or (`test-points-v1`) copied from recent normal work.
        reward_points, points_source = challenge_points(body.task_type, body.reward_points)
        model_sha256 = validated_model_hash(body.task_type, body.payload)
        if body.answer_model_sha256 is not None:
            # `answer-model-v1`: the known answer must come from the file pinned now, or an
            # honest rig running that file fails the test and gets a strike.
            if model_sha256 is None:
                raise HTTPException(status_code=422, detail=(
                    f"{body.task_type} runs no model; leave answer_model_sha256 out"))
            if body.answer_model_sha256.lower() != model_sha256:
                raise HTTPException(status_code=409, detail=(
                    f"{ANSWER_MODEL_STALE} than the one pinned here for this model, so an "
                    "honest rig would fail it; nothing was queued. Make a new answer with "
                    f"the pinned file ({ANSWER_MODEL_RULE})"))
        # `payload-form-v1`: the same rewrite as normal work, so a test written by the
        # operator's own tools looks like a job from any submitter's script.
        payload = standard_payload(body.task_type, body.payload)
        ttl_seconds, window_source = challenge_window(body.task_type, payload,
                                                      body.ttl_seconds)
        if not tasks.get(body.task_type).verify(payload, body.expected_result).ok:
            raise HTTPException(status_code=422,
                                detail="expected_result fails this task's own verifier")
        if body.blend_check:
            # `blend-check-v1`: the health warnings' checks, before the test reaches a rig.
            # Operator-only answer, so it may name what stands out (never values).
            odd = ledger.blend_check(body.task_type, payload, reward_points)
            if odd:
                raise HTTPException(status_code=409, detail=(
                    f"{BLEND_CHECK_STANDS_OUT} from recent normal work of this type by: "
                    f"{', '.join(odd)}; nothing was queued ({BLEND_CHECK_RULE})"))
        t = now()
        aim_fit = None
        if body.target() is not None:
            # `aim-fit-v1`: an aimed test none of its rigs can run would wait unseen until
            # its deadline and expire, and the pool would lose it. Refuse it instead.
            aim_fit = ledger.aim_fit(body.target(), body.task_type, model_sha256, int(t))
            if aim_fit["aimed"] and not aim_fit["can_run"]:
                why = []
                if aim_fit["no_task_type"]:
                    why.append(f"{aim_fit['no_task_type']} didn't list {body.task_type} when "
                               "it registered (no llama-cli there?)")
                if aim_fit["other_model_file"]:
                    why.append(f"{aim_fit['other_model_file']} last reported other model "
                               "files than this test's (pin the same file there)")
                raise HTTPException(status_code=409, detail=(
                    f"{AIM_FIT_NONE}: of {aim_fit['aimed']} rig(s), {'; '.join(why)}. Nothing "
                    f"was queued; aim it elsewhere or send another task type ({AIM_FIT_RULE})"))
        # `test-spread-v1`: held until its own random second; the deadline counts from then
        # (and is signed again when it is released, like a re-check).
        release = test_release_time(t)
        fields, signature = new_job_fields(body.task_type, payload, reward_points,
                                           release + ttl_seconds, model_sha256)
        try:
            ledger.create_job(fields, signature, settings.max_attempts, t, job_kind="challenge",
                              expected_result=body.expected_result, target=body.target(),
                              release_at=release if release > t else None)
        except HiddenTestRevealed as exc:
            # `test-reuse-v2`: the rigs that ran this input (or a near copy) before can tell
            # it's a test. Says how it matched, never which old test or what it contained.
            what = ("this exact input" if exc.match == "exact" else
                    "this input differs only in case, spacing, punctuation or settings "
                    "(seed, max_tokens, timeout, model), or in look-alike letters from "
                    "another alphabet, from one that")
            raise HTTPException(status_code=409, detail=(
                f"{what} was already a hidden test in a period a ledger copy covers "
                f"(up to {exc.revealed_until}), so the rigs that ran it can recognise it; "
                "make a new hidden test with a different question")) from None
        # Same line as a normal job: logs never say which jobs are hidden tests.
        log.info("job created", extra={"job_id": fields["job_id"], "task_type": body.task_type})
        job = ledger.get_job(fields["job_id"]) or {}
        return {"job_id": fields["job_id"], "status": "queued", "job_kind": "challenge",
                "target": body.target(), "assigned_worker": job.get("assigned_worker"),
                "deadline_window": {"rule": TEST_WINDOW_RULE, "seconds": ttl_seconds,
                                    "source": window_source},
                "points": {"rule": TEST_POINTS_RULE, "points": reward_points,
                           "source": points_source},
                "release":{"rule": TEST_SPREAD_RULE, "held_seconds": release - t},
                "blend_check": {"rule": BLEND_CHECK_RULE, "checked": body.blend_check},
                "answer_model": {"rule": ANSWER_MODEL_RULE,
                                 "checked": body.answer_model_sha256 is not None},
                "siblings": aimed_siblings(body.target_worker, t),
                "aim_fit": (None if aim_fit is None else {"rule": AIM_FIT_RULE, **aim_fit})}

    @app.get("/v1/audits")
    def list_audits(x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        require_operator(x_operator_token)
        return {"audits": ledger.audits(), "audit_rate": settings.audit_rate,
                "audit_policy": audit_policy.describe(settings)}

    @app.get("/v1/workers/{worker_id}/trust")
    def worker_trust(worker_id: str,
                     x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        require_operator(x_operator_token)
        if not ledger.has_worker(worker_id):
            raise HTTPException(status_code=404, detail="unknown worker")
        # Operator-only: the tier says how closely this rig is watched (threat model #1).
        history = ledger.audit_history(worker_id, now=now())
        decision = audit_policy.decide_for(history, settings)
        days = audit_policy.trust_days(settings)
        view = ledger.worker_trust(worker_id) | {
            "audit_tier": decision.tier, "audit_rate": decision.rate,
            "checks_passed": history["checks_passed"], "strikes": decision.strikes,
            "audit_policy": audit_policy.policy_version(settings),
            "checks_counted_for_days": days or None}
        if days:
            # `audit-tier-v2`: the count that decided the tier, and why a rig with enough
            # checks in its life is still (or again) `new`.
            view["checks_passed_recent"] = history["checks_passed_recent"]
            if (decision.tier == "new"
                    and history["checks_passed"] >= settings.audit_new_until > 0):
                view["tier_note"] = (f"{history['checks_passed']} check(s) passed in its life, but "
                                f"only {history['checks_passed_recent']} on results from the "
                                f"last {days} days, under the {settings.audit_new_until} "
                                "needed: re-checked at the new-rig rate until it has more "
                                "(AUDIT_TRUST_DAYS)")
        return view

    @app.get("/v1/rewards/report")
    def reward_report(since: int = Query(default=0, ge=0, le=input_limits.MAX_TIMESTAMP),
                      until: int | None = Query(default=None, ge=0,
                                                le=input_limits.MAX_TIMESTAMP),
                      sign: bool = False,
                      x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Operator-only Phase 5 report. Operator-only because a live per-job settlement
        view could let a worker spot a failed hidden challenge right after submitting;
        publish a report only after its period has closed. `sign=true` adds the
        coordinator's Ed25519 signature and is refused while the period is still open."""
        require_operator(x_operator_token)
        try:
            t = now()
            report = rewards.build_report(ledger, since, until if until is not None else t + 1,
                                          settings.reward_scoring)
            if not sign:
                return report
            signed = rewards.sign_report(report, signer, t)
            # `ledger-clock-v1`: the signed period's end becomes a recorded time.
            ledger.record_signed_report(t, since, report["period"]["until"],
                                        signed["report_sha256"])
            return signed
        except rewards.ReportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/v1/jobs/{job_id}")
    def job_status(job_id: str) -> dict[str, Any]:
        job = ledger.get_job(job_id)
        # `recheck-release-v1`: a held re-check doesn't exist publicly until released.
        if job is None or job.get("release_at") is not None:
            raise HTTPException(status_code=404, detail="unknown job")
        public = ("job_id", "task_type", "status", "attempts", "max_attempts", "expires_at",
                  "lease_expires_at", "worker_id")
        # `refusal-log-v1`: filtered and capped in the database, oldest first.
        # `public-events-v1`: without the ledger-wide event ids (app/ledger.py).
        events, total = ledger.public_job_events(job_id, PRIVATE_EVENTS, MAX_JOB_EVENTS)
        return {k: job[k] for k in public} | {"events": events, "events_total": total,
                                              "events_limit": MAX_JOB_EVENTS,
                                              "public_rules": [PUBLIC_EVENTS_RULE]}

    @app.post("/v1/jobs/next", response_model=JobEnvelope)
    def next_job(worker_id: str | None = None,
                 pins: str | None = Query(default=None, max_length=MAX_PINS * 65),
                 authorization: str | None = Header(default=None)) -> JobEnvelope:
        worker_id = authenticate_worker(authorization, worker_id)
        # `rig-fit-v1`: the model files pinned on the rig; checked before anything changes.
        try:
            rig_pins = None if pins is None else parse_pins(pins)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        t = now()
        # `lease-fit-v1`: the lease outlasts the job's own time limit (app/tasks.py).
        job = ledger.claim_next(worker_id, settings.lease_seconds, t,
                                lease_for=tasks.lease_needed, pins=rig_pins)
        if job is None:
            raise HTTPException(status_code=404, detail="no queued jobs")
        log.info("job leased", extra={"job_id": job["job_id"], "worker_id": worker_id,
                                      "attempt": job["attempts"],
                                      "lease_seconds": int(job["lease_expires_at"]) - t})
        return envelope(current_signature(job))

    @app.post("/v1/jobs/{job_id}/submit")
    def submit_result(job_id: str, body: ResultSubmission,
                      authorization: str | None = Header(default=None)) -> dict[str, Any]:
        worker_id = authenticate_worker(authorization, body.worker_id)
        t = now()
        if body.completed_at < body.started_at or body.completed_at > t + 30:
            raise HTTPException(status_code=422, detail="invalid worker timestamps")
        if sha256_text(body.result) != body.result_hash:
            raise HTTPException(status_code=422, detail="result hash mismatch")
        receipt = body.model_dump()
        if receipt["receipt_version"] != schemas.RECEIPT_SCHEMA_VERSION:
            log.warning("receipt refused", extra={"job_id": job_id, "worker_id": worker_id,
                                                  "reason": "unsupported receipt_version"})
            raise HTTPException(status_code=422, detail=schemas.receipt_problem(receipt, {}))
        job = ledger.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        # Track E: the receipt must say it ran this job version, on this input, with this
        # model. A mismatch is a mistake or a stale worker; it changes nothing but the log.
        problem = schemas.receipt_problem(receipt, job)
        if problem:
            ledger.note(t, "receipt_mismatch", job_id, worker_id, problem)
            log.warning("receipt refused", extra={"job_id": job_id, "worker_id": worker_id,
                                                  "reason": problem})
            raise HTTPException(status_code=422, detail=problem)
        # Task-specific verifier. It checks the answer (or only its shape, for tasks
        # marked "schema-only"); it never proves which hardware executed the task.
        executor = tasks.get(job["task_type"])
        verdict = executor.verify(job["payload"], body.result)
        # Phase 4: an unproven work result is re-run by a different worker. How often
        # depends on this worker's record (`audit-tier-v1`, threat model #1): new rigs and
        # rigs with a strike are re-checked more often than established ones.
        # The audit job is prepared here and only stored if the result is accepted.
        # Same time window as the original, so the deadline doesn't give the audit away.
        window = job["expires_at"] - job["created_at"]
        audit_job = tiebreak_job = None
        audit_release = tiebreak_release = None
        if (verdict.ok and verdict.needs_audit and job["job_kind"] == "work"
                and rng.random() < audit_policy.decide_for(
                    ledger.audit_history(worker_id, now=t), settings).rate):
            # `recheck-release-v1`: held until a random later second; the deadline counts
            # from then (and is signed again when it is released).
            audit_release = recheck_release_time(t)
            # Copy the original's model hash: a re-pin since then must not change the job.
            audit_job = new_job_fields(job["task_type"], job["payload"], job["reward_points"],
                                       audit_release + window, job["model_sha256"])
        # A tie-breaker is prepared for every audit result but only stored on a mismatch.
        if verdict.ok and job["job_kind"] == "audit" and settings.tiebreak:
            tiebreak_release = recheck_release_time(t)
            tiebreak_job = new_job_fields(job["task_type"], job["payload"],
                                          job["reward_points"], tiebreak_release + window,
                                          job["model_sha256"])
        outcome, job = ledger.submit(job_id, worker_id, body.result_hash, verdict.ok, t,
                                     verdict.method, verdict.confidence, result=body.result,
                                     needs_audit=verdict.needs_audit, audit_job=audit_job,
                                     agree=executor.results_agree, tiebreak_job=tiebreak_job,
                                     audit_release_at=audit_release,
                                     tiebreak_release_at=tiebreak_release,
                                     agree_rule=executor.agree_rule)
        log.log(logging.INFO if outcome in ("accepted", "duplicate") else logging.WARNING,
                "result submitted", extra={"job_id": job_id, "worker_id": worker_id,
                                           "outcome": outcome, "verification": verdict.method})
        receipt = {"job_id": job_id, "verification": verdict.method,
                   "confidence": verdict.confidence, "needs_audit": verdict.needs_audit,
                   "execution_proof": False}
        if outcome in ("accepted", "duplicate"):
            return receipt | {"status": "accepted", "reward_points": job["reward_points"],
                              "idempotent_replay": outcome == "duplicate"}
        errors = {
            "unknown": (404, "unknown job"),
            "conflict": (409, "job already accepted with a different result"),
            "not_leased": (409, "job is not awaiting a result"),
            "wrong_worker": (403, "job leased to a different worker"),
            "expired": (410, "job expired"),
            "rejected_requeued": (422, "result failed verification; job requeued"),
            "rejected_final": (422, "result failed verification; no attempts left"),
        }
        code, detail = errors[outcome]
        raise HTTPException(status_code=code, detail=detail)

    @app.get("/v1/ledger")
    def read_ledger(limit: int = Query(default=DEFAULT_PAGE, ge=1, le=MAX_PAGE),
                    after: str | None = Query(default=None, max_length=120),
                    order: str = Query(default="oldest", max_length=10),
                    x_operator_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Public ledger. `public-delay-v1` (threat model #14): a result's settlement bucket
        and confidence show only PUBLIC_SETTLE_DELAY_SECONDS after it was accepted; until
        then it counts as "pending". `public-no-hashes-v1` (threat model #14 follow-up):
        public entries never show `result_hash`, because a re-check that agrees has the
        same hash as the job it re-checked. `public-counts-v1` (threat model #14): public job
        counts are taken once per PUBLIC_COUNTS_INTERVAL_SECONDS window, because live
        `queued` rose the instant a result was picked for a re-check. With the operator
        token the view is live and complete.

        `ledger-pages-v1` (code audit, twelfth pass): entries come in pages of `limit`
        (default 100, at most 1000), oldest first or `order=newest`; pass the reply's
        `next_after` back as `after` for the next page. Before, every reply held every
        result ever accepted and re-ran the whole consistency check, so one address asking
        four times a second (inside the request limit) could stall the coordinator for the
        rigs. The public point totals and consistency check (which read the whole ledger)
        are now taken once per counts window, like the job counts (`totals_taken_at`).

        `live-rule-v1`: every reply names the tolerance rule each task type uses today
        (`agree_rules`). The operator's rows also say which rule judged each compared result
        (`agree_rule`, as in signed reports); public rows never do, because a held result and
        a never-checked one look the same publicly and only the held one would name a rule."""
        if order not in ("oldest", "newest"):
            raise HTTPException(status_code=422, detail="order must be 'oldest' or 'newest'")
        cursor = None
        if after is not None:
            m = LEDGER_CURSOR.fullmatch(after)
            if not m or int(m.group(1)) > input_limits.MAX_TIMESTAMP:
                # Never echo the value back (`input-limits-v1`).
                raise HTTPException(status_code=422, detail="after must be a next_after "
                                    "value from an earlier reply")
            cursor = (int(m.group(1)), m.group(2))
        operator = x_operator_token is not None
        if operator:
            require_operator(x_operator_token)
            delay, view = 0, "operator-live"
        else:
            delay, view = settings.public_settle_delay_seconds, "public-delayed"
        t = now()
        cutoff = t - delay if delay else None
        counts = (public_counts.live(ledger.status_counts, t) if operator
                  else batched_counts.view(t))
        rules = [] if operator else ((["public-delay-v1"] if delay else [])
                                     + ["public-no-hashes-v1"]
                                     + ([public_counts.RULE]
                                        if counts["public_counts_interval_seconds"] else [])
                                     + ([public_counts.TIMER_RULE]
                                        if counts["public_counts_interval_seconds"]
                                        and settings.recheck_release_tick_seconds > 0
                                        else []))
        rules = rules if operator else rules + [LEDGER_PAGES_RULE, LIVE_RULE_RULE]
        entries, next_cursor = ledger.entries_page(cutoff, with_hashes=operator, limit=limit,
                                                   after=cursor,
                                                   newest_first=order == "newest",
                                                   with_rules=operator)
        if operator:
            summary, summary_at = ledger_summary(cutoff), t
        else:
            summary, summary_at, _ = batched_summary.take(t)
        return {"entries": entries, "entries_count": ledger.entries_count(),
                "entries_order": order, "entries_limit": limit,
                "next_after": f"{next_cursor[0]}:{next_cursor[1]}" if next_cursor else None,
                **summary, "totals_taken_at": summary_at,
                "view": view, "public_settle_delay_seconds": delay,
                "public_rules": rules,
                "hidden_fields": [] if operator else ["result_hash", "agree_rule"],
                "agree_rules": tasks.agree_rules_in_force(),
                **counts,
                "notice": "Simulated points only; not tokens or money."}

    # `head-v1` (app/head_too.py): every GET route answers HEAD too, as RFC 9110 9.1 asks of
    # a general-purpose server (`curl -I`, uptime monitors); the same code runs, uvicorn
    # sends no body. POST routes never answer HEAD.
    head_too.add_head(app)
    # `expect-close-v1` (app/expect_close.py): a request with `Expect: 100-continue` that is
    # answered before anything asked for its body gets `Connection: close`, so a client that
    # leaves the body out (as the RFC allows) can't have its next request read as that body.
    # Wrapped first, so no-store-v1 below stays the outermost layer.
    expect_close.wrap(app)
    # `no-store-v1` (app/reply_headers.py): every reply, from any route, guard or error
    # handler (the framework's own 500 included), says `Cache-Control: no-store`, so a
    # cache in front never keeps an operator's or a rig's reply and hands it to a stranger.
    reply_headers.wrap(app)
    # `no-framework-pages-v1`: every route is one we listed, or the app doesn't start.
    no_framework_pages.check(app)
    return app


def __getattr__(name: str) -> Any:
    # `uvicorn app.main:app` builds the app lazily so importing this module (tests,
    # tooling) never touches the default database or creates a signing key.
    if name == "app":
        global app
        observability.configure_logging()
        app = create_app()
        return app
    raise AttributeError(name)
