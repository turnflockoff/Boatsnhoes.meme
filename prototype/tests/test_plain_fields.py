"""Request body fields read as written (`plain-fields-v1`, 155th pass).

The last nine passes asked "do two readers of the same request see the same request?" of
the body's bytes, the query string, headers named twice, where the body ends, the path,
trailers, the rest of the head, `Content-Type` and the query's spelling. This pass asks it
of the body's *fields*. Shown on 0.5.261 (FastAPI 0.163.1, Pydantic 2.14.3), each of these
got 200:

  * `POST /v1/challenges` with `"target_wroker": "wk-a"`: the key was ignored, so a hidden
    test meant for one rig was queued for any rig; `"blend_chek": true` skipped the blend
    check; `"answer_model_sha25"` skipped the model-file check;
  * `POST /v1/jobs` with `"reward_points": "10"`, `"1_0"`, `" 10 "`, `10.0` or `true`
    (= 1 point), or `"reward_point": 500` (ignored: the default was paid);
  * `"blend_check": "yes"`, `"on"`, `1` (true) and `"off"` (false); `"ttl_seconds": "300"`;
  * `POST /v1/enrollments` with `"practise": true` or `"ttl_seconds": "60"`;
  * `POST /v1/workers/register` with `"capabilites": [...]` (the rig registered as
    demo-only); `POST /v1/jobs/{id}/submit` with `"started_at": "1"`, `"completed_at": 2.0`;
  * `POST /v1/operator/pause` with a `"resume_at"` nobody reads.

A reader in front that checks `typeof reward_points === "number"` or "no `target_worker`
means first-come" sees another request from the one the coordinator acted on. Now every
body refuses a key it doesn't have and a value of another JSON type (422, nothing done).
"""
from __future__ import annotations

import hashlib
import json
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import input_limits, models, submit
from app.models import PLAIN_FIELDS_RULE, PlainBody
from tests.auth_helpers import OP, receipt
from tests.test_input_limits import SUBMITTER, T0, job_count, join, make

SUB = {"X-Submitter-Token": SUBMITTER}
CHALLENGE = {"payload": "hello",
             "expected_result": hashlib.sha256(b"hello").hexdigest()}


def h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def codes(tmp_path: Path) -> int:
    with sqlite3.connect(f"file:{tmp_path / 'db.sqlite3'}?mode=ro", uri=True) as db:
        return int(db.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0])


def detail(r: Any) -> list[dict[str, Any]]:
    assert r.status_code == 422, r.text
    return r.json()["detail"]


# -- every body is plain --------------------------------------------------------------------

def body_models(client: TestClient) -> dict[str, type]:
    found = {}
    for route in client.app.routes:
        if isinstance(route, APIRoute):
            for param in route.dependant.body_params:
                found[route.path] = param.field_info.annotation
    return found


def test_every_route_body_is_a_plain_body(tmp_path: Path) -> None:
    """A new route with a body can't come back with Pydantic's forgiving defaults."""
    found = body_models(make(tmp_path))
    assert set(found) == {"/v1/operator/pause", "/v1/enrollments", "/v1/workers/register",
                          "/v1/jobs", "/v1/challenges", "/v1/jobs/{job_id}/submit"}
    for path, model in found.items():
        assert issubclass(model, PlainBody), path
        assert model.model_config.get("extra") == "forbid", path
        assert model.model_config.get("strict") is True, path


def test_the_hint_list_holds_every_body_field() -> None:
    fields = input_limits._body_fields()
    for name in ("target_worker", "blend_check", "reward_points", "practice", "capabilities",
                 "started_at", "reason", "answer_model_sha256", "enrollment_code"):
        assert name in fields


def test_submit_tool_and_coordinator_agree_on_job_fields() -> None:
    """`submit send` already refused unknown keys; its list is the coordinator's list."""
    assert set(submit.JOB_FIELDS) == set(models.JobCreate.model_fields)


# -- the findings: hidden tests -------------------------------------------------------------

