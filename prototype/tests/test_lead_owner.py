"""`lead-owner-v1`: follow up a vouch-check lead by aiming at its owner, not the rig by name.

0.5.94 (`owner-aim-v1`) showed that a hidden test aimed at one card by name can be spotted by
the same person's other card: it asks, gets nothing, and later sees on the public job page
that the test already existed. `challenge_pool issue-leads` still aimed at each lead by
name, so a lead whose owner runs a second card could still spot the test meant to check it.

Now the vouch check says, per lead, how many other active cards its owner runs and how many
hidden tests are already waiting for that owner, and `issue-leads` aims at the owner when
they have other cards (one test per person per run, never a second while one waits). A lead
on its own, an older coordinator, or `--by-name` keeps the by-name aim.

What this does not change: a lead is "checked" only once *it* passes a hidden test. A test
aimed at the owner may be taken by their other card; then the lead is still unchecked and
the next run aims another test at the owner.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, vouches
from tests.auth_helpers import enroll
from tests.test_audits import OP, OPERATOR, claim, pinned, submit  # noqa: F401  (fixture)
from tests.test_challenge_pool import llm_test, mock_client
from tests.test_lead_tests import EXPECTED, caught_with_leads, pool_with
from tests.test_vouches import confirmed_pair, report

pytestmark = pytest.mark.usefixtures("pinned")


def with_sibling(tmp_path: Path, auditors=("wk-b",), siblings=(("wk-b2", "owner-wk-b"),)):
    """wk-a is caught after its work was confirmed by each auditor; then each sibling card
    (same owner as a lead) registers and is active."""
    client, clock, ledger = caught_with_leads(tmp_path, auditors=auditors)
    for worker, owner in siblings:
        enroll(client, worker, owner=owner)
    return client, clock, ledger


def open_tests(ledger) -> list[tuple[str, str]]:
    with ledger._connect() as db:
        return sorted((r["target"], r["status"]) for r in db.execute(
            "SELECT target, status FROM jobs WHERE job_kind='challenge' "
            "AND target != 'worker:wk-a'").fetchall())


# -- the vouch check -------------------------------------------------------------------------

def test_vouch_check_counts_the_owners_other_active_cards(tmp_path: Path) -> None:
    client, _, _ = with_sibling(tmp_path)
    r = report(client)
    assert r["lead_aim"] == "lead-owner-v1"
    (lead,) = r["leads"]
    assert lead["worker_id"] == "wk-b" and lead["owner"] == "owner-wk-b"
    assert lead["other_active_rigs_of_owner"] == 1
    assert lead["owner_tests_waiting"] == 0
    assert lead["aim"] == "owner:owner-wk-b"
    assert "--owner owner-wk-b" in lead["next_step"] and "target_owner" in lead["next_step"]
    assert r["leads_to_test"] == ["wk-b"]


def test_a_lead_on_its_own_is_still_aimed_at_by_name(tmp_path: Path) -> None:
    client, _, _ = caught_with_leads(tmp_path)
    (lead,) = report(client)["leads"]
    assert lead["other_active_rigs_of_owner"] == 0 and lead["aim"] == "worker:wk-b"
    assert "--worker wk-b" in lead["next_step"]


def test_a_revoked_or_quiet_card_of_the_owner_doesnt_count(tmp_path: Path) -> None:
    client, clock, _ = with_sibling(tmp_path)
    assert client.post("/v1/workers/wk-b2/revoke", headers=OP).status_code == 200
    (lead,) = report(client)["leads"]
    assert lead["other_active_rigs_of_owner"] == 0 and lead["aim"] == "worker:wk-b"

    client, clock, _ = with_sibling(tmp_path / "quiet")
    clock.t += 10_000  # wk-b2 hasn't asked for work in a long time: not active
    claim(client, "wk-b")  # the lead itself is still around
    (lead,) = report(client)["leads"]
    assert lead["other_active_rigs_of_owner"] == 0 and lead["aim"] == "worker:wk-b"


def test_a_test_waiting_for_the_owner_means_nothing_more_to_send(tmp_path: Path) -> None:
    client, clock, _ = with_sibling(tmp_path)
    c = client.post("/v1/challenges", headers=OP, json={
        **llm_test("Owner secret"), "target_owner": "owner-wk-b", "ttl_seconds": 300})
    assert c.status_code == 200, c.text
    r = report(client)
    assert r["leads"][0]["owner_tests_waiting"] == 1
    assert r["unchecked_leads"] == ["wk-b"] and r["leads_to_test"] == []
    assert "aimed hidden test(s) waiting for its owner: 1" in vouches.render_text(r)
    # Past its deadline it no longer counts.
    clock.t += 301
    assert report(client)["leads_to_test"] == ["wk-b"]


def test_tests_for_another_owner_dont_count(tmp_path: Path) -> None:
    client, _, _ = with_sibling(tmp_path, siblings=(("wk-b2", "owner-wk-b"),
                                                    ("wk-d", "someone-else")))
    c = client.post("/v1/challenges", headers=OP, json={
        **llm_test("Other person"), "target_owner": "someone-else"})
    assert c.status_code == 200, c.text
    assert report(client)["leads_to_test"] == ["wk-b"]


def test_pure_report_without_the_new_counts_keeps_the_old_answer() -> None:
    def row(job_id: str, kind: str, worker: str) -> dict:
        return {"job_id": job_id, "job_kind": kind, "worker_id": worker, "reward_points": 1,
                "accepted_at": 10}

    def rec(owner: str | None, strikes: int = 0) -> dict:
        return {"owner": owner, "revoked": False, "strikes": strikes,
                "hidden_tests_passed": 0, "first_struck_result_at": None}

    groups = [{"root": f"g{w}", "task_type": "llm:generate",
               "agreed": [row(f"g{w}", "work", "x"), row(f"g{w}a", "audit", w)]}
              for w in ("p", "q", "r")]
    record = {"x": rec("ox", 1), "p": rec("Pat"), "q": rec(None), "r": rec("sam")}
    plain = vouches.build_report(groups, record, now=100)
    assert plain["leads_to_test"] == ["p", "q", "r"]
    assert {x["aim"] for x in plain["leads"]} == {"worker:p", "worker:q", "worker:r"}

    r = vouches.build_report(groups, record, now=100, open_owner={"pat": 1},
                             other_active={"p": 1, "q": 3, "r": 2})
    leads = {x["worker_id"]: x for x in r["leads"]}
    assert leads["p"]["owner_tests_waiting"] == 1  # owner labels matched without case
    assert leads["p"]["aim"] == "owner:pat"
    assert leads["q"]["aim"] == "worker:q"  # no owner label: by name is the only choice
    assert leads["r"]["aim"] == "owner:sam"
    assert r["leads_to_test"] == ["q", "r"]


# -- issue-leads against an in-process coordinator ------------------------------------------

def test_issue_leads_aims_at_the_owner_and_a_second_run_adds_none(tmp_path: Path) -> None:
    client, _, ledger = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test(f"Owner lead {i}") for i in range(3)])
    first = challenge_pool.issue_to_leads(path, client, OPERATOR)
    assert first["stopped"] is None and first["skipped"] == []
    (aimed,) = first["aimed"]
    assert aimed["worker_id"] == "wk-b" and aimed["aim"] == "owner:owner-wk-b"
    assert open_tests(ledger) == [("owner:owner-wk-b", "queued")]
    text = challenge_pool.leads_text(first)
    assert "via its owner owner-wk-b" in text

    second = challenge_pool.issue_to_leads(path, client, OPERATOR)
    assert second["aimed"] == [] and second["already_waiting"] == ["wk-b"]
    assert len(open_tests(ledger)) == 1


def test_neither_card_is_passed_over_and_the_lead_can_pass_it(tmp_path: Path) -> None:
    client, _, _ = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test("Shared owner test")])
    (aimed,) = challenge_pool.issue_to_leads(path, client, OPERATOR)["aimed"]
    job_id = aimed["job_id"]
    # Whichever card was picked, the lead itself may take it (sibling-share-v1).
    got = claim(client, "wk-b")
    assert got.status_code == 200 and got.json()["job_id"] == job_id
    assert submit(client, job_id, "wk-b", EXPECTED).status_code == 200
    r = report(client)
    assert r["unchecked_leads"] == [] and r["leads"][0]["hidden_tests_passed"] == 1
    assert client.get("/v1/ledger", headers=OP).json()["consistency_problems"] == []


def test_if_the_other_card_takes_it_the_lead_stays_unchecked(tmp_path: Path) -> None:
    client, _, _ = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test(f"Other card {i}") for i in range(2)])
    (aimed,) = challenge_pool.issue_to_leads(path, client, OPERATOR)["aimed"]
    got = claim(client, "wk-b2")
    assert got.status_code == 200 and got.json()["job_id"] == aimed["job_id"]
    assert submit(client, aimed["job_id"], "wk-b2", EXPECTED).status_code == 200
    r = report(client)
    # wk-b2 passed, not wk-b: the lead is still unchecked and gets the next test.
    assert r["unchecked_leads"] == ["wk-b"] and r["leads_to_test"] == ["wk-b"]
    again = challenge_pool.issue_to_leads(path, client, OPERATOR)
    assert [a["aim"] for a in again["aimed"]] == ["owner:owner-wk-b"]


def test_two_leads_of_one_person_get_one_test_per_run(tmp_path: Path) -> None:
    client, _, ledger = caught_with_leads(tmp_path, auditors=("wk-b",))
    enroll(client, "wk-b2", owner="owner-wk-b")
    # wk-b2 (wk-b's owner's other card) also confirms some of wk-a's work: two leads, one
    # person. Which came first doesn't matter to the vouch check.
    confirmed_pair(client, "wk-a", "wk-b2", "Name boat late.")
    r = report(client)
    assert sorted(r["leads_to_test"]) == ["wk-b", "wk-b2"]
    path = pool_with(tmp_path, [llm_test(f"One per person {i}") for i in range(3)])
    result = challenge_pool.issue_to_leads(path, client, OPERATOR)
    assert len(result["aimed"]) == 1 and result["aimed"][0]["aim"] == "owner:owner-wk-b"
    (covered,) = result["covered"]
    assert covered["owner"] == "owner-wk-b"
    assert {covered["worker_id"], result["aimed"][0]["worker_id"]} == {"wk-b", "wk-b2"}
    assert open_tests(ledger) == [("owner:owner-wk-b", "queued")]
    assert "Same person" in challenge_pool.leads_text(result)
    assert result["ready_left"] == 2


def test_by_name_keeps_the_old_aim(tmp_path: Path) -> None:
    client, _, ledger = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test("By name on purpose")])
    result = challenge_pool.issue_to_leads(path, client, OPERATOR, by_name=True)
    assert [a["aim"] for a in result["aimed"]] == ["worker:wk-b"]
    assert open_tests(ledger) == [("worker:wk-b", "queued")]
    assert result["spottable"] == 1
    assert "passed over" in challenge_pool.leads_text(result)


def test_dry_run_says_who_would_get_one_and_sends_nothing(tmp_path: Path) -> None:
    client, _, ledger = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test("Dry owner")])
    before = path.read_bytes()
    result = challenge_pool.issue_to_leads(path, client, OPERATOR, dry_run=True)
    assert path.read_bytes() == before and open_tests(ledger) == []
    assert [a["aim"] for a in result["aimed"]] == ["owner:owner-wk-b"]
    assert "via its owner owner-wk-b" in challenge_pool.leads_text(result)


def test_output_has_no_inputs_or_answers(tmp_path: Path) -> None:
    client, _, _ = with_sibling(tmp_path)
    path = pool_with(tmp_path, [llm_test("Very secret owner prompt")])
    result = challenge_pool.issue_to_leads(path, client, OPERATOR)
    text = challenge_pool.leads_text(result) + json.dumps(result)
    assert "Very secret owner prompt" not in text and EXPECTED not in text


# -- older or hostile coordinators (mock) ---------------------------------------------------

def mock_coordinator(body: dict, sent: list[dict], posts: list[httpx.Response] | None = None):
    posts = posts if posts is not None else [
        httpx.Response(200, json={"job_id": f"job-{i}", "target": None}) for i in range(5)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=body)
        sent.append(json.loads(request.content))
        reply = posts.pop(0)
        return reply
    return mock_client(handler)


def lead(worker: str, **extra) -> dict:
    return {"worker_id": worker, "task_types": ["llm:generate"], **extra}


def test_an_older_coordinator_gets_the_by_name_aim(tmp_path: Path) -> None:
    # Before 0.5.95 the vouch check didn't count tests waiting for an owner, so an owner
    # aim would be sent again on every run: keep aiming by name there.
    body = {"leads": [lead("wk-b", owner="pat", other_active_rigs_of_owner=1)],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    sent: list[dict] = []
    path = pool_with(tmp_path, [llm_test("Old coordinator owner")])
    result = challenge_pool.issue_to_leads(path, mock_coordinator(body, sent), OPERATOR)
    assert [s.get("target_worker") for s in sent] == ["wk-b"]
    assert "target_owner" not in sent[0]
    assert result["aimed"][0]["aim"] == "worker:wk-b"


@pytest.mark.parametrize("owner", ["../x", "a" * 65, "", 7, None, "bad name", "pat\x1b[2J"])
def test_an_owner_label_in_the_wrong_shape_falls_back_to_by_name(tmp_path: Path,
                                                                 owner) -> None:
    body = {"lead_aim": "lead-owner-v1",
            "leads": [lead("wk-b", owner=owner, other_active_rigs_of_owner=1,
                           owner_tests_waiting=0)],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    sent: list[dict] = []
    path = pool_with(tmp_path, [llm_test(f"Shape {owner!r}")])
    result = challenge_pool.issue_to_leads(path, mock_coordinator(body, sent), OPERATOR)
    assert [s.get("target_worker") for s in sent] == ["wk-b"]
    assert all("target_owner" not in s for s in sent)
    assert result["aimed"][0]["aim"] == "worker:wk-b"


@pytest.mark.parametrize("count", [True, -1, "1", 1.5, 10**9])
def test_a_card_count_in_the_wrong_shape_is_refused(tmp_path: Path, count) -> None:
    body = {"lead_aim": "lead-owner-v1",
            "leads": [lead("wk-b", owner="pat", other_active_rigs_of_owner=count)],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    sent: list[dict] = []
    path = pool_with(tmp_path, [llm_test(f"Count {count!r}")])
    before = path.read_bytes()
    with pytest.raises(challenge_pool.PoolError, match="nothing was sent"):
        challenge_pool.issue_to_leads(path, mock_coordinator(body, sent), OPERATOR)
    assert sent == [] and path.read_bytes() == before


def test_owner_label_is_sent_in_lower_case(tmp_path: Path) -> None:
    body = {"lead_aim": "lead-owner-v1",
            "leads": [lead("wk-b", owner="Pat", other_active_rigs_of_owner=1)],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    sent: list[dict] = []
    path = pool_with(tmp_path, [llm_test("Case owner")])
    posts = [httpx.Response(200, json={"job_id": "job-1", "target": "owner:pat"})]
    result = challenge_pool.issue_to_leads(path, mock_coordinator(body, sent, posts), OPERATOR)
    assert [s.get("target_owner") for s in sent] == ["pat"]
    assert result["aimed"][0]["aim"] == "owner:pat" and result["aim_not_confirmed"] == 0


def test_an_unconfirmed_owner_aim_is_reported(tmp_path: Path) -> None:
    body = {"lead_aim": "lead-owner-v1",
            "leads": [lead("wk-b", owner="pat", other_active_rigs_of_owner=1)],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    sent: list[dict] = []
    path = pool_with(tmp_path, [llm_test("Unconfirmed owner")])
    posts = [httpx.Response(200, json={"job_id": "job-1"})]  # no `target` in the reply
    result = challenge_pool.issue_to_leads(path, mock_coordinator(body, sent, posts), OPERATOR)
    assert result["aim_not_confirmed"] == 1
    assert "didn't confirm" in challenge_pool.leads_text(result)


def test_cli_has_a_by_name_switch(tmp_path: Path, capsys, monkeypatch) -> None:
    path = pool_with(tmp_path, [llm_test("Cli by name")])
    monkeypatch.setenv("OPERATOR_TOKEN", OPERATOR)
    # Port 9 refuses; the point is that the option parses and nothing secret is printed.
    code = challenge_pool.main(["issue-leads", "--pool", str(path), "--url",
                                "http://127.0.0.1:9", "--by-name", "--dry-run"])
    out = capsys.readouterr()
    assert code == 2 and "couldn't reach" in out.err and "Cli by name" not in out.out + out.err
