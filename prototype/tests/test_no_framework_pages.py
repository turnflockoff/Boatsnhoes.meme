"""No pages the coordinator didn't write (`no-framework-pages-v1`, code audit
hundred-and-sixty-first pass; see app/no_framework_pages.py).

Shown on 0.5.267 with a real Chromium against the real `python -m app.serve`: FastAPI's own
`/docs` (Swagger UI), `/docs/oauth2-redirect`, `/redoc` and `/openapi.json` were served to
anyone. `/docs` ran code from cdn.jsdelivr.net (`swagger-ui-dist@5`, no integrity check) as
the coordinator's own page, past `browser-guard-v1`, with a form field for the operator token
on every operator route. A stand-in for that CDN file read the ledger, mapped all 18 routes
and copied the operator token when the page sent it (the request got 200).
"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import main as coordinator
from app import no_framework_pages as nfp
from app import reply_headers
from tests.auth_helpers import OP, OPERATOR
from tests.test_input_limits import SUBMITTER, join, make

PROTO = Path(__file__).resolve().parents[1]
CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def concrete(path: str) -> str:
    return path.replace("{job_id}", "job-does-not-exist").replace("{worker_id}", "wk-a")


# -- the rule on its own ----------------------------------------------------------------------

def test_every_framework_page_is_switched_off() -> None:
    assert nfp.OPTIONS == {"docs_url": None, "redoc_url": None, "openapi_url": None,
                           "swagger_ui_oauth2_redirect_url": None}


def test_the_framework_paths_are_what_fastapi_serves_by_default() -> None:
    # A bare FastAPI app serves exactly these; if a new FastAPI adds another page, this
    # fails and the new page gets looked at.
    default = {p for _, p in nfp.served(FastAPI())}
    assert default == set(nfp.FRAMEWORK_PATHS)


def test_check_names_the_framework_pages_of_a_default_app() -> None:
    with pytest.raises(RuntimeError) as caught:
        nfp.check(FastAPI())
    message = str(caught.value)
    for path in nfp.FRAMEWORK_PATHS:
        assert path in message
    assert nfp.RULE in message


def test_check_passes_an_app_built_with_the_options() -> None:
    nfp.check(FastAPI(**nfp.OPTIONS))


def test_a_route_with_no_method_list_counts_as_unexpected() -> None:
    app = FastAPI(**nfp.OPTIONS)
    app.mount("/static", FastAPI(**nfp.OPTIONS))
    assert nfp.unexpected(app) == [("*", "/static")]


def test_the_route_list_has_no_repeats() -> None:
    # Since 0.5.273 (`head-v1`) ALLOWED also has HEAD for each of the 10 GET routes.
    assert len(nfp.ROUTES) == len({(m, p) for m, p, _ in nfp.ROUTES}) == 18
    assert len(nfp.ALLOWED) == 18 + 10


# -- the coordinator app ----------------------------------------------------------------------

def test_the_coordinator_serves_exactly_the_listed_routes(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert nfp.served(client.app) == set(nfp.ALLOWED)


@pytest.mark.parametrize("path", [*nfp.FRAMEWORK_PATHS, "/docs/", "/openapi.yaml",
                                  "/docs/swagger-ui.css"])
@pytest.mark.parametrize("token", [False, True])
def test_the_framework_pages_are_a_plain_404(tmp_path: Path, path: str, token: bool) -> None:
    client = make(tmp_path)
    response = client.get(path, headers=OP if token else None)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert b"swagger" not in response.content.lower()
    assert b"openapi" not in response.content.lower()


def test_create_app_refuses_to_start_with_the_framework_pages_on(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nfp, "OPTIONS", {})
    with pytest.raises(RuntimeError, match=nfp.RULE):
        make(tmp_path)


def test_create_app_refuses_a_route_nobody_listed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nfp, "ALLOWED", nfp.ALLOWED - {("GET", "/v1/audits")})
    with pytest.raises(RuntimeError, match="GET /v1/audits"):
        make(tmp_path)


def test_create_app_checks_the_routes_last(tmp_path: Path) -> None:
    # The check sits after every route is added: the last statement before `return app`.
    source = Path(coordinator.__file__).read_text(encoding="utf-8")
    body = source[source.index("def create_app("):source.index("\ndef __getattr__")]
    tail = body.rstrip().splitlines()[-2:]
    assert tail[0].strip() == "no_framework_pages.check(app)"
    assert tail[1].strip() == "return app"


# -- the new reply headers --------------------------------------------------------------------

def assert_locked(response) -> None:
    assert response.headers.get_list("content-security-policy") == [CSP], (
        response.request.url.path, response.status_code)
    assert response.headers.get_list("referrer-policy") == ["no-referrer"]


def test_the_headers_are_part_of_every_reply() -> None:
    assert (b"content-security-policy", CSP.encode()) in reply_headers.HEADERS
    assert (b"referrer-policy", b"no-referrer") in reply_headers.HEADERS
    names = [name for name, _ in reply_headers.HEADERS]
    assert len(names) == len(set(names))


def test_every_route_without_a_token(tmp_path: Path) -> None:
    client = make(tmp_path)
    for method, path, _ in nfp.ROUTES:
        assert_locked(client.request(method, concrete(path),
                                     json={} if method == "POST" else None))


def test_every_get_route_with_the_operator_token(tmp_path: Path) -> None:
    client = make(tmp_path)
    for method, path, _ in nfp.ROUTES:
        if method == "GET":
            assert_locked(client.get(concrete(path), headers=OP))


def test_refusals_and_unknown_paths(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert_locked(client.get("/docs"))
    assert_locked(client.get("/nowhere"))
    assert_locked(client.post("/v1/jobs", content=b"{", headers={
        "X-Submitter-Token": SUBMITTER, "Content-Type": "application/json"}))
    assert_locked(client.get("/v1/ledger", headers={"Sec-Fetch-Site": "cross-site"}))


def test_a_header_of_ours_set_inside_is_replaced_not_doubled() -> None:
    got = reply_headers.with_headers([(b"Content-Security-Policy", b"script-src *"),
                                      (b"referrer-policy", b"unsafe-url")])
    assert got == list(reply_headers.HEADERS)


def test_honest_use_is_unchanged(tmp_path: Path) -> None:
    client = make(tmp_path)
    auth = join(client)
    queued = client.post("/v1/jobs", headers={"X-Submitter-Token": SUBMITTER},
                         json={"task_type": "demo:sha256", "payload": "hello"})
    assert queued.status_code == 200, queued.text
    lease = client.post("/v1/jobs/next?worker_id=wk-a", headers=auth)
    assert lease.status_code == 200, lease.text
    assert client.get("/v1/ledger", headers=OP).status_code == 200
    assert client.get("/health").json()["status"] == "ok"


# -- the route list for people ----------------------------------------------------------------

def test_the_route_table_lists_every_route(capsys: pytest.CaptureFixture[str]) -> None:
    assert nfp.main([]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(nfp.ROUTES)
    for (method, path, who), line in zip(nfp.ROUTES, lines):
        assert line.split()[:2] == [method, path]
        assert line.rstrip().endswith(who)


def test_help_and_a_wrong_argument(capsys: pytest.CaptureFixture[str]) -> None:
    assert nfp.main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("usage: python -m app.no_framework_pages")
    assert nfp.main(["--json"]) == 2
    assert "unknown argument" in capsys.readouterr().err


def test_the_route_table_runs_on_a_bare_python() -> None:
    # `-S`: none of the project's packages, the way a fresh clone's python3 starts.
    done = subprocess.run([sys.executable, "-S", "-m", "app.no_framework_pages"], cwd=PROTO,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "/v1/operator/health" in done.stdout


def test_the_readme_no_longer_points_at_the_docs_page() -> None:
    readme = (PROTO / "README.md").read_text(encoding="utf-8")
    assert "8000/docs" not in readme
    assert "python -m app.no_framework_pages" in readme


# -- the real command, end to end -------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(port: int, path: str) -> tuple[int, bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
                     .encode())
        data = b""
        while chunk := conn.recv(65536):
            data += chunk
    head = data.split(b"\r\n\r\n", 1)[0]
    return int(head.split(b" ", 2)[1]), head.lower()


@pytest.fixture
def serve(tmp_path: Path):
    port = free_port()
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    log = tmp_path / "log.txt"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MAX_", "REQUEST_DEADLINE", "REPLY_DEADLINE"))}
    env.update(DATABASE_PATH=str(data / "db.sqlite3"), OPERATOR_TOKEN=OPERATOR)
    proc = subprocess.Popen([sys.executable, "-m", "app.serve", "--port", str(port)],
                            cwd=PROTO, env=env, stdout=log.open("wb"),
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if get(port, "/health")[0] == 200:
                    break
            except OSError:
                pass
            assert proc.poll() is None, log.read_text()
            assert time.monotonic() < deadline, log.read_text()
            time.sleep(0.2)
        yield port
    finally:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def test_python_m_app_serve_has_no_framework_pages(serve: int) -> None:
    for path in nfp.FRAMEWORK_PATHS:
        code, head = get(serve, path)
        assert code == 404, path
        assert b"content-security-policy: default-src 'none'" in head
    code, head = get(serve, "/health")
    assert code == 200
    assert b"referrer-policy: no-referrer" in head


def _chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("needs Playwright (pre-installed on the build machine, not in CI)")
    return sync_playwright


def test_a_real_browser_opening_docs_loads_nothing_from_outside(serve: int) -> None:
    sync_playwright = _chromium()
    outside: list[str] = []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - no browser here: skip, don't fail
            pytest.skip(f"Chromium didn't start: {type(exc).__name__}")
        try:
            page = browser.new_page()

            def stand_in(route) -> None:  # what a changed CDN file would serve
                outside.append(route.request.url)
                route.fulfill(content_type="application/javascript",
                              body="window.__ran = true;")

            page.route("https://**/*", stand_in)
            for path in ("/docs", "/redoc", "/openapi.json"):
                response = page.goto(f"http://127.0.0.1:{serve}{path}")
                assert response is not None and response.status == 404, path
            assert page.evaluate("window.__ran === true") is False
            # A coordinator reply shown as a page may run nothing: the CSP blocks a script
            # added to it (Playwright adds it as a <script> element, like an injection).
            page.goto(f"http://127.0.0.1:{serve}/health")
            with pytest.raises(Exception):
                page.add_script_tag(content="window.__ran = true;")
            assert page.evaluate("window.__ran === true") is False
        finally:
            browser.close()
    assert outside == []
