"""Every site-check request has a whole-answer deadline, and a bad answer is one line, not a
crash (`fetch-deadline-v1`, code audit hundred-and-twenty-second pass; see app/site_check.py).

Shown on 0.5.217 with a real local server: `fetch_url(..., timeout=2)` took 18.5 s when the
headers came one byte every 0.5 s and 6 s when the body did, because urllib's timeout limits
each single read, not the answer (at the real 15 s and 2 MB, hours; the weekly workflow had
no time limit, so GitHub's 6 hours applied). An answer that wasn't HTTP, had 101 headers or a
70,000-byte header line raised `http.client` errors that `live_check` never caught, so one
odd site among the outbound links crashed the whole run with a traceback and no report. A
body that stopped before its stated length came back as a normal 200.

These tests use real sockets on 127.0.0.1 (plain and TLS with a certificate made here).
"""
from __future__ import annotations

import json
import socket
import ssl
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization

from app import site_check as sc
from tests.test_ca_file import _authority, _pem, _server_cert
from tests.test_site_check import REPO, FakeWeb, make_site, outbound_notes, problems

SHORT = 1.0  # the deadline these tests give; every read alone stays well under `timeout`


class Scripted:
    """A one-connection server on 127.0.0.1 that runs `script(conn, stop)` and then closes.
    `stop` is set when the test ends, so a dripping script always finishes."""

    def __init__(self, script: Callable[[socket.socket, threading.Event], None],
                 tls: ssl.SSLContext | None = None):
        self.stop = threading.Event()
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.srv.settimeout(10)
        self.port = self.srv.getsockname()[1]

        def run() -> None:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            try:
                if tls is not None:
                    conn = tls.wrap_socket(conn, server_side=True)
                conn.settimeout(10)
                script(conn, self.stop)
            except (OSError, ssl.SSLError):
                pass  # the client hung up: what the deadline is for
            finally:
                conn.close()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def url(self, scheme: str = "http") -> str:
        return f"{scheme}://127.0.0.1:{self.port}/"

    def __enter__(self) -> Scripted:
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        self.srv.close()
        self.thread.join(5)


def _read_request(conn: socket.socket) -> None:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            return
        data += chunk


