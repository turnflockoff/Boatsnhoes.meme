"""`reports-rules-v1` (0.5.116): the public logbook says which tolerance rule judged each
period's checked results.

Why: since 0.5.114 every signed report entry settled by comparing two answers carries
`agree_rule`, but `reports/index.json` (what the /reports/ page shows) only listed rig,
result and point counts. A visitor had to download the report and read JSON to learn which
rule judged a period, and nothing on the page would show when the rule changes (it will,
once the RX 470s are measured). Now each index entry has `agree_rules`: one item per rule
named in the signed report, with how many of the period's results it judged and what it
means in plain words (from `tasks.AGREE_RULE_TEXT`). `check` (CI) re-derives it from the
signed report, like every other number on the page, and refuses a rule this code can't
describe, so the page never shows a name nobody can look up.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import publish_report as pub
from app import tasks
from app.ledger_copy import export_copy
from tests.test_audits import T0, make, pinned  # noqa: F401  (pytest fixture)
from tests.test_ledger_copy import UNTIL, busy_period
from tests.test_publish_report import LATER, add, signed, two_periods

pytestmark = pytest.mark.usefixtures("pinned")

WS = "collapse-whitespace-v1"


def rules_in(report_path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for e in json.loads(report_path.read_text())["entries"]:
        if "agree_rule" in e:
            counts[e["agree_rule"]] = counts.get(e["agree_rule"], 0) + 1
    return counts


def edit_index(folder: Path, change) -> None:
    path = folder / "index.json"
    index = json.loads(path.read_text())
    change(index["periods"][0])
    path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")


# -- add writes it -------------------------------------------------------------------------------

def test_add_lists_each_rule_with_its_count_and_meaning(tmp_path: Path) -> None:
    s = two_periods(tmp_path)
    first = add(s, 1)
    expected = rules_in(s["r1"])
    assert expected and set(expected) == {WS}  # the busy period has compared AI answers
    assert first["agree_rules"] == [
        {"rule": WS, "results": expected[WS], "means": tasks.AGREE_RULE_TEXT[WS]}]
    index = json.loads((s["dir"] / "index.json").read_text())
    assert index["periods"][0]["agree_rules"] == first["agree_rules"]
    assert pub.check_folder(s["dir"], s["key"]) == []


def test_a_period_with_nothing_compared_lists_no_rule(tmp_path: Path) -> None:
    s = two_periods(tmp_path)
    add(s, 1)
    second = add(s, 2)  # one exact SHA-256 job: recomputed, never compared
    assert rules_in(s["r2"]) == {}
    assert second["agree_rules"] == []
    assert pub.check_folder(s["dir"], s["key"]) == []


def test_several_rules_are_sorted_by_name(tmp_path: Path) -> None:
    report = {"entries": [{"agree_rule": WS}, {"agree_rule": "byte-exact-v1"},
                          {"agree_rule": WS}, {}]}
    assert pub._rules_summary(report) == [
        {"rule": "byte-exact-v1", "results": 1, "means": "byte for byte"},
        {"rule": WS, "results": 2, "means": "equal after collapsing whitespace"}]


# -- check re-derives it from the signed report ---------------------------------------------------

@pytest.mark.parametrize("change, why", [
    (lambda p: p["agree_rules"][0].update(results=p["agree_rules"][0]["results"] + 1),
     "a count edited"),
    (lambda p: p["agree_rules"][0].update(means="exactly the same"), "a meaning reworded"),
    (lambda p: p["agree_rules"][0].update(rule="byte-exact-v1",
                                          means="byte for byte"), "a rule swapped"),
    (lambda p: p.update(agree_rules=[]), "the rules left out"),
    (lambda p: p["agree_rules"].append(
        {"rule": "byte-exact-v1", "results": 1, "means": "byte for byte"}), "a rule added"),
])
def test_check_catches_an_edited_rules_list(tmp_path: Path, change, why) -> None:
    s = two_periods(tmp_path)
    add(s, 1)
    edit_index(s["dir"], change)
    problems = pub.check_folder(s["dir"], s["key"])
    assert any("agree_rules" in p for p in problems), (why, problems)


@pytest.mark.parametrize("value", [
    None, "collapse-whitespace-v1", {"collapse-whitespace-v1": 4}, [WS],
    [{"rule": WS, "results": "4", "means": "x"}],
    [{"rule": WS, "results": True, "means": "x"}],
    [{"rule": WS, "results": -1, "means": "x"}],
    [{"rule": WS, "results": 4}],
    [{"rule": WS, "results": 4, "means": "x", "extra": 1}],
    [{"rule": "Bad Rule\x1b[2J", "results": 4, "means": "x"}],
    [{"rule": WS, "results": 4, "means": "x" * 300}],
])
def test_a_malformed_rules_list_is_a_problem_not_a_crash(tmp_path: Path, value) -> None:
    s = two_periods(tmp_path)
    add(s, 1)
    edit_index(s["dir"], lambda p: p.update(agree_rules=value))
    problems = pub.check_folder(s["dir"], s["key"])
    assert any("agree_rules is malformed" in p for p in problems), problems
    assert not any("\x1b" in p for p in problems)


def test_an_index_entry_without_the_rules_is_incomplete(tmp_path: Path) -> None:
    s = two_periods(tmp_path)
    add(s, 1)
    edit_index(s["dir"], lambda p: p.pop("agree_rules"))
    problems = pub.check_folder(s["dir"], s["key"])
    assert any("incomplete (agree_rules)" in p for p in problems), problems


# -- a rule this code can't describe --------------------------------------------------------------

def unknown_rule_period(tmp_path: Path) -> dict:
    """A genuinely signed report and matching copy whose tie-breaker names a rule this build
    has never heard of (as a newer coordinator might write)."""
    client, clock, ledger = make(tmp_path)
    ids = busy_period(client)
    clock.t = T0 + 200
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE events SET detail='confirmed [rule=newer-rule-v9]' WHERE job_id=? "
                   "AND event='tiebreak_majority'", (ids["llm"],))
        db.commit()
    export_copy(ledger.path, tmp_path / "copy.sqlite3", UNTIL, int(clock.t))
    (tmp_path / "report.json").write_text(json.dumps(signed(client, 0, UNTIL)))
    assert "newer-rule-v9" in rules_in(tmp_path / "report.json")
    return {"r": tmp_path / "report.json", "c": tmp_path / "copy.sqlite3",
            "dir": tmp_path / "reports", "key": client.app.state.signer.public_key_hex}


def test_add_refuses_a_rule_this_code_cant_describe(tmp_path: Path) -> None:
    u = unknown_rule_period(tmp_path)
    with pytest.raises(pub.PublishError, match="newer-rule-v9"):
        pub.publish(u["r"], u["c"], u["dir"], u["key"], LATER)
    assert not u["dir"].exists()


def test_check_flags_a_published_rule_this_code_cant_describe(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    u = unknown_rule_period(tmp_path)
    # Published by a newer build that knew the rule...
    monkeypatch.setitem(tasks.AGREE_RULE_TEXT, "newer-rule-v9", "some newer comparison")
    pub.publish(u["r"], u["c"], u["dir"], u["key"], LATER)
    assert pub.check_folder(u["dir"], u["key"]) == []
    # ...checked by this one, which can't vouch for what the page says it means.
    monkeypatch.delitem(tasks.AGREE_RULE_TEXT, "newer-rule-v9")
    problems = pub.check_folder(u["dir"], u["key"])
    assert any("newer-rule-v9" in p and "doesn't know" in p for p in problems), problems


def test_every_known_rule_has_a_short_printable_meaning() -> None:
    # The page shows these words next to every period; keep them short and plain.
    assert set(tasks.AGREE_RULE_TEXT) == set(tasks.AGREE_RULES)
    for rule, text in tasks.AGREE_RULE_TEXT.items():
        assert pub.RULE_NAME_RE.fullmatch(rule), rule
        assert 0 < len(text) <= pub.MAX_MEANS_CHARS and text.isprintable() and text.isascii()


def test_the_repo_index_still_checks_out() -> None:
    assert pub.check_folder(pub.DEFAULT_DIR) == []
