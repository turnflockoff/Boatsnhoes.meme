"""The certificates https trusts can't be changed by other accounts (`ca-file-v1`, code
audit ninety-sixth pass; see app/ca_file.py).

Shown on 0.5.170 with a real second account (`nobody`): `SSL_CERT_FILE` named a bundle in
a folder others could write; `nobody` swapped in a bundle holding its own certificate
authority, and `python -m app.submit send --url https://...` handed the operator token to
an impostor whose certificate that authority had signed. These tests use real https
servers on this machine with certificates made here, real files with permission bits, and
(when run as root) the real `nobody` account.
"""
from __future__ import annotations

import datetime
import ipaddress
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app import ca_file, model_registry
from app.operator_client import OperatorClient, check_operator_url

pytestmark = pytest.mark.skipif(os.name != "posix", reason="permission bits are POSIX")

PROTOTYPE = Path(__file__).resolve().parents[1]
TOKEN = "bnho_" + "t" * 40
NET_VARS = ("SSL_CERT_FILE", "SSL_CERT_DIR", "http_proxy", "HTTP_PROXY", "https_proxy",
            "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY")


# ---- certificates made here -----------------------------------------------------------

def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _authority(cn: str) -> tuple[Any, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(_name(cn))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True,
                                         False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                           critical=False)
            .sign(key, hashes.SHA256()))
    return key, cert


def _server_cert(ca_key: Any, ca: x509.Certificate) -> tuple[Any, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(_name("coordinator"))
            .issuer_name(ca.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                           critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def _pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """A company authority (the one SSL_CERT_FILE is meant to name), an attacker's, and an
    impostor server certificate for 127.0.0.1 signed by the attacker's."""
    _corp_key, corp = _authority("Corp Root CA")
    evil_key, evil = _authority("Evil CA")
    srv_key, srv = _server_cert(evil_key, evil)
    folder = tmp_path_factory.mktemp("pki")
    (folder / "srv.pem").write_bytes(_pem(srv))
    (folder / "srv.key").write_bytes(srv_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return {"corp": _pem(corp), "evil": _pem(evil), "folder": folder}


class Impostor:
    """A real https server on 127.0.0.1 whose certificate the attacker's authority signed.
    Records every request and its token header; answers like a coordinator."""

    def __init__(self, pki: dict[str, Any]) -> None:
        self.seen: list[dict[str, Any]] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size).decode() if size else ""
                owner.seen.append({"line": self.requestline, "body": body,
                                   "token": self.headers.get("X-Operator-Token")
                                   or self.headers.get("Authorization")})
                raw = json.dumps({"id": "job-1", "status": "queued"}).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _answer

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pki["folder"] / "srv.pem", pki["folder"] / "srv.key")
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)


@pytest.fixture
def impostor(pki: dict[str, Any]) -> Iterator[Impostor]:
    server = Impostor(pki)
    yield server
    server.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NET_VARS:
        monkeypatch.delenv(name, raising=False)


def _private_folder(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o755)
    return path


def _bundle(folder: Path, data: bytes, mode: int = 0o644) -> Path:
    path = folder / "ca.pem"
    path.write_bytes(data)
    path.chmod(mode)
    return path


# ---- which variable, and plain http ------------------------------------------------------

def test_neither_set_uses_the_built_in_list() -> None:
    assert ca_file.in_use({}) is None
    assert ca_file.problems({}) == []
    ctx = ca_file.tls_context("https://coordinator.example", {})
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED
    assert len(ctx.get_ca_certs()) > 50  # certifi's list


def test_file_wins_over_folder_and_empty_values_count_as_unset(tmp_path: Path) -> None:
    assert ca_file.in_use({"SSL_CERT_FILE": "/a", "SSL_CERT_DIR": "/b"}) == ("SSL_CERT_FILE",
                                                                              "/a")
    assert ca_file.in_use({"SSL_CERT_FILE": "", "SSL_CERT_DIR": "/b"}) == ("SSL_CERT_DIR",
                                                                           "/b")
    assert ca_file.in_use({"SSL_CERT_FILE": "", "SSL_CERT_DIR": ""}) is None


def test_plain_http_never_reads_the_settings(tmp_path: Path) -> None:
    """A missing or unsafe list can't stop a run that never checks a certificate."""
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    bad = _bundle(open_folder, b"junk", 0o666)
    for env in ({"SSL_CERT_FILE": "/nonexistent/ca.pem"}, {"SSL_CERT_FILE": str(bad)},
                {"SSL_CERT_DIR": str(open_folder)}):
        for url in ("http://127.0.0.1:8000", "http://192.0.2.2:8000"):
            ctx = ca_file.tls_context(url, env)
            assert len(ctx.get_ca_certs()) > 50
            ca_file.check(url, env)


