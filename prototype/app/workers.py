"""Worker enrollment and revocation for the operator.

How a rig joins:
    1. The operator makes a one-time enrollment code tied to an `owner` label
       (the person or group running the rig): `POST /v1/enrollments`, or this CLI.
    2. The rig sends the code once to `POST /v1/workers/register` and gets back its own
       worker key. The coordinator stores only sha256 hashes of codes and keys.
    3. The rig sends `Authorization: Bearer <key>` on every claim and submit. A key only
       works for its own worker id, so one rig can't claim or submit as another.

Workers with the same owner never audit or break ties on each other's results. Give each
real person their own owner label. For a test where your own two RX 470s should check each
other, enroll them under two labels (for example `owner-gpu0` and `owner-gpu1`) and
remember that agreement between them proves less.

Hand the rig the coordinator's PUBLIC key together with the code (`first-contact-v1`,
0.5.118): `enroll` prints it (`BNH_COORDINATOR_KEY=...`) and its fingerprint on stderr when
the signing key file exists. A rig on another machine won't trust the key a server serves on
first contact without it (or the fingerprint, or an explicit --trust-first-contact).
Since `handover-handout-v1` (0.5.119) it also prints `BNH_HANDOVER_KEY=...` when the offline
handover key is set (read from `.env` like the coordinator), so a rig that joins while the
signing key is already stolen can't be handed the thief's handover key.

CLI (needs the database file, not the API):
    python -m app.workers enroll --owner alice [--ttl 86400] [--practice] [--db ./data/prototype.sqlite3]
    python -m app.workers revoke <worker_id>
    python -m app.workers list
    python -m app.workers near

`owner-near-v1` (0.5.120): `enroll` for a label nobody has used yet also prints, on stderr,
existing labels it is close to (`bobby` next to `bob`, `bob2`, `alcie` next to `alice`), so
the operator can stop and use the existing label if it's the same person. A hint, never a
refusal. `near` lists such pairs already in the ledger.

`practice-guard-v1` (0.5.155, code audit eighty-first pass): a practice ledger
(app/practice_ledger.py) is for rehearsals, and its points are never signed or published.
If the real coordinator is started with the practice ledger's DATABASE_PATH by mistake,
inviting a friend's rig there would cost them real work. So `enroll` on a practice ledger
needs `--practice` and is refused without it (nothing is made), and `--practice` on a real
ledger is refused too, so the flag can't be passed out of habit. Every registration reply
from a practice ledger says so, which the worker prints each time it starts
(demo_worker.py `note_practice`).

`practice-guard-v2` (0.5.156, code audit eighty-second pass): the operator API follows the
same rule. On 0.5.155 `POST /v1/enrollments` on a practice ledger only added a note to its
reply, so the same slip made through a script or curl still invited a friend's rig. Now the
request must say `"practice": true` there (the rehearsal does) and is refused with `409`
without it; `"practice": true` on a real ledger is refused the same way. Nothing is made
either time, and the refusal text is shared with the CLI below.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
import time
from pathlib import Path

from . import code_files, config, key_rotation, ledger_clock, ledger_role, owners
from .config import handover_public_key_env
from .ledger import CoordinatorPaused, Ledger
from .security import sha256_text
from .screen import say
from .signing import ManifestSigner, SigningKeyError, fingerprint

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}\Z")
MIN_TTL, MAX_TTL = 60, 7 * 86400
HANDOUT_RULE = "handover-handout-v1"
PRACTICE_GUARD_RULE = "practice-guard-v2"
PRACTICE_NOTICE = ("This coordinator runs a practice ledger (for rehearsals): points "
                   "earned here are never signed or published.")


def practice_refusal(where: str) -> str:
    """Why inviting a rig to a practice ledger without saying so is refused. `where` is the
    CLI's `--db` path, or "api" (the API never shows a file path)."""
    api = where == "api"
    name = "this coordinator's ledger" if api else where
    flag = 'send "practice": true' if api else "add --practice"
    return (f"refused: {name} is a practice ledger (for rehearsals). Points a rig earns "
            "there are never signed or published, so a real rig invited here would work "
            "for nothing. If this should be the real coordinator, check DATABASE_PATH. If "
            f"this is a test rig, {flag} ({PRACTICE_GUARD_RULE}). Nothing was made.")


def not_practice_refusal(where: str) -> str:
    """Why the practice flag is refused on a real ledger (see practice_refusal)."""
    api = where == "api"
    name = "this coordinator's ledger" if api else where
    flag = '"practice": true' if api else "--practice"
    return (f"refused: {flag} was given but {name} isn't a practice ledger, so this rig's "
            f"points would count in the real books. Leave out {flag} for a real rig; for a "
            "test rig, use a practice ledger (python -m app.practice_ledger make). Nothing "
            "was made.")


