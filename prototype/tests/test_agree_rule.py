"""`agree-rule-v1` (0.5.113): every tolerance rule has a name, the coordinator writes that name
next to every comparison it makes, and the review queue flags held cases that were judged
under a rule that has since changed.

Why: the rule that decides whether two AI answers agree ("equal after collapsing
whitespace") is a guess until `app.repeat_check` has measured the real cards, so it is
expected to change. Before this, nothing recorded which rule judged a dispute, a
tie-breaker or a hidden test. After a change, the review queue re-ran today's rule over old
answers, so a case could read "disputed" while showing both answers as agreeing, with
nothing to say why. Now each case says which rule judged it, today's rule, and (when they
differ) who agreed with whom under each.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import review, tasks
from app.ledger import DECISION_EVENTS, rule_in_detail, rule_note
from app.ledger_copy import export_copy
from tests.test_audits import (  # noqa: F401
    OP,
    claim,
    llm_payload,
    make,
    make_dispute,
    pinned,
    run_llm_job,
    sha,
    submit,
)

pytestmark = pytest.mark.usefixtures("pinned")

WS = "collapse-whitespace-v1"


def decision_details(ledger, job_id: str) -> dict[str, list[str | None]]:
    out: dict[str, list[str | None]] = {}
    for e in ledger.events(job_id):
        if e["event"] in DECISION_EVENTS:
            out.setdefault(e["event"], []).append(e["detail"])
    return out


def only_case(client) -> dict:
    r = client.get("/v1/operator/review", headers=OP)
    assert r.status_code == 200, r.text
    (case,) = r.json()["cases"]
    return case


def roles(case: dict) -> dict[str, dict]:
    return {a["role"]: a for a in case["answers"]}


def health(client) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def casefold_rule(monkeypatch: pytest.MonkeyPatch, name: str = "casefold-test-v1") -> str:
    """Pretend a later build loosened the AI rule to ignore letter case too."""
    monkeypatch.setitem(tasks.AGREE_RULES, name,
                        lambda a, b: " ".join(a.split()).casefold()
                        == " ".join(b.split()).casefold())
    monkeypatch.setattr(tasks.LlmGenerateTask, "agree_rule", name)
    return name


# -- the rules themselves ----------------------------------------------------------------------

def test_every_task_names_a_known_rule_and_uses_it() -> None:
    assert tasks.get("demo:sha256").agree_rule == "byte-exact-v1"
    assert tasks.get("llm:generate").agree_rule == WS
    pairs = [("a", "a"), ("a", "b"), ("The  Salty\nHoe ", "The Salty Hoe"),
             ("The Salty Hoe", "The salty hoe"), ("", " ")]
    for executor in tasks.EXECUTORS.values():
        assert executor.agree_rule in tasks.AGREE_RULES
        assert executor.agree_rule in tasks.AGREE_RULE_TEXT
        rule = tasks.AGREE_RULES[executor.agree_rule]
        for a, b in pairs:
            assert executor.results_agree(a, b) == rule(a, b)


# A rule's name must always mean the same comparison. If one of these fails, the rule was
# edited in place: give the new behaviour a new name (e.g. collapse-whitespace-v2) instead,
# so comparisons recorded under the old name can still be re-run exactly.
FROZEN = [
    ("The Salty Hoe", "The Salty Hoe", True, True),
    ("The  Salty\nHoe ", "The Salty Hoe", False, True),
    ("\tThe Salty Hoe\r\n", "The Salty Hoe", False, True),
    ("The Salty Hoe", "The salty hoe", False, False),
    ("The Salty Hoe.", "The Salty Hoe", False, False),
    ("TheSalty Hoe", "The Salty Hoe", False, False),
    ("", "", True, True),
    ("", "   ", False, True),
    ("café", "café", False, False),
]


@pytest.mark.parametrize("a,b,exact,ws", FROZEN)
def test_rule_answers_are_frozen(a: str, b: str, exact: bool, ws: bool) -> None:
    assert tasks.AGREE_RULES["byte-exact-v1"](a, b) is exact
    assert tasks.AGREE_RULES[WS](a, b) is ws
    assert tasks.agree_by_rule(WS, a, b) is ws


def test_an_unknown_or_missing_rule_says_so_instead_of_guessing() -> None:
    assert tasks.agree_by_rule("no-such-rule-v1", "a", "a") is None
    assert tasks.agree_by_rule(None, "a", "a") is None
    assert tasks.agree_by_rule("", "a", "a") is None


def test_rule_note_round_trip() -> None:
    assert rule_note("job-1", WS) == f"job-1 [rule={WS}]"
    assert rule_note(None, WS) == f"[rule={WS}]"
    assert rule_note("job-1", None) == "job-1"
    assert rule_note(None, None) is None
    for detail in (rule_note("job-1", WS), rule_note(None, WS),
                   rule_note("confirmed (tie-breaker x)", WS)):
        assert rule_in_detail(detail) == WS
    assert rule_in_detail("job-1") is None and rule_in_detail(None) is None
    # Only a plain name at the very end counts.
    for odd in ("[rule=Big-Rule]", "[rule=a b]", "[rule=x]\n", "[rule=x] later", "[rule=]",
                "[rule=" + "a" * 65 + "]"):
        assert rule_in_detail(odd) is None, odd


# -- the coordinator records the rule ----------------------------------------------------------

def test_an_agreeing_audit_records_the_rule_on_both_jobs(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    audit = claim(client, "wk-b").json()["job_id"]
    assert submit(client, audit, "wk-b", "The  Salty Hoe\n").status_code == 200
    assert decision_details(ledger, original) == {"audit_match": [f"{audit} [rule={WS}]"]}
    assert decision_details(ledger, audit) == {"audit_match": [f"{original} [rule={WS}]"]}


def test_a_dispute_and_its_tiebreaker_record_the_rule(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    original, audit = make_dispute(client)
    assert decision_details(ledger, original) == {"audit_mismatch": [f"{audit} [rule={WS}]"]}
    tb = claim(client, "wk-c").json()["job_id"]
    assert submit(client, tb, "wk-c", "The Salty Hoe").status_code == 200
    for job_id in (original, audit, tb):
        (detail,) = decision_details(ledger, job_id)["tiebreak_majority"]
        assert rule_in_detail(detail) == WS
        assert f"(tie-breaker {tb})" in detail  # the old detail is still there


def test_an_unresolved_tiebreaker_records_the_rule(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    original, _ = make_dispute(client)
    tb = claim(client, "wk-c").json()["job_id"]
    submit(client, tb, "wk-c", "A third boat")
    (detail,) = decision_details(ledger, original)["tiebreak_unresolved"]
    assert rule_in_detail(detail) == WS


def test_hidden_tests_record_the_rule(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, audit_rate=0.0)
    ok = client.post("/v1/challenges", headers=OP,
                     json={"task_type": "llm:generate", "payload": llm_payload("Hidden one?"),
                           "expected_result": "The Salty Hoe"}).json()["job_id"]
    assert claim(client, "wk-a").json()["job_id"] == ok
    submit(client, ok, "wk-a", "The Salty  Hoe")
    assert decision_details(ledger, ok) == {"passed_challenge": [f"[rule={WS}]"]}
    bad = client.post("/v1/challenges", headers=OP,
                      json={"task_type": "llm:generate", "payload": llm_payload("Hidden two?"),
                            "expected_result": "The Salty Hoe"}).json()["job_id"]
    assert claim(client, "wk-b").json()["job_id"] == bad
    submit(client, bad, "wk-b", "Something else")
    assert decision_details(ledger, bad) == {"failed_challenge": [f"[rule={WS}]"]}
    exact = client.post("/v1/challenges", headers=OP,
                        json={"payload": "known", "expected_result": sha("known")}
                        ).json()["job_id"]
    assert claim(client, "wk-c").json()["job_id"] == exact
    submit(client, exact, "wk-c", sha("known"))
    assert decision_details(ledger, exact) == {"passed_challenge": ["[rule=byte-exact-v1]"]}


def test_the_rule_stays_off_job_pages_and_copies_keep_only_its_name(tmp_path: Path) -> None:
    """Job pages never show it. Since `report-rule-v1` (0.5.114) a ledger copy keeps the bare
    name on comparison events so reward reports can name it; nothing else from the detail."""
    client, clock, ledger = make(tmp_path)
    original, audit = make_dispute(client)
    tb = claim(client, "wk-c").json()["job_id"]
    submit(client, tb, "wk-c", "The Salty Hoe")  # settled, so the period can be shared
    for job_id in (original, audit, tb):
        assert "rule=" not in client.get(f"/v1/jobs/{job_id}").text
    until = int(clock()) + 1
    clock.t += 10
    out = tmp_path / "copy.sqlite3"
    export_copy(ledger.path, out, until, int(clock()))
    raw = out.read_bytes()
    assert f"[rule={WS}]".encode() in raw
    assert b"tie-breaker" not in raw and b"held for review" not in raw


# -- the review queue --------------------------------------------------------------------------

def test_a_case_says_which_rule_judged_it(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    make_dispute(client)
    case = only_case(client)
    assert case["decided_under"] == WS and case["current_rule"] == WS
    assert case["rule_changed"] is False
    assert all("agreed_with_then" not in a for a in case["answers"])
    h = health(client)
    assert h["review"]["rule_changed"] == 0
    assert not any("tolerance rule" in w for w in h["warnings"])
    text = review.render_text(review.review_queue(client.app.state.ledger, 0), show_all=True)
    assert f"rule: {WS} (equal after collapsing whitespace)" in text


def test_a_failed_hidden_test_says_which_rule_judged_it(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path, audit_rate=0.0)
    c = client.post("/v1/challenges", headers=OP,
                    json={"task_type": "llm:generate", "payload": llm_payload("Hidden?"),
                          "expected_result": "The Salty Hoe"}).json()["job_id"]
    claim(client, "wk-b")
    submit(client, c, "wk-b", "the salty hoe")
    case = only_case(client)
    assert case["kind"] == "failed_hidden_test" and case["decided_under"] == WS


def test_a_case_judged_under_a_rule_that_since_changed_is_flagged(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, ledger = make(tmp_path)
    # Judged under today's rule: letter case counts, so these two disagree.
    original, _ = make_dispute(client, "The Salty Hoe", "the salty hoe")
    new = casefold_rule(monkeypatch)  # a later build loosens the rule
    case = only_case(client)
    assert case["decided_under"] == WS and case["current_rule"] == new
    assert case["rule_changed"] is True
    a = roles(case)
    # Status from the old rule, "agrees with" from the new one: they contradict each other,
    # and now the case says so and shows both.
    assert a["original"]["audit_status"] == "disputed"
    assert a["original"]["agrees_with"] == ["audit"]
    assert a["original"]["agreed_with_then"] == [] and a["audit"]["agreed_with_then"] == []
    h = health(client)
    assert h["review"]["rule_changed"] == 1
    assert any("1 held case(s) were judged under a tolerance rule that has since changed" in w
               for w in h["warnings"])
    text = review.render_text(review.review_queue(ledger, 0), show_all=True)
    assert f"CHANGED: judged under {WS}, today's rule is {new}" in text
    assert "[agrees with: audit; under the old rule: nobody]" in text
    assert ledger.submission(original)["audit_status"] == "disputed"  # nothing re-judged


def test_a_later_decision_under_the_new_rule_clears_the_flag(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = make(tmp_path)
    make_dispute(client, "The Salty Hoe", "the salty hoe")
    new = casefold_rule(monkeypatch)
    tb = claim(client, "wk-c").json()["job_id"]
    submit(client, tb, "wk-c", "THE SALTY HOE")  # agrees with both under the new rule
    case = only_case(client)
    assert case["stage"] == "needs_review"  # sided with both: unresolved
    assert case["decided_under"] == new and case["rule_changed"] is False


def test_a_rule_this_build_does_not_know_is_named_not_guessed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, ledger = make(tmp_path)
    with pytest.MonkeyPatch.context() as later_build:
        casefold_rule(later_build, "future-rule-v9")
        make_dispute(client, "The Salty Hoe", "A different boat")
    case = only_case(client)  # back on this build's rule; it has never heard of v9
    assert case["decided_under"] == "future-rule-v9" and case["current_rule"] == WS
    assert case["rule_changed"] is True
    assert all(a["agreed_with_then"] is None for a in case["answers"])
    text = review.render_text(review.review_queue(ledger, 0), show_all=True)
    assert "under the old rule: unknown to this build" in text


def test_cases_from_before_rules_were_recorded_are_not_flagged(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    make_dispute(client)
    with closing(sqlite3.connect(ledger.path)) as db, db:  # a ledger written by 0.5.112
        db.execute("UPDATE events SET detail = substr(detail, 1, instr(detail, ' [rule=') - 1) "
                   "WHERE detail LIKE '% [rule=%'")
    case = only_case(client)
    assert case["decided_under"] is None and case["rule_changed"] is False
    assert health(client)["review"]["rule_changed"] == 0
    text = review.render_text(review.review_queue(ledger, 0), show_all=True)
    assert "rule: not recorded (judged before 0.5.113)" in text
