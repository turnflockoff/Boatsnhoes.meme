"""Who agreed with a rig that was later caught (`vouch-check-v1`, threat model #3).

A colluding auditor confirms a friend's fake answer: both results become "confirmed" and
nothing looks wrong. Random auditor picks (0.5.8) make that rarer, but when it happens the
software can't see it. What *can* be seen later is that the friend got caught: it failed a
hidden known-answer test or was outvoted in a tie-breaker (a "strike", app/audit_policy.py).
From then on, every earlier agreement with that rig is worth a second look:

    leads                rigs whose re-run (or original) agreed with a caught rig's answer.
                         An honest rig shows up here too, because a cheater is often honest
                         on most jobs, so a lead is a reason to check, not evidence. Two
                         caught rigs that agreed with each other (`also_caught`) come first
    weak confirmations   "confirmed" results whose only independent agreement came from a
                         caught rig: the confirmation rests on the word of a rig that has
                         since been caught

The cheap, fair check for a lead is a hidden known-answer test aimed at it (`target_worker`
on `POST /v1/challenges`, or `python -m app.challenge_pool issue ... --worker <id>`): an honest
rig passes and costs nothing; a colluder has to answer honestly or get a strike of its own.
`/v1/operator/health` warns about leads that are not revoked, not caught themselves (the
strike warning already names those) and have never passed a hidden test, because those are
the ones nothing has checked independently.

Since 0.5.44 (`lead-tests-v1`) each lead also shows `open_aimed_tests` (hidden tests aimed at
it by name that it can still take) and the `task_types` it agreed on, and the report lists
`leads_to_test`: unchecked leads with no aimed test waiting. `python -m app.challenge_pool
issue-leads` reads that list and aims one test from the private pool at each, of a task type
the lead agreed on, so running it twice doesn't pile tests onto the same rig.

Since 0.5.95 (`lead-owner-v1`) each lead also shows `other_active_rigs_of_owner` (the same
person's other active cards) and `owner_tests_waiting` (hidden tests aimed at that person,
`target_owner`, that one of their cards can still take), and `aim` says how to aim its
test: at the owner (`owner:<label>`) when they run other cards, because a test aimed at one
card by name makes the other cards see themselves passed over (0.5.93/0.5.94); else at the
rig by name (`worker:<id>`). A lead with either kind of test waiting is left out of
`leads_to_test`. A lead still counts as checked only once *it* passes a test: if the
owner's other card takes the one aimed at the owner, the lead stays unchecked.

What this is not:
  - Read-only. No points, statuses, tiers or auditor picks change. What should happen to
    weakly confirmed points is part of scoring v2 (owner decision).
  - Operator-only. It names which rigs audited which, so it lives behind `OPERATOR_TOKEN`
    (`GET /v1/operator/vouches`) or needs the database file (CLI). It contains no prompts,
    answers or expected answers.

CLI (opens the database read-only):
    python -m app.vouches [--db ./data/prototype.sqlite3] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from . import code_files, config, read_types
from .ledger import Ledger
from .screen import say_lines

VOUCH_RULE = "vouch-check-v1"
# `lead-owner-v1` (0.5.95): leads say how to aim their test and count owner-aimed tests.
LEAD_AIM_RULE = "lead-owner-v1"
ROLE_BY_KIND = {"work": "original", "audit": "audit", "tiebreak": "tie-breaker"}
OWNER_LABEL = re.compile(r"[A-Za-z0-9._-]{1,64}")


def lead_aim(worker_id: str, owner: str | None, other_active: int) -> str:
    """`lead-owner-v1`: at the owner when they run other active cards (so none is passed
    over), else at the rig by name."""
    if owner and OWNER_LABEL.fullmatch(owner) and other_active > 0:
        return f"owner:{owner.lower()}"
    return f"worker:{worker_id}"


def _next_step(worker_id: str, aim: str) -> str:
    if aim.startswith("owner:"):
        owner = aim.removeprefix("owner:")
        return (f"Aim a hidden known-answer test at its owner (they run other active cards, "
                f"which would see themselves passed over by a test aimed at this one by "
                f"name): POST /v1/challenges with target_owner={owner}, or `python -m "
                f"app.challenge_pool issue --pool <file> --url <coordinator> --count 1 "
                f"--owner {owner}` (or `issue-leads` for every unchecked lead at once). "
                f"The lead counts as checked once it passes one itself; if another of the "
                f"owner's cards takes it, aim another.")
    return (f"Aim a hidden known-answer test at it: POST /v1/challenges with "
            f"target_worker={worker_id}, or `python -m app.challenge_pool issue --pool <file> "
            f"--url <coordinator> --count 1 --worker {worker_id}` (or `issue-leads` for every "
            f"unchecked lead at once). An honest rig passes; if it fails it gets a strike of "
            f"its own.")


def build_report(groups: list[dict[str, Any]], record: dict[str, dict[str, Any]],
                 now: int, open_aimed: dict[str, int] | None = None,
                 open_owner: dict[str, int] | None = None,
                 other_active: dict[str, int] | None = None) -> dict[str, Any]:
    """Pure function over Ledger.agreement_groups(), Ledger.check_record(),
    Ledger.open_aimed_tests(), Ledger.open_owner_tests() and Ledger.other_active_rigs()."""
    open_aimed = open_aimed or {}
    open_owner = open_owner or {}
    other_active = other_active or {}
    caught = {w for w, r in record.items() if r["strikes"] > 0}
    cases: list[dict[str, Any]] = []
    leads: dict[str, dict[str, Any]] = {}
    for group in groups:
        agreed = group["agreed"]
        if len({a["worker_id"] for a in agreed}) < 2:
            continue
        if not any(a["worker_id"] in caught for a in agreed):
            continue
        weak = []
        for a in agreed:
            partners = {b["worker_id"] for b in agreed if b["worker_id"] != a["worker_id"]}
            if partners and partners <= caught:
                weak.append(a)
            for p in sorted(partners & caught):
                lead = leads.setdefault(a["worker_id"], {"agreed_with_caught": 0,
                                                         "caught_partners": {},
                                                         "task_types": set()})
                lead["agreed_with_caught"] += 1
                lead["task_types"].add(group["task_type"])
                lead["caught_partners"][p] = lead["caught_partners"].get(p, 0) + 1
        cases.append({
            "case_id": group["root"], "task_type": group["task_type"],
            "agreed": [{"role": ROLE_BY_KIND.get(a["job_kind"], a["job_kind"]),
                        "job_id": a["job_id"], "worker_id": a["worker_id"],
                        "owner": record.get(a["worker_id"], {}).get("owner"),
                        "caught": a["worker_id"] in caught,
                        "points": int(a["reward_points"] or 0),
                        "accepted_at": a["accepted_at"]} for a in agreed],
            "weak_confirmations": [a["job_id"] for a in weak],
            "weak_points": sum(int(a["reward_points"] or 0) for a in weak),
        })
    lead_rows = []
    for worker_id, lead in leads.items():
        r = record.get(worker_id, {})
        owner = r.get("owner")
        siblings = int(other_active.get(worker_id, 0))
        aim = lead_aim(worker_id, owner, siblings)
        lead_rows.append({
            "worker_id": worker_id, "owner": r.get("owner"),
            "revoked": bool(r.get("revoked")),
            "also_caught": worker_id in caught,
            "agreed_with_caught": lead["agreed_with_caught"],
            "caught_partners": dict(sorted(lead["caught_partners"].items())),
            "hidden_tests_passed": int(r.get("hidden_tests_passed", 0)),
            "open_aimed_tests": int(open_aimed.get(worker_id, 0)),
            "owner_tests_waiting": int(open_owner.get(owner.lower(), 0)) if owner else 0,
            "other_active_rigs_of_owner": siblings,
            "aim": aim,
            "task_types": sorted(lead["task_types"]),
            "next_step": _next_step(worker_id, aim),
        })
    lead_rows.sort(key=lambda x: (not x["also_caught"], -x["agreed_with_caught"],
                                  x["worker_id"]))
    unchecked = [x for x in lead_rows
                 if not x["revoked"] and not x["also_caught"] and x["hidden_tests_passed"] == 0]
    caught_rows = [{"worker_id": w, "owner": record[w]["owner"],
                    "strikes": record[w]["strikes"],
                    "first_struck_result_at": record[w]["first_struck_result_at"],
                    "revoked": bool(record[w]["revoked"])} for w in sorted(caught)]
    return {
        "rule": VOUCH_RULE, "checked_at": now, "caught_rigs": caught_rows,
        "cases": cases, "leads": lead_rows,
        "weak_confirmations": {"results": sum(len(c["weak_confirmations"]) for c in cases),
                               "points": sum(c["weak_points"] for c in cases)},
        "unchecked_leads": [x["worker_id"] for x in unchecked],
        # `lead-tests-v1`: the unchecked leads that don't already have an aimed test waiting
        # (`lead-owner-v1`: aimed at them by name or at their owner).
        "leads_to_test": [x["worker_id"] for x in unchecked
                          if x["open_aimed_tests"] == 0 and x["owner_tests_waiting"] == 0],
        "lead_aim": LEAD_AIM_RULE,
        "note": "Read-only. A lead agreed with a rig that was later caught; honest rigs "
                "show up too, so it is a reason to aim a hidden test, not proof.",
    }


def vouch_report(ledger: Ledger, now: int) -> dict[str, Any]:
    return build_report(ledger.agreement_groups(), ledger.check_record(), now,
                        ledger.open_aimed_tests(now), ledger.open_owner_tests(now),
                        ledger.other_active_rigs(now))


def render_text(report: dict[str, Any]) -> str:
    caught = report["caught_rigs"]
    weak = report["weak_confirmations"]
    lines = [(f"Vouch check ({report['rule']}): {len(caught)} caught rig(s), "
              f"{len(report['leads'])} lead(s), {weak['results']} weak confirmation(s) "
              f"worth {weak['points']} simulated point(s).")]
    if not caught:
        lines.append("No rig has a strike, so there is nothing to follow up.")
    for c in caught:
        lines.append(f"  caught: {c['worker_id']} (owner {c['owner']}, strikes {c['strikes']}"
                     f"{', revoked' if c['revoked'] else ''})")
    for lead in report["leads"]:
        partners = ", ".join(f"{w} x{n}" for w, n in lead["caught_partners"].items())
        flags = [f for f, on in (("ALSO CAUGHT", lead["also_caught"]),
                                 ("revoked", lead["revoked"])) if on]
        lines += ["", (f"lead: {lead['worker_id']} (owner {lead['owner']}"
                       f"{', ' + ', '.join(flags) if flags else ''})"),
                  f"  agreed with caught rig(s): {partners}",
                  f"  hidden tests passed: {lead['hidden_tests_passed']}"]
        if lead["open_aimed_tests"]:
            lines.append(f"  aimed hidden test(s) waiting for it: {lead['open_aimed_tests']}")
        if lead.get("owner_tests_waiting"):
            lines.append(f"  aimed hidden test(s) waiting for its owner: "
                         f"{lead['owner_tests_waiting']}")
        if lead.get("other_active_rigs_of_owner"):
            lines.append(f"  its owner runs {lead['other_active_rigs_of_owner']} other active "
                         f"card(s)")
        if not lead["revoked"]:
            lines.append(f"  next: {lead['next_step']}")
    lines += ["", report["note"]]
    return say_lines(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.vouches",
                                     description="List rigs that agreed with a rig that was "
                                                 "later caught. Read-only.")
    parser.add_argument("--db", type=Path, default=None, help=config.DB_HELP)
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)
    # `tool-ledger-v1`: the ledger the coordinator uses unless --db says otherwise.
    args.db, source = config.tool_ledger_path(args.db)
    if not args.db.exists():
        print(config.tool_ledger_missing(args.db, source), file=sys.stderr)
        return 2
    # `code-before-ledger-v1`: before any byte of the ledger is read.
    refusal = code_files.ledger_refusal(args.db)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    # `copy-read-v1`: a shared copy is vetted like any stranger's file; one that fails
    # (or a ledger SQLite can't read) gets one line, never a traceback.
    # `plain-types-v1` (app/read_types.py): a wrong-typed value that trips the reading or
    # the rendering is named in that same line; the text is ready before any is printed.
    def work() -> str:
        report = vouch_report(Ledger(args.db, read_only=True), int(time.time()))
        if args.json:
            return json.dumps(report, indent=2, sort_keys=True) + "\n"
        return render_text(report)
    try:
        text = read_types.guarded(args.db, work)
    except sqlite3.DatabaseError as exc:  # includes copy_guard.UnsafeCopyError
        print(f"refusing to read {args.db}: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
