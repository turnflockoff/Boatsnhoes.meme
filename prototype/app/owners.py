"""Owner labels and worker ids that look the same (`owner-name-v1`, code audit pass 27;
`owner-name-v2`, pass 48).

The rule "rigs with the same owner never audit or break ties on each other's results"
(threat model #2, #3, #6) is only as good as the owner label. The operator types that label
each time they make an enrollment code, so the same person can easily end up as `Alice` one
day and `alice` the next, or `bob-smith` and `bob_smith`. Before this rule those were
different owners, and one person's second rig could re-run (and confirm) their first rig's
answer.

  * Owner labels are saved in lower case (`canonical`), and every owner comparison in the
    ledger ignores letter case, which also covers labels written by older code.
  * A new label that matches an existing one once `.`, `_` and `-` are dropped
    (`owner_key`), but isn't the same label, is refused with the existing name, so the
    operator either types that exact name or picks a clearly different one.
  * Worker ids are chosen by the rig at registration. One that matches an existing worker
    id once letter case and `.`, `_`, `-`, `:` are ignored (`worker_key`) is refused, so a
    new rig can't call itself `WK-A` or `wk_a` next to `wk-a` on the operator's screens.

`owner-name-v2` (0.5.102): both keys also fold look-alike characters, so `b0b` reads as
`bob`, `a1ice` and `AIice` as `alice`, `rnike` as `mike`, `vvill` as `will`, and `rig-0`,
`RIG-I` and `rig-l` as `rig-o` / `rig-1`. Folded: `0`->`o`; `1` and `i`->`l` (capital `I`
is lower-cased first); then `rn`->`m` and `vv`->`w`. Left apart on purpose: `5`/`s`, `8`/`b`
and `2`/`z` (alike only in upper case, and `rig-8` beside `rig-b` is a normal pair), and
digit order (`rig-10` and `rig-01` stay different). Rows written before a rule are not
changed or merged: `lookalike_groups` lists them for operator health instead.

Not covered: spelling variants, letters from other alphabets (labels and ids are ASCII by
their pattern), or one person using two genuinely different names. Labels are still only as
good as the operator's hand-out (threat model #2).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable

OWNER_RULE = "owner-name-v2"

_OWNER_SEPARATORS = re.compile(r"[._-]")
_WORKER_SEPARATORS = re.compile(r"[._:-]")
# Single characters first, then pairs, so `rn` and `vv` are matched after `1`/`i` -> `l`.
_LOOKALIKE_CHARS = str.maketrans({"0": "o", "1": "l", "i": "l"})
_LOOKALIKE_PAIRS = (("rn", "m"), ("vv", "w"))


class OwnerLookalike(ValueError):
    """A new owner label or worker id reads as an existing, different one."""

    def __init__(self, kind: str, existing: str) -> None:
        super().__init__(lookalike_message(kind, existing))
        self.kind = kind
        self.existing = existing


def canonical(owner: str) -> str:
    """How an owner label is saved: lower case. Labels are ASCII (see the model's pattern)."""
    return owner.lower()


def _fold(text: str) -> str:
    """Lower case, then look-alike characters folded to one of them (`owner-name-v2`)."""
    text = text.lower().translate(_LOOKALIKE_CHARS)
    for pair, single in _LOOKALIKE_PAIRS:
        text = text.replace(pair, single)
    return text


def owner_key(owner: str) -> str:
    """Owner labels with the same key read as the same person."""
    return _fold(_OWNER_SEPARATORS.sub("", owner))


def worker_key(worker_id: str) -> str:
    """Worker ids with the same key read as the same rig."""
    return _fold(_WORKER_SEPARATORS.sub("", worker_id))


def lookalike_groups(names: Iterable[str], key: Callable[[str], str],
                     limit: int) -> tuple[list[list[str]], int]:
    """Groups of two or more different names with the same key, each sorted, sorted by
    first name; at most `limit` groups, plus how many there are in all."""
    by_key: dict[str, set[str]] = {}
    for name in names:
        by_key.setdefault(key(name), set()).add(name)
    groups = sorted(sorted(group) for group in by_key.values() if len(group) > 1)
    return groups[:limit], len(groups)


def _say(text: str, limit: int = 80) -> str:
    """A stored name in a message: printable ASCII only, cut short. The message goes to the
    operator's terminal, logs and HTTP replies."""
    clean = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)
    return clean if len(clean) <= limit else clean[:limit] + "..."


def lookalike_name(existing: str) -> str:
    """A stored owner label, safe to put in a message (printable ASCII, cut short)."""
    return _say(existing)


def lookalike_message(kind: str, existing: str) -> str:
    if kind == "owner":
        return (f"owner looks like the existing owner '{_say(existing)}' (only case, . _ - or "
                f"look-alikes like 0/o 1/l rn/m differ); use exactly that name if it's the "
                f"same person, or a clearly different one")
    return (f"worker id looks like the existing worker '{_say(existing)}' (only case, . _ - : "
            f"or look-alikes like 0/o 1/l differ); pick a clearly different id")