@pytest.mark.parametrize("key,meant", [("target_wroker", "target_worker"),
                                       ("target_owner_", "target_owner"),
                                       ("blend_chek", "blend_check"),
                                       ("answer_model_sha25", "answer_model_sha256"),
                                       ("expected_results", "expected_result"),
                                       ("ttl_second", "ttl_seconds")])
def test_a_misspelled_challenge_key_queues_nothing(tmp_path: Path, key: str, meant: str) -> None:
    client = make(tmp_path)
    value: Any = True if "blend" in key else ("a" * 64 if "sha" in key else "wk-a")
    if key == "ttl_second":
        value = 300
    r = client.post("/v1/challenges", json=CHALLENGE | {key: value}, headers=OP)
    problems = detail(r)
    assert job_count(client) == 0
    extra = [p for p in problems if p["type"] == "extra_forbidden"]
    assert extra and extra[0]["loc"] == ["body", key]
    assert extra[0]["hint"] == f"did you mean {meant}?"
    assert extra[0]["rule"] == PLAIN_FIELDS_RULE


@pytest.mark.parametrize("value", ["yes", "on", "true", "True", 1, 0, "off", "false", "no",
                                   None, [], {}])
def test_blend_check_is_json_true_or_false_only(tmp_path: Path, value: Any) -> None:
    client = make(tmp_path)
    r = client.post("/v1/challenges", json=CHALLENGE | {"blend_check": value}, headers=OP)
    assert detail(r)[0]["loc"] == ["body", "blend_check"]
    assert job_count(client) == 0


@pytest.mark.parametrize("value", ["300", 300.0, True, "3e2", " 300"])
def test_a_challenge_window_is_a_json_whole_number(tmp_path: Path, value: Any) -> None:
    client = make(tmp_path)
    r = client.post("/v1/challenges", json=CHALLENGE | {"ttl_seconds": value}, headers=OP)
    assert detail(r)[0]["loc"] == ["body", "ttl_seconds"]
    assert job_count(client) == 0


def test_an_aimed_challenge_written_plainly_is_still_aimed(tmp_path: Path) -> None:
    client = make(tmp_path)
    join(client, "wk-a")
    r = client.post("/v1/challenges", json=CHALLENGE | {
        "target_worker": "wk-a", "ttl_seconds": 300, "blend_check": False}, headers=OP)
    assert r.status_code == 200, r.text
    assert r.json()["target"] == "worker:wk-a"
    assert job_count(client) == 1


def test_every_field_a_challenge_has_can_be_sent_plainly(tmp_path: Path) -> None:
    """What `challenge_pool issue` sends at most (aim, window, blend check)."""
    client = make(tmp_path)
    r = client.post("/v1/challenges", json={
        "task_type": "demo:sha256", "payload": "hello", "expected_result": h("hello"),
        "reward_points": 1, "ttl_seconds": 300, "blend_check": False,
        "answer_model_sha256": None, "target_worker": None, "target_tier": "new",
        "target_owner": None}, headers=OP)
    assert r.status_code == 200, r.text


# -- the findings: normal jobs --------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("reward_points", "10"), ("reward_points", "1_0"), ("reward_points", " 10 "),
    ("reward_points", 10.0), ("reward_points", True), ("reward_points", False),
    ("reward_points", 1e1), ("reward_points", [10]), ("ttl_seconds", "300"),
    ("ttl_seconds", 300.5), ("ttl_seconds", 300.0), ("payload", 5), ("payload", ["hi"]),
    ("task_type", 1), ("payload", True)])
def test_a_job_field_of_another_json_type_queues_nothing(tmp_path: Path, field: str,
                                                         value: Any) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi"} | {field: value}, headers=SUB)
    problems = detail(r)
    assert problems[0]["loc"] == ["body", field]
    assert job_count(client) == 0


def test_a_misspelled_job_key_queues_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi", "reward_point": 500}, headers=SUB)
    assert detail(r)[0]["hint"] == "did you mean reward_points?"
    assert job_count(client) == 0


