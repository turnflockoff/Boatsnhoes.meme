"""`live-rule-v1` (0.5.115): the ledger reply names the tolerance rules in force, the
operator's live view names the rule behind each checked result, and the public view
deliberately does not.

Why: since 0.5.114 signed reward reports say which rule ("do two answers agree?") judged
each result, but `GET /v1/ledger` said nothing about rules at all, so nobody reading the
live ledger could tell which rule was in force today, and the operator had to dig through
the private audit trail to see which rule judged a given row.

Why the public view does NOT get a per-row rule name: in the public live view a result a
re-check *disagreed* with (held) and a result that was *never checked* (unverified) look
exactly the same: `schema-check`, `schema-only`. That is on purpose, so a rig can't watch
the live ledger to learn which of its results were disputed or were hidden tests. A rule
name only appears on rows that were compared, so adding it per row would split those two
apart again. Reports show settlement per row anyway, but only once a period is published.
The test `test_held_and_unchecked_look_the_same_in_public` replays that.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import rewards, tasks
from tests.auth_helpers import OP
from tests.test_audits import (  # noqa: F401
    make,
    pinned,
    run_llm_job,
)
from tests.test_ledger_copy import UNTIL, busy_period
from tests.test_public_delay import DELAY
from tests.test_public_delay import make as make_delayed
from tests.test_report_rule import strip_rules

pytestmark = pytest.mark.usefixtures("pinned")

WS = "collapse-whitespace-v1"
IN_FORCE = {"demo:sha256": "byte-exact-v1", "llm:generate": WS}
OLD_ENTRY_KEYS = frozenset(("job_id", "worker_id", "result_hash", "reward_points",
                            "accepted_at", "verifier_method", "confidence",
                            "settlement_visible"))


def operator(client, **params) -> dict:
    r = client.get("/v1/ledger", headers=OP, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def public(client, **params) -> dict:
    r = client.get("/v1/ledger", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def by_job(entries: list[dict]) -> dict[str, dict]:
    return {e["job_id"]: e for e in entries}


# -- rules in force --------------------------------------------------------------------------------

@pytest.mark.parametrize("view", [operator, public])
def test_both_views_name_the_rules_in_force(tmp_path: Path, view) -> None:
    client, _, _ = make(tmp_path)
    body = view(client)
    assert body["agree_rules"] == IN_FORCE
    assert all(name in tasks.AGREE_RULES for name in body["agree_rules"].values())


def test_rules_in_force_follow_the_tasks(tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Read from the task list on every reply, never copied: a build that changes a task's
    rule changes what the ledger says."""
    monkeypatch.setitem(tasks.AGREE_RULES, "casefold-test-v1", lambda a, b: a.lower() == b.lower())
    monkeypatch.setattr(tasks.LlmGenerateTask, "agree_rule", "casefold-test-v1")
    client, _, _ = make(tmp_path)
    assert public(client)["agree_rules"]["llm:generate"] == "casefold-test-v1"
    assert tasks.agree_rules_in_force() == {**IN_FORCE, "llm:generate": "casefold-test-v1"}


def test_rules_in_force_cover_every_task_and_only_known_rules() -> None:
    rules = tasks.agree_rules_in_force()
    assert rules.keys() == tasks.EXECUTORS.keys()
    assert list(rules) == sorted(rules)
    assert set(rules.values()) <= tasks.AGREE_RULES.keys()