# ---- SSL_CERT_FILE -----------------------------------------------------------------------

def test_a_safe_file_is_used_and_only_it(tmp_path: Path, pki: dict[str, Any]) -> None:
    path = _bundle(_private_folder(tmp_path / "certs"), pki["corp"])
    env = {"SSL_CERT_FILE": str(path)}
    assert ca_file.problems(env) == []
    ctx = ca_file.tls_context("https://coordinator.example", env)
    names = [dict(x[0] for x in c["subject"])["commonName"] for c in ctx.get_ca_certs()]
    assert names == ["Corp Root CA"]


@pytest.mark.parametrize("mode", [0o666, 0o646, 0o664])
def test_a_file_others_can_change_is_refused(tmp_path: Path, pki: dict[str, Any],
                                             mode: int) -> None:
    path = _bundle(_private_folder(tmp_path / "certs"), pki["corp"], mode)
    if mode == 0o664 and not ca_file._others(os.stat(path), 0o222, path):
        pytest.skip("root's group holds nobody else here; group write isn't 'others'")
    env = {"SSL_CERT_FILE": str(path)}
    found = ca_file.problems(env)
    assert any("other users can change the certificate file" in p for p in found), found
    with pytest.raises(ca_file.CertFileError) as caught:
        ca_file.tls_context("https://coordinator.example", env)
    text = str(caught.value)
    assert text.startswith("ca-file-v1: SSL_CERT_FILE") and "Nothing was sent." in text
    assert "chmod go-w" in text


def test_a_folder_others_can_write_is_refused_although_the_file_is_fine(
        tmp_path: Path, pki: dict[str, Any]) -> None:
    """The case shown on 0.5.170: file 0644, folder 0777."""
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    path = _bundle(folder, pki["corp"])
    found = ca_file.problems({"SSL_CERT_FILE": str(path)})
    assert any("other users can add or swap files in" in p and "shared" in p
               for p in found), found


def test_a_sticky_folder_is_fine_for_a_file(tmp_path: Path, pki: dict[str, Any]) -> None:
    folder = tmp_path / "sticky"
    folder.mkdir()
    folder.chmod(0o1777)
    path = _bundle(folder, pki["corp"])
    assert ca_file.problems({"SSL_CERT_FILE": str(path)}) == []


def test_a_link_into_an_open_folder_is_refused(tmp_path: Path, pki: dict[str, Any]) -> None:
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    real = _bundle(open_folder, pki["corp"])
    mine = _private_folder(tmp_path / "mine")
    (mine / "ca.pem").symlink_to(real)
    found = ca_file.problems({"SSL_CERT_FILE": str(mine / "ca.pem")})
    assert any("open" in p and "add or swap" in p for p in found), found


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to give a file to nobody")
def test_a_file_another_account_owns_is_refused(tmp_path: Path, pki: dict[str, Any]) -> None:
    path = _bundle(_private_folder(tmp_path / "certs"), pki["corp"])
    os.chown(path, 65534, 65534)
    found = ca_file.problems({"SSL_CERT_FILE": str(path)})
    assert any("belongs to another user (uid 65534)" in p for p in found), found


def test_a_missing_file_says_so_and_stops_https(tmp_path: Path) -> None:
    env = {"SSL_CERT_FILE": str(tmp_path / "gone.pem")}
    with pytest.raises(ca_file.CertFileError) as caught:
        ca_file.tls_context("https://coordinator.example", env)
    assert "which doesn't exist" in str(caught.value)
    assert "Nothing was sent." in str(caught.value)


@pytest.mark.parametrize("content", [b"", b"not a certificate\n"])
def test_a_file_with_no_certificates_is_refused(tmp_path: Path, content: bytes) -> None:
    path = _bundle(_private_folder(tmp_path / "certs"), content)
    with pytest.raises(ca_file.CertFileError) as caught:
        ca_file.tls_context("https://coordinator.example", {"SSL_CERT_FILE": str(path)})
    assert "can't be loaded" in str(caught.value)


def test_a_folder_named_as_the_file_is_refused(tmp_path: Path) -> None:
    folder = _private_folder(tmp_path / "certs")
    found = ca_file.problems({"SSL_CERT_FILE": str(folder)})
    assert found and "is not a regular file" in found[0]


# ---- SSL_CERT_DIR ------------------------------------------------------------------------

