"""`rehearsal-target-v2` (code audit, seventy-ninth pass): an unused enrollment code also
means "not a test coordinator", and a rig that joins during the run is reported.

0.5.152 (`rehearsal-target-v1`) made the rehearsal refuse while any rig is registered or the
ledger holds real results. Its own honest-limits note left one gap: the operator has made an
enrollment code for a friend's rig (`python -m app.workers enroll`), the friend hasn't used
it yet, so the coordinator has no rig and no results, and the rehearsal ran. The friend's rig
could then register in the middle of the run, take a rehearsal job and earn points beside
two made-up rehearsal owners, and the report said "all passed".

Now:

* the operator health page counts unused, unexpired enrollment codes (`enrollments`);
* the rehearsal refuses while there is one (nothing enrolled, nothing queued), and says when
  it expires; a coordinator too old to say is refused too ("not known" means "careful");
* after the run it checks again: a rig that registered (or a code made) during the run
  fails the `no_rig_joined` check, so the report can't say "all passed";
* the rehearsal's own codes last 60 s (the shortest allowed), so a code left by an
  interrupted run blocks the next one for a minute, not ten."""
from __future__ import annotations

from contextlib import closing
from typing import Any

import httpx

from app import rehearsal
from app.rehearsal import Rehearsal, local_coordinator
from tests.test_rehearsal_target import practice_flag

OP = "X-Operator-Token"


def code_for(client: Any, token: str, owner: str = "alice", ttl: int = 86400) -> str:
    r = client.post("/v1/enrollments", headers={OP: token},
                    json={"owner": owner, "ttl_seconds": ttl,
                          **practice_flag(client, {OP: token})})
    assert r.status_code == 200, r.text
    return str(r.json()["enrollment_code"])


def register(client: Any, code: str, worker: str = "alice-rig0") -> str:
    r = client.post("/v1/workers/register", json={
        "worker_id": worker, "capabilities": ["demo:sha256"], "enrollment_code": code})
    assert r.status_code == 200, r.text
    return str(r.json()["worker_key"])


def state(client: Any) -> dict[str, Any]:
    ledger = client.app.state.ledger
    with closing(ledger._connect()) as db:  # the test looks inside
        codes = db.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0]
    return {"jobs": ledger.status_counts(), "codes": codes,
            "workers": sorted(w["worker_id"] for w in ledger.list_workers()),
            "paid": sorted({e["worker_id"] for e in ledger.entries()})}


def health(client: Any, token: str) -> dict[str, Any]:
    r = client.get("/v1/operator/health", headers={OP: token})
    assert r.status_code == 200
    return dict(r.json())


def test_health_counts_unused_unexpired_codes_only() -> None:
    with local_coordinator() as (client, token, clock):
        assert health(client, token)["enrollments"] == {"unused": 0, "last_expires_at": None}
        code_for(client, token, "alice", ttl=600)
        code_for(client, token, "bob", ttl=3600)
        used = code_for(client, token, "carol", ttl=600)
        register(client, used, worker="carol-rig0")
        t = int(clock())
        assert health(client, token)["enrollments"] == {"unused": 2,
                                                        "last_expires_at": t + 3600}
        clock.advance(601)  # alice's has expired, bob's hasn't
        assert health(client, token)["enrollments"] == {"unused": 1,
                                                        "last_expires_at": t + 3600}
        clock.advance(3000)
        assert health(client, token)["enrollments"] == {"unused": 0, "last_expires_at": None}


def test_refuses_while_a_friends_code_is_unused() -> None:
    """No rig, no results, nothing queued: v1 ran here. The code is a sign this is the real
    coordinator, and its rig could register in the middle of the run."""
    with local_coordinator() as (client, token, clock):
        code_for(client, token, "alice", ttl=3600)
        before = state(client)
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"], rehearsal.summary(report)
        assert "1 unused enrollment code(s)" in report["aborted"]
        assert "expires" in report["aborted"] and "DATABASE_PATH" in report["aborted"]
        assert report["checks"] == [] and report["all_passed"] is False
        assert state(client) == before  # no code made, nobody enrolled, nothing queued
        assert report["target_rule"] == "rehearsal-target-v3"


def test_runs_once_the_code_has_expired() -> None:
    with local_coordinator() as (client, token, clock):
        code_for(client, token, "alice", ttl=600)
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["aborted"]
        clock.advance(601)
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["all_passed"], rehearsal.summary(report)


def test_a_used_code_is_not_an_unused_one() -> None:
    """Codes the rehearsal itself used, run after run, never block the next run."""
    with local_coordinator() as (client, token, clock):
        for _ in range(3):
            report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
            assert report["all_passed"], rehearsal.summary(report)
        assert health(client, token)["enrollments"]["unused"] == 0


