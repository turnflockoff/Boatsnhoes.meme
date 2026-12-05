"""First contact with a coordinator on another machine (`first-contact-v1`, threat model #9).

A rig that had nothing pinned and wasn't given the coordinator key used to trust whatever
key the first server it reached served ("trust on first use"). On another machine, that
first server can be an impostor: a lab on plain http (`--allow-plain-http`) with someone
in the middle, a typo'd or hijacked address. The old worker then pinned the impostor's key
*and sent it the one-time enrollment code*, which the impostor can redeem on the real
coordinator.

Now, for a coordinator that isn't on this machine, a first run needs the key from the
operator (`--coordinator-key` / `BNH_COORDINATOR_KEY`), or its short fingerprint read out by
the operator (`--expect-fingerprint`), or an explicit `--trust-first-contact`. It stops
before sending anything else (no enrollment code). This machine (`127.0.0.1`, `localhost`)
keeps the old behaviour, so the Quick start is unchanged.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

import demo_worker
from app import workers
from app.key_rotation import rotate
from app.ledger import Ledger
from app.signing import ManifestSigner

REAL_CLIENT = httpx.Client  # before any test patches it (some run the worker twice)
CODE = "bnhe_" + "C" * 43
WORKER_KEY = "bnhw_" + "W" * 43


class FakeCoordinator:
    """Serves `signer`'s public key and records every request (path, body)."""

    def __init__(self, signer: ManifestSigner, rotations: list[Any] | None = None) -> None:
        self.signer, self.rotations = signer, rotations or []
        self.requests: list[tuple[str, bytes]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.url.path, request.content))
        if request.url.path == "/v1/coordinator/key":
            return httpx.Response(200, json={
                "algorithm": "ed25519", "public_key": self.signer.public_key_hex,
                "fingerprint": self.signer.fingerprint, "rotations": self.rotations,
                "handover_key": None})
        if request.url.path == "/v1/workers/register":
            return httpx.Response(200, json={"worker_id": "rig-1", "worker_key": WORKER_KEY})
        return httpx.Response(404, json={"detail": "No queued jobs"})

    @property
    def code_sent(self) -> bool:
        return any(CODE.encode() in body for _, body in self.requests)


@pytest.fixture
def real(tmp_path: Path) -> ManifestSigner:
    return ManifestSigner.load_or_create(tmp_path / "real.key")


@pytest.fixture
def impostor(tmp_path: Path) -> ManifestSigner:
    return ManifestSigner.load_or_create(tmp_path / "impostor.key")


def run_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, served: ManifestSigner,
               url: str, *extra: str, rotations: list[Any] | None = None
               ) -> tuple[FakeCoordinator, str]:
    """demo_worker.main() against a fake coordinator at `url`; returns it and all output
    (a clean stop's message included)."""
    fake = FakeCoordinator(served, rotations)
    monkeypatch.setattr(demo_worker.httpx, "Client", lambda **kw: REAL_CLIENT(
        transport=httpx.MockTransport(fake.handler), **kw))
    monkeypatch.setattr(demo_worker, "pause", lambda s: None)
    monkeypatch.delenv("BNH_COORDINATOR_KEY", raising=False)
    monkeypatch.delenv("BNH_HANDOVER_KEY", raising=False)
    monkeypatch.delenv("BNH_ENROLLMENT_CODE", raising=False)
    monkeypatch.chdir(tmp_path)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    try:
        demo_worker.main(["--url", url, "--worker-id", "rig-1", "--once",
                          "--enrollment-code", CODE, *extra])
    except SystemExit as stop:
        out.append(str(stop.code))
    return fake, "\n".join(out)


PIN = Path("data") / "coordinator.pub"


# --- the problem: an impostor on first contact -------------------------------------------

