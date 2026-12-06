"""`reports-key-v1`: the public logbook knows when each coordinator key was retired.

A key rotation exists because an old key may have been stolen. Before this rule the logbook
had no idea a rotation had happened: `check` was told to trust "the old and the new key",
so either key could sign any period. Someone holding the old (stolen) key could sign a
made-up period that ends long after the key was handed over, build a matching ledger copy
on top of the public one, and every check passed.

Now the coordinator's public handover history can be published next to the reports
(`publish_report keys`, `reports/key-history.json`). With it:
  * a period whose signing key was handed over before the period ended is refused by `add`
    and flagged by `check` (a retired key can't have signed it: `sign_report` only signs
    after `until`, and the old private key is deleted at the handover);
  * every signer must be one of the keys in the history;
  * a reader trusts only the current key; older keys are trusted through the signed chain;
  * the published history can only be extended, never rewritten.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import publish_report as pub
from app import rewards
from app.key_rotation import HISTORY_FORMAT, ROTATION_PURPOSE
from app.signing import ManifestSigner
from tests.test_audits import T0, pinned  # noqa: F401  (pytest fixture)
from tests.test_ledger_copy import UNTIL
from tests.test_publish_report import LATER, UNTIL2, add, two_periods

ROTATED = T0 + 300  # after period 1 ends (UNTIL), before period 2 ends (UNTIL2)


def new_signer() -> ManifestSigner:
    return ManifestSigner(Ed25519PrivateKey.generate())


def handover(old: ManifestSigner, new: ManifestSigner, seq: int, at: int) -> dict:
    """One entry exactly as `key_rotation.rotate` writes it (signed by both keys)."""
    st = {"purpose": ROTATION_PURPOSE, "sequence": seq, "old_public_key": old.public_key_hex,
          "new_public_key": new.public_key_hex, "rotated_at": at}
    return st | {"old_fingerprint": old.fingerprint, "new_fingerprint": new.fingerprint,
                 "signatures": {"old": old.sign(st), "new": new.sign(st)}}


def history_file(path: Path, rotations: list[dict]) -> Path:
    """The coordinator's own `<key>.history.json` format."""
    path.write_text(json.dumps({"format": HISTORY_FORMAT, "rotations": rotations}, indent=2))
    return path


def resign(report_path: Path, signer: ManifestSigner, out: Path) -> Path:
    report = json.loads(report_path.read_text())
    body = {k: v for k, v in report.items() if k != "signature"}
    out.write_text(json.dumps(rewards.sign_report(body, signer, LATER)))
    return out


def rotated(tmp_path: Path) -> dict:
    """Two periods; the coordinator key K0 (which signed both reports) is handed over to K1
    at ROTATED, i.e. before period 2 ended. Period 2's K0 signature is what a thief holding
    the old key could make."""
    s = two_periods(tmp_path)
    s["k0"] = s["client"].app.state.signer
    s["k1"] = new_signer()
    s["rotations"] = [handover(s["k0"], s["k1"], 1, ROTATED)]
    s["history"] = history_file(tmp_path / "coordinator-signing.key.history.json",
                                s["rotations"])
    return s


@pytest.mark.usefixtures("pinned")
def test_a_retired_key_cant_publish_a_period_that_ended_after_its_handover(
        tmp_path: Path) -> None:
    s = rotated(tmp_path)
    add(s, 1)
    pub.publish_keys(s["history"], s["dir"])
    with pytest.raises(pub.PublishError, match="handed over"):
        add(s, 2)  # signed by K0 for a period ending after K0 was retired
    assert [p["id"] for p in pub.load_index(s["dir"])["periods"]] == [
        pub.period_id(0, UNTIL)]


