"""The offline handover key goes to the rig with its code (`handover-handout-v1`, threat
model #9 follow-up "give them the handover key too").

The offline handover key exists for one moment: the coordinator's signing key was stolen,
and the owner moves every rig to a new key with a handover the thief can't sign. Rigs learned
that handover key from the coordinator's own announcement, signed by the coordinator key.
But a rig that first connects while the theft is still unnoticed takes that announcement
from whoever holds the stolen key. Shown on 0.5.118 with the real worker code: the rig was
given the coordinator key `enroll` printed (as `first-contact-v1` asks), its next run reached
the thief's server, it pinned the THIEF's handover key, then refused the owner's genuine
rescue rotation and followed the thief's rotation to a key of their own.

Now `enroll` also prints `BNH_HANDOVER_KEY=...` (and its fingerprint) when
`COORDINATOR_HANDOVER_PUBLIC_KEY` is set, read the same way the coordinator reads it
(`prototype/.env` included), so the rig pins the real one before it ever talks to a server.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app import workers
from app.config import Settings
from app.key_rotation import make_handover_key, rotate
from app.ledger import Ledger
from app.main import create_app
from app.signing import ManifestSigner
from demo_worker import handover_pin_path, load_or_pin_coordinator_key
from tests.auth_helpers import OPERATOR, WorkerClient

T0 = 1_800_000_000


def coordinator(folder: Path, handover: str | None) -> WorkerClient:
    settings = Settings(database_path=folder / "prototype.sqlite3", operator_token=OPERATOR,
                        handover_public_key=handover)
    return WorkerClient(create_app(settings, clock=lambda: T0))


@pytest.fixture
def owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, ManifestSigner]:
    """The owner's coordinator folder (ledger + signing key) and the offline key on a stick,
    with COORDINATOR_HANDOVER_PUBLIC_KEY set as USER_TODO says."""
    folder = tmp_path / "data"
    coordinator(folder, None)
    stick = make_handover_key(tmp_path / "usb" / "bnh-handover.key",
                              folder / "coordinator-signing.key")
    monkeypatch.delenv("COORDINATOR_SIGNING_KEY_FILE", raising=False)
    monkeypatch.setenv("COORDINATOR_HANDOVER_PUBLIC_KEY", stick.public_key_hex)
    return folder, stick


def enroll(folder: Path, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    capsys.readouterr()
    assert workers.main(["--db", str(folder / "prototype.sqlite3"), "enroll",
                         "--owner", "pat"]) == 0
    out = capsys.readouterr()
    return out.out, out.err


def handed_out(err: str) -> dict[str, str]:
    """The `NAME=value` lines a volunteer would paste into the rig's .env."""
    return dict(line.split("=", 1) for line in err.splitlines()
                if line.startswith("BNH_") and "=" in line)


# --- what enroll hands out -------------------------------------------------------------------

def test_enroll_prints_the_handover_key_and_its_fingerprint_with_the_code(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str]) -> None:
    folder, stick = owner
    out, err = enroll(folder, capsys)
    assert out.strip().startswith("bnhe_") and len(out.strip().splitlines()) == 1
    given = handed_out(err)
    assert given["BNH_HANDOVER_KEY"] == stick.public_key_hex
    assert given["BNH_COORDINATOR_KEY"] == ManifestSigner.load(
        folder / "coordinator-signing.key").public_key_hex
    assert stick.fingerprint in err


def test_the_handed_out_key_is_the_one_the_coordinator_announces(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str]) -> None:
    folder, stick = owner
    _, err = enroll(folder, capsys)
    announced = coordinator(folder, stick.public_key_hex).get(
        "/v1/coordinator/key").json()["handover_key"]
    assert handed_out(err)["BNH_HANDOVER_KEY"] == announced["handover_public_key"]
    assert announced["fingerprint"] in err


def test_enroll_never_prints_private_material_from_the_stick(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str]) -> None:
    folder, _ = owner
    _, err = enroll(folder, capsys)
    stick_file = (folder.parent / "usb" / "bnh-handover.key").read_text()
    body = "".join(line for line in stick_file.splitlines() if "-----" not in line)
    assert body and body not in err.replace("\n", "")
    assert "BEGIN" not in err
    assert "PRIVATE" not in err.upper().replace("PRIVATELY", "")