def _cert_dir(tmp_path: Path, pki: dict[str, Any], name: str = "certs") -> Path:
    folder = _private_folder(tmp_path / name)
    (folder / "1a2b3c4d.0").write_bytes(pki["corp"])
    (folder / "1a2b3c4d.0").chmod(0o644)
    return folder


def test_a_safe_folder_passes(tmp_path: Path, pki: dict[str, Any]) -> None:
    folder = _cert_dir(tmp_path, pki)
    env = {"SSL_CERT_DIR": str(folder)}
    assert ca_file.problems(env) == []
    ca_file.tls_context("https://coordinator.example", env)


def test_a_sticky_certificate_folder_is_refused(tmp_path: Path, pki: dict[str, Any]) -> None:
    """Unlike a file's folder: in a sticky folder others can still *add* a certificate."""
    folder = _cert_dir(tmp_path, pki)
    folder.chmod(0o1777)
    found = ca_file.problems({"SSL_CERT_DIR": str(folder)})
    assert any("other users can add certificates" in p for p in found), found


def test_only_files_openssl_reads_are_checked(tmp_path: Path, pki: dict[str, Any]) -> None:
    folder = _cert_dir(tmp_path, pki)
    (folder / "README").write_text("notes")
    (folder / "README").chmod(0o666)
    (folder / "corp.pem").write_bytes(pki["corp"])
    (folder / "corp.pem").chmod(0o666)
    assert ca_file.problems({"SSL_CERT_DIR": str(folder)}) == []
    (folder / "deadbeef.r1").write_bytes(b"")
    (folder / "deadbeef.r1").chmod(0o666)
    found = ca_file.problems({"SSL_CERT_DIR": str(folder)})
    assert any("deadbeef.r1" in p for p in found), found


def test_a_hash_link_into_an_open_folder_is_refused(tmp_path: Path,
                                                    pki: dict[str, Any]) -> None:
    folder = _cert_dir(tmp_path, pki)
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    target = _bundle(open_folder, pki["evil"])
    (folder / "0badc0de.0").symlink_to(target)
    found = ca_file.problems({"SSL_CERT_DIR": str(folder)})
    assert any("open" in p for p in found), found


def test_a_dangling_link_matters_only_if_others_can_fill_it(tmp_path: Path,
                                                            pki: dict[str, Any]) -> None:
    folder = _cert_dir(tmp_path, pki)
    mine = _private_folder(tmp_path / "mine")
    (folder / "0badc0de.0").symlink_to(mine / "not-yet.pem")
    assert ca_file.problems({"SSL_CERT_DIR": str(folder)}) == []
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    (folder / "0badc0de.1").symlink_to(open_folder / "not-yet.pem")
    found = ca_file.problems({"SSL_CERT_DIR": str(folder)})
    assert any("open" in p for p in found), found


def test_every_folder_in_a_colon_list_is_checked(tmp_path: Path, pki: dict[str, Any]) -> None:
    good = _cert_dir(tmp_path, pki, "good")
    bad = _cert_dir(tmp_path, pki, "bad")
    bad.chmod(0o777)
    found = ca_file.problems({"SSL_CERT_DIR": f"{good}:{bad}"})
    assert found and all("bad" in p for p in found), found
    with pytest.raises(ca_file.CertFileError):
        ca_file.tls_context("https://x.example", {"SSL_CERT_DIR": f"{good}::{tmp_path}/no"})


def test_a_folder_named_as_the_folder_must_be_one(tmp_path: Path, pki: dict[str, Any]) -> None:
    path = _bundle(_private_folder(tmp_path / "certs"), pki["corp"])
    assert "is not a folder" in ca_file.problems({"SSL_CERT_DIR": str(path)})[0]


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to give a folder to nobody")
def test_a_certificate_folder_another_account_owns_is_refused(tmp_path: Path,
                                                              pki: dict[str, Any]) -> None:
    folder = _cert_dir(tmp_path, pki)
    os.chown(folder, 65534, 65534)
    found = ca_file.problems({"SSL_CERT_DIR": str(folder)})
    assert any("belongs to another user (uid 65534), who can add certificates" in p
               for p in found), found


@pytest.mark.skipif(not Path("/etc/ssl/certs").is_dir(), reason="no system certificate folder")
def test_the_system_certificate_folder_passes() -> None:
    """On GitHub's runner, /usr/share (where these links point) comes open to other
    accounts; CI closes it with the printed fix and checks it before the tests run."""
    assert ca_file.problems({"SSL_CERT_DIR": "/etc/ssl/certs"}) == []


