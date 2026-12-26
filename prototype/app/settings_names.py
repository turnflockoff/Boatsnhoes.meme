"""Setting names checked before they are trusted (`settings-names-v1`, code audit pass 32).

Settings come from `.env` (read by python-dotenv) and from the program's environment. Both
were read by name only: a name nobody asks for is ignored without a word. So a typo in
`.env` quietly left a protection off while the owner believed it was on, for example:

- `POINTS_TABLES=...` (one letter extra): whoever queues a job picks its points again;
- `COORDINATOR_HANDOVER_PUBLIC_KY=...`: key handovers no longer need the offline key;
- `BNH_COORDINATOR_KY=...` on a rig: the worker trusts whatever key it is shown first;
- `auditor_pick=trusted-first`: names are case-sensitive, so the rule stayed "uniform";
- the same name written twice: only the LAST line counts, so `RATE_LIMIT_PER_MINUTE=60`
  near the top was undone by a forgotten `RATE_LIMIT_PER_MINUTE=0` further down;
- a line python-dotenv can't read (`TRUSTED PROXIES=...`) was skipped with a log line.

What this module does, for the coordinator (`config.get_settings`) and the worker:

- Refuses to start (one message listing every problem) when `.env` has a line it can't
  read, a name written twice, or a name that is not a setting but looks like one (same
  letters in another case, a close spelling, or a known name with its unit cut off).
- Warns (log line, and on the operator health page) about other unknown names in `.env`,
  about names in the environment that look like a typo of a setting (other programs put
  their own names there, so it can't refuse), and about a setting written in `.env` that
  the environment overrides (python-dotenv never replaces a value already set, so an edit
  to `.env` would do nothing).

Messages name settings and line numbers, never values: `.env` holds tokens and keys.

Since 0.5.136 (`env-file-v1`, app/env_file.py) the same check also refuses a `.env` that
other users on the machine can change, or read while it holds a token or code, or that
another account put there (python-dotenv also looks in every folder above the code).
"""
from __future__ import annotations

import difflib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from . import env_file

RULE = "settings-names-v1"

# Every name any part of the prototype reads. tests/test_settings_names.py checks this
# against the source code and .env.example, so a new setting can't be forgotten here.
COORDINATOR_SETTINGS = frozenset({
    "DATABASE_PATH", "LOG_FORMAT", "LOG_LEVEL", "COORDINATOR_SIGNING_KEY_FILE",
    "COORDINATOR_HANDOVER_PUBLIC_KEY", "LEASE_SECONDS", "MAX_ATTEMPTS", "AUDIT_RATE",
    "AUDIT_RATE_NEW", "AUDIT_RATE_SUSPECT", "AUDIT_NEW_UNTIL", "AUDIT_TRUST_DAYS",
    "TIEBREAK",
    "AUDITOR_ACTIVE_SECONDS", "AUDITOR_PICK", "TIEBREAK_DECIDES", "REWARD_SCORING",
    "PUBLIC_SETTLE_DELAY_SECONDS", "PUBLIC_COUNTS_INTERVAL_SECONDS",
    "RECHECK_DELAY_MIN_SECONDS", "RECHECK_DELAY_MAX_SECONDS", "RECHECK_RELEASE_TICK_SECONDS",
    "TEST_DELAY_MIN_SECONDS", "TEST_DELAY_MAX_SECONDS", "RELEASE_WITH_WORK_MAX_SECONDS",
    "AUDIT_ASSIGN_SECONDS", "AUDIT_DROP_WARN", "OPERATOR_TOKEN", "SUBMITTER_TOKEN",
    "POINTS_TABLE", "MAX_BODY_BYTES", "CLOCK_BEHIND_LIMIT_SECONDS", "CLOCK_STEP_WARN_SECONDS",
    "DISK_RESERVE_MB", "DISK_WARN_MB", "RATE_LIMIT_PER_MINUTE", "AUTH_FAILURE_LIMIT",
    "AUTH_FAILURE_WINDOW_SECONDS", "IPV6_CLIENT_PREFIX", "RATE_LIMIT_MAX_CLIENTS",
    "LOG_LINES_PER_CLIENT_PER_MINUTE", "LOG_LINES_PER_MINUTE",
    "TRUSTED_PROXIES", "ALLOWED_HOSTS",
    "REQUEST_DEADLINE_SECONDS", "MAX_CONNECTIONS", "MAX_CONNECTIONS_PER_ADDRESS",
    "REPLY_DEADLINE_SECONDS",
})
WORKER_SETTINGS = frozenset({
    "LLAMA_CLI", "MODEL_DIR", "MODEL_REGISTRY", "LLM_VK_DEVICE", "LLM_GPU_LAYERS",
    "LLM_THREADS", "BNH_ENROLLMENT_CODE", "BNH_COORDINATOR_KEY", "BNH_HANDOVER_KEY",
    "BNH_CARD_LOCK_DIR",
})
# No longer used; `config.get_settings` has its own message for it.
RETIRED_SETTINGS = frozenset({"PROTOTYPE_SECRET"})
KNOWN_SETTINGS = COORDINATOR_SETTINGS | WORKER_SETTINGS

