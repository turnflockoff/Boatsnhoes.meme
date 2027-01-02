"""Limits for reading JSON from strangers, standard library only (`bare-python-v1`, 0.5.236).

  MAX_JSON_DEPTH / json_depth   how deeply brackets nest, counted without parsing, in time
                                in step with the body's size (`linear-depth-v1`, 0.5.347:
                                a string that never closed made it quadratic, ~5 minutes
                                for one 256 KB request body).
  parser_encoding               which encoding Python's JSON reader would read bytes in
                                (`utf8-body-v1`, 0.5.253: UTF-16/32 hid nesting from the count).
  strict_problem                a key twice or `NaN` in bytes Python's reader would take
                                (`strict-body-v1`, 0.5.254: the coordinator kept the last copy).
  finite_float                  `parse_float` hook that refuses numbers like `1e400`.

These lived in `app/input_limits.py` (the coordinator's web middleware, which imports
FastAPI) and `app/worker_guard.py` (the worker's network code, which imports httpx).
`app/json_file.py` only needed these three names, but importing them pulled in both
packages, so `python3 -m app.phase3_check` on a rig's plain `python3`, the way USER_TODO
says to run it, stopped with "No module named 'fastapi'" before reading a byte. Both old
modules re-export the names, so existing callers keep working.
"""
from __future__ import annotations

import json
import math
import re

# No coordinator request nests deeper than 2 (an object holding a list of names).
MAX_JSON_DEPTH = 32

# `linear-depth-v1` (0.5.347): a string runs to its closing quote or, if it never closes, to
# the end of the body (group 1 is then empty or one backslash). Up to 0.5.346 only a closed
# string matched, so on `"` followed by many `\"` pairs every quote started an attempt that
# read to the end and failed: n^2/2 steps, about five minutes for one 256 KB request. Now
# every attempt succeeds, so none is repeated.
_STRING = re.compile(rb'"(?:[^"\\]|\\.)*("|\\?\Z)', re.DOTALL)


def _drop_closed_string(match: re.Match[bytes]) -> bytes:
    """A closed string's brackets aren't structure; an unclosed one's are still counted,
    as they always were (the JSON reader refuses the body there anyway)."""
    return b"" if match.group(1) == b'"' else match.group(0)
_NOT_BRACKETS = bytes(b for b in range(256) if b not in b"[]{}")


def parser_encoding(raw: bytes) -> str:
    """The encoding Python's `json.loads` will read `raw` in: "utf-8", "utf-8-sig", or a
    UTF-16/UTF-32 name when the bytes start with that mark or have zero bytes where those
    encodings put them (`utf8-body-v1`). FastAPI hands request bodies to `json.loads` as
    bytes, so this is what the coordinator would read."""
    return json.detect_encoding(raw)


def json_depth(raw: bytes) -> int:
    """The deepest bracket nesting in `raw`, ignoring brackets inside JSON strings.
    Doesn't check the JSON is valid; the framework's parser does that afterwards.

    `utf8-body-v1`: bytes Python's reader would take as UTF-16 or UTF-32 are counted in the
    text it would see. Counted raw, one character there can carry a `"` byte (U+2200 is
    `00 22` in UTF-16-LE), which paired the wrong quotes and hid 10,000 levels as 1."""
    encoding = parser_encoding(raw)
    if encoding not in ("utf-8", "utf-8-sig"):
        try:
            raw = raw.decode(encoding).encode("utf-8")
        except UnicodeDecodeError:
            pass  # the parser can't read it either; count what is there
    brackets = _STRING.sub(_drop_closed_string, raw).translate(None, _NOT_BRACKETS)
    depth = deepest = 0
    for b in brackets:
        depth += 1 if b in (0x5B, 0x7B) else -1  # [ {  vs  ] }
        deepest = max(deepest, depth)
    return deepest


class _NotStrict(ValueError):
    """Raised inside `strict_problem`'s parse; carries the plain-words reason."""


def _refuse_constant(name: str) -> object:
    raise _NotStrict(f"{name} is not JSON; send a number or null")


def _refuse_twice(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            shown = "".join(c if " " <= c <= "~" else "?" for c in key[:40])
            raise _NotStrict(f"key {shown!r} appears twice in one object; send each key once")
        out[key] = value
    return out


def strict_problem(raw: bytes) -> str | None:
    """Why `raw` is JSON Python's reader takes but strict JSON refuses, else None
    (`strict-body-v1`, 0.5.254).

    Read exactly as FastAPI reads a request body (`json.loads` on the bytes), plus two
    rules the project's file readers (`app/json_file.py`) already keep: no key twice in
    one object (Python keeps the last copy, many other readers the first, so the same
    bytes meant two different jobs) and no `NaN`/`Infinity`/`-Infinity` (not JSON at all).
    Keys are compared after escapes are undone, so `"p\\u0061yload"` is `"payload"`.
    Anything that isn't JSON at all returns None: the framework refuses it as before.
    Callers check the nesting first (`json_depth`), so this never recurses deeply."""
    try:
        json.loads(raw, parse_constant=_refuse_constant, object_pairs_hook=_refuse_twice)
    except _NotStrict as exc:
        return str(exc)
    except (ValueError, RecursionError):  # not JSON, not UTF-8, a 4,300-digit number...
        return None
    return None


def finite_float(text: str) -> float:
    """`parse_float` hook: `1e400` would otherwise quietly become infinity."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number too big")
    return value
