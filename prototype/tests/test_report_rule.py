"""`report-rule-v1` (0.5.114): signed reward reports say which tolerance rule decided each
checked result, and ledger copies keep that rule's name so the report still re-checks.

Why: since 0.5.113 the coordinator writes the rule's name (`[rule=collapse-whitespace-v1]`)
next to every comparison, but only in the private audit trail. A published report said a
result was "confirmed" without saying under which rule, so once the rule changes (it will,
after the RX 470s are measured) nobody outside could tell which results were judged under
the old rule. Now each report entry settled by a comparison carries `agree_rule`, and a
ledger copy keeps exactly that name on each comparison event (nothing else from the detail).

Compatibility: an entry gets `agree_rule` only when the ledger recorded one, so a ledger
from before 0.5.113 gives byte-identical reports (same `report_sha256`). A copy made before
this change has no rule names; `compare` accepts it against a newer copy that names them,
but only when the older copy names none at all, and says the names weren't checked.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import rewards
from app.ledger import DECISION_EVENTS, Ledger, rule_in_detail
from app.ledger_compare import compare_copies
from app.ledger_copy import export_copy
from tests.test_audits import (  # noqa: F401
    T0,
    claim,
    llm_payload,
    make,
    pinned,
    run_llm_job,
    submit,
)
from tests.test_ledger_copy import UNTIL, busy_period, rows, signed_report
from tests.test_rewards import sha_job

pytestmark = pytest.mark.usefixtures("pinned")

WS = "collapse-whitespace-v1"
DECISIONS = ",".join(f"'{e}'" for e in DECISION_EVENTS)


def by_job(report: dict) -> dict[str, dict]:
    return {e["job_id"]: e for e in report["entries"]}


def strip_rules(path: Path) -> None:
    """Make a ledger look like one written before 0.5.113: no rule names anywhere."""
    with closing(sqlite3.connect(path)) as db:
        for r in db.execute(f"SELECT id, detail FROM events WHERE event IN ({DECISIONS})"
                            ).fetchall():
            if r[1] and rule_in_detail(r[1]):
                db.execute("UPDATE events SET detail=? WHERE id=?",
                           (r[1][:r[1].rindex("[rule=")].rstrip() or None, r[0]))
        db.commit()


def old_style_copy(path: Path, until: int) -> None:
    """Make a copy look like one exported before this change: every detail empty and no
    events at or after `until`."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE events SET detail=NULL")
        db.execute("DELETE FROM events WHERE at>=?", (until,))
        db.commit()


# -- the report names the rule -------------------------------------------------------------------