# Ordinary names llama-cli is allowed to see (app/llm_runner.py): an owner may set a GPU
# driver option in `.env` on purpose, so these are never "unknown".
SYSTEM_NAMES = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "XDG_RUNTIME_DIR",
    "VK_ICD_FILENAMES", "VK_DRIVER_FILES",
})
SYSTEM_PREFIXES = ("MESA_", "RADV_", "GGML_VK_", "VK_")

# Settings whose value is a secret: whoever reads it can act as the operator, queue jobs,
# or enroll a rig. An unknown name is treated as secret when it looks like one.
SECRET_SETTINGS = frozenset({"OPERATOR_TOKEN", "SUBMITTER_TOKEN", "BNH_ENROLLMENT_CODE"})
_SECRET_LOOKING = re.compile(r"TOKEN|SECRET|PASS|KEY|CREDENTIAL|AUTH|COOKIE|CODE", re.IGNORECASE)

# How alike two names must be (difflib ratio) to call one a typo of the other.
CLOSE_RATIO = 0.8


class SettingsNameError(ValueError):
    """`.env` has a problem that would silently change a setting. The message lists every
    problem found, by name and line number, never by value."""


@dataclass
class Findings:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _is_allowed(name: str) -> bool:
    return (name in KNOWN_SETTINGS or name in RETIRED_SETTINGS or name in SYSTEM_NAMES
            or name.startswith(SYSTEM_PREFIXES))


def looks_secret(name: str) -> bool:
    """Whether a variable *name* looks like it holds a secret (TOKEN, KEY, CODE, ...). The one
    rule for the whole project (`run-env-v1`): `llm_runner` and `gpu_run` hold such variables
    back from the programs they start, and `gpu_run` refuses them as `--env`. Before 0.5.168
    each kept its own copy, and `gpu_run`'s had no CODE, so `--env BNH_ENROLLMENT_CODE=...`
    was accepted and written into a shareable report."""
    return bool(_SECRET_LOOKING.search(name))


def is_secret(name: str) -> bool:
    """A setting whose value must not be readable by other users (`env-file-v1`)."""
    if name in KNOWN_SETTINGS:
        return name in SECRET_SETTINGS
    return bool(_SECRET_LOOKING.search(name))


def looks_like(name: str) -> str | None:
    """The setting `name` was probably meant to be, or None. `name` itself is not known."""
    upper = name.upper()
    if upper in KNOWN_SETTINGS:
        return upper  # right letters, wrong case
    # A known name with its unit or last word cut off: RECHECK_DELAY_MAX, DISK_RESERVE.
    cut = sorted(k for k in KNOWN_SETTINGS if k.startswith(upper + "_"))
    if len(cut) == 1:
        return cut[0]
    close = difflib.get_close_matches(upper, sorted(KNOWN_SETTINGS), n=1, cutoff=CLOSE_RATIO)
    return close[0] if close else None


