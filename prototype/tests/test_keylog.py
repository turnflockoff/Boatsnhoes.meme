"""`keylog-v1` (code audit ninety-seventh pass): our https connections never write their
TLS session keys to the file `SSLKEYLOGFILE` names.

Python's `ssl.create_default_context()` reads `SSLKEYLOGFILE` and appends every session's
secrets to that file. Shown on 0.5.172 on this machine: with the file made beforehand by
the `nobody` account (readable by it), `submit send` over https wrote the secrets there,
and `nobody` decrypted a recording of the connection and read `X-Operator-Token`. Every
https client in the project gets its context from `ca_file.tls_context`, so that is where
the rule lives; these tests use real https servers and real files.
"""
from __future__ import annotations

import os
import ssl
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app import ca_file
from app.operator_client import OperatorClient
from tests.test_ca_file import (
    NET_VARS,
    PROTOTYPE,
    TOKEN,
    Impostor,
    _authority,
    _bundle,
    _pem,
    _private_folder,
    _server_cert,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="permission bits are POSIX")

KEYLOG = "SSLKEYLOGFILE"


@pytest.fixture(scope="module")
def trusted(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """A coordinator certificate signed by an authority the operator *chose* to trust (so
    the connection really succeeds: the leak is about a good connection, not an impostor)."""
    from cryptography.hazmat.primitives import serialization
    ca_key, ca = _authority("Coordinator CA")
    srv_key, srv = _server_cert(ca_key, ca)
    folder = tmp_path_factory.mktemp("trusted")
    (folder / "srv.pem").write_bytes(_pem(srv))
    (folder / "srv.key").write_bytes(srv_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return {"ca": _pem(ca), "folder": folder}


@pytest.fixture
def server(trusted: dict[str, Any]) -> Any:
    srv = Impostor(trusted)
    yield srv
    srv.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*NET_VARS, KEYLOG):
        monkeypatch.delenv(name, raising=False)


def _ca_file(tmp_path: Path, trusted: dict[str, Any]) -> Path:
    return _bundle(_private_folder(tmp_path / "certs"), trusted["ca"])


def _keylog(tmp_path: Path, made: bool = True) -> Path:
    """A key log file someone else made ready (open to everyone), or just a name."""
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o1777)
    path = folder / "tls-keys.log"
    if made:
        path.touch()
        path.chmod(0o666)
    return path


# ---- the context itself -------------------------------------------------------------------

