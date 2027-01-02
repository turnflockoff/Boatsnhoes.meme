"""The litepaper's numbers and decisions match the repo (`litepaper-facts-v1`).

The litepaper (/litepaper) is the page outsiders read to judge the project, and it states
facts: how many tests run, how many audit rounds were done, how often rigs are re-checked,
how many checks the rehearsal makes, which choices the owner has already made. It was
written at 0.5.73 and then left alone for 159 releases, so by 0.5.232 it said 2,496 tests
(the suite had 5,674), 22 audit rounds (there were 131), a 28-check rehearsal (29), signers
"not yet chosen" (picked 2026-12-16) and the chain "undecided" (own chain, later).

These tests read each number from where it really lives (the code's own defaults, a real
rehearsal run, the threat model's table, the task list, the build log's latest full-suite
line) and fail when the page drifts from it. Counts that only grow (tests, audit rounds) are
allowed to lag a little, never to run ahead.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]
LITEPAPER = ROOT / "litepaper.html"
TOKENOMICS = ROOT / "tokenomics.html"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def text_of(path: Path) -> str:
    parser = _Text()
    parser.feed(path.read_text(encoding="utf-8"))
    return re.sub(r"\s+", " ", "".join(parser.parts))


def section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i)]


def number(raw: str) -> int:
    return int(raw.replace(",", ""))


@pytest.fixture(scope="module")
def paper() -> str:
    return text_of(LITEPAPER)


# --- counts that only grow: may lag, never run ahead -------------------------------------

def latest_full_suite() -> int:
    """The newest "Full suite: **N passed" line in the build log (the last recorded run)."""
    found = re.findall(r"Full suite: \*\*([\d,]+) passed",
                       (ROOT / "docs" / "BUILD-LOG.md").read_text(encoding="utf-8"))
    assert found, "the build log records no full-suite run"
    return number(found[-1])


def audit_rounds() -> int:
    """Rounds listed under the code-audit item of the task list ("first pass done in
    Phase 4: ...; second pass: ...; ...")."""
    line = next(l for l in (ROOT / "docs" / "plan" / "TASKS.md").read_text(
        encoding="utf-8").splitlines() if "Code audit and bug bounty" in l)
    return len(re.findall(r"\b[a-z]+(?:-[a-z]+)* pass(?: done in Phase 4)?:", line))


def test_test_count_is_recent_and_never_more_than_ran(paper: str) -> None:
    m = re.search(r"([\d,]+) automated tests", paper)
    assert m, "the status table should say how many automated tests run"
    claimed, ran = number(m.group(1)), latest_full_suite()
    assert claimed <= ran, f"the page claims {claimed} tests; the last full run passed {ran}"
    assert claimed >= ran // 2, (
        f"the page says {claimed} tests but the last full run passed {ran}; update it")


def test_audit_rounds_are_recent_and_never_more_than_done(paper: str) -> None:
    m = re.search(r"([\d,]+) rounds of an internal code audit", paper)
    assert m, "section 10 should say how many audit rounds were done"
    claimed, done = number(m.group(1)), audit_rounds()
    assert done >= 131  # the task list itself still parses as expected
    assert claimed <= done
    assert claimed >= done * 8 // 10, f"the page says {claimed} rounds; the task list has {done}"


# --- numbers that must match exactly ------------------------------------------------------

def test_rehearsal_check_count_matches_a_real_run(paper: str) -> None:
    from app.rehearsal import Rehearsal, local_coordinator

    with local_coordinator() as (client, token, clock):
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
    assert report["all_passed"] is True
    m = re.search(r"(\d+)-check rehearsal", paper)
    assert m, "the status table should name the rehearsal's size"
    assert int(m.group(1)) == len(report["checks"])


def test_threat_model_attack_count_matches_its_table(paper: str) -> None:
    model = (ROOT / "docs" / "VERIFICATION-THREAT-MODEL.md").read_text(encoding="utf-8")
    table = model[model.index("## Attacks, current defense"):model.index("## Honest limits")]
    rows = re.findall(r"^\| (\d+) \|", table, flags=re.M)
    assert rows == [str(i) for i in range(1, len(rows) + 1)]
    m = re.search(r"The full model, with (\d+) attacks", paper)
    assert m and int(m.group(1)) == len(rows)


def test_audit_rates_match_the_code_defaults(paper: str) -> None:
    s = Settings(database_path=Path("unused.db"))
    rates = section(paper, "7.1 Hidden re-runs", "7.2 Hidden tests")
    assert f"{round(s.audit_rate_new * 100)}% for new rigs" in rates
    assert f"fewer than {s.audit_new_until} independently checked results" in rates
    assert f"last {s.audit_trust_days} days" in rates
    assert f"{round(s.audit_rate_suspect * 100)}% for rigs with a strike" in rates
    assert f"base {round(s.audit_rate * 100)}% for established rigs" in rates
    survive = 1 - s.audit_rate
    assert f"{survive:.2f}<sup>n</sup>" in LITEPAPER.read_text(encoding="utf-8")
    threats = section(paper, "11. Threat model", "12. Hardware plan")
    assert f"{round(s.audit_rate * 100)}–{round(s.audit_rate_suspect * 100)}%" in threats
    assert f"survive at {survive:.2f} per job" in threats


def test_points_match_the_owners_points_table(paper: str) -> None:
    todo = (ROOT / "docs" / "plan" / "USER_TODO.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"([a-z]+:[a-z0-9]+)=(\d+)",
                            re.search(r"POINTS_TABLE=(\S+?)`", todo).group(1)))
    points = section(paper, "9. Points and reports", "10. Running it safely")
    assert f"{table['demo:sha256']} for the demo task" in points
    assert f"{table['llm:generate']} for an AI job" in points


# --- decisions already made are not called open -------------------------------------------

def test_decided_choices_are_not_listed_as_open(paper: str) -> None:
    assert "signers not yet chosen" not in paper
    assert "two signers" in section(paper, "6. Rigs and identity", "7. Verification")
    roadmap = section(paper, "16. Roadmap", "17. Glossary")
    for decided in ("points table", "release signers", "chain path"):
        assert decided not in roadmap, f"{decided!r} was decided on 2026-12-16"
    coin = section(paper, "13. The coin", "14. Later directions")
    assert "its own chain" in coin
    assert "fork of an Ethereum-compatible" not in coin
    tokenomics = text_of(TOKENOMICS)
    assert "its own chain" in section(tokenomics, "Which chain?", "Strict cap").lower()
    assert "chain choice" not in tokenomics


def test_first_contact_line_matches_the_fix_since_0_5_118(paper: str) -> None:
    threats = section(paper, "11. Threat model", "12. Hardware plan")
    assert "First contact trusts the first key seen" not in threats
    assert "fingerprint" in threats


def test_kaggle_run_is_reported_without_claiming_a_model_ran(paper: str) -> None:
    status = section(paper, "2. Status at a glance", "3. Why useful work")
    assert "Kaggle" in status and "Not yet run" in status
    assert "RX 470" in status


def test_draft_badge_names_a_release_that_mentions_the_litepaper() -> None:
    html = LITEPAPER.read_text(encoding="utf-8")
    version = re.search(r"Litepaper · draft (0\.5\.\d+) · (\w+ \d{4})", html)
    assert version, "the badge should say which release this draft matches"
    changelog = (ROOT / "docs" / "plan" / "README.md").read_text(encoding="utf-8")
    line = next((l for l in changelog.splitlines()
                 if l.startswith(f"- **{version.group(1)} ")), "")
    assert "litepaper" in line.lower(), (
        f"the plan's changelog line for {version.group(1)} should say the litepaper changed")
