"""`reclaim-unseen-v1` (0.5.100): a hidden test that expired before any rig took it goes back.

Shown before, in-process with the real pool tool and coordinator: a test aimed at wk-a was
issued while wk-a could run it (`aim-fit-v1` let it through). wk-a then restarted without
llama-cli, so (since `rig-fit-v1`) it was never handed the test. At its deadline the job
read `expired`, `attempts: 0`, no `job_leased` event: no rig had ever seen it. The pool
still counted it as used (`used: {"issued": 1}`), and its input and answer were gone from
the pool file, so that real model answer (which needs the rig and the pinned file to make)
was lost for nothing. The same happens to a first-come test nobody asked for in time.

Now `issue` keeps a copy of each issued test in the private pool file, and `reclaim` reads
the coordinator's public job page for each one: expired with no lease ever puts the test
back in the pool; any other end deletes the copy for good; anything unclear changes
nothing. It never sends the operator token, and prints job ids and counts only.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app import challenge_pool
from tests.test_aim_fit import fit
from tests.test_aimed_tests import EXPECTED, claim, submit
from tests.test_answer_model import challenges, new_pool
from tests.test_audits import OPERATOR, pinned  # noqa: F401  (fixture)
from tests.test_operator_client import InProcess, hostile, printable
from tests.test_rig_fit import AI, DEMO, ask, set_caps

pytestmark = pytest.mark.usefixtures("pinned")
PAST_DEADLINE = 4000  # longer than any hidden test's window plus its hold


def pool(path: Path) -> dict:
    return challenge_pool.load_pool(path)


def expire(client, clock, worker: str = "wk-b") -> None:
    """Time passes; any request makes the coordinator sweep overdue jobs."""
    clock.t += PAST_DEADLINE
    ask(client, worker)


def issue_one(path: Path, client, **aim) -> str:
    out = challenge_pool.issue_tests(path, client, OPERATOR, 1, **aim)
    assert len(out["issued"]) == 1, out
    return out["issued"][0]["job_id"]


def secret_free(text: str, path: Path) -> bool:
    """Nothing printed contains any test's input or answer."""
    p = pool(path)
    everything = p["entries"] + [u[challenge_pool.KEPT_COPY] for u in p["used"]
                                 if challenge_pool.KEPT_COPY in u]
    return all(e["payload"] not in text and e["expected_result"] not in text
               for e in everything) and EXPECTED not in text


# -- the bug, end to end ----------------------------------------------------------------------

def test_a_test_whose_rig_lost_llama_cli_goes_back_to_the_pool(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    job_id = issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)  # restarted without llama-cli after the test was queued
    expire(client, clock)
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert page["status"] == "expired" and page["attempts"] == 0
    # Before 0.5.100 the pool said used: {"issued": 1} and only 1 test was ready.
    out = challenge_pool.reclaim_tests(path, client)
    assert out["put_back"] == [{"job_id": job_id, "task_type": "llm:generate"}]
    status = challenge_pool.pool_status(pool(path))
    assert status["ready_total"] == 2 and status["used_total"] == 0
    assert status["reclaim"] == {"rule": "reclaim-unseen-v1", "put_back": 1, "fate_unknown": 0}
    text = challenge_pool.reclaim_text(out)
    assert "Put back 1 test(s)" in text and job_id in text and secret_free(text, path)


def test_the_put_back_test_can_be_sent_again_and_passed(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    first = issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)
    expire(client, clock)
    challenge_pool.reclaim_tests(path, client)
    second = issue_one(path, client, target_worker="wk-b")
    assert second != first
    got = claim(client, "wk-b")
    assert got.json()["job_id"] == second
    assert submit(client, second, "wk-b", EXPECTED).status_code == 200
    assert [j["status"] for j in challenges(ledger)
            if j["job_id"] == second] == ["accepted"]
    outcomes = [u["outcome"] for u in pool(path)["used"]]
    assert outcomes == ["reclaimed", "issued"]