def test_hidden_test_fields_in_a_normal_job_queue_nothing(tmp_path: Path) -> None:
    """`expected_result` sent to /v1/jobs was dropped and the test went out as normal work."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi", "expected_result": "x"}, headers=OP)
    assert detail(r)[0]["loc"] == ["body", "expected_result"]
    assert job_count(client) == 0


def test_a_plain_job_still_queues(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "hi",
                                      "reward_points": 10, "ttl_seconds": 300}, headers=SUB)
    assert r.status_code == 200, r.text
    assert r.json()["reward_points"] == 10
    r = client.post("/v1/jobs", json={"payload": "hi", "reward_points": None}, headers=SUB)
    assert r.status_code == 200, r.text
    assert job_count(client) == 2


# -- the findings: enrollments, registration, results, pause ---------------------------------

@pytest.mark.parametrize("extra", [{"practise": True}, {"ttl_seconds": "60"},
                                   {"ttl_seconds": 3600.0}, {"practice": 0},
                                   {"practice": "false"}, {"owner_name": "bob"}])
def test_an_enrollment_not_written_plainly_makes_no_code(tmp_path: Path, extra: dict) -> None:
    client = make(tmp_path)
    r = client.post("/v1/enrollments", json={"owner": "bob"} | extra, headers=OP)
    detail(r)
    assert codes(tmp_path) == 0


def test_a_plain_enrollment_still_makes_a_code(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/enrollments", json={"owner": "bob", "ttl_seconds": 3600,
                                             "practice": False}, headers=OP)
    assert r.status_code == 200, r.text
    assert codes(tmp_path) == 1


def test_a_misspelled_capabilities_key_registers_nothing(tmp_path: Path) -> None:
    """On 0.5.261 the rig registered as demo-only and never got the AI work it asked for."""
    client = make(tmp_path)
    from app import workers
    code, _ = workers.issue_code(client.app.state.ledger, "bob", 3600, T0)
    r = client.post("/v1/workers/register", json={
        "worker_id": "wk-a", "capabilites": ["llm:generate"], "enrollment_code": code})
    assert detail(r)[0]["hint"] == "did you mean capabilities?"
    r = client.post("/v1/workers/register", json={
        "worker_id": "wk-a", "capabilities": ["llm:generate"], "enrollment_code": code})
    assert r.status_code == 200, r.text  # the code was not used up by the refusal


def leased(client: TestClient) -> tuple[dict[str, Any], dict[str, str]]:
    auth = join(client)
    job = client.post("/v1/jobs", json={"payload": "hi"}, headers=OP).json()
    assert client.post("/v1/jobs/next", headers=auth).status_code == 200
    return job, auth


def honest_result(client: TestClient, job: dict[str, Any]) -> dict[str, Any]:
    result = h("hi")
    return {"result": result, "result_hash": h(result), "started_at": T0,
            "completed_at": T0} | receipt(client, job["job_id"])


@pytest.mark.parametrize("change", [{"started_at": str(T0)}, {"completed_at": float(T0)},
                                    {"started_at": True}, {"result": 5},
                                    {"model_sha256": 0}, {"worker_idd": "wk-a"},
                                    {"points": 1000}])
def test_a_result_not_written_plainly_is_not_accepted(tmp_path: Path, change: dict) -> None:
    client = make(tmp_path)
    job, auth = leased(client)
    r = client.post(f"/v1/jobs/{job['job_id']}/submit",
                    json=honest_result(client, job) | change, headers=auth)
    detail(r)
    r = client.post(f"/v1/jobs/{job['job_id']}/submit", json=honest_result(client, job),
                    headers=auth)
    assert r.status_code == 200, r.text  # still the rig's to finish


def test_a_pause_with_a_field_nobody_reads_pauses_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", json={"reason": "x", "resume_at": T0 + 60},
                    headers=OP)
    detail(r)
    assert client.app.state.ledger.pause_state() is None
    r = client.post("/v1/operator/pause", json={"reason": "x"}, headers=OP)
    assert r.status_code == 200, r.text
    assert client.app.state.ledger.pause_state() is not None


# -- what the 422 says ----------------------------------------------------------------------

@pytest.mark.parametrize("key", ["Target_Worker", "evil\x1b[2J", "x" * 65, "a b", "ключ",
                                 "1abc", "_x", "a-b", ""])
def test_a_key_that_isnt_plain_is_never_repeated(tmp_path: Path, key: str) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi", key: "SECRET-VALUE"}, headers=SUB)
    problems = detail(r)
    assert problems[0]["loc"] == ["body", input_limits.NOT_PLAIN_KEY]
    assert "hint" not in problems[0]
    text = r.text
    assert "SECRET-VALUE" not in text
    if key:
        assert json.dumps(key)[1:-1] not in text
    assert job_count(client) == 0


def test_a_plain_key_with_nothing_close_has_no_hint(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi", "zzz": 1}, headers=SUB)
    problems = detail(r)
    assert problems[0]["loc"] == ["body", "zzz"] and "hint" not in problems[0]


def test_a_wrong_type_never_repeats_the_value(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "hi", "reward_points": "SECRET-123"},
                    headers=SUB)
    problems = detail(r)
    assert "SECRET-123" not in r.text
    assert problems[0]["type"] == "int_type" and problems[0]["rule"] == PLAIN_FIELDS_RULE


def test_older_422s_are_unchanged(tmp_path: Path) -> None:
    """Range and pattern problems say what they said before, with no rule added."""
    client = make(tmp_path)
    problems = detail(client.post("/v1/jobs", json={"payload": "hi", "reward_points": 5000},
                                  headers=SUB))
    assert problems[0]["type"] == "less_than_equal" and "rule" not in problems[0]


# -- a real server, both of uvicorn's parsers -----------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, TestClient]]:
    client = make(tmp_path)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port,
                                        log_level="error", http=request.param))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def post(port: int, path: str, body: dict[str, Any], headers: dict[str, str]) -> int:
    raw = json.dumps(body).encode()
    head = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    data = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(raw)}\r\nConnection: close\r\n{head}\r\n").encode() + raw
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(data)
        while chunk := conn.recv(65536):
            out += chunk
    return int(out.split(b" ", 2)[1])


@pytest.mark.parametrize("path,body,headers", [
    ("/v1/jobs", {"payload": "hi", "reward_points": "10"}, SUB),
    ("/v1/jobs", {"payload": "hi", "reward_points": True}, SUB),
    ("/v1/jobs", {"payload": "hi", "reward_point": 500}, SUB),
    ("/v1/challenges", CHALLENGE | {"target_wroker": "wk-a"}, OP),
    ("/v1/challenges", CHALLENGE | {"blend_check": "yes"}, OP)])
def test_a_real_server_queues_nothing_for_the_findings(server, path: str, body: dict,
                                                       headers: dict) -> None:
    port, client = server
    assert post(port, path, body, headers) == 422
    assert job_count(client) == 0


def test_a_real_server_still_takes_a_plain_job(server) -> None:
    port, client = server
    assert post(port, "/v1/jobs", {"payload": "hi", "reward_points": 10}, SUB) == 200
    assert job_count(client) == 1


# -- the docs -------------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]


def test_every_documented_curl_body_is_plain(tmp_path: Path) -> None:
    """Each `curl -d '{...}' .../v1/...` in the docs sends a body its route now takes."""
    import re
    found = body_models(make(tmp_path))
    files = [REPO / "README.md", REPO / "prototype" / "README.md",
             *sorted((REPO / "docs").rglob("*.md"))]
    checked = 0
    for path in files:
        if not path.is_file() or path.name == "BUILD-LOG.md":
            continue
        text = re.sub(r"\\\n\s*", " ", path.read_text(encoding="utf-8"))
        for line in text.splitlines():
            if not re.search(r"\bcurl\b", line):
                continue
            body = re.search(r"\s(?:-d|--data(?:-raw)?)\s+'(\{[^']*\})'", line)
            route = re.search(r"/v1/[a-z/_]+", line)
            if not body or not route or route.group(0) not in found:
                continue
            model = found[route.group(0)]
            model.model_validate_json(body.group(1))  # raises on an unknown key or type
            checked += 1
    assert checked >= 3  # the Quick start's job, the rehearsal's enrollment, the pause