@pytest.mark.parametrize("url", ["https://coordinator.example", "http://127.0.0.1:8000"])
def test_the_built_in_list_never_logs_keys(tmp_path: Path, url: str,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    log = _keylog(tmp_path, made=False)
    monkeypatch.setenv(KEYLOG, str(log))
    ctx = ca_file.tls_context(url)
    assert ctx.keylog_filename is None
    assert not log.exists(), "making the context must not even create the file"


def test_a_checked_file_never_logs_keys(tmp_path: Path, trusted: dict[str, Any],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    log = _keylog(tmp_path, made=False)
    monkeypatch.setenv(KEYLOG, str(log))
    monkeypatch.setenv("SSL_CERT_FILE", str(_ca_file(tmp_path, trusted)))
    assert ca_file.tls_context("https://coordinator.example").keylog_filename is None
    assert not log.exists()


def test_a_checked_folder_never_logs_keys(tmp_path: Path, trusted: dict[str, Any],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _private_folder(tmp_path / "capath")
    (folder / "0a1b2c3d.0").write_bytes(trusted["ca"])
    (folder / "0a1b2c3d.0").chmod(0o644)
    log = _keylog(tmp_path, made=False)
    monkeypatch.setenv(KEYLOG, str(log))
    monkeypatch.setenv("SSL_CERT_DIR", str(folder))
    assert ca_file.tls_context("https://coordinator.example").keylog_filename is None
    assert not log.exists()


def _settings(ctx: ssl.SSLContext) -> dict[str, Any]:
    return {"protocol": ctx.protocol, "verify_mode": ctx.verify_mode,
            "check_hostname": ctx.check_hostname, "verify_flags": ctx.verify_flags,
            "options": ctx.options, "minimum_version": ctx.minimum_version,
            "maximum_version": ctx.maximum_version, "post_handshake_auth":
            ctx.post_handshake_auth, "cas": ctx.get_ca_certs()}


@pytest.mark.parametrize("use", ["built-in", "file"])
def test_same_checks_as_pythons_own_default(tmp_path: Path, trusted: dict[str, Any],
                                            use: str) -> None:
    """Leaving out the key log must change nothing else: certificate and host-name checks,
    flags (Python 3.13 added stricter ones), protocol limits and the trusted list are the
    same as `ssl.create_default_context` on whichever Python runs this."""
    import certifi
    cafile = certifi.where() if use == "built-in" else str(_ca_file(tmp_path, trusted))
    ours = ca_file.client_context(cafile=cafile)
    python = ssl.create_default_context(cafile=cafile)
    assert _settings(ours) == _settings(python)
    assert ours.verify_mode == ssl.CERT_REQUIRED and ours.check_hostname


# ---- real connections ------------------------------------------------------------------------

def test_the_old_hole_replayed(tmp_path: Path, trusted: dict[str, Any], server: Impostor,
                               monkeypatch: pytest.MonkeyPatch) -> None:
    """With Python's default context (the code before 0.5.173), a good https connection
    writes its secrets into a key log file another account made. Kept so the danger stays
    visible in the tests."""
    log = _keylog(tmp_path)
    monkeypatch.setenv(KEYLOG, str(log))
    ctx = ssl.create_default_context(cafile=str(_ca_file(tmp_path, trusted)))
    with OperatorClient(server.url, verify=ctx) as client:
        assert client.get("/v1/ping").status_code == 201
    assert "CLIENT_TRAFFIC_SECRET_0" in log.read_text()


def test_an_operator_tool_writes_no_keys(tmp_path: Path, trusted: dict[str, Any],
                                         server: Impostor, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    log = _keylog(tmp_path)
    monkeypatch.setenv(KEYLOG, str(log))
    monkeypatch.setenv("SSL_CERT_FILE", str(_ca_file(tmp_path, trusted)))
    with OperatorClient(server.url) as client:
        assert client.get("/v1/ping", headers={"X-Operator-Token": TOKEN}).status_code == 201
    assert server.seen and server.seen[0]["token"] == TOKEN  # the request really went
    assert log.read_bytes() == b""
    err = capsys.readouterr().err
    assert "keylog-v1" in err and KEYLOG in err and str(log) not in err


def test_no_note_without_the_setting_or_over_plain_http(monkeypatch: pytest.MonkeyPatch,
                                                         tmp_path: Path) -> None:
    assert ca_file.keylog_note("https://coordinator.example") is None
    monkeypatch.setenv(KEYLOG, str(tmp_path / "k.log"))
    assert ca_file.keylog_note("http://127.0.0.1:8000") is None
    note = ca_file.keylog_note("https://coordinator.example")
    assert note is not None and "keylog-v1" in note and str(tmp_path) not in note
    monkeypatch.setenv(KEYLOG, "")
    assert ca_file.keylog_note("https://coordinator.example") is None


def _run(args: list[str], env_extra: dict[str, str], cwd: Path = PROTOTYPE
         ) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in (*NET_VARS, KEYLOG)
           and not k.startswith("BNH_") and k not in ("OPERATOR_TOKEN", "SUBMITTER_TOKEN")}
    env.update(env_extra)
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=60, check=False)


def test_submit_send_writes_no_keys(tmp_path: Path, trusted: dict[str, Any],
                                    server: Impostor) -> None:
    """The exact run that leaked on 0.5.172."""
    log = _keylog(tmp_path)
    jobs = tmp_path / "jobs.jsonl"
    jobs.write_text('{"task_type": "demo:sha256", "payload": "hello"}\n')
    done = _run(["-m", "app.submit", "send", "--file", str(jobs), "--url", server.url,
                 "--mean-gap", "1"], {"SSL_CERT_FILE": str(_ca_file(tmp_path, trusted)),
                                      "OPERATOR_TOKEN": TOKEN, KEYLOG: str(log)})
    assert server.seen and server.seen[0]["token"] == TOKEN, done.stderr
    assert log.read_bytes() == b"", "the session keys went to the key log"
    assert "keylog-v1" in done.stderr and "Traceback" not in done.stderr


def test_the_worker_writes_no_keys(tmp_path: Path, trusted: dict[str, Any],
                                   server: Impostor) -> None:
    log = _keylog(tmp_path, made=False)
    rig = _private_folder(tmp_path / "rig")
    done = _run([str(PROTOTYPE / "demo_worker.py"), "--url", server.url, "--worker-id",
                 "rig-a", "--trust-first-contact", "--key-file", str(rig / "w.key"),
                 "--coordinator-key-file", str(rig / "c.pub")],
                {"SSL_CERT_FILE": str(_ca_file(tmp_path, trusted)), KEYLOG: str(log),
                 "BNH_ENROLLMENT_CODE": "bnhe_" + "c" * 30}, cwd=rig)
    assert server.seen, (done.stdout, done.stderr)  # it really connected over https
    assert not log.exists(), "the worker created the key log"
    assert "keylog-v1" in done.stderr and "Traceback" not in done.stderr