@pytest.mark.parametrize("url, extra", [
    ("https://coord.example.org", ()),
    ("http://192.168.1.20:8000", ("--allow-plain-http",)),
])
def test_first_contact_with_another_machine_needs_the_key_from_the_operator(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, impostor: ManifestSigner,
        url: str, extra: tuple[str, ...]) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, impostor, url, *extra)
    assert "first-contact-v1" in out and "--coordinator-key" in out
    assert "--expect-fingerprint" in out and "--trust-first-contact" in out
    assert not (tmp_path / PIN).exists()  # the impostor's key was not pinned
    assert not fake.code_sent  # and the one-time code never left the rig
    assert [path for path, _ in fake.requests] == []  # nothing was sent at all


def test_this_machine_still_pins_on_first_contact(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, real, "http://127.0.0.1:8000")
    assert "First contact: pinned coordinator key" in out
    assert (tmp_path / PIN).read_text().strip() == real.public_key_hex
    assert fake.code_sent


def test_localhost_by_name_counts_as_this_machine(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner) -> None:
    _, out = run_worker(tmp_path, monkeypatch, real, "http://localhost:8000")
    assert "First contact: pinned coordinator key" in out


# --- the ways through -----------------------------------------------------------------------

def test_the_key_given_by_the_operator_still_works_on_another_machine(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                           "--coordinator-key", real.public_key_hex)
    assert "Pinned the coordinator key you gave" in out
    assert fake.code_sent


def test_the_fingerprint_read_out_by_the_operator_pins_the_served_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                           "--expect-fingerprint", real.fingerprint)
    assert "matches the fingerprint you gave" in out
    assert (tmp_path / PIN).read_text().strip() == real.public_key_hex
    assert fake.code_sent


@pytest.mark.parametrize("spelling", [
    lambda fp: fp.upper(), lambda fp: fp.replace("-", ""), lambda fp: fp.replace("-", " "),
    lambda fp: f"  {fp}  ",
])
def test_the_fingerprint_may_be_typed_loosely(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        spelling: Any) -> None:
    _, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                        "--expect-fingerprint", spelling(real.fingerprint))
    assert (tmp_path / PIN).read_text().strip() == real.public_key_hex, out


def test_a_different_fingerprint_stops_before_anything_is_pinned_or_sent(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        impostor: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, impostor, "https://coord.example.org",
                           "--expect-fingerprint", real.fingerprint)
    assert "does NOT match" in out and impostor.fingerprint in out and real.fingerprint in out
    assert not (tmp_path / PIN).exists()
    assert not fake.code_sent
    assert [path for path, _ in fake.requests] == ["/v1/coordinator/key"]


def test_a_different_fingerprint_stops_on_this_machine_too(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        impostor: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, impostor, "http://127.0.0.1:8000",
                           "--expect-fingerprint", real.fingerprint)
    assert "does NOT match" in out and not (tmp_path / PIN).exists() and not fake.code_sent


@pytest.mark.parametrize("bad", ["0c74-ea31", "zzzz-zzzz-zzzz-zzzz", "", "0c74-ea31-24dd-92f4-0000",
                                 "\x1b[2J0c74-ea31-24dd-92f4"])
def test_a_malformed_fingerprint_is_refused_before_connecting(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner, bad: str) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                           "--expect-fingerprint", bad)
    assert "fingerprint" in out and "16 hex" in out
    assert "\x1b" not in out
    assert fake.requests == []


def test_a_fingerprint_must_agree_with_a_key_given_alongside(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        impostor: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                           "--coordinator-key", real.public_key_hex,
                           "--expect-fingerprint", impostor.fingerprint)
    assert "does NOT match" in out and not fake.code_sent
    assert not (tmp_path / PIN).exists()


def test_a_fingerprint_must_agree_with_an_earlier_pin(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        impostor: ManifestSigner) -> None:
    run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
               "--coordinator-key", real.public_key_hex)
    _, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
                        "--expect-fingerprint", impostor.fingerprint)
    assert "does NOT match" in out
    assert (tmp_path / PIN).read_text().strip() == real.public_key_hex


def test_trust_first_contact_is_an_explicit_choice_and_says_so(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, impostor: ManifestSigner) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, impostor, "https://coord.example.org",
                           "--trust-first-contact")
    assert "First contact: pinned coordinator key" in out
    assert "--trust-first-contact" in out and "compare" in out.lower()
    assert fake.code_sent