def test_public_rules_say_rule_names_are_withheld(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    run_llm_job(client, "wk-a", "The Salty Hoe")
    body = public(client)
    assert "live-rule-v1" in body["public_rules"]
    assert body["hidden_fields"] == ["result_hash", "agree_rule"]
    live = operator(client)
    assert live["hidden_fields"] == [] and live["public_rules"] == []


# -- the operator sees the rule per row ------------------------------------------------------------

def test_operator_rows_name_the_rule_like_the_signed_report(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t += 200
    rows = by_job(operator(client)["entries"])
    report = by_job(rewards.build_report(ledger, 0, UNTIL)["entries"])
    for name in ("llm", "audit", "tiebreak", "challenge"):
        assert rows[ids[name]]["agree_rule"] == WS, name
    # The exact job was recomputed, never compared: no key at all (absent, not null).
    assert "agree_rule" not in rows[ids["exact"]]
    for job_id, row in rows.items():
        assert row.get("agree_rule") == report[job_id].get("agree_rule"), job_id


def test_operator_rows_never_compared_name_no_rule(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path / "a")
    pending = run_llm_job(client, "wk-a", "The Salty Hoe")  # re-check queued, not run
    assert "agree_rule" not in by_job(operator(client)["entries"])[pending]
    client, _, _ = make(tmp_path / "b", audit_rate=0.0)
    unchecked = run_llm_job(client, "wk-a", "The Salty Hoe")  # never picked for a re-check
    assert "agree_rule" not in by_job(operator(client)["entries"])[unchecked]


def test_later_events_that_compare_nothing_keep_the_rule(tmp_path: Path) -> None:
    """Only comparison events count: a later private note on the same job (here one that
    even looks like a rule tail) neither hides nor changes the rule."""
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    with closing(sqlite3.connect(ledger.path)) as db:
        for job in (ids["llm"], ids["challenge"]):
            db.execute("INSERT INTO events (job_id, worker_id, event, detail, at) "
                       "VALUES (?, NULL, 'audit_assignment_expired', ?, ?)",
                       (job, "note [rule=not-a-comparison-v1]", int(clock.t) + 5))
            db.execute("INSERT INTO events (job_id, worker_id, event, detail, at) "
                       "VALUES (?, NULL, 'job_leased', NULL, ?)", (job, int(clock.t) + 6))
        db.commit()
    rows = by_job(operator(client)["entries"])
    assert rows[ids["llm"]]["agree_rule"] == WS
    assert rows[ids["challenge"]]["agree_rule"] == WS


def test_operator_rows_follow_the_latest_comparison(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    ids = busy_period(client)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE events SET detail='confirmed [rule=newer-rule-v9]' WHERE job_id=? "
                   "AND event='tiebreak_majority'", (ids["llm"],))
        db.commit()
    rows = by_job(operator(client)["entries"])
    assert rows[ids["llm"]]["agree_rule"] == "newer-rule-v9"
    assert rows[ids["audit"]]["agree_rule"] == WS


def test_operator_rows_keep_the_rule_on_every_page_and_order(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    ids = busy_period(client)
    whole = by_job(operator(client)["entries"])
    for order in ("oldest", "newest"):
        seen, after = {}, None
        while True:
            params = {"limit": 1, "order": order} | ({"after": after} if after else {})
            body = operator(client, **params)
            seen |= by_job(body["entries"])
            after = body["next_after"]
            if not after:
                break
        assert seen == whole, order
    assert whole[ids["llm"]]["agree_rule"] == WS


def test_a_ledger_from_before_rule_names_gives_the_old_rows(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    busy_period(client)
    strip_rules(ledger.path)
    assert {frozenset(e) for e in operator(client)["entries"]} == {OLD_ENTRY_KEYS}


# -- the public view does not ----------------------------------------------------------------------

def test_held_and_unchecked_look_the_same_in_public(tmp_path: Path) -> None:
    """The reason per-row names stay private. A disputed (held) result and a never-checked
    one show the same public fields; only the operator's rule name tells them apart."""
    client, clock, _ = make(tmp_path / "a")
    ids = busy_period(client)
    clock.t += 200
    held = by_job(public(client)["entries"])[ids["audit"]]
    held_live = by_job(operator(client)["entries"])[ids["audit"]]
    client, clock, _ = make(tmp_path / "b", audit_rate=0.0)
    unchecked_id = run_llm_job(client, "wk-a", "The Salty Hoe")
    clock.t += 200
    unchecked = by_job(public(client)["entries"])[unchecked_id]
    unchecked_live = by_job(operator(client)["entries"])[unchecked_id]
    same = ("verifier_method", "confidence", "settlement_visible")
    assert [held[k] for k in same] == [unchecked[k] for k in same] == [
        "schema-check", "schema-only", True]
    assert held.keys() == unchecked.keys()
    # What a public row name would have given away:
    assert held_live["agree_rule"] == WS and "agree_rule" not in unchecked_live


def test_public_rows_never_name_a_rule(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    busy_period(client)
    for _ in range(2):
        body = public(client)
        assert body["entries"]
        assert {frozenset(e) for e in body["entries"]} == {OLD_ENTRY_KEYS - {"result_hash"}}
        clock.t += 10_000


def test_public_rows_never_name_a_rule_with_the_delay_on(tmp_path: Path) -> None:
    client, clock, _ = make_delayed(tmp_path)
    busy_period(client)
    for step in (0, DELAY + 1):
        clock.t += step
        for order in ("oldest", "newest"):
            entries = public(client, order=order)["entries"]
            assert entries and all("agree_rule" not in e for e in entries)
    text = client.get("/v1/ledger").text
    assert "[rule=" not in text and f'"agree_rule":"{WS}"' not in text
