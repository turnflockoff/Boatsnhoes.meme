"""A query string written one plain way (`plain-query-v1`, 154th pass).

The last eight passes asked "do two readers of the same request see the same request?" of
the body, headers named twice, where the body ends, the path, what comes after the body,
the rest of the head and `Content-Type`. This pass asks it of the query string. Shown on
0.5.260 (FastAPI 0.163.1, Pydantic 2.14.3), each of these got 200 and did what the plain
spelling does:

  * `?until=10&sign=1` (and `on`, `yes`, `YES`, `y`, `t`, `True`, `TRUE`) signed the report;
  * `?until=10&si%67n=true` and `?sign=%74rue` signed it (escapes decoded in names and values);
  * `until=1_0`, `+10`, `010`, `10.0`, `%2010`, `10%20` all signed a period ending at 10;
  * `/v1/ledger?limit=5.0`, `limit=%35`, `order=newes%74`; `needs_person_only=on`.

Now refused right after `plain-path-v1`, before the browser guard, rate limiter, any route,
token check or ledger write: 400 for a shape or character that could be read two ways, 422 for
a number or switch not written plainly. The reason never repeats a value.
"""
from __future__ import annotations

import inspect
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.routing import APIRoute

from app import plain_query
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, join, make

OP = {"X-Operator-Token": OPERATOR}
PIN_A = "a" * 64
PIN_B = "b" * 64

# Each signed the report for a period ending at 10 on 0.5.260.
SIGN_FINDINGS = [
    "until=10&sign=1", "until=10&sign=on", "until=10&sign=yes", "until=10&sign=YES",
    "until=10&sign=y", "until=10&sign=t", "until=10&sign=True", "until=10&sign=TRUE",
    "until=10&sign=On", "until=10&si%67n=true", "until=10&sign=%74rue", "until=10&sign=tru%65",
    "until=1_0&sign=true", "until=+10&sign=true", "until=%2B10&sign=true", "until=010&sign=true",
    "until=10.0&sign=true", "until=%2010&sign=true", "until=10%20&sign=true",
]
OTHER_FINDINGS = [
    "/v1/ledger?limit=5.0", "/v1/ledger?limit=%35", "/v1/ledger?order=newes%74",
    "/v1/ledger?lim%69t=5", "/v1/operator/review?needs_person_only=on",
    "/v1/operator/review?needs_person_only=1",
]

FINE = [
    b"", b"until=10&sign=true", b"until=10&sign=false", b"since=0&until=10",
    b"limit=1&order=newest", b"limit=1000", b"needs_person_only=true",
    b"worker_id=wk-a&pins=", b"worker_id=wk-a~b.c_d:1",
    b"pins=" + PIN_A.encode() + b"%2C" + PIN_B.encode(),
    b"pins=" + PIN_A.encode() + b"%2c" + PIN_B.encode(),
    b"pins=" + PIN_A.encode() + b"," + PIN_B.encode(),
    b"after=12%3Awk-a%3Ax", b"after=12%3awk-a", b"after=12:wk-a", b"limit=0",
    b"until=9223372036854775807", b"anything_else=plain-value",
    # A name written twice is plain here; `one-value-v1` refuses it with its own reason.
    b"worker_id=wk-a&worker_id=wk-b",
]
REFUSED = [
    # pieces
    b"&", b"&&", b"sign=true&", b"&sign=true", b"sign=true&&until=10", b"sign", b"sign==true",
    b"sign=true=true", b"until=10;sign=true", b"=true",
    # names
    b"si%67n=true", b"SIGN=true", b"Sign=true", b"sign%3Dtrue", b"sign+x=true",
    b"needs+person+only=true", b"sign-x=true", b"sign.x=true", b"s1gn=true", b"x" * 41 + b"=1",
    b"sign[]=true", b"sign\x00=true", b"\xc3\xa9=1",
    # values
    b"worker_id=wk%2Da", b"worker_id=wk+a", b"worker_id=wk%20a", b"worker_id=wk a",
    b"worker_id=wk;a", b"worker_id=wk%3Ba", b"worker_id=wk%2Fa", b"worker_id=wk/a",
    b"worker_id=wk%25a", b"worker_id=wk%", b"worker_id=wk%2", b"worker_id=wk%ZZ",
    b"worker_id=wk\xc3\xa9", b"worker_id=wk%C3%A9", b"worker_id=wk\x00", b"worker_id=wk%00",
    b"worker_id=wk#a", b"worker_id=wk?a", b"worker_id=wk'a", b"worker_id=wk\"a",
    b"pins=" + PIN_A.encode() + b"%2C%20" + PIN_B.encode(),
    # numbers
    b"until=+10", b"until=-1", b"until=010", b"until=00", b"until=1_0", b"until=10.0",
    b"until=1e1", b"until=0x10", b"until=", b"limit=%35", b"limit=five",
    b"until=12345678901234567890", b"since=%2010",
    # switches
    b"sign=", b"sign=1", b"sign=0", b"sign=on", b"sign=off", b"sign=yes", b"sign=no",
    b"sign=True", b"sign=FALSE", b"sign=t", b"sign=f", b"sign=y", b"sign=n",
    b"sign=%74rue", b"needs_person_only=on", b"needs_person_only=",
]


