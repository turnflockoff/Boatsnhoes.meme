"""Look-alike letters from other alphabets (`input-fingerprint-v2`, threat model #11).

`input-fingerprint-v1` (0.5.39) folded case, spacing, punctuation, invisible characters and
NFKC forms, but not letters from another alphabet that look like Latin ones. So a revealed
hidden test "SECRET-CHALLENGE-name-a-ship" came back as a "new" input when a few letters
were swapped for Cyrillic or Greek twins (Cyrillic "\u0430" U+0430 for Latin "a"): on screen,
and to a rig that remembers the question, it is the same test. v2 folds those letters to
the Latin letter they look like, after case folding, so upper and lower case still match.

Strings are written with \\u escapes on purpose: the whole point is that they look alike.
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest

from app import challenge_pool, tasks
from app.ledger import Ledger
from tests.test_audits import MODEL_ID, OP, OPERATOR, llm_payload, make, pinned  # noqa: F401  (fixture)
from tests.test_challenge_pool import NOW, llm_test, new_pool
from tests.test_hidden_test_reuse import exported, hidden_test, job_count, operator_health
from tests.test_ledger_copy import CHALLENGE_PROMPT, EXPECTED

pytestmark = pytest.mark.usefixtures("pinned")


def payload(prompt: str, **settings) -> str:
    return json.dumps({"model_id": MODEL_ID, "prompt": prompt, "max_tokens": 16, "seed": 7,
                       "timeout_s": 30} | settings)


def fp(p: str, task_type: str = "llm:generate") -> str:
    return tasks.input_fingerprint(task_type, p)


# CHALLENGE_PROMPT = "SECRET-CHALLENGE-name-a-ship", revealed by the exported ledger copy.
LOOKALIKES = {
    # Cyrillic small \u0430, \u0435 in "name-a"
    "cyrillic small letters": "SECRET-CHALLENGE-n\u0430m\u0435-\u0430-ship",
    # Cyrillic capitals \u0405 \u0415 \u0421 \u0422 \u041d \u0410 in "SECRET-CHALLENGE"
    "cyrillic capitals": ("\u0405\u0415\u0421R\u0415\u0422-\u0421\u041d\u0410LL\u0415NG\u0415"
                          "-name-a-ship"),
    # Cyrillic \u0455 \u04bb \u0456 \u0440: "ship" with no Latin letter left
    "cyrillic word": "SECRET-CHALLENGE-name-a-\u0455\u04bb\u0456\u0440",
    # Greek capitals \u0395 \u03a4 \u0397 \u0391 \u039d
    "greek capitals": "S\u0395CR\u0395\u03a4-C\u0397\u0391LL\u0395\u039dG\u0395-name-a-ship",
    # Greek small \u03b1 and \u03b9
    "greek small letters": "SECRET-CHALLENGE-n\u03b1me-\u03b1-sh\u03b9p",
    # Latin dotless \u0131, still "another letter" to a byte compare
    "dotless i": "SECRET-CHALLENGE-name-a-sh\u0131p",
    # Cyrillic plus the v1 tricks: lower case, spaces, punctuation, another seed
    "mixed with v1 tricks": "secret challenge: n\u0430me \u0430 \u0455hip?",
}


# -- the fingerprint ------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(LOOKALIKES))
def test_lookalike_letters_share_a_fingerprint(name: str) -> None:
    text = LOOKALIKES[name]
    assert text != CHALLENGE_PROMPT and not text.isascii()  # really other letters...
    assert fp(payload(text, seed=8)) == fp(payload(CHALLENGE_PROMPT))  # ...the same test


def test_other_alphabets_keep_their_own_case_folding() -> None:
    """The fold runs after case folding, so a Greek or Russian word matches itself in
    capitals (as in v1); folding capitals and small letters separately would split them
    (Greek capital \u039d looks like N, small \u03bd like v)."""
    for upper, lower in (("\u039d\u0391\u0399", "\u03bd\u03b1\u03b9"),  # \u039d\u0391\u0399 / \u03bd\u03b1\u03b9
                         ("\u041d\u0410\u0417\u041e\u0412\u0418 \u041a\u041e\u0420\u0410\u0411\u041b\u042c",
                          "\u043d\u0430\u0437\u043e\u0432\u0438 \u043a\u043e\u0440\u0430\u0431\u043b\u044c")):
        assert fp(payload(upper)) == fp(payload(lower))


def test_different_questions_stay_different() -> None:
    # Russian: "name a ship" vs "name a boat" stay two questions.
    ship = "\u041d\u0430\u0437\u043e\u0432\u0438 \u043a\u043e\u0440\u0430\u0431\u043b\u044c"
    boat = "\u041d\u0430\u0437\u043e\u0432\u0438 \u043b\u043e\u0434\u043a\u0443"
    assert fp(payload(ship)) != fp(payload(boat))
    # Greek: two different words.
    assert fp(payload("\u03c0\u03bb\u03bf\u03af\u03bf")) != fp(payload("\u03b2\u03ac\u03c1\u03ba\u03b1"))
    # Latin letters are never folded into each other (that would merge real words:
    # corn/com, lid/iid), and digits stay digits (10 ships vs lo ships).
    for a, b in (("Name a corn", "Name a com"), ("lid", "iid"), ("Name 10 ships", "Name lO ships"),
                 ("Name a ship", "Name a shop")):
        assert fp(payload(a)) != fp(payload(b)), (a, b)
    # Accented Latin letters are other letters, not look-alikes (a\u00f1o vs ano).
    assert fp(payload("a\u00f1o")) != fp(payload("ano"))


def test_the_fold_table_is_well_formed() -> None:
    table = tasks.LOOKALIKE_LETTERS
    assert len(table) >= 40
    for src, dst in table.items():
        assert len(src) == 1 and not src.isascii() and src.isalpha(), repr(src)
        # Keys are what case folding and NFKC leave behind, so the table is reached.
        assert src == src.casefold() == unicodedata.normalize("NFKC", src), repr(src)
        assert len(dst) == 1 and dst.isascii() and dst.islower(), repr(src)
        assert unicodedata.name(src).split()[0] in ("CYRILLIC", "GREEK", "LATIN", "ARMENIAN")


def test_normalise_text_folds_only_lookalikes() -> None:
    assert tasks.normalise_text("\u0405\u04bb\u0456\u0440") == "ship"
    # Letters with no Latin twin are kept as they are (still compared exactly).
    assert tasks.normalise_text("\u0436\u03bb") == "\u0436\u03bb"


def test_fingerprint_rule_names() -> None:
    assert tasks.FINGERPRINT_RULE == "input-fingerprint-v2"
    assert tasks.FINGERPRINT_RULES == ("input-fingerprint-v1", "input-fingerprint-v2")
    p = payload("Name a ship")
    # Every rule gives a different hash (the rule name is part of it).
    prints = tasks.input_fingerprints("llm:generate", p)
    assert len(prints) == 2 and fp(p) in prints
    # v1 still exists for old pool records, and still misses the look-alike.
    v1 = tasks.input_fingerprint("llm:generate", p, rule="input-fingerprint-v1")
    assert v1 in prints
    assert tasks.input_fingerprint("llm:generate", payload("N\u0430me a ship"),
                                   rule="input-fingerprint-v1") != v1
    with pytest.raises(ValueError):
        tasks.input_fingerprint("llm:generate", p, rule="input-fingerprint-v9")


# -- the coordinator ------------------------------------------------------------------------

def test_lookalikes_of_a_revealed_test_are_refused(tmp_path: Path) -> None:
    client, _clock, ledger, _ = exported(tmp_path)
    before = job_count(ledger)
    for name, text in LOOKALIKES.items():
        r = hidden_test(client, text)
        assert r.status_code == 409, name
        detail = r.json()["detail"]
        assert "look-alike letters" in detail and "already a hidden test" in detail, name
        assert "ship" not in r.text.lower() and EXPECTED not in r.text
    assert job_count(ledger) == before


def test_retired_inputs_counts_lookalikes_once(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    for prompt in ("Name a ketch", "N\u0430me \u0430 k\u0435tch", "Name a yawl"):
        assert hidden_test(client, prompt).status_code == 200
    health = operator_health(client)
    assert health["hidden_test_reuse"]["open_sharing_input"] == 2
    clock.t += 10
    ledger.record_copy(int(clock.t), int(clock.t), "0" * 64)
    reuse = operator_health(client)["hidden_test_reuse"]
    assert reuse["retired_inputs"] == 2 and reuse["fingerprint"] == "input-fingerprint-v2"


def test_ledger_reports_the_new_rule(tmp_path: Path) -> None:
    assert Ledger(tmp_path / "l.sqlite3").test_reuse()["fingerprint"] == "input-fingerprint-v2"


# -- the private pool -----------------------------------------------------------------------

def test_pool_skips_lookalikes_of_its_own_tests(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)  # holds "Secret prompt 0"
    pool = challenge_pool.load_pool(path)
    added, skipped = challenge_pool.add_tests(
        pool, [("cyrillic", llm_test("S\u0435cr\u0435t pr\u043empt 0")),
               ("fresh", llm_test("Secret prompt 1")),
               ("greek-in-batch", llm_test("SECRET PR\u039f\u039c\u03a1T 1"))], "test", NOW)
    assert added == 1 and len(skipped) == 2
    assert all("near copy" in line and "look-alike" in line for line in skipped)
    assert all("secret" not in line.lower() for line in skipped)


def test_pool_used_records_store_the_new_fingerprint(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)
    client, _clock, _ledger = make(tmp_path)
    assert len(challenge_pool.issue_tests(path, client, OPERATOR, 1)["issued"]) == 1
    pool = challenge_pool.load_pool(path)
    assert pool["used"][0]["input_fingerprint"] == fp(llm_payload("Secret prompt 0"))
    added, skipped = challenge_pool.add_tests(
        pool, [("again", llm_test("\u0455ecret-prompt-0"))], "test", NOW)
    assert added == 0 and "near copy" in skipped[0]


def test_pool_used_records_from_v1_still_block_near_copies(tmp_path: Path) -> None:
    """Used records keep only a fingerprint, not the input, so records written before
    0.5.103 hold a v1 fingerprint that can't be recomputed. A new test is checked under
    both rules, so plain near copies of those (case, spacing) are still skipped."""
    path = new_pool(tmp_path, 0)
    pool = challenge_pool.load_pool(path)
    old = llm_payload("Old prompt")
    pool["used"].append({"id": "old", "task_type": "llm:generate",
                         "input_sha256": challenge_pool.input_hash("llm:generate", old),
                         "input_fingerprint": tasks.input_fingerprint(
                             "llm:generate", old, rule="input-fingerprint-v1"),
                         "outcome": "issued", "job_id": "j", "target": None, "at": "x"})
    challenge_pool.save_pool(path, pool)
    pool = challenge_pool.load_pool(path)
    added, skipped = challenge_pool.add_tests(
        pool, [("near", llm_test("OLD PROMPT!")), ("fresh", llm_test("New prompt"))],
        "test", NOW)
    assert added == 1 and "near copy" in skipped[0]