def test_enroll_reads_the_handover_setting_from_the_coordinators_env_file(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The coordinator reads `prototype/.env`; enroll must hand out what the coordinator
    will announce, not only what happens to be in the shell's environment."""
    folder, stick = owner
    from app import config
    env_file = folder.parent / ".env"
    env_file.write_text(f"COORDINATOR_HANDOVER_PUBLIC_KEY={stick.public_key_hex}\n")
    monkeypatch.setattr(config, "_DOTENV_PATH", str(env_file))
    monkeypatch.delenv("COORDINATOR_HANDOVER_PUBLIC_KEY")  # only the file has it now
    _, err = enroll(folder, capsys)
    assert handed_out(err)["BNH_HANDOVER_KEY"] == stick.public_key_hex


def test_no_handover_key_yet_says_how_to_make_one_and_still_gives_the_code(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    folder, _ = owner
    monkeypatch.setenv("COORDINATOR_HANDOVER_PUBLIC_KEY", "")
    out, err = enroll(folder, capsys)
    assert out.strip().startswith("bnhe_")
    assert "BNH_HANDOVER_KEY" not in handed_out(err)
    assert "No offline handover key" in err and "make-handover-key" in err


def test_a_malformed_handover_setting_is_never_handed_out(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    folder, _ = owner
    monkeypatch.setenv("COORDINATOR_HANDOVER_PUBLIC_KEY", "abc\x1b[2Jdef")
    out, err = enroll(folder, capsys)
    assert out.strip().startswith("bnhe_")
    assert "BNH_HANDOVER_KEY" not in handed_out(err)
    assert "COORDINATOR_HANDOVER_PUBLIC_KEY" in err and "won't start" in err
    assert "\x1b" not in err


@pytest.mark.parametrize("which", ["current", "retired"])
def test_a_signing_key_in_the_handover_setting_is_never_handed_out(
        owner: tuple[Path, ManifestSigner], capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch, which: str) -> None:
    """The coordinator refuses to start with its own (or a retired) signing key as the
    handover key; telling rigs to pin it would make the stick pointless."""
    folder, _ = owner
    key_file = folder / "coordinator-signing.key"
    old = ManifestSigner.load(key_file).public_key_hex
    if which == "retired":
        monkeypatch.delenv("COORDINATOR_HANDOVER_PUBLIC_KEY")
        rotate(key_file, T0)
    bad = old if which == "retired" else ManifestSigner.load(key_file).public_key_hex
    monkeypatch.setenv("COORDINATOR_HANDOVER_PUBLIC_KEY", bad)
    _, err = enroll(folder, capsys)
    assert "BNH_HANDOVER_KEY" not in handed_out(err)
    assert "separate offline key" in err


def test_without_a_signing_key_yet_the_handover_key_is_still_handed_out(
        tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    Ledger(folder / "prototype.sqlite3")
    stick = make_handover_key(tmp_path / "usb" / "h.key", folder / "coordinator-signing.key")
    monkeypatch.delenv("COORDINATOR_SIGNING_KEY_FILE", raising=False)
    monkeypatch.setenv("COORDINATOR_HANDOVER_PUBLIC_KEY", stick.public_key_hex.upper())
    _, err = enroll(folder, capsys)
    assert handed_out(err)["BNH_HANDOVER_KEY"] == stick.public_key_hex  # lower case, as pinned
    assert "No coordinator signing key yet" in err
    assert not (folder / "coordinator-signing.key").exists()


# --- why: a rig that joins while the signing key is already stolen ---------------------------

def thief_with_stolen_key(tmp_path: Path, folder: Path) -> tuple[Path, ManifestSigner]:
    """A look-alike coordinator holding a copy of the real signing key file, announcing a
    'handover key' of the thief's own (validly signed by the stolen key)."""
    lair = tmp_path / "thief"
    lair.mkdir(mode=0o700)
    shutil.copy(folder / "coordinator-signing.key", lair / "coordinator-signing.key")
    (lair / "coordinator-signing.key").chmod(0o600)
    fake_stick = make_handover_key(tmp_path / "thief-usb" / "h.key",
                                   lair / "coordinator-signing.key")
    return lair, fake_stick


def test_a_rig_given_what_enroll_prints_ignores_the_thiefs_handover_announcement(
        tmp_path: Path, owner: tuple[Path, ManifestSigner],
        capsys: pytest.CaptureFixture[str]) -> None:
    folder, stick = owner
    given = handed_out(enroll(folder, capsys)[1])
    lair, fake_stick = thief_with_stolen_key(tmp_path, folder)
    thief = coordinator(lair, fake_stick.public_key_hex)
    pin = tmp_path / "rig" / "coordinator.pub"
    load_or_pin_coordinator_key(thief, pin, given=given["BNH_COORDINATOR_KEY"],
                                handover_given=given.get("BNH_HANDOVER_KEY"))
    load_or_pin_coordinator_key(thief, pin)  # a later run, nothing extra, same thief
    assert handover_pin_path(pin).read_text().strip() == stick.public_key_hex
    assert "Keeping the pinned one" in capsys.readouterr().out


def test_the_owners_rescue_rotation_reaches_that_rig_and_the_thiefs_does_not(
        tmp_path: Path, owner: tuple[Path, ManifestSigner],
        capsys: pytest.CaptureFixture[str]) -> None:
    folder, stick = owner
    given = handed_out(enroll(folder, capsys)[1])
    lair, fake_stick = thief_with_stolen_key(tmp_path, folder)
    pin = tmp_path / "rig" / "coordinator.pub"
    load_or_pin_coordinator_key(coordinator(lair, fake_stick.public_key_hex), pin,
                                given=given["BNH_COORDINATOR_KEY"],
                                handover_given=given.get("BNH_HANDOVER_KEY"))
    load_or_pin_coordinator_key(coordinator(lair, fake_stick.public_key_hex), pin)

    # The thief moves to a key of their own, signed by the stolen key and their own stick.
    rotate(lair / "coordinator-signing.key", T0 + 5, fake_stick, fake_stick.public_key_hex)
    with pytest.raises(SystemExit, match="not signed by the pinned handover key"):
        load_or_pin_coordinator_key(coordinator(lair, fake_stick.public_key_hex), pin)

    # The owner rotates with the real stick (docs/INCIDENT-RESPONSE.md): the rig follows.
    entry = rotate(folder / "coordinator-signing.key", T0 + 10, stick, stick.public_key_hex)
    trusted = load_or_pin_coordinator_key(coordinator(folder, stick.public_key_hex), pin)
    assert trusted == entry["new_public_key"] == pin.read_text().strip()
