"""A query parameter or credential header sent twice (`one-value-v1`, code audit, 148th pass).

Last session's lesson was "if two programs read the same message differently, one of them can
be fooled". The body was fixed in 0.5.254 (`strict-body-v1`); the rest of a request was not.
Shown on 0.5.254 with the test client:

  * the web framework keeps the LAST copy of a query parameter written twice, so
        POST /v1/jobs/next?worker_id=wk-a&worker_id=wk-b   (with wk-b's key)
    leased a job to wk-b, while a proxy, a log reader or a limiter that keeps the first
    copy (Go's `Query().Get`, many WAFs) saw a request from wk-a. The same for `pins` (which
    model files the rig says it has) and for `sign` and `since` on the reward report
    (`?sign=false&sign=true` signed it);
  * it keeps the FIRST copy of a header sent twice, so two `X-Operator-Token` headers,
    right one first, were let in (200) while anything keeping the last saw a wrong token;
    the same for `Authorization` (two rigs' keys in one request) and `X-Submitter-Token`.

So the coordinator and the thing in front of it could each believe a different request.
Now any request with a query parameter named twice, or with `Authorization`,
`X-Operator-Token`, `X-Submitter-Token`, `Content-Type` or `Content-Length` sent twice, is
refused with 400 before any route, token check or ledger write. Names are compared the way
the framework reads them (`p%69ns` is `pins`, `a+b` is `a b`; header names in any case).
Headers that may honestly come more than once (`X-Forwarded-For` from a chain of proxies,
`X-Request-ID` a proxy adds beside the client's, `Accept`) are left alone, and `Host`,
`Origin` and `Sec-Fetch-Site` already had this rule (`browser-guard-v1`, 0.5.85).
"""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from fastapi.testclient import TestClient

from app import one_value
from app.config import Settings
from app.main import create_app
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, join, make

OP = [("X-Operator-Token", OPERATOR)]
WRONG = "wrong-token-wrong-token-wrong-token"


def scope(headers: list[tuple[bytes, bytes]] = (), query: bytes = b"") -> dict:
    return {"type": "http", "headers": list(headers), "query_string": query}


def detail(response) -> str:
    return response.json()["detail"]


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [b"authorization", b"x-operator-token", b"x-submitter-token",
                                  b"content-type", b"content-length"])
def test_a_credential_or_body_header_twice_is_named(name: bytes) -> None:
    problem = one_value.problem(scope([(name, b"a"), (b"accept", b"*/*"), (name, b"b")]))
    assert problem == f"header {name.decode()!r} appears twice; send it once"


def test_header_names_are_compared_in_any_case() -> None:
    """ASGI servers give lower-case names, but the rule doesn't rely on it."""
    problem = one_value.problem(scope([(b"Authorization", b"Bearer a"),
                                       (b"AUTHORIZATION", b"Bearer b")]))
    assert problem == "header 'authorization' appears twice; send it once"


def test_twice_with_the_same_value_is_still_refused() -> None:
    """Simpler to explain, and no client of ours ever sends a header twice."""
    assert one_value.problem(scope([(b"x-operator-token", b"t"), (b"x-operator-token", b"t")]))


@pytest.mark.parametrize("name", [b"x-forwarded-for", b"x-request-id", b"accept", b"via",
                                  b"user-agent"])
def test_headers_that_may_come_twice_are_left_alone(name: bytes) -> None:
    assert one_value.problem(scope([(name, b"a"), (name, b"b")])) is None


@pytest.mark.parametrize("query, name", [
    (b"worker_id=wk-a&worker_id=wk-b", "worker_id"),
    (b"pins=aa&limit=1&pins=bb", "pins"),
    (b"p%69ns=aa&pins=bb", "pins"),            # percent-escapes undone first, as the app does
    (b"a+b=1&a%20b=2", "a b"),                 # '+' and %20 are both a space
    (b"sign=&sign=true", "sign"),              # a blank value still counts
    (b"since=0&since=0", "since"),             # the same value twice too
])
def test_a_query_parameter_twice_is_named(query: bytes, name: str) -> None:
    problem = one_value.problem(scope(query=query))
    assert problem == f"query parameter {name!r} appears twice; send each parameter once"


@pytest.mark.parametrize("query", [b"", b"worker_id=wk-a&pins=aa,bb", b"a=1&A=2", b"&&a=1&",
                                   b"limit=1&after=5%3Ajob"])
def test_one_value_per_name_passes(query: bytes) -> None:
    assert one_value.problem(scope([(b"authorization", b"Bearer k"),
                                    (b"x-forwarded-for", b"10.0.0.1"),
                                    (b"x-forwarded-for", b"10.0.0.2")], query)) is None


def test_a_strange_name_is_shown_safely_and_cut() -> None:
    query = b"%1b%5b2J" + b"x" * 200 + b"=1&%1b%5b2J" + b"x" * 200 + b"=2"
    problem = one_value.problem(scope(query=query))
    assert problem is not None
    assert "\x1b" not in problem and len(problem) < 120
    assert problem.startswith("query parameter '?[2Jxxx")


def test_matches_how_the_framework_reads_the_query() -> None:
    """The rule must see the names the app will see, or it guards a different request."""
    from starlette.datastructures import QueryParams
    for query in (b"p%69ns=a&pins=b", b"a+b=1&a%20b=2", b"x=1;x=2", b"%ff=1&%ff=2",
                  b"=1&=2", b"a=1&b=2"):
        twice = len(QueryParams(query).multi_items()) != len(QueryParams(query))
        assert (one_value.problem(scope(query=query)) is not None) == twice, query