def test_a_first_come_test_nobody_asked_for_goes_back(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, ledger = fit({"wk-a": AI}, tmp_path)
    job_id = issue_one(path, client)
    clock.t += PAST_DEADLINE
    assert challenge_pool.reclaim_tests(path, client)["put_back"] == []  # not swept yet
    ledger.sweep(int(clock.t))  # the coordinator's next sweep
    out = challenge_pool.reclaim_tests(path, client)
    assert [p["job_id"] for p in out["put_back"]] == [job_id]
    assert pool(path)["entries"] and challenge_pool.pool_status(pool(path))["ready_total"] == 1


# -- what is never put back ------------------------------------------------------------------

def test_a_test_a_rig_took_is_never_put_back_even_if_it_then_expired(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    job_id = issue_one(path, client, target_worker="wk-a")
    assert claim(client, "wk-a").json()["job_id"] == job_id  # wk-a saw the input
    expire(client, clock)
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert page["status"] in ("expired", "failed") and page["attempts"] >= 1
    out = challenge_pool.reclaim_tests(path, client)
    assert out["put_back"] == [] and out["seen"] == 1
    p = pool(path)
    assert p["entries"] == [] and challenge_pool.KEPT_COPY not in p["used"][0]
    assert p["used"][0]["outcome"] == "issued"


def test_an_answered_test_drops_its_copy(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    job_id = issue_one(path, client)
    assert claim(client, "wk-a").json()["job_id"] == job_id
    assert submit(client, job_id, "wk-a", EXPECTED).status_code == 200
    assert challenge_pool.KEPT_COPY in pool(path)["used"][0]
    out = challenge_pool.reclaim_tests(path, client)
    assert out["seen"] == 1 and out["put_back"] == []
    assert challenge_pool.KEPT_COPY not in pool(path)["used"][0]
    # A second run has nothing left to ask about.
    assert challenge_pool.reclaim_tests(path, client)["checked"] == 0


def test_a_waiting_test_is_left_alone(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    issue_one(path, client)
    before = pool(path)
    out = challenge_pool.reclaim_tests(path, client)
    assert out["waiting"] + out["not_shown"] == 1 and out["put_back"] == []
    assert pool(path) == before


def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    job_id = issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)
    expire(client, clock)
    before = path.read_bytes()
    out = challenge_pool.reclaim_tests(path, client, dry_run=True)
    assert [p["job_id"] for p in out["put_back"]] == [job_id]
    assert path.read_bytes() == before
    assert challenge_pool.reclaim_text(out).startswith("Would put back 1")


def test_twice_puts_it_back_once(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)
    expire(client, clock)
    assert len(challenge_pool.reclaim_tests(path, client)["put_back"]) == 1
    assert challenge_pool.reclaim_tests(path, client)["put_back"] == []
    assert len(pool(path)["entries"]) == 1


def test_records_from_before_have_no_copy_and_are_only_counted(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    issue_one(path, client, target_worker="wk-a")
    p = pool(path)
    p["used"][0].pop(challenge_pool.KEPT_COPY)  # what a 0.5.99 pool file holds
    challenge_pool.save_pool(path, p)
    set_caps(client, "wk-a", DEMO)
    expire(client, clock)
    out = challenge_pool.reclaim_tests(path, client)
    assert out["checked"] == 0 and out["no_copy"] == 1 and out["put_back"] == []
    assert "before 0.5.100" in challenge_pool.reclaim_text(out)


def test_status_counts_tests_whose_fate_is_unknown(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    issue_one(path, client)
    status = challenge_pool.pool_status(pool(path))
    assert status["reclaim"]["fate_unknown"] == 1 and status["used_total"] == 1
    assert "`reclaim` puts back" in challenge_pool.status_text(status)


# -- a coordinator this tool doesn't take at its word ----------------------------------------

def unseen_page(job_id: str, **change) -> dict:
    page = {"job_id": job_id, "task_type": "llm:generate", "status": "expired", "attempts": 0,
            "max_attempts": 2, "expires_at": 1, "lease_expires_at": None, "worker_id": None,
            "events": [{"event": "job_created"}, {"event": "job_expired"}],
            "events_total": 2}
    return page | change


def issued_pool(tmp_path: Path) -> tuple[Path, str]:
    path = new_pool(tmp_path, n=1)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    return path, issue_one(path, client)


@pytest.mark.parametrize("change", [
    {"attempts": True}, {"attempts": False}, {"attempts": 0.0}, {"attempts": "0"}, {"attempts": None}, {"attempts": -1},
    {"attempts": 1}, {"status": "EXPIRED"}, {"status": None}, {"events": "none"},
    {"events": [{"event": "job_created"}, {"event": "job_leased"}]},
    {"worker_id": "wk-a"}, {"events_total": 500},
])
def test_put_back_only_when_the_page_clearly_says_no_rig_took_it(tmp_path: Path,
                                                                 change: dict) -> None:
    path, job_id = issued_pool(tmp_path)
    client = hostile(lambda r: httpx.Response(200, json=unseen_page(job_id, **change)))
    out = challenge_pool.reclaim_tests(path, client)
    assert out["put_back"] == [] and pool(path)["entries"] == []


@pytest.mark.parametrize("change", [
    {"attempts": True}, {"attempts": False}, {"attempts": 0.0}, {"attempts": "0"},
    {"attempts": None}, {"status": "EXPIRED"}, {"status": None}, {"status": "gone"},
    {"events": "none"}, {"events_total": 500},
])
def test_an_odd_page_keeps_the_copy_for_a_later_run(tmp_path: Path, change: dict) -> None:
    path, job_id = issued_pool(tmp_path)
    client = hostile(lambda r: httpx.Response(200, json=unseen_page(job_id, **change)))
    out = challenge_pool.reclaim_tests(path, client)
    assert out["unclear"] == 1 and out["seen"] == 0
    assert challenge_pool.KEPT_COPY in pool(path)["used"][0]


def test_lost_contact_stops_before_the_next_test(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    issue_one(path, client), issue_one(path, client)
    asked: list[str] = []

    def lost(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        raise httpx.ConnectError("gone")

    out = challenge_pool.reclaim_tests(path, hostile(lost))
    assert len(asked) == 1 and out["checked"] == 0 and "lost contact" in out["stopped"]


def test_the_operator_token_is_never_sent_and_only_job_pages_are_read(tmp_path: Path) -> None:
    path, job_id = issued_pool(tmp_path)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=unseen_page(job_id))

    out = challenge_pool.reclaim_tests(path, hostile(handler))
    assert len(out["put_back"]) == 1
    assert [(r.method, r.url.path) for r in seen] == [("GET", f"/v1/jobs/{job_id}")]
    assert all(OPERATOR not in json.dumps(dict(r.headers)) for r in seen)


@pytest.mark.parametrize("answer", [
    lambda r: httpx.Response(200, content=b"not json"),
    lambda r: httpx.Response(200, json=[1, 2]),
    lambda r: httpx.Response(200, content=b"[" * 100_000),
])
def test_unreadable_pages_change_nothing(tmp_path: Path, answer) -> None:
    path, _job_id = issued_pool(tmp_path)
    before = path.read_bytes()
    out = challenge_pool.reclaim_tests(path, hostile(answer))
    assert out["unclear"] == 1 and path.read_bytes() == before


def test_errors_stop_the_run_safely_and_print_cleanly(tmp_path: Path) -> None:
    path, _job_id = issued_pool(tmp_path)
    before = path.read_bytes()
    client = hostile(lambda r: httpx.Response(500, json={"detail": "\x1b[2Jboom\nRefusing: run x"}))
    out = challenge_pool.reclaim_tests(path, client)
    assert out["stopped"] and path.read_bytes() == before
    assert printable(challenge_pool.reclaim_text(out))

    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("gone")

    out = challenge_pool.reclaim_tests(path, hostile(lost))
    assert "lost contact" in out["stopped"] and path.read_bytes() == before


def test_rate_limited_pages_are_asked_again(tmp_path: Path) -> None:
    path, job_id = issued_pool(tmp_path)
    replies = iter([httpx.Response(429, headers={"Retry-After": "2"}),
                    httpx.Response(200, json=unseen_page(job_id))])
    waits: list[float] = []
    out = challenge_pool.reclaim_tests(path, hostile(lambda r: next(replies)),
                                       wait=waits.append)
    assert waits == [2] and len(out["put_back"]) == 1


def test_a_held_test_is_left_for_later(tmp_path: Path) -> None:
    path, _job_id = issued_pool(tmp_path)
    before = path.read_bytes()
    out = challenge_pool.reclaim_tests(
        path, hostile(lambda r: httpx.Response(404, json={"detail": "unknown job"})))
    assert out["not_shown"] == 1 and out["stopped"] is None and path.read_bytes() == before


def test_one_test_not_shown_yet_doesnt_stop_the_others(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    first, second = issue_one(path, client), issue_one(path, client)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(first):
            return httpx.Response(404, json={"detail": "unknown job"})
        return httpx.Response(200, json=unseen_page(second))

    out = challenge_pool.reclaim_tests(path, hostile(handler))
    assert out["not_shown"] == 1 and [p["job_id"] for p in out["put_back"]] == [second]


def test_a_test_already_back_in_the_pool_is_not_added_twice(tmp_path: Path) -> None:
    path, job_id = issued_pool(tmp_path)
    p = pool(path)
    p["entries"].append(dict(p["used"][0][challenge_pool.KEPT_COPY]))  # put back by hand
    challenge_pool.save_pool(path, p)
    out = challenge_pool.reclaim_tests(
        path, hostile(lambda r: httpx.Response(200, json=unseen_page(job_id))))
    assert len(out["put_back"]) == 1 and len(pool(path)["entries"]) == 1


# -- the command line ------------------------------------------------------------------------

def test_cli_reclaim_through_the_guarded_client(tmp_path: Path, capsys, monkeypatch) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)
    expire(client, clock)
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)  # not needed: public pages only
    real = challenge_pool.OperatorClient

    def guarded(url, **kw):
        return real(url, transport=InProcess(client), **kw)

    monkeypatch.setattr(challenge_pool, "OperatorClient", guarded)
    capsys.readouterr()
    assert challenge_pool.main(["reclaim", "--pool", str(path), "--url",
                                "http://127.0.0.1:8000", "--dry-run"]) == 0
    assert "Would put back 1" in capsys.readouterr().out
    assert challenge_pool.main(["reclaim", "--pool", str(path), "--url",
                                "http://127.0.0.1:8000"]) == 0
    out = capsys.readouterr().out
    assert "Put back 1" in out and secret_free(out, path)
    assert challenge_pool.main(["reclaim", "--pool", str(path), "--url",
                                "http://192.0.2.1:8000"]) == 2  # plain http elsewhere