def scope(query: bytes) -> dict:
    return {"type": "http", "http_version": "1.1", "query_string": query}


def signed(response: httpx.Response) -> bool:
    return response.status_code == 200 and "signature" in response.json()


def signed_reports(client: TestClient) -> int:
    from contextlib import closing
    with closing(client.app.state.ledger._connect()) as db:
        return db.execute("SELECT COUNT(*) FROM events WHERE event = ?",
                          ("reward_report_signed",)).fetchone()[0]


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("query", FINE)
def test_plain_queries_are_fine(query: bytes) -> None:
    assert plain_query.problem(scope(query)) is None


@pytest.mark.parametrize("query", REFUSED)
def test_any_other_spelling_is_refused(query: bytes) -> None:
    found = plain_query.problem(scope(query))
    assert found is not None
    status, reason = found
    assert status in (400, 422)
    assert len(reason) <= 200
    assert all(" " <= c <= "~" for c in reason), reason


@pytest.mark.parametrize("query", REFUSED)
def test_the_reason_never_repeats_a_value(query: bytes) -> None:
    """`ledger-pages-v1` never echoed a bad parameter; neither does this rule."""
    _, reason = plain_query.problem(scope(query))
    for piece in query.split(b"&"):
        value = piece.partition(b"=")[2]
        if len(value) > 2:  # "on" is in "only"
            assert value.decode("latin-1") not in reason, reason


def test_numbers_and_switches_get_422_the_rest_400() -> None:
    assert plain_query.problem(scope(b"sign=1"))[0] == 422
    assert plain_query.problem(scope(b"until=1_0"))[0] == 422
    assert plain_query.problem(scope(b"limit=lots"))[0] == 422
    assert plain_query.problem(scope(b"sign=%74rue"))[0] == 400
    assert plain_query.problem(scope(b"si%67n=true"))[0] == 400
    assert plain_query.problem(scope(b"until=+10"))[0] == 400


def test_no_query_at_all_is_fine() -> None:
    assert plain_query.problem({"type": "http"}) is None


def why(query: bytes) -> str:
    return plain_query.problem(scope(query))[1]


def test_the_reasons_say_what_to_send() -> None:
    assert "'true' or 'false'" in why(b"sign=1")
    assert "plain whole number" in why(b"until=1_0")
    assert "never %-escaped" in why(b"si%67n=true")
    assert "no '+', ';' or %-escape" in why(b"worker_id=wk+a")
    assert "'worker_id'" in why(b"worker_id=wk+a")
    assert "one name=value pair" in why(b"sign")
    assert "empty part" in why(b"sign=true&")