def drip(prefix: bytes, byte: bytes = b"a", every: float = 0.2) -> Callable:
    def script(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        conn.sendall(prefix)
        while not stop.wait(every):
            conn.sendall(byte)
    return script


def answer(raw: bytes) -> Callable:
    def script(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        conn.sendall(raw)
    return script


def silent(conn: socket.socket, stop: threading.Event) -> None:
    stop.wait(10)


def timed(url: str, **kw) -> tuple[float, object]:
    start = time.monotonic()
    try:
        result: object = sc.fetch_url(url, timeout=10.0, deadline=SHORT, **kw)
    except sc.FetchError as e:
        result = e
    return time.monotonic() - start, result


# ---------------------------------------------------------------- the deadline itself

@pytest.mark.parametrize("prefix", [
    b"HTTP/1.1 200 OK\r\nX-Slow: ",                          # headers never end
    b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n",   # body never ends
], ids=["headers", "body"])
def test_a_dripping_answer_is_cut_at_the_deadline(prefix):
    with Scripted(drip(prefix)) as s:
        took, result = timed(s.url())
    assert isinstance(result, sc.FetchError) and f"no whole answer within {SHORT:g} s" in str(result)
    assert took < SHORT + 1.5, took  # each read alone was far under the 10 s timeout


def test_a_dripping_error_body_is_not_waited_for():
    # A 404 is judged by its status; its body is never read, so a slow one costs nothing.
    with Scripted(drip(b"HTTP/1.1 404 Not Found\r\nContent-Length: 100000\r\n\r\n")) as s:
        took, result = timed(s.url())
    assert isinstance(result, sc.Response) and result.status == 404 and result.body == b""
    assert took < SHORT, took


@pytest.fixture(scope="module")
def tls(tmp_path_factory: pytest.TempPathFactory) -> dict:
    ca_key, ca = _authority("Site Check Test CA")
    key, cert = _server_cert(ca_key, ca)
    folder = tmp_path_factory.mktemp("tls")
    (folder / "ca.pem").write_bytes(_pem(ca))
    (folder / "srv.pem").write_bytes(_pem(cert))
    (folder / "srv.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(folder / "srv.pem", folder / "srv.key")
    return {"ctx": ctx, "ca": folder / "ca.pem"}


def test_a_tls_handshake_that_never_comes_is_cut(tls, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(tls["ca"]))
    with Scripted(silent) as s:  # accepts the connection, never answers the TLS hello
        took, result = timed(s.url("https"))
    assert isinstance(result, sc.FetchError) and "no whole answer" in str(result), result
    assert took < SHORT + 1.5, took


def test_dripping_headers_over_tls_are_cut(tls, monkeypatch):
    # The TLS wrap detaches the socket the watch first saw; shutting its duplicate still works.
    monkeypatch.setenv("SSL_CERT_FILE", str(tls["ca"]))
    with Scripted(drip(b"HTTP/1.1 200 OK\r\nX-Slow: "), tls=tls["ctx"]) as s:
        took, result = timed(s.url("https"))
    assert isinstance(result, sc.FetchError) and "no whole answer" in str(result), result
    assert took < SHORT + 1.5, took


def test_a_whole_tls_answer_in_time_passes(tls, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(tls["ca"]))
    with Scripted(answer(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"), tls=tls["ctx"]) as s:
        _took, result = timed(s.url("https"))
    assert isinstance(result, sc.Response) and (result.status, result.body) == (200, b"hi"), result


def test_the_default_deadline_is_used_when_none_is_given(monkeypatch):
    seen = []
    real = sc._Watchdog

    def spy(seconds):
        seen.append(seconds)
        return real(seconds)
    monkeypatch.setattr(sc, "_Watchdog", spy)
    with Scripted(answer(b"HTTP/1.1 204 No Content\r\n\r\n")) as s:
        assert sc.fetch_url(s.url()).status == 204
    assert seen == [sc.WHOLE_ANSWER_SECONDS] and sc.WHOLE_ANSWER_SECONDS <= 60


def test_a_connection_made_after_the_deadline_is_shut_at_once():
    # Connecting (TCP, then TLS) can outlast the deadline before the watch sees the socket;
    # the socket must then be shut the moment it is handed over, or the TLS hello could wait.
    watch = sc._Watchdog(0.05)
    watch.start()
    time.sleep(0.3)
    assert watch.fired
    ours, theirs = socket.socketpair()
    try:
        watch.attach(ours)
        ours.settimeout(2)
        assert ours.recv(1) == b""  # shut for reading: the waiting read ends at once
    finally:
        watch.stop()
        ours.close()
        theirs.close()


def test_no_thread_or_socket_is_left_behind():
    before = threading.active_count()
    for _ in range(3):
        with Scripted(answer(b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nx")) as s:
            assert sc.fetch_url(s.url(), deadline=5).body == b"x"
        with Scripted(drip(b"HTTP/1.1 200 OK\r\nX: ")) as s:
            timed(s.url())
    assert threading.active_count() == before


# ---------------------------------------------------------------- answers that aren't whole HTTP

@pytest.mark.parametrize("raw", [
    b"HELLO THERE\r\n\r\n",
    b"HTTP/1.1 200 OK\r\n" + b"".join(b"X-%d: y\r\n" % i for i in range(101)) + b"\r\n",
    b"HTTP/1.1 200 OK\r\nX: " + b"a" * 70_000 + b"\r\n\r\n",
], ids=["not-http", "101-headers", "long-header-line"])
def test_an_answer_that_isnt_http_is_a_fetch_error_not_a_crash(raw):
    with Scripted(answer(raw)) as s:
        _took, result = timed(s.url())
    assert isinstance(result, sc.FetchError) and "not a proper HTTP answer" in str(result), result
    assert len(str(result)) < 300


def test_a_body_cut_short_is_not_a_normal_answer():
    with Scripted(answer(b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\nonly-twelve!")) as s:
        _took, result = timed(s.url())
    assert isinstance(result, sc.FetchError) and "cut short: 12 of 40" in str(result), result


def test_a_body_past_the_cap_is_still_capped_not_cut_short(monkeypatch):
    monkeypatch.setattr(sc, "MAX_BODY", 10)
    with Scripted(answer(b"HTTP/1.1 200 OK\r\nContent-Length: 30\r\n\r\n" + b"z" * 30)) as s:
        _took, result = timed(s.url())
    assert isinstance(result, sc.Response) and result.body == b"z" * 10


# ---------------------------------------------------------------- the live check keeps going

def _mixed(fake: FakeWeb, real: dict[str, str]) -> Callable[[str], sc.Response]:
    def fetch(url: str) -> sc.Response:
        if url in real:
            return sc.fetch_url(real[url], timeout=10.0, deadline=SHORT)
        return fake(url)
    return fetch


def test_one_odd_outbound_site_is_a_note_and_the_report_is_written(tmp_path, monkeypatch, capsys):
    site = make_site(tmp_path, index_body='<a href="https://odd.example/">o</a>'
                                          '<a href="https://slow.example/">s</a>')
    fake = FakeWeb()
    fake.routes["https://fine.example/"] = (200, {}, b"ok")
    with Scripted(answer(b"HELLO\r\n\r\n")) as odd, Scripted(drip(b"HTTP/1.1 200 OK\r\nX: ")) as slow:
        fetch = _mixed(fake, {"https://odd.example/": odd.url(), "https://slow.example/": slow.url()})
        real = sc.live_check
        monkeypatch.setattr(sc, "live_check", lambda *a, **kw: real(*a, fetch=fetch, **kw))
        out = tmp_path / "report.json"
        code = sc.main(["live", "--url", "https://example.test", "--root", str(site), "--page", "/",
                        "--no-www", "--no-share-image", "--outbound", "--out", str(out)])
    report = json.loads(out.read_text())
    assert code == 0, problems(report)
    notes = outbound_notes(report)
    assert any("odd.example" in n and "not a proper HTTP answer" in n for n in notes), notes
    assert any("slow.example" in n and "no whole answer" in n for n in notes), notes
    assert "Traceback" not in capsys.readouterr().err


def test_an_odd_answer_from_the_site_itself_fails_one_line(tmp_path):
    fake = FakeWeb()
    with Scripted(answer(b"HTTP/1.1 200 OK\r\n" + b"".join(b"X-%d: y\r\n" % i for i in range(101))
                         + b"\r\n")) as s:
        fetch = _mixed(fake, {"https://example.test/about": s.url()})
        result = sc.live_check("https://example.test", root=make_site(tmp_path), fetch=fetch,
                               pages=["/", "/about", "/assets/site.css"])
    found = problems(result)
    assert result["ok"] is False and len(found) == 1, found
    assert "/about" in found[0] and "could not connect" in found[0] and "not a proper HTTP" in found[0]


def test_the_outbound_pass_stops_asking_when_its_time_is_used_up(tmp_path, monkeypatch):
    now = [0.0]

    def clock() -> float:
        return now[0]
    monkeypatch.setattr(sc, "_clock", clock)
    fake = FakeWeb()
    for i in range(6):
        fake.routes[f"https://o{i}.example/"] = (200, {}, b"ok")

    def slow_fetch(url: str) -> sc.Response:
        if "example.test" not in url:
            now[0] += sc.OUTBOUND_BUDGET_SECONDS / 2.5  # each outbound site takes 40% of the budget
        return fake(url)
    body = "".join(f'<a href="https://o{i}.example/">{i}</a>' for i in range(6))
    result = sc.live_check("https://example.test", root=make_site(tmp_path, index_body=body),
                           fetch=slow_fetch, pages=["/"], outbound=True)
    asked = [u for u in fake.seen if "example.test" not in u]
    assert asked == ["https://o0.example/", "https://o1.example/", "https://o2.example/"], asked
    notes = [c for c in result["checks"] if c["name"] == "outbound" and c["status"] == "note"]
    assert len(notes) == 1 and "3 other-site addresses not asked" in notes[0]["detail"], notes
    assert notes[0]["not_asked"] == [f"https://o{i}.example/" for i in (3, 4, 5)]
    assert result["ok"] is True  # not asked is not broken


def test_the_weekly_workflow_has_a_time_limit():
    text = (REPO / ".github" / "workflows" / "site-check.yml").read_text()
    line = next(x for x in text.splitlines() if x.strip().startswith("timeout-minutes:"))
    minutes = int(line.split(":", 1)[1])
    assert 10 <= minutes <= 45, minutes  # room for 30 s per page and the 600 s outbound pass
    assert minutes * 60 > sc.OUTBOUND_BUDGET_SECONDS + 20 * sc.WHOLE_ANSWER_SECONDS


def test_the_module_still_needs_no_installed_packages():
    # The live check runs on GitHub with nothing pip-installed (see app/out_file.py).
    import ast
    tree = ast.parse(Path(sc.__file__).read_text())
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree)
              if isinstance(n, ast.ImportFrom) and n.module and n.level == 0}
    import sys
    assert names - set(sys.stdlib_module_names) <= {"app"}, names