# -- the coordinator --------------------------------------------------------------------------

def queue_job(client) -> None:
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "hello"},
                    headers={"X-Operator-Token": OPERATOR})
    assert r.status_code == 200, r.text


def test_a_rig_named_twice_is_refused_and_nothing_is_leased(tmp_path: Path) -> None:
    client = make(tmp_path)
    join(client, "wk-a")
    key_b = join(client, "wk-b")
    queue_job(client)
    r = client.post("/v1/jobs/next?worker_id=wk-a&worker_id=wk-b", headers=key_b)
    assert r.status_code == 400
    assert detail(r) == ("ambiguous request: query parameter 'worker_id' appears twice; "
                         "send each parameter once")
    assert client.app.state.ledger.status_counts() == {"queued": 1}
    # The same rig asking once is served as before.
    assert client.post("/v1/jobs/next?worker_id=wk-b", headers=key_b).status_code == 200


def test_pins_twice_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    key = join(client, "wk-a")
    queue_job(client)
    r = client.post("/v1/jobs/next?worker_id=wk-a&pins=" + "a" * 64 + "&pins=" + "b" * 64,
                    headers=key)
    assert r.status_code == 400
    assert "'pins' appears twice" in detail(r)
    assert client.app.state.ledger.status_counts() == {"queued": 1}


def test_two_rigs_keys_in_one_request_are_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    key_a = join(client, "wk-a")["Authorization"]
    key_b = join(client, "wk-b")["Authorization"]
    queue_job(client)
    r = client.post("/v1/jobs/next", headers=[("Authorization", key_a),
                                              ("Authorization", key_b)])
    assert r.status_code == 400
    assert detail(r) == "ambiguous request: header 'authorization' appears twice; send it once"
    assert client.app.state.ledger.status_counts() == {"queued": 1}


@pytest.mark.parametrize("tokens", [(OPERATOR, WRONG), (WRONG, OPERATOR), (OPERATOR, OPERATOR)])
def test_two_operator_tokens_are_refused_whichever_comes_first(tmp_path: Path,
                                                              tokens: tuple[str, str]) -> None:
    client = make(tmp_path)
    r = client.get("/v1/operator/health", headers=[("X-Operator-Token", t) for t in tokens])
    assert r.status_code == 400
    assert "'x-operator-token' appears twice" in detail(r)


def test_two_submitter_tokens_queue_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"},
                    headers=[("X-Submitter-Token", SUBMITTER), ("X-Submitter-Token", WRONG)])
    assert r.status_code == 400
    assert job_count(client) == 0


def test_two_content_types_queue_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=b'{"task_type":"demo:sha256","payload":"x"}',
                    headers=OP + [("Content-Type", "text/plain"),
                                  ("Content-Type", "application/json")])
    assert r.status_code == 400
    assert "'content-type' appears twice" in detail(r)
    assert job_count(client) == 0


@pytest.mark.parametrize("query", ["since=0&since=5", "sign=false&sign=true",
                                   "until=10&until=20&sign=true"])
def test_the_reward_report_period_or_signing_named_twice_is_refused(tmp_path: Path,
                                                                     query: str) -> None:
    client = make(tmp_path)
    r = client.get(f"/v1/rewards/report?{query}", headers=OP)
    assert r.status_code == 400
    assert "appears twice" in detail(r)


def test_a_ledger_page_size_named_twice_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/v1/ledger?limit=1&limit=500", headers=OP)
    assert r.status_code == 400


def test_refused_before_the_token_is_checked(tmp_path: Path) -> None:
    """No token check runs, so a refused request never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(3):
        r = client.get("/v1/operator/health",
                       headers=[("X-Operator-Token", WRONG), ("X-Operator-Token", WRONG)])
        assert r.status_code == 400
    assert client.get("/v1/operator/health", headers=OP).status_code == 200


def test_honest_requests_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    key = join(client, "wk-a")
    queue_job(client)
    r = client.post("/v1/jobs/next?worker_id=wk-a&pins=", headers=key)
    assert r.status_code == 200, r.text
    r = client.get("/v1/ledger?limit=1&order=newest", headers=OP)
    assert r.status_code == 200, r.text
    # A proxy chain and a proxy's own request id beside the client's are not refused.
    r = client.get("/health", headers=[("X-Forwarded-For", "10.0.0.1"),
                                       ("X-Forwarded-For", "10.0.0.2"),
                                       ("X-Request-ID", "client-id"),
                                       ("X-Request-ID", "proxy-id")])
    assert r.status_code == 200, r.text


def test_the_worker_and_the_rehearsal_send_each_name_once() -> None:
    """Our own clients never trip the rule: one value per parameter."""
    import demo_worker
    params = demo_worker.next_job_params("wk-a")
    assert sorted(params) == ["pins", "worker_id"]
    assert all(isinstance(v, str) for v in params.values())


# -- a real server ----------------------------------------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[str, object]]:
    client = make(tmp_path)
    app = client.app
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                        http=request.param))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}", app
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def test_a_real_server_passes_both_copies_on_and_the_coordinator_refuses(server) -> None:
    url, app = server
    with httpx.Client(base_url=url) as c:
        r = c.get("/v1/operator/health",
                  headers=[("X-Operator-Token", OPERATOR), ("X-Operator-Token", WRONG)])
        assert r.status_code == 400, r.text
        r = c.get("/v1/ledger?limit=1&limit=2", headers=OP)
        assert r.status_code == 400, r.text
        r = c.get("/v1/operator/health", headers=OP)
        assert r.status_code == 200, r.text