def test_a_strange_name_is_never_repeated() -> None:
    assert "x%41" not in why(b"x%41=1")
    assert len(why(b"worker_id=" + b"%41" * 500)) < 200


def test_every_typed_query_parameter_is_listed(tmp_path: Path) -> None:
    """Every number and switch the routes read from the query is held to the plain form,
    and every listed name is one some route really reads, so the lists can't drift."""
    app = make(tmp_path).app
    ints, bools, seen = set(), set(), set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for param in route.dependant.query_params:
            seen.add(param.alias)
            kind = param.field_info.annotation
            args = getattr(kind, "__args__", (kind,))
            if bool in args:
                bools.add(param.alias)
            elif int in args:
                ints.add(param.alias)
    assert bools == plain_query.BOOL_NAMES
    assert ints == plain_query.INT_NAMES
    assert seen >= plain_query.INT_NAMES | plain_query.BOOL_NAMES


# -- the app ----------------------------------------------------------------------------------

@pytest.mark.parametrize("query", SIGN_FINDINGS)
def test_the_findings_sign_nothing(tmp_path: Path, query: str) -> None:
    """The finding: each of these signed a report on 0.5.260."""
    client = make(tmp_path)
    r = client.get(f"/v1/rewards/report?{query}", headers=OP)
    assert r.status_code in (400, 422), r.text
    prefix = "ambiguous request: " if r.status_code == 400 else "invalid query: "
    assert r.json()["detail"].startswith(prefix)
    assert r.headers.get("x-request-id")
    assert not signed(r)
    assert signed_reports(client) == 0


@pytest.mark.parametrize("path", OTHER_FINDINGS)
def test_the_other_findings_are_refused(tmp_path: Path, path: str) -> None:
    client = make(tmp_path)
    r = client.get(path, headers=OP)
    assert r.status_code in (400, 422), r.text
    assert r.json()["detail"].startswith(("ambiguous request: ", "invalid query: "))


@pytest.mark.parametrize("value", ["true", "false"])
def test_the_plain_spellings_still_work(tmp_path: Path, value: str) -> None:
    client = make(tmp_path)
    r = client.get(f"/v1/rewards/report?until=10&sign={value}", headers=OP)
    assert r.status_code == 200, r.text
    assert signed(r) is (value == "true")
    assert signed_reports(client) == (1 if value == "true" else 0)
    assert client.get("/v1/ledger?limit=1&order=newest").status_code == 200
    assert client.get("/v1/operator/review?needs_person_only=true", headers=OP).status_code == 200


def test_httpx_params_as_the_tools_send_them_still_work(tmp_path: Path) -> None:
    """The operator tools and the rehearsal pass `params=` to httpx, which writes `true`
    for True and escapes `,` and `:` as %2C and %3A."""
    client = make(tmp_path)
    r = client.get("/v1/rewards/report", params={"since": 0, "until": 10, "sign": True},
                   headers=OP)
    assert signed(r), r.text
    r = client.get("/v1/ledger", params={"limit": 1, "order": "newest"})
    assert r.status_code == 200, r.text
    r = client.get("/v1/ledger", params={"limit": 1, "after": "1:x"}, headers=OP)
    assert "ambiguous" not in r.text, r.text


def queue_job(client: TestClient) -> None:
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "hello"}, headers=OP)
    assert r.status_code == 200, r.text


def test_the_worker_way_of_asking_still_leases(tmp_path: Path) -> None:
    """demo_worker.py sends `worker_id` and `pins` (comma-joined, escaped by httpx)."""
    client = make(tmp_path)
    key = join(client, "wk-a")
    queue_job(client)
    r = client.post("/v1/jobs/next", params={"worker_id": "wk-a", "pins": f"{PIN_A},{PIN_B}"},
                    headers=key)
    assert r.status_code == 200, r.text
    queue_job(client)
    assert client.post("/v1/jobs/next?worker_id=wk-a&pins=", headers=key).status_code == 200


