"""Files CI trusts from the repo are read with the strict JSON rules (`repo-json-v1`).

`licenses.json` (which licenses are allowed and what each locked package is) and
`vuln-exceptions.json` (known security problems a person accepted) decide whether CI passes,
and CI runs on pull requests from strangers. Both were read with a plain
`json.loads(path.read_text())`, so a reviewer and the checker could read the same file
differently. The coordinator's key history (`<key>.history.json`) was read the same way.

Every test goes through the real command (`main`) or loader, and each checks that nothing
was passed, fetched or trusted on a refused file.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from app import deps_check as dc
from app import key_rotation as kr
from app import vuln_check as vc

PROTO = Path(__file__).resolve().parent.parent
LICENSES_TEXT = (PROTO / "licenses.json").read_text(encoding="utf-8")
HIDDEN = {"package": "pytest", "id": "GHSA-hide-hide-hide",
          "reason": "a hidden exception that nobody reviewed at all",
          "reviewed": "2026-12-01", "expires": "2027-01-01"}


def _append_key(text: str, key: str, value_json: str) -> str:
    """Add `"key": value` as the last member of the top-level object in `text`."""
    body = text.rstrip()
    assert body.endswith("}")
    return body[:-1].rstrip() + f',\n  "{key}": {value_json}\n}}\n'


def _within(seconds: float, fn, *args):
    """Run fn(*args) in a thread; fail (instead of hanging the suite) if it takes too long."""
    out: dict = {}

    def run():
        try:
            out["value"] = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - handed back to the test
            out["error"] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"still running after {seconds} s (hung on the file)"
    if "error" in out:
        raise out["error"]
    return out["value"]


def _no_traceback(text: str) -> None:
    assert "Traceback" not in text and "RecursionError" not in text


def _lock_args(tmp_path: Path, licenses: Path) -> list[str]:
    return ["lock", "--lock", str(PROTO / "requirements.lock"),
            "--requirements", str(PROTO / "requirements.txt"), "--licenses", str(licenses)]


def _deps(tmp_path: Path, capsys, licenses_text: str | bytes) -> tuple[int, str]:
    p = tmp_path / "licenses.json"
    if isinstance(licenses_text, bytes):
        p.write_bytes(licenses_text)
    else:
        p.write_text(licenses_text, encoding="utf-8")
    code = dc.main(_lock_args(tmp_path, p))
    cap = capsys.readouterr()
    return code, cap.out + cap.err


class NoFetch:
    """A PyPI stand-in that records any lookup: a refused exceptions file must stop first."""

    def __init__(self):
        self.calls = 0

    def __call__(self, name, version):
        self.calls += 1
        return {"vulnerabilities": []}


def _vulns(tmp_path: Path, capsys, exceptions: str | bytes | Path) -> tuple[int, str, int]:
    if isinstance(exceptions, Path):
        p = exceptions
    else:
        p = tmp_path / "vuln-exceptions.json"
        if isinstance(exceptions, bytes):
            p.write_bytes(exceptions)
        else:
            p.write_text(exceptions, encoding="utf-8")
    fetch = NoFetch()
    code = vc.main(["--lock", str(PROTO / "requirements.lock"), "--exceptions", str(p)],
                   fetch=fetch)
    cap = capsys.readouterr()
    return code, cap.out + cap.err, fetch.calls


EMPTY_EXCEPTIONS = json.dumps({"schema": vc.EXCEPTIONS_SCHEMA, "exceptions": []}, indent=2)


# -- licenses.json -------------------------------------------------------------------------
def test_real_licenses_file_still_passes(tmp_path, capsys):
    code, out = _deps(tmp_path, capsys, LICENSES_TEXT)
    assert code == 0, out


def test_licenses_allowed_list_written_twice_is_refused(tmp_path, capsys):
    """A second "allowed" list at the bottom quietly allowed AGPL: a reviewer reads the
    first list, the checker used the last."""
    allowed = json.loads(LICENSES_TEXT)["allowed"] + ["AGPL-3.0-only"]
    code, out = _deps(tmp_path, capsys, _append_key(LICENSES_TEXT, "allowed", json.dumps(allowed)))
    assert code == 2
    assert "allowed appears twice" in out
    assert "pass" not in out.lower()  # stopped before any check ran


def test_licenses_key_twice_inside_a_package_is_refused(tmp_path, capsys):
    data = json.loads(LICENSES_TEXT)
    name = next(iter(data["packages"]))
    entry = data["packages"][name]
    text = LICENSES_TEXT.replace(f'"license": "{entry["license"]}"',
                                 f'"license": "AGPL-3.0-only", "license": "{entry["license"]}"', 1)
    assert text != LICENSES_TEXT
    code, out = _deps(tmp_path, capsys, text)
    assert code == 2 and "license appears twice" in out


def test_licenses_same_package_under_two_spellings_is_refused(tmp_path, capsys):
    """`Annotated_Doc` and `annotated-doc` are the same package to pip; the checker kept
    whichever came last, so a refused license could hide behind an allowed one."""
    data = json.loads(LICENSES_TEXT)
    name = next(iter(data["packages"]))
    other = name.replace("-", "_").title()
    assert other != name
    packages = {other: dict(data["packages"][name], license="AGPL-3.0-only"), **data["packages"]}
    data["packages"] = packages
    code, out = _deps(tmp_path, capsys, json.dumps(data, indent=2))
    assert code == 2
    assert f"lists {name} twice" in out and other in out


def test_licenses_nan_is_refused(tmp_path, capsys):
    code, out = _deps(tmp_path, capsys, _append_key(LICENSES_TEXT, "x", "NaN"))
    assert code == 2 and "NaN is not JSON" in out


def test_licenses_nested_too_deep_is_one_line_not_a_traceback(tmp_path, capsys):
    text = _append_key(LICENSES_TEXT, "x", "[" * 100_000 + "]" * 100_000)
    code, out = _deps(tmp_path, capsys, text)
    assert code == 2 and "nested deeper" in out
    _no_traceback(out)


def test_licenses_byte_order_mark_says_how_to_fix(tmp_path, capsys):
    code, out = _deps(tmp_path, capsys, b"\xef\xbb\xbf" + LICENSES_TEXT.encode("utf-8"))
    assert code == 2 and "byte-order mark" in out and "save it as plain UTF-8" in out


def test_licenses_not_utf8_is_one_line(tmp_path, capsys):
    code, out = _deps(tmp_path, capsys, LICENSES_TEXT.encode("utf-8") + b"\xff")
    assert code == 2 and "not UTF-8" in out
    _no_traceback(out)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_licenses_named_pipe_is_refused_not_waited_on(tmp_path, capsys):
    pipe = tmp_path / "licenses.json"
    os.mkfifo(pipe)
    code = _within(5, dc.main, _lock_args(tmp_path, pipe))
    cap = capsys.readouterr()
    assert code == 2 and "not a regular file" in cap.err


def test_licenses_too_big_is_refused(tmp_path, capsys):
    big = _append_key(LICENSES_TEXT, "x", json.dumps("a" * (dc.MAX_REPO_FILE_BYTES + 1)))
    code, out = _deps(tmp_path, capsys, big)
    assert code == 2 and "too big" in out


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_lock_and_requirements_named_pipe_are_refused(tmp_path, capsys):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    lic = PROTO / "licenses.json"
    code = _within(5, dc.main, ["lock", "--lock", str(pipe), "--licenses", str(lic)])
    assert code == 2 and "not a regular file" in capsys.readouterr().err
    code = _within(5, dc.main, ["lock", "--lock", str(PROTO / "requirements.lock"),
                                "--requirements", str(pipe), "--licenses", str(lic)])
    assert code == 2 and "not a regular file" in capsys.readouterr().err


def test_lock_not_utf8_is_one_line(tmp_path, capsys):
    lock = tmp_path / "requirements.lock"
    lock.write_bytes((PROTO / "requirements.lock").read_bytes() + b"# caf\xe9\n")
    code = dc.main(["lock", "--lock", str(lock), "--requirements", str(PROTO / "requirements.txt"),
                    "--licenses", str(PROTO / "licenses.json")])
    err = capsys.readouterr().err
    assert code == 2 and "not UTF-8" in err
    _no_traceback(err)


# -- vuln-exceptions.json ------------------------------------------------------------------
def test_missing_exceptions_file_still_means_none(tmp_path):
    assert vc.load_exceptions(tmp_path / "missing.json")["exceptions"] == []


def test_exceptions_list_written_twice_is_refused_before_any_lookup(tmp_path, capsys):
    """The reviewer sees `"exceptions": []` at the top; the checker used a second list,
    with an exception nobody reviewed, at the bottom."""
    text = _append_key(EMPTY_EXCEPTIONS, "exceptions", json.dumps([HIDDEN]))
    assert vc.load_exceptions  # the real loader, through the real command:
    code, out, calls = _vulns(tmp_path, capsys, text)
    assert code == 2 and "exceptions appears twice" in out
    assert calls == 0


def test_exception_date_written_twice_is_refused(tmp_path, capsys):
    one = json.dumps(HIDDEN).replace('"expires": "2027-01-01"',
                                     '"expires": "2026-12-02", "expires": "2027-01-01"')
    text = json.dumps({"schema": vc.EXCEPTIONS_SCHEMA, "exceptions": []}).replace("[]", f"[{one}]")
    code, out, calls = _vulns(tmp_path, capsys, text)
    assert code == 2 and "expires appears twice" in out and calls == 0


@pytest.mark.parametrize("bad, words", [
    (_append_key(EMPTY_EXCEPTIONS, "x", "Infinity"), "Infinity is not JSON"),
    (_append_key(EMPTY_EXCEPTIONS, "x", "[" * 100_000 + "]" * 100_000), "nested deeper"),
    (b"\xef\xbb\xbf" + EMPTY_EXCEPTIONS.encode(), "byte-order mark"),
    (EMPTY_EXCEPTIONS.encode() + b"\xff", "not UTF-8"),
])
def test_exceptions_file_not_plain_json_is_one_line(tmp_path, capsys, bad, words):
    code, out, calls = _vulns(tmp_path, capsys, bad)
    assert code == 2 and words in out and calls == 0
    _no_traceback(out)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_exceptions_named_pipe_is_refused_not_waited_on(tmp_path, capsys):
    pipe = tmp_path / "vuln-exceptions.json"
    os.mkfifo(pipe)
    code, out, calls = _within(5, _vulns, tmp_path, capsys, pipe)
    assert code == 2 and "not a regular file" in out and calls == 0


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_vuln_check_lock_named_pipe_is_refused(tmp_path, capsys):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    fetch = NoFetch()
    code = _within(5, vc.main, ["--lock", str(pipe), "--exceptions",
                                str(PROTO / "vuln-exceptions.json")], fetch)
    assert code == 2 and "not a regular file" in capsys.readouterr().err and fetch.calls == 0


# -- the coordinator's key history ---------------------------------------------------------
def test_missing_history_is_still_empty(tmp_path):
    assert kr.load_history(tmp_path / "missing.json") == []


def test_history_with_rotations_written_twice_is_refused(tmp_path):
    p = tmp_path / "k.history.json"
    p.write_text('{"format": "%s", "rotations": [], "rotations": [{"sequence": 1}]}'
                 % kr.HISTORY_FORMAT)
    with pytest.raises(kr.RotationError, match="rotations appears twice"):
        kr.load_history(p)


def test_history_nested_too_deep_is_a_rotation_error(tmp_path):
    p = tmp_path / "k.history.json"
    p.write_text('{"format": "%s", "rotations": %s}'
                 % (kr.HISTORY_FORMAT, "[" * 100_000 + "]" * 100_000))
    with pytest.raises(kr.RotationError, match="nested deeper"):
        kr.load_history(p)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_history_named_pipe_is_a_rotation_error_not_a_hang(tmp_path):
    p = tmp_path / "k.history.json"
    os.mkfifo(p)
    with pytest.raises(kr.RotationError, match="not a regular file"):
        _within(5, kr.load_history, p)


def test_size_limit_stays_a_few_mib():
    """The tests above build their too-big file from the constant, so pin the constant too."""
    assert dc.MAX_REPO_FILE_BYTES == 4 * 1024 * 1024


def test_exceptions_path_that_is_a_folder_is_refused_not_read_as_none(tmp_path, capsys):
    """Only a file that isn't there means "no exceptions"; anything else stops the check."""
    folder = tmp_path / "vuln-exceptions.json"
    folder.mkdir()
    code, out, calls = _vulns(tmp_path, capsys, folder)
    assert code == 2 and "not a regular file" in out and calls == 0
