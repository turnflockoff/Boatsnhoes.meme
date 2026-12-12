"""`submit-retry-v1` (code audit, eighty-sixth pass): a finished result survives a short
coordinator outage.

The question: the operator restarts the coordinator (an update, a reboot, a crash and a
service manager bringing it back) while rigs are in the middle of jobs. What happens to the
work they finish during those few seconds?

Shown on 0.5.159 with a real `uvicorn` coordinator and a real worker process on this cloud
machine: the worker claimed a job, the coordinator was stopped while the job ran and started
again 3 s later on the same ledger. The worker's submit hit "connection refused" and it
stopped at once ("Stopped: could not reach the coordinator (ConnectError)"), throwing the
finished result away. The job sat leased to that rig until its lease ran out and then went
to someone else, and a re-check or hidden test dropped that way counts against the rig in
`audit_follow_through` ("dropped"), so an operator restart could make honest rigs look like
they dodge checks. An AI job on an RX 470 is minutes of card time.

Now the worker keeps the finished result and tries to send it again when the coordinator
can't be reached or the reply is cut off: waits of 2, 4, 8, 16 and then 30 s, at most 300 s
of waiting in all, and never past the job's own deadline. Sending it again is safe because
the coordinator treats the same rig sending the same answer as a replay (`duplicate`, paid
once), which also covers a submit that landed but whose reply was lost.

Not retried, on purpose:
- replies that break the worker's limits (too big, compressed, too slow, bad JSON): that is
  a coordinator or proxy misbehaving, not a restart (`worker-input-v1`);
- asking for work (`/v1/jobs/next`): nothing is lost when that fails, and the worker is run
  again by its loop or timer anyway.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest

import demo_worker
from app import worker_guard
from app.config import Settings
from app.main import create_app
from app.signing import ManifestSigner
from tests.auth_helpers import OPERATOR, FirstPickRng, WorkerClient, enroll
from tests.test_audits import T0, Clock
from tests.test_worker_guard import run_quietly, signed_job, signer, worker_main  # noqa: F401


def refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("[Errno 111] Connection refused", request=request)


def cut_off(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadError("connection reset by peer", request=request)


def fake_coordinator(job: dict[str, Any], submit_answers: list[Any]
                     ) -> tuple[Callable[[str], httpx.Response], list[str]]:
    """A claim always returns `job`; each submit takes the next answer. An answer that is
    an exception class is raised, as httpx would when the connection fails."""
    answers = iter(submit_answers)
    submitted: list[str] = []

    def coordinator(path: str) -> httpx.Response:
        if not path.endswith("/submit"):
            return httpx.Response(200, json=job)
        submitted.append(path)
        answer = next(answers)
        if isinstance(answer, type) and issubclass(answer, Exception):
            raise answer("coordinator went away", request=httpx.Request("POST", path))
        return answer
    return coordinator, submitted


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    monkeypatch.setattr(demo_worker.time, "time", lambda: T0)
    seen: list[float] = []
    monkeypatch.setattr(demo_worker, "pause", seen.append)
    return seen


# --- the guard tells "couldn't reach it" apart from "it sent something bad" --------------

def test_a_failed_connection_is_reported_as_unreachable() -> None:
    client = httpx.Client(transport=httpx.MockTransport(refused), base_url="https://c.test")
    with pytest.raises(worker_guard.CoordinatorUnreachable) as caught:
        worker_guard.request_json(client, "GET", "/health")
    assert "could not reach the coordinator (ConnectError)" in str(caught.value)
    assert isinstance(caught.value, worker_guard.CoordinatorError)  # old callers still work


class CutMidway(httpx.SyncByteStream):
    """A reply whose body stops halfway: the coordinator went down while answering."""

    def __iter__(self):  # type: ignore[override]
        yield b'{"status": "acc'
        raise httpx.ReadError("connection reset by peer")


def test_a_reply_cut_off_halfway_is_reported_as_unreachable() -> None:
    def halfway(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=CutMidway())
    client = httpx.Client(transport=httpx.MockTransport(halfway), base_url="https://c.test")
    with pytest.raises(worker_guard.CoordinatorUnreachable) as caught:
        worker_guard.request_json(client, "GET", "/health")
    assert "reply cut off (ReadError)" in str(caught.value)


def test_a_reply_that_breaks_a_limit_is_not_unreachable() -> None:
    def not_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>proxy error page</html>")
    client = httpx.Client(transport=httpx.MockTransport(not_json), base_url="https://c.test")
    with pytest.raises(worker_guard.CoordinatorError) as caught:
        worker_guard.request_json(client, "GET", "/health")
    assert not isinstance(caught.value, worker_guard.CoordinatorUnreachable)


def test_an_http_error_that_is_not_a_connection_failure_is_not_unreachable() -> None:
    """Only refused, reset and timed-out connections count; a reply httpx couldn't decode
    (a broken compressed body, say) is something the coordinator sent, not a restart."""
    def undecodable(request: httpx.Request) -> httpx.Response:
        raise httpx.DecodingError("incorrect header check", request=request)
    client = httpx.Client(transport=httpx.MockTransport(undecodable), base_url="https://c.test")
    with pytest.raises(worker_guard.CoordinatorError) as caught:
        worker_guard.request_json(client, "GET", "/health")
    assert not isinstance(caught.value, worker_guard.CoordinatorUnreachable)
    assert "(DecodingError)" in str(caught.value)


# --- the worker keeps a finished result through a short outage ---------------------------

@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadError, httpx.ReadTimeout,
                                     httpx.ConnectTimeout, httpx.RemoteProtocolError])
def test_the_worker_sends_a_finished_result_again_after_the_coordinator_comes_back(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float], failure: type[Exception]) -> None:
    job = signed_job(signer)
    coordinator, submitted = fake_coordinator(job, [
        failure, failure, httpx.Response(200, json={"status": "accepted"})])
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, ["--once"])
    assert len(submitted) == 3 and waits == [2, 4]
    assert "Stopped" not in out and "200 " in out
    assert "Couldn't send the result: " in out and "Keeping it" in out
    assert out.count("trying again in") == 2


def test_waits_grow_and_stop_at_the_outage_budget(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float]) -> None:
    job = signed_job(signer, expires_at=T0 + 3600)
    coordinator, submitted = fake_coordinator(job, [httpx.ConnectError] * 100)
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, ["--once"])
    assert waits == [2, 4, 8, 16] + [30] * 9
    assert sum(waits) == demo_worker.SUBMIT_OUTAGE_SECONDS == 300
    assert len(submitted) == len(waits) + 1
    # It says plainly what was lost and why, and names the job (no stack trace).
    assert "Stopped: could not reach the coordinator (ConnectError)" in out
    assert "was not delivered" in out and job["job_id"] in out
    assert "Traceback" not in out


def test_it_never_waits_past_the_jobs_own_deadline(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float]) -> None:
    job = signed_job(signer, expires_at=T0 + 20)
    coordinator, submitted = fake_coordinator(job, [httpx.ConnectError] * 100)
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, ["--once"])
    assert waits == [2, 4, 8] and sum(waits) < 20  # 16 more would pass T0 + 20
    assert len(submitted) == 4 and "was not delivered" in out


def test_a_reply_that_breaks_the_workers_limits_is_not_sent_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float]) -> None:
    job = signed_job(signer)
    coordinator, submitted = fake_coordinator(job, [
        httpx.Response(200, content=b"<html>proxy error page</html>"),
        httpx.Response(200, json={"status": "accepted"})])
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, ["--once"])
    assert len(submitted) == 1 and waits == []
    assert "Stopped: reply is not valid JSON" in out


def test_asking_for_work_is_still_not_retried(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float]) -> None:
    calls: list[str] = []

    def coordinator(path: str) -> httpx.Response:
        calls.append(path)
        raise httpx.ConnectError("refused", request=httpx.Request("POST", path))
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, [])
    assert calls == ["/v1/jobs/next"] and waits == []
    assert "Stopped: could not reach the coordinator (ConnectError)" in out


def test_a_refusal_after_the_outage_is_reported_not_retried(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        signer: ManifestSigner, waits: list[float]) -> None:
    """The lease ran out while the coordinator was down and the job went back in the queue:
    the coordinator says 409. One more try changes nothing, so the worker stops asking."""
    job = signed_job(signer)
    coordinator, submitted = fake_coordinator(job, [
        httpx.ConnectError, httpx.Response(409, json={"detail": "job is not awaiting a result"}),
        httpx.Response(200, json={"status": "accepted"})])
    out = worker_main(tmp_path, monkeypatch, signer, coordinator, capsys, ["--once"])
    assert len(submitted) == 2 and waits == [2]
    assert "409 " in out


# --- against the real coordinator: a lost reply is paid once ------------------------------

def test_a_submit_that_landed_but_lost_its_reply_is_paid_once(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        waits: list[float]) -> None:
    """The first submit reaches the real coordinator and is accepted, then the connection
    drops before the reply comes back. The worker sends it again; the coordinator answers
    with a replay, and the ledger holds one result and one payment."""
    clock = Clock()
    app = create_app(Settings(database_path=tmp_path / "db" / "db.sqlite3",
                              operator_token=OPERATOR, rate_limit_per_minute=0,
                              audit_rate=0.0, audit_rate_new=0.0, audit_rate_suspect=0.0),
                     clock=clock, rng=FirstPickRng(1))
    coordinator = WorkerClient(app)
    key = enroll(coordinator, "rig-1")
    assert coordinator.post("/v1/jobs", json={"task_type": "demo:sha256",
                                              "payload": "boats"}).status_code == 200
    key_file = tmp_path / "worker.key"
    key_file.write_text(key + "\n")
    key_file.chmod(0o600)
    replies: list[int] = []
    dropped = []

    def forward(request: httpx.Request) -> httpx.Response:
        r = coordinator.request(request.method, request.url.path,
                                params=dict(request.url.params), content=request.content,
                                headers={k: v for k, v in request.headers.items()
                                         if k.lower() in ("authorization", "content-type")})
        replies.append(r.status_code)
        if request.url.path.endswith("/submit") and not dropped:
            dropped.append(r.json())
            raise httpx.ReadError("connection reset by peer", request=request)
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    real_client = httpx.Client
    monkeypatch.setattr(demo_worker.httpx, "Client", lambda **kw: real_client(
        transport=httpx.MockTransport(forward), **kw))
    monkeypatch.chdir(tmp_path)
    out = run_quietly(lambda: demo_worker.main([
        "--url", "https://coord.test", "--worker-id", "rig-1", "--key-file", str(key_file),
        "--coordinator-key", app.state.signer.public_key_hex, "--once"]), capsys)
    assert dropped and dropped[0]["status"] == "accepted"
    assert waits == [2] and '"idempotent_replay": true' in out
    ledger = app.state.ledger
    with closing(ledger._connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 1
        assert db.execute("SELECT SUM(reward_points) FROM submissions").fetchone()[0] == 1
    assert ledger.check_consistency() == []