def new_enrollment_code() -> str:
    return "bnhe_" + secrets.token_urlsafe(32)


def new_worker_key() -> str:
    return "bnhw_" + secrets.token_urlsafe(32)


def issue_code(ledger: Ledger, owner: str, ttl_seconds: int, now: int) -> tuple[str, int]:
    """Create a one-time enrollment code. Returns (code, expires_at). The code itself is
    never stored, so this is the only time anyone sees it."""
    if not OWNER_PATTERN.match(owner):
        raise ValueError("owner must be 1-64 letters, digits, dot, dash or underscore")
    if not MIN_TTL <= ttl_seconds <= MAX_TTL:
        raise ValueError(f"ttl must be between {MIN_TTL} and {MAX_TTL} seconds")
    code = new_enrollment_code()
    # Saved as `owners.canonical(owner)`; raises owners.OwnerLookalike (a ValueError) if it
    # reads as a different existing owner (`owner-name-v1`).
    ledger.create_enrollment(sha256_text(code), owner, now, now + ttl_seconds)
    return code, now + ttl_seconds


def signing_key_path(db: Path) -> Path:
    """Where the coordinator using `db` keeps its signing key: COORDINATOR_SIGNING_KEY_FILE,
    else next to the database (as `Settings.resolved_signing_key_path`)."""
    raw = os.getenv("COORDINATOR_SIGNING_KEY_FILE")
    return Path(raw) if raw else db.parent / "coordinator-signing.key"


def key_handout_lines(db: Path) -> list[str]:
    """`first-contact-v1`: what to give the rig with its code, so its first run doesn't have
    to trust whatever key a server serves. Reads the signing key only if it exists (never
    creates one: that's the coordinator's first start or `python -m app.signing`) and
    prints only its PUBLIC half. Since `handover-handout-v1` the offline handover key's
    public half too (see `handover_handout_lines`)."""
    path = signing_key_path(db)
    signer: ManifestSigner | None = None
    if not path.exists():
        lines = [("No coordinator signing key yet: start the coordinator once (or run "
                  "`python -m app.signing`), then give the rig the public key it prints "
                  "(BNH_COORDINATOR_KEY) with this code.")]
    else:
        try:
            signer = ManifestSigner.load(path)
        except SigningKeyError as exc:
            lines = [(f"Couldn't read the signing key to show its public half "
                      f"({say(str(exc), 200)}). Give the rig the public key "
                      "`python -m app.signing` prints.")]
        else:
            lines = ["Give the rig this too (PUBLIC keys, safe to share; first-contact-v1):",
                     f"BNH_COORDINATOR_KEY={signer.public_key_hex}",
                     (f"fingerprint {signer.fingerprint} (to read out over the phone: the "
                      "rig can pass --expect-fingerprint instead)")]
    return lines + handover_handout_lines(signer, path)


def handover_handout_lines(signer: ManifestSigner | None, key_path: Path) -> list[str]:
    """`handover-handout-v1` (threat model #9): the offline handover key goes to the rig with
    its code. Before, a rig learned it only from the coordinator's announcement, signed by the
    coordinator key, so a rig that first connected while that key was already stolen pinned
    the THIEF's handover key, then refused the owner's rescue rotation and followed the
    thief's. Read exactly as the coordinator reads it (`.env` included); a value the
    coordinator would refuse to start with is explained, never handed out."""
    try:
        handover = handover_public_key_env()
    except ValueError as exc:
        return [(f"COORDINATOR_HANDOVER_PUBLIC_KEY is set but isn't a public key "
                 f"({say(str(exc), 200)}); the coordinator won't start with it. Fix it, then "
                 "give the rig BNH_HANDOVER_KEY with the code.")]
    if handover is None:
        return [("No offline handover key set (COORDINATOR_HANDOVER_PUBLIC_KEY), so there is "
                 "none to hand out. Make one before rigs go online: `python -m "
                 "app.key_rotation make-handover-key --out <USB stick>/bnh-handover.key` "
                 "(see docs/plan/USER_TODO.md).")]
    signing_keys: set[str] = set()
    if signer is not None:
        signing_keys.add(signer.public_key_hex)
        try:
            signing_keys |= key_rotation.retired_keys(
                key_rotation.load_history(key_rotation.history_path(key_path)))
        except key_rotation.RotationError:
            pass  # the coordinator itself refuses a broken history at start
    if handover in signing_keys:
        return [("COORDINATOR_HANDOVER_PUBLIC_KEY is a coordinator signing key, not a separate "
                 "offline key; the coordinator won't start with it, so it is not handed out. "
                 "Make a real one with `python -m app.key_rotation make-handover-key`.")]
    return [f"BNH_HANDOVER_KEY={handover}",
            (f"handover fingerprint {fingerprint(handover)} (the offline key on your USB "
             "stick: with it pinned, a stolen coordinator key can't move this rig to "
             f"another key; {HANDOUT_RULE})")]


