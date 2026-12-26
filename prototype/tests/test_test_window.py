"""`test-window-v1` (code audit, thirty-fourth pass): a hidden test's deadline window.

A job's deadline window (seconds from creation to `expires_at`) is in the signed job every
rig gets and on the public job page (`expires_at` and the `job_created` time). Normal jobs
get whatever window the submitter sends (300 s by default); the private pool sent every
hidden test with 600 s. So a rig could tell every hidden test from normal work by a single
subtraction, before running it (shown before the fix: 40 of 40 guessed right).

Now a hidden test sent without a window copies one from a random recent normal job of the
same type (long enough for the test), and operator health warns about open tests whose
window no recent normal job has.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, tasks
from app.config import Settings
from app.ledger import TEST_WINDOW_RULE, WORK_WINDOW_SAMPLE
from app.main import create_app
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import MODEL_ID, T0, Clock, pinned  # noqa: F401  (pytest fixture)


def make(tmp_path: Path, seed: int = 3):
    clock = Clock()
    settings = Settings(database_path=tmp_path / "db" / "db.sqlite3", operator_token=OPERATOR,
                        rate_limit_per_minute=0, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0)
    app = create_app(settings, clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    enroll(client, "wk-a")
    return client, clock, app.state.ledger


def work(client: WorkerClient, payload: str, ttl: int | None = None,
         task_type: str = "demo:sha256") -> str:
    body = {"task_type": task_type, "payload": payload}
    if ttl is not None:
        body["ttl_seconds"] = ttl
    r = client.post("/v1/jobs", json=body)
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def hidden(client: WorkerClient, payload: str, ttl: int | None = None,
           task_type: str = "demo:sha256", expected: str | None = None):
    body = {"task_type": task_type, "payload": payload,
            "expected_result": expected or sha256_text(payload)}
    if ttl is not None:
        body["ttl_seconds"] = ttl
    return client.post("/v1/challenges", headers=OP, json=body)


def window(client: WorkerClient, job_id: str) -> int:
    """What anyone sees on the public job page: deadline minus creation time."""
    page = client.get(f"/v1/jobs/{job_id}").json()
    created = next(e["at"] for e in page["events"] if e["event"] == "job_created")
    return int(page["expires_at"]) - int(created)


def llm(prompt: str, timeout_s: int = 30) -> str:
    return json.dumps({"model_id": MODEL_ID, "prompt": prompt, "max_tokens": 16, "seed": 7,
                       "timeout_s": timeout_s})


def health(client: WorkerClient) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def window_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "deadline window" in w
            or "no normal work" in w]


# -- the leak, replayed ---------------------------------------------------------------------

def test_pool_defaults_no_longer_stand_out_from_normal_work(tmp_path: Path) -> None:
    """The old failure: normal jobs at the API default (300 s), hidden tests from the pool at
    its default (then 600 s). A rig guessing "test" whenever the window isn't 300 s was
    right every time. Now the windows are the same, so the guess is no better than a coin."""
    client, clock, _ = make(tmp_path)
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(10), "make-demo", clock())
    challenge_pool.save_pool(pool, p)
    kinds = {}
    for i in range(20):
        clock.t += 3
        if i % 2:
            kinds[work(client, f"work {i}")] = "work"
        else:
            out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                             wait=lambda s: None)
            kinds[out["issued"][0]["job_id"]] = "hidden"
    seen: Counter = Counter()
    for _ in range(20):
        job = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
        seen[(kinds[job["job_id"]], window(client, job["job_id"]),
              job["expires_at"] - int(clock()))] += 1
        result = sha256_text(job["payload"])
        assert client.post(f"/v1/jobs/{job['job_id']}/submit", json={
            "worker_id": "wk-a", "result": result, "result_hash": sha256_text(result),
            "started_at": int(clock()), "completed_at": int(clock()),
            **receipt(client, job["job_id"])}).status_code == 200
    by_kind = {k: {(w, left) for (kk, w, left) in seen if kk == k} for k in ("work", "hidden")}
    assert {w for w, _ in by_kind["hidden"]} == {w for w, _ in by_kind["work"]} == {300}
    assert window_warnings(client) == []


def test_signed_deadline_matches_normal_work(tmp_path: Path) -> None:
    """The signed `expires_at` the rig is handed tells the same story as the public page."""
    client, clock, _ = make(tmp_path)
    work(client, "normal", ttl=900)
    r = hidden(client, "secret")
    assert r.status_code == 200, r.text
    assert r.json()["deadline_window"] == {"rule": TEST_WINDOW_RULE, "seconds": 900,
                                           "source": "copied-from-normal-work"}
    first = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    second = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    assert first["expires_at"] == second["expires_at"] == T0 + 900
    assert window(client, r.json()["job_id"]) == 900


# -- how the window is picked ---------------------------------------------------------------

def test_windows_follow_how_often_normal_work_uses_them(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, seed=11)
    for i, ttl in enumerate([300] * 6 + [900] * 3 + [1800]):
        clock.t += 1
        work(client, f"w{i}", ttl=ttl)
    picked = Counter()
    for i in range(400):
        r = hidden(client, f"test {i}")
        assert r.status_code == 200
        picked[r.json()["deadline_window"]["seconds"]] += 1
    assert set(picked) == {300, 900, 1800}
    # 60% / 30% / 10% of normal work; with 400 picks each is well within these bounds.
    assert 190 <= picked[300] <= 290 and 80 <= picked[900] <= 160 and 15 <= picked[1800] <= 70


def test_only_the_newest_normal_jobs_are_copied(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    for i in range(50):
        clock.t += 1
        work(client, f"old {i}", ttl=700)
    for i in range(WORK_WINDOW_SAMPLE):
        clock.t += 1
        work(client, f"new {i}", ttl=300)
    assert ledger.work_windows("demo:sha256") == [300] * WORK_WINDOW_SAMPLE
    assert {hidden(client, f"t{i}").json()["deadline_window"]["seconds"]
            for i in range(30)} == {300}


def test_windows_too_short_for_the_test_are_skipped(pinned, tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    short_needed = tasks.lease_needed("llm:generate", llm("x", 30))
    long_needed = tasks.lease_needed("llm:generate", llm("x", 300))
    assert short_needed < 200 < long_needed < 2000
    work(client, llm("Name a boat."), ttl=200, task_type="llm:generate")
    work(client, llm("Name a dock."), ttl=2000, task_type="llm:generate")
    for i in range(20):
        r = hidden(client, llm(f"Slow secret {i}", 300), task_type="llm:generate",
                   expected="The Flagship")
        assert r.status_code == 200, r.text
        assert r.json()["deadline_window"]["seconds"] == 2000


def test_only_the_same_task_type_is_copied(pinned, tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "demo work", ttl=1234)
    r = hidden(client, llm("Secret"), task_type="llm:generate", expected="The Flagship")
    assert r.status_code == 200, r.text
    needed = tasks.lease_needed("llm:generate", llm("Secret"))
    assert r.json()["deadline_window"] == {"rule": TEST_WINDOW_RULE,
                                           "seconds": max(300, needed),
                                           "source": "default-no-normal-work"}
    warned = window_warnings(client)
    assert len(warned) == 1 and "no normal work queued yet" in warned[0]
    assert health(client)["hidden_test_windows"]["no_work_to_compare"] == 1


def test_hidden_tests_never_copy_each_other(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    assert hidden(client, "first", ttl=777).json()["deadline_window"]["source"] == "as-asked"
    work(client, "normal")
    assert ledger.work_windows("demo:sha256") == [300]
    assert {hidden(client, f"t{i}").json()["deadline_window"]["seconds"]
            for i in range(10)} == {300}


def test_rechecks_and_tests_are_not_copied(tmp_path: Path) -> None:
    """Only normal work counts: re-checks already copy their original's window, and
    tests copying tests would let one odd window spread."""
    client, _, ledger = make(tmp_path)
    work(client, "normal", ttl=450)
    for kind in ("audit", "tiebreak", "challenge"):
        job_id = work(client, f"becomes {kind}", ttl=999)
        with ledger._tx() as db:
            db.execute("UPDATE jobs SET job_kind=? WHERE job_id=?", (kind, job_id))
    assert ledger.work_windows("demo:sha256") == [450]
    assert ledger.work_windows("llm:generate") == []


# -- a window the operator asks for ---------------------------------------------------------

def test_an_asked_window_is_used_and_warned_about(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    work(client, "normal")
    r = hidden(client, "odd one", ttl=600)
    assert r.status_code == 200
    assert r.json()["deadline_window"] == {"rule": TEST_WINDOW_RULE, "seconds": 600,
                                           "source": "as-asked"}
    warned = window_warnings(client)
    assert len(warned) == 1 and "pick them out" in warned[0] and "--ttl" in warned[0]
    assert health(client)["status"] == "attention"
    counts = health(client)["hidden_test_windows"]
    assert counts["open"] == 1 and counts["unlike_work"] == 1
    # Once the test is done it no longer counts.
    jobs = [client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json() for _ in range(2)]
    for job in jobs:
        result = sha256_text(job["payload"])
        client.post(f"/v1/jobs/{job['job_id']}/submit", json={
            "worker_id": "wk-a", "result": result, "result_hash": sha256_text(result),
            "started_at": int(clock()), "completed_at": int(clock()),
            **receipt(client, job["job_id"])})
    assert window_warnings(client) == []


def test_an_asked_window_matching_normal_work_is_not_warned_about(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "normal", ttl=600)
    assert hidden(client, "same", ttl=600).status_code == 200
    assert window_warnings(client) == []


def test_an_asked_window_still_has_to_fit_the_job(pinned, tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    r = hidden(client, llm("Secret", 300), ttl=60, task_type="llm:generate",
               expected="The Flagship")
    assert r.status_code == 422 and "ttl_seconds must be at least" in r.text
    assert ledger.test_windows()["open"] == 0
    for bad in (5, 3601, "300", None):
        body = {"task_type": "demo:sha256", "payload": "p", "expected_result": sha256_text("p"),
                "ttl_seconds": bad}
        r = client.post("/v1/challenges", headers=OP, json=body)
        # "300" (a string) was read as 300 until `plain-fields-v1` (0.5.262); now 422.
        assert (r.status_code == 200) == (bad is None), (bad, r.text)


def test_nothing_about_the_window_rule_reaches_rigs(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "normal", ttl=900)
    job_id = hidden(client, "secret").json()["job_id"]
    envelope = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    page = client.get(f"/v1/jobs/{job_id}").json()
    public = json.dumps(envelope) + json.dumps(page) + json.dumps(client.get("/health").json())
    for word in ("deadline_window", "copied", TEST_WINDOW_RULE, "challenge"):
        assert word not in public
    assert client.get("/v1/operator/health").status_code in (401, 403)


# -- the private pool -----------------------------------------------------------------------

def recording_client(sent: list) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"job_id": "00000000-0000-4000-8000-%012d" % len(sent),
                                         "status": "queued"})
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://coordinator")


def demo_pool(tmp_path: Path, n: int = 2) -> Path:
    path = tmp_path / "pool.json"
    challenge_pool.init_pool(path, T0)
    pool = challenge_pool.load_pool(path)
    challenge_pool.add_tests(pool, challenge_pool.make_demo_tests(n), "make-demo", T0)
    challenge_pool.save_pool(path, pool)
    return path


def test_pool_sends_no_window_unless_asked(tmp_path: Path) -> None:
    sent: list = []
    path = demo_pool(tmp_path)
    challenge_pool.issue_tests(path, recording_client(sent), OPERATOR, 1, now=lambda: T0)
    challenge_pool.issue_tests(path, recording_client(sent), OPERATOR, 1, ttl_seconds=900,
                               now=lambda: T0)
    assert "ttl_seconds" not in sent[0] and sent[1]["ttl_seconds"] == 900


def test_pool_cli_ttl_is_optional_and_still_checked(tmp_path: Path, capsys,
                                                    monkeypatch) -> None:
    path = demo_pool(tmp_path)
    monkeypatch.setenv("OPERATOR_TOKEN", OPERATOR)
    for cmd in ("issue", "issue-leads"):
        extra = ["--count", "1"] if cmd == "issue" else []
        assert challenge_pool.main([cmd, "--pool", str(path), "--url", "http://127.0.0.1:9",
                                    "--ttl", "5", *extra]) == 2
        assert "--ttl must be 10-3600" in capsys.readouterr().err
    for cmd in ("issue", "issue-leads"):
        with pytest.raises(SystemExit):
            challenge_pool.main([cmd, "--help"])
        assert "copy the deadline window" in " ".join(capsys.readouterr().out.split())


def test_issue_leads_passes_no_window_by_default(tmp_path: Path) -> None:
    sent: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/operator/vouches":
            return httpx.Response(200, json={"leads": [{"worker_id": "wk-b",
                                                        "task_types": ["demo:sha256"]}],
                                             "leads_to_test": ["wk-b"],
                                             "unchecked_leads": ["wk-b"]})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"job_id": "00000000-0000-4000-8000-000000000001",
                                         "status": "queued"})
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://coordinator")
    out = challenge_pool.issue_to_leads(demo_pool(tmp_path), client, OPERATOR,
                                        now=lambda: T0, wait=lambda s: None)
    assert out["aimed"] and len(sent) == 1
    assert "ttl_seconds" not in sent[0] and sent[0]["target_worker"] == "wk-b"


def test_pool_cli_sends_no_window_by_default(tmp_path: Path, monkeypatch) -> None:
    path = demo_pool(tmp_path)
    monkeypatch.setenv("OPERATOR_TOKEN", OPERATOR)
    asked: list = []

    def record(*args, **kwargs):
        asked.append(kwargs["ttl_seconds"])
        raise challenge_pool.PoolError("stop here")
    monkeypatch.setattr(challenge_pool, "issue_tests", record)
    monkeypatch.setattr(challenge_pool, "issue_to_leads", record)
    for extra in ([], ["--ttl", "900"]):
        assert challenge_pool.main(["issue", "--pool", str(path), "--url",
                                    "http://127.0.0.1:9", "--count", "1", *extra]) == 2
        assert challenge_pool.main(["issue-leads", "--pool", str(path), "--url",
                                    "http://127.0.0.1:9", *extra]) == 2
    assert asked == [None, None, 900, 900]