@pytest.mark.usefixtures("pinned")
def test_check_flags_a_late_signature_already_in_the_folder(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    add(s, 1)
    add(s, 2)  # published before the history was (or by code that ignored it)
    history_file(s["dir"] / "key-history.json", s["rotations"])
    # The old advice "after a rotation, trust both keys" let this through.
    problems = pub.check_folder(s["dir"], [s["k0"].public_key_hex, s["k1"].public_key_hex])
    assert any("handed over" in p and pub.period_id(UNTIL, UNTIL2) in p for p in problems)
    assert not any(pub.period_id(0, UNTIL) + ":" in p for p in problems)  # period 1 is fine
    # CI runs `check` with no key at all: it must still catch it.
    assert any("handed over" in p for p in pub.check_folder(s["dir"]))


@pytest.mark.usefixtures("pinned")
def test_publishing_history_that_exposes_a_late_signature_is_refused(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    add(s, 1)
    add(s, 2)
    with pytest.raises(pub.PublishError, match="incident"):
        pub.publish_keys(s["history"], s["dir"])
    assert not (s["dir"] / "key-history.json").exists()


@pytest.mark.usefixtures("pinned")
def test_old_periods_are_trusted_through_the_chain_from_the_current_key(
        tmp_path: Path) -> None:
    s = rotated(tmp_path)
    k0, k1 = s["k0"].public_key_hex, s["k1"].public_key_hex
    pub.publish_keys(s["history"], s["dir"])
    # Period 1 ended before the handover: its K0 signature is genuine, and it may be
    # published after the rotation with only the current key given.
    first = add(s, 1, key=k1)
    assert first["signed_by"]["public_key"] == k0
    # Period 2 signed by the new key.
    resign(s["r2"], s["k1"], s["r2"])
    second = add(s, 2, key=k1)
    assert second["signed_by"]["public_key"] == k1
    assert pub.check_folder(s["dir"], k1) == []
    assert pub.check_folder(s["dir"]) == []
    # Trust never runs forward: trusting only the old key doesn't vouch for the new one.
    problems = pub.check_folder(s["dir"], k0)
    assert len(problems) == 1 and "not a key you trust" in problems[0]
    assert pub.period_id(UNTIL, UNTIL2) in problems[0]


@pytest.mark.usefixtures("pinned")
def test_without_history_only_the_given_key_counts(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    with pytest.raises(pub.PublishError, match="different key"):
        add(s, 1, key=s["k1"].public_key_hex)
    assert not s["dir"].exists()


@pytest.mark.usefixtures("pinned")
def test_a_signer_outside_the_history_is_flagged(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    stranger = new_signer()
    resign(s["r1"], stranger, s["r1"])
    add(s, 1, key=stranger.public_key_hex)
    history_file(s["dir"] / "key-history.json", s["rotations"])
    problems = pub.check_folder(s["dir"])
    assert any("isn't one of the coordinator keys" in p for p in problems)
    with pytest.raises(pub.PublishError, match="coordinator keys"):
        resign(s["r2"], stranger, s["r2"])
        add(s, 2, key=stranger.public_key_hex)


@pytest.mark.usefixtures("pinned")
def test_published_key_history_is_only_ever_extended(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    d = s["dir"]
    with pytest.raises(pub.PublishError, match="no handovers"):
        pub.publish_keys(history_file(tmp_path / "empty.json", []), d)
    assert pub.publish_keys(s["history"], d)["added"] == 1
    published = (d / "key-history.json").read_bytes()
    assert json.loads(published) == {"format": HISTORY_FORMAT, "rotations": s["rotations"]}
    assert pub.publish_keys(s["history"], d)["added"] == 0  # same history: nothing to do
    # A rewritten first handover (here: a later rotation time) is refused.
    k2 = new_signer()
    rewritten = [handover(s["k0"], s["k1"], 1, ROTATED + 1000)]
    with pytest.raises(pub.PublishError, match="only ever extended"):
        pub.publish_keys(history_file(tmp_path / "rewritten.json", rewritten), d)
    # A second handover appended is fine.
    longer = s["rotations"] + [handover(s["k1"], k2, 2, ROTATED + 50)]
    assert pub.publish_keys(history_file(tmp_path / "longer.json", longer), d)["added"] == 1
    assert json.loads((d / "key-history.json").read_text())["rotations"] == longer
    # Shorter than what's published is a rewrite too.
    with pytest.raises(pub.PublishError, match="only ever extended"):
        pub.publish_keys(s["history"], d)


@pytest.mark.usefixtures("pinned")
def test_forged_or_malformed_histories_are_refused(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    d = s["dir"]
    forged = json.loads(json.dumps(s["rotations"]))
    forged[0]["rotated_at"] = ROTATED + 10_000  # moves the handover later, unsigned
    bad_type = json.loads(json.dumps(s["rotations"]))
    bad_type[0]["sequence"] = True
    cases = {
        "forged.json": {"format": HISTORY_FORMAT, "rotations": forged},
        "type.json": {"format": HISTORY_FORMAT, "rotations": bad_type},
        "format.json": {"format": "something-else", "rotations": s["rotations"]},
        "extra.json": {"format": HISTORY_FORMAT, "rotations": s["rotations"], "x": 1},
        "list.json": s["rotations"],
    }
    for name, data in cases.items():
        path = tmp_path / name
        path.write_text(json.dumps(data))
        with pytest.raises(pub.PublishError):
            pub.publish_keys(path, d)
    (tmp_path / "dup.json").write_text('{"format": "x", "format": "%s", "rotations": []}'
                                       % HISTORY_FORMAT)
    with pytest.raises(pub.PublishError):
        pub.publish_keys(tmp_path / "dup.json", d)
    assert not (d / "key-history.json").exists()
    # A damaged history already in the folder: check says so, add refuses.
    add(s, 1)
    (d / "key-history.json").write_text(json.dumps(cases["forged.json"]))
    assert any("key-history.json" in p for p in pub.check_folder(d))
    with pytest.raises(pub.PublishError, match="key-history.json"):
        add(s, 2)


@pytest.mark.usefixtures("pinned")
def test_cli_publishes_keys_and_warns_about_trusting_several_keys(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    s = rotated(tmp_path)
    monkeypatch.setattr(pub.time, "time", lambda: float(LATER))
    d = str(s["dir"])
    k0, k1 = s["k0"].public_key_hex, s["k1"].public_key_hex
    assert pub.main(["add", str(s["r1"]), str(s["c1"]), "--dir", d, "--public-key", k0]) == 0
    capsys.readouterr()
    assert pub.main(["check", "--dir", d, "--public-key", k0, "--public-key", k1]) == 0
    assert "key-history.json" in capsys.readouterr().out  # the warning
    assert pub.main(["keys", str(s["history"]), "--dir", d]) == 0
    out = capsys.readouterr().out
    assert "1 new handover" in out and "--public-key" in out
    assert pub.main(["check", "--dir", d, "--public-key", k1]) == 0
    assert "key-history.json" not in capsys.readouterr().out
    assert pub.main(["add", str(s["r2"]), str(s["c2"]), "--dir", d, "--public-key", k1]) == 2
    assert "handed over" in capsys.readouterr().err
    assert pub.main(["keys", str(tmp_path / "missing.json"), "--dir", d]) == 2


@pytest.mark.usefixtures("pinned")
def test_a_period_ending_on_the_handover_second_is_fine(tmp_path: Path) -> None:
    s = rotated(tmp_path)
    # Rotated exactly when period 2 ended: K0 could still sign it (sign at `until`, rotate).
    s["rotations"] = [handover(s["k0"], s["k1"], 1, UNTIL2)]
    history_file(s["history"], s["rotations"])
    pub.publish_keys(s["history"], s["dir"])
    add(s, 1, key=s["k1"].public_key_hex)
    add(s, 2, key=s["k1"].public_key_hex)
    assert pub.check_folder(s["dir"], s["k1"].public_key_hex) == []


@pytest.mark.usefixtures("pinned")
def test_a_signed_history_with_a_non_number_time_is_refused_not_a_crash(
        tmp_path: Path) -> None:
    s = rotated(tmp_path)
    st = {"purpose": ROTATION_PURPOSE, "sequence": 1, "old_public_key": s["k0"].public_key_hex,
          "new_public_key": s["k1"].public_key_hex, "rotated_at": str(ROTATED)}
    odd = [st | {"signatures": {"old": s["k0"].sign(st), "new": s["k1"].sign(st)}}]
    with pytest.raises(pub.PublishError, match="malformed"):
        pub.publish_keys(history_file(tmp_path / "odd.json", odd), s["dir"])
    add(s, 1)
    history_file(s["dir"] / "key-history.json", odd)
    assert any("malformed" in p for p in pub.check_folder(s["dir"]))