def test_its_own_codes_last_one_minute() -> None:
    """A code left by a run that lost contact between "make code" and "register" blocks
    the next rehearsal for a minute at most."""
    with local_coordinator() as (client, token, clock):
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["all_passed"]
        with closing(client.app.state.ledger._connect()) as db:
            spans = {r[0] for r in db.execute(
                "SELECT expires_at - created_at FROM enrollments").fetchall()}
        assert spans == {60}
        # A leftover rehearsal code (the run was cut off before registering):
        code_for(client, token, "rehearsal-old1-owner0", ttl=60)
        assert "unused enrollment code" in str(
            Rehearsal(client, token, now=clock, wait=clock.advance).run()["aborted"])
        clock.advance(61)
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["all_passed"]


def test_a_coordinator_that_does_not_count_codes_is_refused() -> None:
    """An older coordinator can't say whether a code is waiting: careful means refuse."""
    with local_coordinator() as (client, token, clock):
        real_request = client.request

        def old_health(method: str, url: str, *args: Any, **kwargs: Any) -> httpx.Response:
            response = real_request(method, url, *args, **kwargs)
            if url.endswith("/v1/operator/health") and response.status_code == 200:
                body = response.json()
                body.pop("enrollments", None)
                return httpx.Response(200, json=body, request=response.request)
            return response

        client.request = old_health  # type: ignore[method-assign]
        before = state(client)
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "unused enrollment codes" in report["aborted"]
        assert state(client) == before


def test_a_rig_that_registers_during_the_run_fails_the_report() -> None:
    """The operator made the code a moment after the preflight; the rig registered while
    the rehearsal was waiting for a job to expire."""
    with local_coordinator() as (client, token, clock):
        joined: list[str] = []

        def wait(seconds: float) -> None:
            if not joined:
                register(client, code_for(client, token, "alice"))
                joined.append("alice-rig0")
            clock.advance(seconds)

        report = Rehearsal(client, token, now=clock, wait=wait).run()
        assert joined, "the rehearsal never waited, so the test didn't test anything"
        (check,) = [c for c in report["checks"] if c["name"] == "no_rig_joined"]
        assert check["passed"] is False
        assert check["got"] == {"live_rigs": 1, "unused_codes": 0}
        assert report["all_passed"] is False
        assert "FAILED no_rig_joined" in rehearsal.summary(report)


def test_a_code_made_during_the_run_fails_the_report() -> None:
    with local_coordinator() as (client, token, clock):
        made: list[str] = []

        def wait(seconds: float) -> None:
            if not made:
                made.append(code_for(client, token, "alice"))
            clock.advance(seconds)

        report = Rehearsal(client, token, now=clock, wait=wait).run()
        (check,) = [c for c in report["checks"] if c["name"] == "no_rig_joined"]
        assert check["got"] == {"live_rigs": 0, "unused_codes": 1}
        assert check["passed"] is False and report["all_passed"] is False


def test_a_clean_run_passes_the_new_check() -> None:
    with local_coordinator() as (client, token, clock):
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        (check,) = [c for c in report["checks"] if c["name"] == "no_rig_joined"]
        assert check["passed"] and check["got"] == {"live_rigs": 0, "unused_codes": 0}
        assert report["all_passed"], rehearsal.summary(report)


def test_a_rehearsal_worker_left_unrevoked_is_not_blamed_on_a_joiner() -> None:
    """If revoking one rehearsal worker failed, `workers_revoked` already says so; the new
    check counts only rigs that aren't this run's own."""
    with local_coordinator() as (client, token, clock):
        real_request = client.request
        skipped: list[str] = []

        def flaky(method: str, url: str, *args: Any, **kwargs: Any) -> httpx.Response:
            if url.endswith("-gpu1/revoke") and not skipped:
                skipped.append(url)
                return httpx.Response(503, json={"detail": "busy"},
                                      request=httpx.Request(method, url))
            return real_request(method, url, *args, **kwargs)

        client.request = flaky  # type: ignore[method-assign]
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert skipped
        checks = {c["name"]: c for c in report["checks"]}
        assert checks["workers_revoked"]["passed"] is False
        assert checks["no_rig_joined"]["passed"] is True
        assert checks["no_rig_joined"]["got"] == {"live_rigs": 0, "unused_codes": 0}


def test_an_unreadable_health_page_at_the_end_stops_cleanly() -> None:
    """The end-of-run look fails: the report says so instead of the tool crashing, and the
    workers are still revoked."""
    with local_coordinator() as (client, token, clock):
        real_request = client.request
        reads: list[int] = []

        def late_503(method: str, url: str, *args: Any, **kwargs: Any) -> httpx.Response:
            if url.endswith("/v1/operator/health"):
                reads.append(1)
                if len(reads) > 1:  # the preflight's read works, the end-of-run one doesn't
                    return httpx.Response(503, json={"detail": "busy"},
                                          request=httpx.Request(method, url))
            return real_request(method, url, *args, **kwargs)

        client.request = late_503  # type: ignore[method-assign]
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "at the end" in report["aborted"]
        assert report["all_passed"] is False
        checks = {c["name"]: c for c in report["checks"]}
        assert checks["workers_revoked"]["passed"] is True
        assert "no_rig_joined" not in checks