@pytest.mark.parametrize("query", ["worker_id=wk%2Da", "worker_%69d=wk-a", "worker_id=wk-a;x",
                                   "worker_id=wk-a&pins=" + PIN_A + "+"])
def test_a_rig_named_another_way_leases_nothing(tmp_path: Path, query: str) -> None:
    client = make(tmp_path)
    key = join(client, "wk-a")
    queue_job(client)
    r = client.post(f"/v1/jobs/next?{query}", headers=key)
    assert r.status_code == 400, r.text
    assert "ambiguous request" in r.text
    assert client.app.state.ledger.status_counts() == {"queued": 1}


def test_a_name_written_twice_still_gets_one_values_reason(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/v1/rewards/report?until=10&until=20&sign=true", headers=OP)
    assert r.status_code == 400
    assert "'until' appears twice" in r.text
    assert signed_reports(client) == 0


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        submitter_token=SUBMITTER, auth_failure_limit=1,
                        rate_limit_per_minute=2, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.get("/v1/rewards/report?sign=1",
                       headers={"X-Operator-Token": "wrong-token-wrong-token-wrong"})
        assert r.status_code == 422, r.text
        assert "invalid query" in r.text
    assert client.get("/v1/operator/health", headers=OP).status_code == 200


def test_refused_before_the_browser_guard_counts_it(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/v1/ledger?order=newes%74", headers={"Origin": "https://evil.example"})
    assert r.status_code == 400
    assert "ambiguous request" in r.text
    r = client.get("/v1/ledger?limit=5.0", headers={"Origin": "https://evil.example"})
    assert r.status_code == 422
    assert "invalid query" in r.text


def test_health_is_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/health?x=%41").status_code == 400
    assert client.get("/health").status_code == 200


def test_the_refusal_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    client = make(tmp_path)
    with caplog.at_level("INFO"):
        client.get("/v1/rewards/report?sign=1", headers=OP)
    rules = [getattr(r, "rule", None) for r in caplog.records]
    assert plain_query.RULE in rules
    statuses = [getattr(r, "status", None) for r in caplog.records if r.getMessage() == "request"]
    assert 422 in statuses
    # The query itself never reaches a log line (it can name rigs).
    ours = [r for r in caplog.records if r.name.startswith("bnh")]
    assert ours
    assert not any("sign=1" in r.getMessage() or "sign=1" in str(r.__dict__) for r in ours)


def test_the_worker_sends_only_plain_queries() -> None:
    import demo_worker
    src = inspect.getsource(demo_worker.next_job_params)
    assert "worker_id" in src and "pins" in src
    url = httpx.URL("http://x/v1/jobs/next",
                    params={"worker_id": "wk-a", "pins": ",".join([PIN_A, PIN_B])})
    assert plain_query.problem(scope(url.query)) is None


# -- a real server, both of uvicorn's parsers --------------------------------------------------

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


def get_raw(port: int, target: bytes) -> tuple[int, bytes]:
    data = (b"GET " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Operator-Token: "
            + OPERATOR.encode() + b"\r\nConnection: close\r\n\r\n")
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
        conn.sendall(data)
        try:
            while chunk := conn.recv(65536):
                out += chunk
        except (socket.timeout, ConnectionResetError):
            pass
    return int(out[9:12]), out.split(b"\r\n\r\n", 1)[-1]


@pytest.mark.parametrize("query", [q.encode() for q in SIGN_FINDINGS])
def test_a_real_server_signs_nothing_for_the_findings(server, query: bytes) -> None:
    port, client = server
    status, body = get_raw(port, b"/v1/rewards/report?" + query)
    assert status in (400, 422), body[:300]
    assert b"ambiguous request" in body or b"invalid query" in body
    assert signed_reports(client) == 0


def test_a_real_server_still_signs_the_plain_way(server) -> None:
    port, client = server
    status, body = get_raw(port, b"/v1/rewards/report?until=10&sign=true")
    assert status == 200, body[:300]
    assert "signature" in json.loads(body)
    assert signed_reports(client) == 1