def _plain(text: str, limit: int = 60) -> str:
    """A name as it may be shown: printable ASCII only, cut short (it comes from a file)."""
    clean = "".join(ch if " " <= ch <= "~" else "?" for ch in text)
    return clean if len(clean) <= limit else clean[:limit] + "..."


def check(dotenv_path: str | Path | None, environ: Mapping[str, str]) -> Findings:
    """Look at `.env` (if there is one) and the environment. Never raises for a missing or
    unreadable file: a missing `.env` is normal, and python-dotenv would read nothing."""
    # bare-python-v1: imported here, not at the top, so `gpu_run` (which only needs
    # `looks_secret` and the name lists) runs on a rig's plain `python3`.
    from dotenv import dotenv_values
    from dotenv.parser import parse_stream

    found = Findings()
    text = None
    opened = None
    if dotenv_path:
        try:
            # `env-file-v1`: opened once; who owns it and who else can change it.
            opened = env_file.read(dotenv_path)
        except (OSError, UnicodeDecodeError) as exc:
            found.warnings.append(f".env could not be checked ({type(exc).__name__})")
        else:
            found.errors.extend(opened.errors)
            text = opened.text
    from_file: dict[str, list[int]] = {}
    secrets_set: set[str] = set()
    if text is not None:
        for binding in parse_stream(io.StringIO(text)):
            line = binding.original.line
            if binding.error:
                found.errors.append(f".env line {line} can't be read, so it would be skipped "
                                    "(write it as NAME=value, the name without spaces)")
                continue
            if binding.key is None:
                continue  # blank line or comment
            from_file.setdefault(binding.key, []).append(line)
            if binding.value and is_secret(binding.key):
                secrets_set.add(_plain(binding.key))
        # `env-file-v1`: a token or code in a file other users can read.
        found.errors.extend(env_file.secret_problems(dotenv_path, opened, secrets_set))
        for name, lines in from_file.items():
            shown = _plain(name)
            if len(lines) > 1:
                where = ", ".join(str(n) for n in lines)
                found.errors.append(f"{shown} is written {len(lines)} times in .env (lines "
                                    f"{where}); only the last one would count. Keep one.")
            if _is_allowed(name):
                continue
            meant = looks_like(name)
            if meant:
                found.errors.append(f"{shown} in .env (line {lines[0]}) is not a setting; "
                                    f"did you mean {meant}? It would be ignored.")
            else:
                found.warnings.append(f"{shown} in .env (line {lines[0]}) is not a setting "
                                      "any part of the prototype reads; it is ignored")
        # Values only matter when nothing above stops the start (reading them again would
        # also repeat python-dotenv's own "could not parse" line).
        values = {} if found.errors else dotenv_values(stream=io.StringIO(text))
        for name in sorted(set(from_file) & KNOWN_SETTINGS):
            in_file, in_env = values.get(name), environ.get(name)
            if in_file is not None and in_env is not None and in_file != in_env:
                found.warnings.append(f"{name} is set both in .env and in the environment "
                                      "with different values; the environment's value is "
                                      "used (python-dotenv never replaces it)")
    for name in sorted(environ):
        if name in from_file or _is_allowed(name):
            continue
        meant = looks_like(name)
        if meant:
            found.warnings.append(f"{_plain(name)} in the environment is not a setting; did "
                                  f"you mean {meant}? It is ignored")
    return found


def enforce(dotenv_path: str | Path | None, environ: Mapping[str, str]) -> list[str]:
    """Raise SettingsNameError listing every error; otherwise return the warnings."""
    found = check(dotenv_path, environ)
    if found.errors:
        raise SettingsNameError(f"settings not used as written or not safe ({RULE}, "
                                f"{env_file.RULE}); fix .env and start again:\n"
                                + "\n".join(f"  - {e}" for e in found.errors))
    return found.warnings