# ---- python -m app.ca_file: check this shell's setting on its own -----------------------

def test_the_command_says_ok_for_the_built_in_list(monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    assert ca_file.main([]) == 0
    assert "built-in list" in capsys.readouterr().out


def test_the_command_says_ok_for_a_safe_folder(tmp_path: Path, pki: dict[str, Any],
                                               monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    folder = _cert_dir(tmp_path, pki)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setenv("SSL_CERT_DIR", str(folder))
    assert ca_file.main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK (ca-file-v1)") and "SSL_CERT_DIR" in out


def test_the_command_fails_with_every_problem_and_the_fix(tmp_path: Path, pki: dict[str, Any],
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]
                                                          ) -> None:
    folder = _cert_dir(tmp_path, pki)
    folder.chmod(0o777)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setenv("SSL_CERT_DIR", str(folder))
    assert ca_file.main([]) == 1
    out = capsys.readouterr().out
    assert "problem(s) (ca-file-v1)" in out and "chmod go-w" in out
    assert "Nothing was sent" in out


# ---- the operator tools, with a real https impostor -------------------------------------

def test_the_old_hole_replayed(tmp_path: Path, pki: dict[str, Any], impostor: Impostor,
                               monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rule switched off (httpx reads SSL_CERT_FILE itself, verify=True), a bundle
    another account swapped lets the impostor read the operator token over 'checked'
    https. Kept so the danger stays visible in the tests."""
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    path = _bundle(folder, pki["corp"] + pki["evil"])
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    monkeypatch.setattr(ca_file, "check", lambda url, environ=None: None)
    with OperatorClient(impostor.url, verify=True) as client:
        client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"},
                    headers={"X-Operator-Token": TOKEN})
    assert impostor.seen and impostor.seen[0]["token"] == TOKEN


def test_operator_client_refuses_a_swapped_bundle(tmp_path: Path, pki: dict[str, Any],
                                                  impostor: Impostor,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    path = _bundle(folder, pki["corp"] + pki["evil"])
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    with pytest.raises(ValueError, match="ca-file-v1"):
        check_operator_url(impostor.url)
    with pytest.raises(ca_file.CertFileError):
        OperatorClient(impostor.url)
    assert impostor.seen == []


def test_operator_client_uses_the_checked_list(tmp_path: Path, pki: dict[str, Any],
                                               impostor: Impostor,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """A safe list is really used: with only the company authority the impostor is
    refused by TLS; a list you deliberately made that holds its authority reaches it."""
    folder = _private_folder(tmp_path / "certs")
    path = _bundle(folder, pki["corp"])
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    with OperatorClient(impostor.url) as client, pytest.raises(httpx.ConnectError):
        client.get("/v1/ping")
    assert impostor.seen == []
    path.write_bytes(pki["corp"] + pki["evil"])
    with OperatorClient(impostor.url) as client:
        assert client.get("/v1/ping").status_code == 201
    assert len(impostor.seen) == 1


def test_operator_tools_on_this_machine_over_http_ignore_a_broken_setting(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")
    assert check_operator_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    OperatorClient("http://127.0.0.1:8000").close()


def _run(args: list[str], env_extra: dict[str, str], cwd: Path = PROTOTYPE,
         stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in NET_VARS
           and not k.startswith("BNH_") and k not in ("OPERATOR_TOKEN", "SUBMITTER_TOKEN")}
    env.update(env_extra)
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env, input=stdin,
                          capture_output=True, text=True, timeout=60, check=False)


def test_submit_send_refuses_before_sending(tmp_path: Path, pki: dict[str, Any],
                                            impostor: Impostor) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    path = _bundle(folder, pki["corp"] + pki["evil"])
    jobs = tmp_path / "jobs.jsonl"
    jobs.write_text('{"task_type": "demo:sha256", "payload": "hello"}\n')
    done = _run(["-m", "app.submit", "send", "--file", str(jobs), "--url", impostor.url,
                 "--mean-gap", "1"], {"SSL_CERT_FILE": str(path), "OPERATOR_TOKEN": TOKEN})
    assert done.returncode == 2, done.stderr
    assert "Refusing: ca-file-v1: SSL_CERT_FILE" in done.stderr
    assert "Nothing was sent." in done.stderr and "Traceback" not in done.stderr
    assert impostor.seen == []


# ---- the worker ----------------------------------------------------------------------------

def _worker_folder(tmp_path: Path) -> Path:
    """A private copy of nothing: the worker runs from the clone, with data in tmp."""
    return _private_folder(tmp_path / "rig")


def test_the_worker_refuses_a_swapped_bundle(tmp_path: Path, pki: dict[str, Any],
                                             impostor: Impostor) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    path = _bundle(folder, pki["corp"] + pki["evil"])
    rig = _worker_folder(tmp_path)
    done = _run([str(PROTOTYPE / "demo_worker.py"), "--url", impostor.url, "--worker-id",
                 "rig-a", "--trust-first-contact", "--key-file", str(rig / "w.key"),
                 "--coordinator-key-file", str(rig / "c.pub")],
                {"SSL_CERT_FILE": str(path), "BNH_ENROLLMENT_CODE": "bnhe_" + "c" * 30},
                cwd=rig)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert "Stopped: ca-file-v1: SSL_CERT_FILE" in done.stderr
    assert "Traceback" not in done.stderr
    assert impostor.seen == []
    assert not (rig / "c.pub").exists() and not (rig / "w.key").exists()


def test_the_worker_over_http_on_this_machine_ignores_a_missing_setting(
        tmp_path: Path) -> None:
    """Shown on 0.5.170: a missing SSL_CERT_FILE crashed the Quick start's worker with a
    FileNotFoundError traceback although plain http never uses certificates."""
    rig = _worker_folder(tmp_path)
    done = _run([str(PROTOTYPE / "demo_worker.py"), "--url", "http://127.0.0.1:9",
                 "--worker-id", "rig-a", "--key-file", str(rig / "w.key"),
                 "--coordinator-key-file", str(rig / "c.pub")],
                {"SSL_CERT_FILE": "/nonexistent/ca.pem"}, cwd=rig)
    assert "Traceback" not in done.stderr, done.stderr
    assert "could not reach the coordinator" in done.stdout + done.stderr


def test_the_worker_over_https_with_a_missing_setting_says_so(tmp_path: Path) -> None:
    rig = _worker_folder(tmp_path)
    done = _run([str(PROTOTYPE / "demo_worker.py"), "--url", "https://127.0.0.1:9",
                 "--worker-id", "rig-a", "--key-file", str(rig / "w.key"),
                 "--coordinator-key-file", str(rig / "c.pub")],
                {"SSL_CERT_FILE": "/nonexistent/ca.pem"}, cwd=rig)
    assert done.returncode == 1
    assert "which doesn't exist" in done.stderr and "Traceback" not in done.stderr


# ---- model downloads -----------------------------------------------------------------------

def test_a_model_download_stops_before_fetching(tmp_path: Path, pki: dict[str, Any],
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    monkeypatch.setenv("SSL_CERT_FILE", str(_bundle(folder, pki["corp"])))
    made: list[Any] = []
    monkeypatch.setattr(model_registry, "_client", lambda *a, **k: made.append(a))
    entry = model_registry.ModelEntry(
        model_id="m", file_name="m.gguf", source_url="https://huggingface.co/x/m.gguf",
        license="MIT", sha256=None, size_bytes=None, min_vram_mb=0,
        raw={"approx_size_mb": 1})
    dest = _private_folder(tmp_path / "models")
    with pytest.raises(model_registry.DownloadError, match="ca-file-v1"):
        model_registry.download(entry, dest)
    assert made == [] and list(dest.iterdir()) == []


# ---- the real second account ---------------------------------------------------------------

@pytest.mark.skipif(os.geteuid() != 0 or shutil.which("su") is None,
                    reason="needs root and su to act as the real nobody account")
def test_real_nobody_swaps_the_bundle_and_is_caught(tmp_path_factory: pytest.TempPathFactory,
                                                    pki: dict[str, Any],
                                                    impostor: Impostor,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    base = Path("/tmp") / f"bnh-ca-{os.getpid()}"
    base.mkdir(mode=0o755)
    try:
        shared = base / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        path = _bundle(shared, pki["corp"])
        swap = base / "swap.pem"
        swap.write_bytes(pki["corp"] + pki["evil"])
        swap.chmod(0o644)
        monkeypatch.setenv("SSL_CERT_FILE", str(path))
        subprocess.run(["su", "-s", "/bin/sh", "nobody", "-c",
                        f"cp {swap} {shared}/.new && mv -f {shared}/.new {path}"],
                       check=True, timeout=30)
        assert os.stat(path).st_uid == 65534
        with pytest.raises(ValueError, match="ca-file-v1"):
            check_operator_url(impostor.url)
        assert impostor.seen == []
    finally:
        shutil.rmtree(base, ignore_errors=True)
