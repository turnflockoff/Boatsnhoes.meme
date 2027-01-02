"""Request bodies with a key written twice, or `NaN` (`strict-body-v1`, code audit, 147th pass).

FastAPI reads a request body with Python's `json.loads`, which takes a key written twice in
one object and keeps the *last* copy. Many other JSON readers (Go's, several proxies and
log tools, the JSON specification's own warning) keep the *first*, or refuse. Shown on
0.5.253 with the test client:

    POST /v1/jobs  {"task_type":"demo:sha256","payload":"first","payload":"second"}
      -> 200, the coordinator signed "second"

so the bytes a submitter, a reverse proxy or a reviewer of a logged request reads as job
"first" became job "second" once inside. The same for a worker's result (`"result"` twice)
and a rig's name (`"worker_id"` twice). `NaN`/`Infinity` in a field the model doesn't use
was accepted too (not JSON at all). The project's own file readers (`app/json_file.py`)
and the submit tool already refuse both; the coordinator was the one lenient reader.

Now the coordinator refuses such a body with 400 before any route sees it, naming the key.
Keys are compared after escapes are undone, so `"p\\u0061yload"` counts as `"payload"`.
Valid bodies, a UTF-8 byte-order mark, the same key in two different objects, and keys that
differ only in case all go through unchanged; bodies that aren't JSON at all still get the
framework's own answer.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.json_limits import strict_problem
from tests.auth_helpers import OP, receipt
from tests.test_input_limits import job_count, join, make

JSON = {"Content-Type": "application/json"}


def post(client, path: str, raw: bytes, headers: dict[str, str] | None = None):
    return client.post(path, content=raw, headers={**JSON, **(headers or {})})


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, key", [
    (b'{"a": 1, "a": 2}', "a"),
    (b'{"payload": "x", "p\\u0061yload": "y"}', "payload"),       # escapes undone first
    (b'{"outer": {"k": 1, "k": 1}}', "k"),                         # nested, same value
    (b'[{"ok": 1}, {"x": 1, "x": 2}]', "x"),                        # inside a list
    (b'\xef\xbb\xbf{"a": 1, "a": 2}', "a"),                         # behind a UTF-8 mark
])
def test_a_key_twice_is_named(raw: bytes, key: str) -> None:
    assert json.loads(raw.removeprefix(b"\xef\xbb\xbf"))  # Python's reader takes it
    problem = strict_problem(raw)
    assert problem == f"key {key!r} appears twice in one object; send each key once"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_infinity_are_not_json(constant: str) -> None:
    raw = f'{{"payload": "x", "extra": {constant}}}'.encode()
    assert strict_problem(raw) == f"{constant} is not JSON; send a number or null"


@pytest.mark.parametrize("raw", [
    b'{"payload": "x"}',
    b'{"a": {"k": 1}, "b": {"k": 2}}',     # same key, different objects
    b'{"Payload": "x", "payload": "y"}',   # differ in case: two keys everywhere
    b'{"a": "NaN"}',                       # the word inside a string
    b'[]', b'"text"', b'0',
])
def test_strict_json_passes(raw: bytes) -> None:
    assert strict_problem(raw) is None


@pytest.mark.parametrize("raw", [
    b'{"a": ',                 # not JSON: the framework answers as before
    b'{"a": "\xff"}',          # not UTF-8
    b'payload=x&payload=y',    # a form, not JSON
    b'{"n": ' + b"9" * 5000 + b'}',  # past Python's digit limit
])
def test_what_isnt_json_is_left_to_the_framework(raw: bytes) -> None:
    assert strict_problem(raw) is None


def test_a_key_with_control_characters_is_shown_safely() -> None:
    raw = b'{"\\u001b[2Jk\\n": 1, "\\u001b[2Jk\\n": 2}'
    problem = strict_problem(raw)
    assert problem is not None and "\x1b" not in problem and "\n" not in problem
    assert "?[2Jk?" in problem


def test_a_long_key_is_cut() -> None:
    key = "k" * 500
    problem = strict_problem(json.dumps({key: 1})[:-1].encode() + f', "{key}": 2}}'.encode())
    assert problem is not None and len(problem) < 100


# -- the coordinator --------------------------------------------------------------------------

def test_a_job_with_payload_twice_is_refused_and_nothing_queued(tmp_path: Path) -> None:
    client = make(tmp_path)
    raw = b'{"task_type":"demo:sha256","payload":"first","payload":"second"}'
    r = post(client, "/v1/jobs", raw, OP)
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == ("request body is not strict JSON: key 'payload' appears "
                                  "twice in one object; send each key once")
    assert job_count(client) == 0


def test_an_escaped_second_copy_is_refused_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"payload":"first","p\\u0061yload":"second"}', OP)
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def test_a_hidden_test_with_its_answer_twice_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    good = hashlib.sha256(b"hi").hexdigest()
    raw = (b'{"payload":"hi","expected_result":"' + good.encode()
           + b'","expected_result":"' + b"0" * 64 + b'"}')
    r = post(client, "/v1/challenges", raw, OP)
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def test_a_rig_name_twice_registers_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    from app import workers
    from tests.test_input_limits import T0
    code, _ = workers.issue_code(client.app.state.ledger, "owner-a", 3600, T0)
    raw = json.dumps({"worker_id": "wk-a", "enrollment_code": code})[:-1].encode()
    raw += b', "worker_id": "wk-b"}'
    r = post(client, "/v1/workers/register", raw)  # no login needed
    assert r.status_code == 400, r.text
    assert "worker_id" in r.json()["detail"]
    # the code wasn't used up: the honest registration still works
    ok = client.post("/v1/workers/register", json={"worker_id": "wk-a", "enrollment_code": code})
    assert ok.status_code == 200, ok.text


def test_a_result_twice_is_refused_and_the_job_stays_leased(tmp_path: Path) -> None:
    client = make(tmp_path)
    auth = join(client)
    job = client.post("/v1/jobs", json={"payload": "hi"}, headers=OP).json()
    assert client.post("/v1/jobs/next", headers=auth).status_code == 200
    honest = hashlib.sha256(b"hi").hexdigest()
    body = {"result": honest, "result_hash": hashlib.sha256(honest.encode()).hexdigest(),
            "started_at": 1_800_000_000, "completed_at": 1_800_000_000}
    body |= receipt(client, job["job_id"])
    raw = json.dumps(body)[:-1].encode() + b', "result": "something else"}'
    r = post(client, f"/v1/jobs/{job['job_id']}/submit", raw, auth)
    assert r.status_code == 400, r.text
    assert "'result'" in r.json()["detail"]
    assert client.get(f"/v1/jobs/{job['job_id']}").json()["status"] == "leased"
    # the same result sent once is accepted
    ok = client.post(f"/v1/jobs/{job['job_id']}/submit", json=body, headers=auth)
    assert ok.status_code == 200, ok.text


def test_an_enrollment_owner_twice_makes_no_code(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/enrollments", b'{"owner":"alice","owner":"bob"}', OP)
    assert r.status_code == 400, r.text
    with closing(sqlite3.connect(tmp_path / "db.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0] == 0


def test_a_pause_reason_twice_does_not_pause(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/operator/pause", b'{"reason":"a","reason":"b"}', OP)
    assert r.status_code == 400, r.text
    assert client.post("/v1/jobs", json={"payload": "hi"}, headers=OP).status_code == 200


def test_nan_in_a_field_nobody_reads_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"payload":"x","note":NaN}', OP)
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith("request body is not strict JSON: NaN is not JSON")
    assert job_count(client) == 0


# -- what still works -------------------------------------------------------------------------

def test_a_normal_job_still_goes_through(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"task_type":"demo:sha256","payload":"first"}', OP)
    assert r.status_code == 200, r.text
    assert r.json()["payload"] == "first"


def test_a_utf8_byte_order_mark_is_still_fine(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'\xef\xbb\xbf{"payload":"first"}', OP)
    assert r.status_code == 200, r.text


def test_the_same_key_in_two_objects_is_fine(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"payload":"x","a":{"k":1},"b":{"k":2}}', OP)
    # Not this rule's 400. Since 0.5.262 `plain-fields-v1` refuses the unknown keys `a` and
    # `b` themselves (422); the same key in two different objects is still no problem here.
    assert r.status_code == 422, r.text
    assert {e["type"] for e in r.json()["detail"]} == {"extra_forbidden"}


def test_broken_json_still_gets_the_frameworks_answer(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"payload": ', OP)
    assert r.status_code in (400, 422), r.text
    assert "strict JSON" not in r.text


def test_an_empty_body_is_left_alone(tmp_path: Path) -> None:
    client = make(tmp_path)
    auth = join(client)
    r = client.post("/v1/jobs/next", headers=auth)
    assert r.status_code == 404, r.text  # no queued jobs, as before


def test_the_refusal_comes_before_the_token_check(tmp_path: Path) -> None:
    # Like the size and depth guards: nothing past the middleware runs, so a refused body
    # never reaches the route, and is never counted as a wrong-token guess.
    client = make(tmp_path)
    r = post(client, "/v1/jobs", b'{"payload":"a","payload":"b"}', {"X-Operator-Token": "wrong"})
    assert r.status_code == 400, r.text