def test_entries_settled_by_a_comparison_name_its_rule(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t += 200
    entries = by_job(rewards.build_report(ledger, 0, UNTIL))
    for name in ("llm", "audit", "tiebreak", "challenge"):
        assert entries[ids[name]]["agree_rule"] == WS, name
    # The exact SHA-256 job was checked by recomputing, not by comparing two answers.
    assert "agree_rule" not in entries[ids["exact"]]
    assert entries[ids["exact"]]["settlement"] == "confirmed"


def test_unchecked_and_pending_results_name_no_rule(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path / "a")
    pending = run_llm_job(client, "wk-a", "The Salty Hoe")  # re-check queued, not run
    entry = by_job(rewards.build_report(ledger, 0, int(clock()) + 1))[pending]
    assert entry["settlement"] == "pending" and "agree_rule" not in entry
    client, clock, ledger = make(tmp_path / "b", audit_rate=0.0)
    unchecked = run_llm_job(client, "wk-a", "The Salty Hoe")  # never picked for a re-check
    entry = by_job(rewards.build_report(ledger, 0, int(clock()) + 1))[unchecked]
    assert entry["settlement"] == "unverified" and "agree_rule" not in entry


def test_a_ledger_from_before_rule_names_gives_the_exact_old_report(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    strip_rules(ledger.path)
    report = rewards.build_report(ledger, 0, UNTIL)
    assert all("agree_rule" not in e for e in report["entries"])
    # Same body as the pre-0.5.114 code built: entries have exactly the old keys.
    assert {frozenset(e) for e in report["entries"]} == {frozenset(
        ("job_id", "worker_id", "task_type", "accepted_at", "reward_points", "settlement",
         "verifier_method", "confidence"))}


def test_the_latest_comparison_names_the_rule(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t += 200
    # The original was first compared with the audit (mismatch), then settled by the
    # tie-breaker. Pretend the tie-breaker ran under a newer rule: the report follows it.
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE events SET detail='confirmed [rule=newer-rule-v9]' WHERE job_id=? "
                   "AND event='tiebreak_majority'", (ids["llm"],))
        db.commit()
    entries = by_job(rewards.build_report(ledger, 0, UNTIL))
    assert entries[ids["llm"]]["agree_rule"] == "newer-rule-v9"
    assert entries[ids["audit"]]["agree_rule"] == WS


# -- ledger copies keep the name, and only the name ------------------------------------------------

def test_signed_report_with_rule_names_rechecks_against_the_copy(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t += 200
    rep = signed_report(client)
    assert by_job(rep)[ids["llm"]]["agree_rule"] == WS
    path = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, path, UNTIL, int(clock.t))
    copy = Ledger(path, read_only=True)
    assert rewards.verify_report(rep, copy, client.app.state.signer.public_key_hex) == []
    assert copy.check_consistency() == []


def test_copy_keeps_only_the_bare_rule_name(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    path = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, path, UNTIL, int(clock.t))
    kept = rows(path, "SELECT event, detail FROM events WHERE detail IS NOT NULL")
    assert kept, "comparison events should keep their rule name"
    for r in kept:
        assert r["event"] in DECISION_EVENTS
        assert r["detail"] == f"[rule={WS}]"  # no job ids, no "(tie-breaker ...)" text
    # Live details had more than the name; none of that extra text reaches the copy.
    live = rows(ledger.path, f"SELECT detail FROM events WHERE event IN ({DECISIONS})")
    assert any("tie-breaker" in (r["detail"] or "") for r in live)
    assert b"tie-breaker" not in path.read_bytes()


def test_copy_keeps_late_comparisons_of_in_period_results_and_nothing_else(
        tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    assert client.post("/v1/jobs", json={"task_type": "llm:generate",
                                         "payload": llm_payload("Late?")}).status_code == 200
    original = claim(client, "wk-a").json()["job_id"]
    submit(client, original, "wk-a", "The Salty Hoe")   # accepted at T0, re-check pending
    clock.t = UNTIL                                     # the period is over
    audit = claim(client, "wk-b").json()["job_id"]
    submit(client, audit, "wk-b", "The  Salty Hoe")     # agrees, decided after UNTIL
    later = sha_job(client, "wk-a")                     # a job of the next period
    clock.t = T0 + 300
    rep = signed_report(client)
    assert by_job(rep)[original]["agree_rule"] == WS
    path = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, path, UNTIL, int(clock.t))
    late = rows(path, "SELECT job_id, event, detail FROM events WHERE at >= ?", (UNTIL,))
    assert late and {r["event"] for r in late} == {"audit_match"}
    assert {r["job_id"] for r in late} == {original, audit} and later not in str(late)
    assert {r["detail"] for r in late} == {f"[rule={WS}]"}
    copy = Ledger(path, read_only=True)
    assert rewards.verify_report(rep, copy, client.app.state.signer.public_key_hex) == []


def test_an_edited_rule_name_in_a_copy_is_caught(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t += 200
    rep = signed_report(client)
    path = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, path, UNTIL, int(clock.t))
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE events SET detail='[rule=byte-exact-v1]' WHERE job_id=? "
                   "AND detail IS NOT NULL", (ids["challenge"],))
        db.commit()
    problems = rewards.verify_report(rep, Ledger(path, untrusted=True, read_only=True))
    assert "ledger gives a different report for this period" in problems
    assert f"entry differs: {ids['challenge']}" in problems


# -- comparing copies across the change --------------------------------------------------------------

def _two_copies(tmp_path: Path):
    client, clock, ledger = make(tmp_path)
    busy_period(client)
    clock.t += 200
    sha_job(client, "wk-a")  # something in the second period
    clock.t += 200
    older, newer = tmp_path / "older.sqlite3", tmp_path / "newer.sqlite3"
    export_copy(ledger.path, older, UNTIL, int(clock.t))
    export_copy(ledger.path, newer, int(clock.t) - 1, int(clock.t))
    return older, newer


def test_compare_two_copies_that_both_name_rules(tmp_path: Path) -> None:
    older, newer = _two_copies(tmp_path)
    result = compare_copies(older, newer)
    assert result["ok"], result["problems"]
    assert result["rule_names_checked"] is True


def test_compare_accepts_an_older_copy_made_before_rule_names(tmp_path: Path) -> None:
    older, newer = _two_copies(tmp_path)
    old_style_copy(older, UNTIL)
    result = compare_copies(older, newer)
    assert result["ok"], result["problems"]
    assert result["rule_names_checked"] is False


def test_compare_catches_a_rule_name_changed_after_the_fact(tmp_path: Path) -> None:
    older, newer = _two_copies(tmp_path)
    with closing(sqlite3.connect(newer)) as db:
        db.execute("UPDATE events SET detail='[rule=byte-exact-v1]' "
                   "WHERE detail IS NOT NULL")
        db.commit()
    result = compare_copies(older, newer)
    assert not result["ok"]
    assert any("changed: detail" in p for p in result["problems"])
    assert any("reward report" in p for p in result["problems"])


def test_an_old_style_copy_cant_hide_a_changed_number(tmp_path: Path) -> None:
    """The leniency only forgives rule names the older copy never had, nothing else."""
    older, newer = _two_copies(tmp_path)
    old_style_copy(older, UNTIL)
    with closing(sqlite3.connect(newer)) as db:
        db.execute("UPDATE submissions SET reward_points=reward_points+1 "
                   "WHERE rowid=(SELECT MIN(rowid) FROM submissions)")
        db.commit()
    result = compare_copies(older, newer)
    assert not result["ok"]
    assert any("reward report" in p for p in result["problems"])


def test_an_older_copy_that_names_rules_gets_no_leniency(tmp_path: Path) -> None:
    older, newer = _two_copies(tmp_path)
    # The newer copy drops one rule name the older copy had.
    with closing(sqlite3.connect(newer)) as db:
        db.execute("UPDATE events SET detail=NULL WHERE id=(SELECT MIN(id) FROM events "
                   "WHERE detail IS NOT NULL)")
        db.commit()
    result = compare_copies(older, newer)
    assert not result["ok"]
    assert result["rule_names_checked"] is True


def test_an_old_style_copy_only_forgives_a_bare_rule_name(tmp_path: Path) -> None:
    older, newer = _two_copies(tmp_path)
    old_style_copy(older, UNTIL)
    with closing(sqlite3.connect(newer)) as db:
        db.execute("UPDATE events SET detail='outvoted, really [rule=" + WS + "]' WHERE id="
                   "(SELECT MIN(id) FROM events WHERE detail IS NOT NULL)")
        db.commit()
    result = compare_copies(older, newer)
    assert not result["ok"]
    assert any("changed: detail" in p for p in result["problems"])
