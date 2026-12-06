"""Threat model #1: trust is earned again after a long gap (`audit-tier-v2`, 0.5.117).

`audit-tier-v1` counted a rig's independently checked results over its whole life. A rig
that passed five checks once stayed `established` (re-checked at the low base rate) forever,
even after months of silence, a new owner, a stolen key or a swapped model file. Since
`audit-tier-v2`, only checks on results accepted in the last `AUDIT_TRUST_DAYS` (default 30)
count towards leaving `new`. Strikes still count for life (it is not forgiving), and
`AUDIT_TRUST_DAYS=0` gives back `audit-tier-v1` exactly, name included.

Like `audit-tier-v1`, this changes how often a rig is checked, never its points, and the
tier stays operator-only.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import audit_policy, settings_names
from app.config import Settings, get_settings
from app.ledger import Ledger
from app.main import create_app
from tests.auth_helpers import WorkerClient, enroll
from tests.test_aimed_tests import aim, take_test
from tests.test_audit_policy import FixedDrawRng
from tests.test_audits import (
    OP,
    Clock,
    audit_status,
    pinned,  # noqa: F401  (pytest fixture)
    run_llm_job,
)

DAY = 86_400


def make(tmp_path: Path, draw: float = 0.4, trust_days: int | None = None):
    """Three rigs; one passed check makes a rig established (new_until=1). draw 0.4 is
    re-checked at the `new` rate (0.5) and not at the base rate (0.25)."""
    extra = {} if trust_days is None else {"audit_trust_days": trust_days}
    settings = Settings(database_path=tmp_path / "db.sqlite3", lease_seconds=30,
                        max_attempts=2, operator_token=OP["X-Operator-Token"],
                        audit_rate=0.25, audit_rate_new=0.5, audit_rate_suspect=1.0,
                        audit_new_until=1, rate_limit_per_minute=0, **extra)
    clock = Clock()
    app = create_app(settings, clock=clock, rng=FixedDrawRng(draw))
    client = WorkerClient(app)
    for w in ("wk-a", "wk-b", "wk-c"):
        enroll(client, w)
    return client, clock, app.state.ledger


def trust(client: WorkerClient, worker: str) -> dict:
    r = client.get(f"/v1/workers/{worker}/trust", headers=OP)
    assert r.status_code == 200, r.text
    return r.json()


def seen(client: WorkerClient, *workers: str) -> None:
    """Each rig asks for work (and gets none), so it counts as active again."""
    for w in workers:
        client.post("/v1/jobs/next", params={"worker_id": w})


# -- the rule itself ----------------------------------------------------------------------
def rule_settings(**over: int) -> SimpleNamespace:
    return SimpleNamespace(**({"audit_rate": 0.25, "audit_rate_new": 0.5,
                               "audit_rate_suspect": 1.0, "audit_new_until": 5,
                               "audit_trust_days": 30} | over))


def test_recent_checks_decide_when_the_ledger_counted_them() -> None:
    s = rule_settings()
    old_record = {"checks_passed": 9, "strikes": 0, "checks_passed_recent": 0}
    d = audit_policy.decide_for(old_record, s)
    assert (d.tier, d.rate, d.checks_passed) == ("new", 0.5, 0)
    assert audit_policy.decide_for(old_record | {"checks_passed_recent": 5}, s).tier == \
        "established"
    # No recent count (AUDIT_TRUST_DAYS=0, or an older caller): lifetime, as in v1.
    assert audit_policy.decide_for({"checks_passed": 9, "strikes": 0}, s).tier == "established"
    # Strikes still count for life: old good checks never outweigh one.
    struck = {"checks_passed": 9, "strikes": 1, "checks_passed_recent": 9}
    assert audit_policy.decide_for(struck, s).tier == "suspect"


def test_policy_name_follows_the_window() -> None:
    assert audit_policy.policy_version(rule_settings()) == "audit-tier-v2"
    assert audit_policy.policy_version(rule_settings(audit_trust_days=0)) == "audit-tier-v1"
    described = audit_policy.describe(rule_settings(audit_trust_days=12))
    assert described["version"] == "audit-tier-v2"
    assert described["checks_counted_for_days"] == 12
    described = audit_policy.describe(rule_settings(audit_trust_days=0))
    assert described["version"] == "audit-tier-v1"
    assert described["checks_counted_for_days"] is None


def test_setting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    assert get_settings().audit_trust_days == 30
    monkeypatch.setenv("AUDIT_TRUST_DAYS", "0")
    assert get_settings().audit_trust_days == 0
    monkeypatch.setenv("AUDIT_TRUST_DAYS", "3650")
    assert get_settings().audit_trust_days == 3650
    for bad in ("-1", "3651", "lots", "1.5"):
        monkeypatch.setenv("AUDIT_TRUST_DAYS", bad)
        with pytest.raises(ValueError, match="AUDIT_TRUST_DAYS"):
            get_settings()
    # A known name, so a typo of it is caught (`settings-names-v1`).
    assert "AUDIT_TRUST_DAYS" in settings_names.COORDINATOR_SETTINGS


# -- the ledger's count -------------------------------------------------------------------
def confirmed_rows(path: Path, rows: list[tuple[str, str, int]]) -> Ledger:
    """A ledger with hand-written accepted results: (worker, audit_status, accepted_at)."""
    ledger = Ledger(path, trust_window_seconds=30 * DAY)
    with closing(sqlite3.connect(path)) as db, db:
        for i, (worker, status, at) in enumerate(rows):
            db.execute("INSERT OR IGNORE INTO workers (worker_id, capabilities, registered_at) "
                       "VALUES (?, '[\"demo:sha256\"]', 1)", (worker,))
            db.execute("INSERT INTO jobs (job_id, task_type, payload, payload_hash, "
                       "reward_points, signature, status, max_attempts, created_at, "
                       "updated_at, expires_at) VALUES (?, 'demo:sha256', '{}', 'h', 1, 's', "
                       "'accepted', 1, ?, ?, ?)", (f"j{i}", at, at, at + 300))
            db.execute("INSERT INTO submissions (job_id, worker_id, result_hash, "
                       "reward_points, accepted_at, audit_status) VALUES (?, ?, 'h', 1, ?, ?)",
                       (f"j{i}", worker, at, status))
    return ledger


def test_ledger_counts_checks_inside_the_window_only(tmp_path: Path) -> None:
    now = 100 * DAY
    ledger = confirmed_rows(tmp_path / "db.sqlite3", [
        ("wk-a", "confirmed", now - 30 * DAY),       # exactly on the edge: counts
        ("wk-a", "confirmed", now - 30 * DAY - 1),   # one second older: doesn't
        ("wk-a", "passed-challenge", now - 5),
        ("wk-a", "outvoted", now - 90 * DAY),        # a strike, however old
        ("wk-a", "unaudited", now),                  # never checked: never counts
    ])
    assert ledger.audit_history("wk-a", now=now) == {
        "checks_passed": 3, "strikes": 1, "checks_passed_recent": 2}
    # Without `now`, the ledger's own newest time is the reference.
    assert ledger.audit_history("wk-a")["checks_passed_recent"] == 2
    assert ledger.audit_history(now=now + 40 * DAY)["wk-a"]["checks_passed_recent"] == 0
    assert ledger.audit_history("nobody", now=now) == {
        "checks_passed": 0, "strikes": 0, "checks_passed_recent": 0}


def test_no_window_keeps_the_v1_shape(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite3"
    confirmed_rows(path, [("wk-a", "confirmed", 10)])
    ledger = Ledger(path)  # trust_window_seconds=0: lifetime counts, as before
    assert ledger.audit_history("wk-a") == {"checks_passed": 1, "strikes": 0}
    assert ledger.audit_history() == {"wk-a": {"checks_passed": 1, "strikes": 0}}
    with pytest.raises(ValueError):
        Ledger(path, trust_window_seconds=-1)


# -- through the coordinator --------------------------------------------------------------
@pytest.mark.usefixtures("pinned")
def test_a_rig_back_after_a_long_gap_is_new_again(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    take_test(client, "wk-a")  # passes one hidden test: established
    t = trust(client, "wk-a")
    assert (t["audit_tier"], t["checks_passed"], t["checks_passed_recent"]) == \
        ("established", 1, 1)
    assert t["audit_policy"] == "audit-tier-v2" and t["checks_counted_for_days"] == 30
    assert "tier_note" not in t and "evidence" in t["note"]
    # 31 days of silence: that check is too old to count.
    clock.t += 31 * DAY
    seen(client, "wk-a", "wk-b", "wk-c")
    t = trust(client, "wk-a")
    assert (t["audit_tier"], t["audit_rate"], t["checks_passed"], t["checks_passed_recent"]) \
        == ("new", 0.5, 1, 0)
    assert "30 days" in t["tier_note"]
    # Its next result is re-checked at the `new` rate again.
    back = run_llm_job(client, "wk-a", "The Salty Hoe")
    assert audit_status(ledger, back) == "pending"
    assert ledger.check_consistency() == []


@pytest.mark.usefixtures("pinned")
def test_a_rig_with_recent_checks_stays_established(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    take_test(client, "wk-a")
    clock.t += 29 * DAY
    seen(client, "wk-a", "wk-b", "wk-c")
    assert trust(client, "wk-a")["audit_tier"] == "established"
    steady = run_llm_job(client, "wk-a", "The Salty Hoe")
    assert audit_status(ledger, steady) == "unaudited"  # base rate: draw 0.4 > 0.25


@pytest.mark.usefixtures("pinned")
def test_zero_days_is_exactly_v1(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, trust_days=0)
    take_test(client, "wk-a")
    clock.t += 400 * DAY
    seen(client, "wk-a", "wk-b", "wk-c")
    t = trust(client, "wk-a")
    assert (t["audit_tier"], t["checks_passed"]) == ("established", 1)
    assert t["audit_policy"] == "audit-tier-v1"
    assert "checks_passed_recent" not in t and t["checks_counted_for_days"] is None
    assert ledger.audit_history("wk-a") == {"checks_passed": 1, "strikes": 0}
    old_rule = run_llm_job(client, "wk-a", "The Salty Hoe")
    assert audit_status(ledger, old_rule) == "unaudited"


@pytest.mark.usefixtures("pinned")
def test_tier_aimed_tests_follow_the_window(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, draw=0.999)
    take_test(client, "wk-a")
    clock.t += 31 * DAY
    seen(client, "wk-a", "wk-b", "wk-c")
    # Nobody is established any more, so a test aimed at that tier waits for one...
    waiting = aim(client, prompt="Aimed ship.", target_tier="established").json()
    assert waiting["assigned_worker"] is None
    # ...and a test aimed at new rigs may now reach wk-a again.
    picked = {aim(client, prompt=f"Ship {i}.", target_tier="new").json()["assigned_worker"]
              for i in range(3)}
    assert "wk-a" in picked


@pytest.mark.usefixtures("pinned")
def test_the_operator_sees_the_window_and_rigs_never_do(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    policy = client.get("/v1/audits", headers=OP).json()["audit_policy"]
    assert policy["version"] == "audit-tier-v2" and policy["checks_counted_for_days"] == 30
    take_test(client, "wk-a")
    clock.t += 31 * DAY
    seen(client, "wk-a", "wk-b", "wk-c")
    job = run_llm_job(client, "wk-a", "The Salty Hoe")
    public = json.dumps([client.get(f"/v1/jobs/{job}").json(),
                         client.get("/v1/ledger").json(), client.get("/health").json()])
    for word in ("tier", "trust_days", "checks_passed", "audit-tier"):
        assert word not in public