def test_later_runs_use_the_pin_and_need_nothing_extra(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner) -> None:
    run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
               "--expect-fingerprint", real.fingerprint)
    fake, out = run_worker(tmp_path, monkeypatch, real, "https://coord.example.org")
    assert "first-contact-v1" not in out
    assert "/v1/jobs/next" in [path for path, _ in fake.requests]


def test_a_pin_still_wins_over_a_new_key_without_a_handover(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: ManifestSigner,
        impostor: ManifestSigner) -> None:
    run_worker(tmp_path, monkeypatch, real, "https://coord.example.org",
               "--expect-fingerprint", real.fingerprint)
    fake, out = run_worker(tmp_path, monkeypatch, impostor, "https://coord.example.org",
                           "--trust-first-contact")
    assert "CHANGED" in out and not fake.code_sent


@pytest.mark.parametrize("which, follows", [("new", True), ("old", False)])
def test_after_a_signed_rotation_the_fingerprint_must_be_the_new_keys(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str, follows: bool) -> None:
    key_path = tmp_path / "rotating.key"
    old = ManifestSigner.load_or_create(key_path)
    run_worker(tmp_path, monkeypatch, old, "https://coord.example.org",
               "--coordinator-key", old.public_key_hex)
    entry = rotate(key_path, 1_800_000_000)
    new = ManifestSigner.load(key_path)
    expected = new if which == "new" else old
    fake, out = run_worker(tmp_path, monkeypatch, new, "https://coord.example.org",
                           "--expect-fingerprint", expected.fingerprint, rotations=[entry])
    pinned = (tmp_path / PIN).read_text().strip()
    if follows:
        assert "Coordinator key rotated" in out and pinned == new.public_key_hex
    else:
        assert "does NOT match" in out and pinned == old.public_key_hex
        assert not any(path == "/v1/jobs/next" for path, _ in fake.requests)


# --- the operator's side: hand out the key with the code ------------------------------------

def test_enroll_prints_the_key_and_fingerprint_to_hand_over_with_the_code(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        ) -> None:
    db = tmp_path / "data" / "prototype.sqlite3"
    db.parent.mkdir(mode=0o700)
    Ledger(db)
    signer = ManifestSigner.load_or_create(db.parent / "coordinator-signing.key")
    monkeypatch.delenv("COORDINATOR_SIGNING_KEY_FILE", raising=False)
    assert workers.main(["--db", str(db), "enroll", "--owner", "pat"]) == 0
    out = capsys.readouterr()
    assert out.out.strip().startswith("bnhe_")  # stdout is still only the code
    assert f"BNH_COORDINATOR_KEY={signer.public_key_hex}" in out.err
    assert signer.fingerprint in out.err
    assert "PRIVATE" not in out.err.upper().replace("PRIVATELY", "")


def test_enroll_follows_the_signing_key_setting(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        ) -> None:
    db = tmp_path / "data" / "prototype.sqlite3"
    db.parent.mkdir(mode=0o700)
    Ledger(db)
    elsewhere = tmp_path / "keys" / "sign.key"
    signer = ManifestSigner.load_or_create(elsewhere)
    monkeypatch.setenv("COORDINATOR_SIGNING_KEY_FILE", str(elsewhere))
    assert workers.main(["--db", str(db), "enroll", "--owner", "pat"]) == 0
    assert f"BNH_COORDINATOR_KEY={signer.public_key_hex}" in capsys.readouterr().err


def test_enroll_never_creates_a_signing_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        ) -> None:
    db = tmp_path / "data" / "prototype.sqlite3"
    db.parent.mkdir(mode=0o700)
    Ledger(db)
    monkeypatch.delenv("COORDINATOR_SIGNING_KEY_FILE", raising=False)
    assert workers.main(["--db", str(db), "enroll", "--owner", "pat"]) == 0
    err = capsys.readouterr().err
    assert not (db.parent / "coordinator-signing.key").exists()
    assert "No coordinator signing key yet" in err and "python -m app.signing" in err
    assert "BNH_COORDINATOR_KEY=" not in err.replace("(BNH_COORDINATOR_KEY)", "")
