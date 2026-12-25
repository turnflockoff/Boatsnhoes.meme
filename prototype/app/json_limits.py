"""Limits for reading JSON from strangers, standard library only (`bare-python-v1`, 0.5.236).

  MAX_JSON_DEPTH / json_depth   how deeply brackets nest, counted without parsing.
  parser_encoding               which encoding Python's JSON reader would read bytes in
                                (`utf8-body-v1`, 0.5.253: UTF-16/32 hid nesting from the count).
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

_STRING = re.compile(rb'"(?:[^"\\]|\\.)*"', re.DOTALL)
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
    brackets = _STRING.sub(b"", raw).translate(None, _NOT_BRACKETS)
    depth = deepest = 0
    for b in brackets:
        depth += 1 if b in (0x5B, 0x7B) else -1  # [ {  vs  ] }
        deepest = max(deepest, depth)
    return deepest


def finite_float(text: str) -> float:
    """`parse_float` hook: `1e400` would otherwise quietly become infinity."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number too big")
    return value