def print_near(ledger: Ledger) -> int:
    """`owner-near-v1`: one line per pair of owner labels close to each other, then a
    summary. Names from an older ledger can hold anything, so they are printed safely."""
    found = ledger.near_owner_names()
    pairs = found["pairs"]
    total = found.get("pairs_total", len(pairs))
    for pair in pairs:
        first, second = pair["owners"]
        print(f"{say(first)}\t{say(second)}\t{owners.NEAR_WORDS[pair['why']]}")
    if not pairs:
        print(f"no owner labels close to each other ({owners.NEAR_RULE})")
        return 0
    shown = f" (first {len(pairs)} shown)" if total > len(pairs) else ""
    print(f"{total} pair(s) of owner labels close to each other{shown} ({owners.NEAR_RULE}). "
          "A hint only: they still count as different people, so their rigs can check each "
          "other. If a pair is one person, revoke the rigs under one label and re-enroll "
          "them under the other.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.workers",
                                     description="Enroll, revoke and list workers.")
    parser.add_argument("--db", type=Path, default=None, help=config.DB_HELP)
    sub = parser.add_subparsers(dest="cmd", required=True)
    enr = sub.add_parser("enroll", help="make a one-time enrollment code")
    enr.add_argument("--owner", required=True, help="who runs the rig (one label per person)")
    enr.add_argument("--ttl", type=int, default=86400, help="seconds until the code expires")
    enr.add_argument("--practice", action="store_true",
                     help="needed (and only allowed) on a practice ledger: the rig is a test "
                          "rig whose points are never signed or published")
    rev = sub.add_parser("revoke", help="block a worker's key")
    rev.add_argument("worker_id")
    sub.add_parser("list", help="list workers (never shows keys)")
    sub.add_parser("near", help="list owner labels close to each other, like bob and bobby "
                                "(a hint: they may be one person)")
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
    if args.cmd in ("enroll", "revoke"):
        note = config.tool_ledger_note(args.db, source)
        if note:
            print(note, file=sys.stderr)
    try:
        ledger = Ledger(args.db)
    except ledger_role.NotLiveLedger as exc:  # `ledger-role-v1`: a backup, never written
        print(str(exc), file=sys.stderr)
        return 2
    if args.cmd in ("list", "near"):
        now = int(time.time())  # read-only
    else:
        try:
            # `ledger-clock-v1`: never earlier than the newest time already in the ledger.
            now = ledger_clock.tool_now(ledger.latest_time())
        except (ledger_clock.ClockBehindError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "near":
        return print_near(ledger)
    if args.cmd == "enroll":
        # `practice-guard-v1`: before anything is made.
        practice = ledger.is_practice()
        if practice and not args.practice:
            print(practice_refusal(str(args.db)), file=sys.stderr)
            return 2
        if args.practice and not practice:
            print(not_practice_refusal(str(args.db)), file=sys.stderr)
            return 2
        # `owner-near-v1`: labels this one is close to, looked up before the code exists.
        near, near_total = ledger.near_owners(args.owner)
        try:
            code, expires_at = issue_code(ledger, args.owner, args.ttl, now)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except CoordinatorPaused as exc:
            print(f"coordinator is paused (since {exc.since}); no new rigs until "
                  "`python -m app.incident resume`", file=sys.stderr)
            return 3
        print(code)
        print(f"owner={owners.canonical(args.owner)} expires_at={expires_at} (single use; share it privately)",
              file=sys.stderr)
        if practice:
            print(f"{PRACTICE_NOTICE} Test rigs only.", file=sys.stderr)
        if near:
            print(owners.near_notice(args.owner, near, near_total), file=sys.stderr)
        # `handover-handout-v1`: read COORDINATOR_SIGNING_KEY_FILE and
        # COORDINATOR_HANDOVER_PUBLIC_KEY from the coordinator's .env too, as it does.
        config.load_env_file()
        for line in key_handout_lines(args.db):
            print(line, file=sys.stderr)
        return 0
    if args.cmd == "revoke":
        if not ledger.has_worker(args.worker_id):
            print(f"unknown worker: {args.worker_id}", file=sys.stderr)
            return 1
        changed = ledger.revoke_worker(args.worker_id, now)
        print("revoked" if changed else "already revoked")
        return 0
    for w in ledger.list_workers():
        state = "revoked" if w["revoked_at"] is not None else (
            "active" if w["has_key"] else "no key (re-enroll)")
        # Names are checked on the way in since 0.5.52, but an older ledger can hold
        # anything, so they are printed safely (`operator-screen-v1`).
        print(f"{say(w['worker_id'])}\towner={say(w['owner'] or '-')}\t{state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
