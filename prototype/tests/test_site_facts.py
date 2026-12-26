"""The subpages say what is true today, like the litepaper (`site-facts-v1`).

0.5.233 brought the litepaper and the Tokenomics page up to date. The other subpages were
written at 0.5.74 and still said, at 0.5.233:

* /mine: the chain is "still open" with an "Open" pill, and mining "hasn't been decided".
  The owner picked the project's own chain, to be built later, on 2026-12-16.
* /mine and /contribute: coins "come from work, starting at the first block" and "when
  mining opens, it's planned as a fair launch". The launch style is only *leaning* in the
  plan's decision table (decision 6), and "when mining opens" promises it will.
* /mine: "has not yet run on a real GPU", with no word of the Kaggle T4 run the litepaper
  reports (the test suite passed there; no AI job has run on a GPU yet).
* /mine: "The first test is AMD" for NVIDIA cards, although the first GPU attempt was the
  NVIDIA T4 on Kaggle, as a stand-in.
* /contribute: "Mining runs for hours", about the tester program, while nothing mines.

These tests read the facts from where they live (the plan's decision table, the litepaper's
status table) and check every subpage. The homepage is the owner's copy and is left out.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_litepaper_facts import _Text, section

ROOT = Path(__file__).resolve().parents[2]
SUBPAGES = sorted(p for p in ROOT.glob("*.html") if p.name != "index.html") + [
    ROOT / "reports" / "index.html"]
HEDGES = ("lean", "isn't final", "not final", "proposed", "proposal")


class _Words(_Text):
    """Page text with a space at every tag, so "PCs</h3><p>Mining" stays two words."""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        super().handle_starttag(tag, attrs)
        self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        super().handle_endtag(tag)
        self.parts.append(" ")


def text_of(path: Path) -> str:
    parser = _Words()
    parser.feed(path.read_text(encoding="utf-8"))
    return re.sub(r"\s+", " ", "".join(parser.parts))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def decision(number: int) -> tuple[str, str]:
    """(what, status) from the plan's decision table row `| n | what | status | date |`."""
    plan = (ROOT / "docs" / "plan" / "README.md").read_text(encoding="utf-8")
    m = re.search(rf"^\| {number} \| ([^|]+?) \| ([^|]+?) \|", plan, flags=re.M)
    assert m, f"decision {number} is missing from the plan's table"
    return m.group(1), m.group(2)


@pytest.fixture(scope="module")
def pages() -> dict[str, str]:
    return {p.relative_to(ROOT).as_posix(): text_of(p) for p in SUBPAGES}


def test_every_subpage_is_checked(pages: dict[str, str]) -> None:
    assert {"mine.html", "contribute.html", "stay-safe.html", "casino.html",
            "tokenomics.html", "litepaper.html", "reports/index.html"} <= set(pages)
    assert "index.html" not in pages  # the owner's homepage copy isn't ours to change


def test_launch_style_is_never_stated_as_settled_while_only_leaning(
        pages: dict[str, str]) -> None:
    what, status = decision(6)
    assert "fair launch" in what.lower()
    if status.strip().lower() in ("locked", "decided", "final"):
        pytest.skip("the owner has settled the launch style; the hedge is no longer needed")
    wrong = [(name, s) for name, text in pages.items() for s in sentences(text)
             if re.search(r"fair launch|first block", s, re.I)
             and re.search(r"\bplan|\bwill\b", s, re.I)
             and not any(h in s.lower() for h in HEDGES)]
    assert not wrong, f"decision 6 is {status!r}, but these say it's settled: {wrong}"


def test_no_page_says_mining_is_coming_or_running(pages: dict[str, str]) -> None:
    claims = re.compile(r"\bwhen mining opens\b|\bmining runs\b|\bonce mining starts\b", re.I)
    wrong = [(name, s) for name, text in pages.items() for s in sentences(text)
             if claims.search(s)]
    assert not wrong, wrong


def test_the_picked_chain_is_never_called_open_or_undecided(pages: dict[str, str]) -> None:
    plan =(ROOT / "docs" / "plan" / "README.md").read_text(encoding="utf-8")
    assert "own chain later" in plan
    stale = re.compile(r"hasn't been decided|undecided|still open|not decided", re.I)
    wrong = [(name, s) for name, text in pages.items() for s in sentences(text)
             if re.search(r"\bchain\b|\bmining\b", s, re.I) and stale.search(s)]
    assert not wrong, f"the owner picked its own chain on 2026-12-16: {wrong}"


def test_mine_page_mining_card_says_own_chain_not_open() -> None:
    html = (ROOT / "mine.html").read_text(encoding="utf-8")
    card = html[html.index("<h3>Mining a coin</h3>"):]
    card = card[:card.index("</div>")]
    assert "its own chain" in card
    assert 'class="pill open"' not in card
    assert "Picked, not designed" in card  # the same words as the Tokenomics table


def test_mine_page_gpu_status_matches_the_litepaper(pages: dict[str, str]) -> None:
    status = section(pages["litepaper.html"], "2. Status at a glance", "3. Why useful work")
    assert "Kaggle" in status and "Not yet run" in status
    card = section(pages["mine.html"], "Useful AI jobs", "Mining a coin")
    assert "Kaggle" in card, "the mine page should report the Kaggle run like the litepaper"
    assert re.search(r"no AI job has run on a GPU yet", card), card


def test_mine_page_nvidia_answer_names_the_stand_in_without_promising(
        pages: dict[str, str]) -> None:
    answer = section(pages["mine.html"], "NVIDIA, Apple or Intel graphics?",
                     "Where can I see the results?")
    assert "The first test is AMD" not in answer
    assert "RX 470" in answer and "Kaggle" in answer
    assert "No compatibility is promised" in answer


def test_contribute_answer_on_earning_is_hedged(pages: dict[str, str]) -> None:
    answer = section(pages["contribute.html"], "Do testers earn $BOATS?",
                     "What will run on my machine?")
    assert "No." in answer
    assert any(h in answer.lower() for h in HEDGES)
