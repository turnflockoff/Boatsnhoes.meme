"""`missing-packages-v1`: a tool started without the project's packages says how to get them.

Most `python -m app.<tool>` commands need the pinned packages from `requirements.lock`
(httpx, python-dotenv, cryptography, packaging, ...). Started from a fresh clone with a
plain `python3`, as the Stay Safe page's download check and USER_TODO's signer step did
until 0.5.237, 19 of the 35 tools stopped with a Python traceback ending in
`ModuleNotFoundError: No module named 'packaging'` (or 'dotenv', 'httpx', ...), which says
nothing about what to do and looks like a broken download to someone checking one.

`install()` (called from `app/__init__.py`) puts a small `sys.excepthook` in front of
Python's own. It only speaks when all of these hold, and otherwise hands the error to the
previous hook unchanged (the normal traceback):

  * the error is a `ModuleNotFoundError` that reached the top uncaught;
  * the missing module is one a package in `requirements.lock` provides (never a standard
    library module, never one of this project's own modules: those are real bugs);
  * the program that is running is one of this project's (`python -m app.<tool>` or
    `demo_worker.py`), so importing `app` from elsewhere changes nothing.

It then prints a few plain lines: which tool, which package, which Python, the two
commands that install the pinned packages (or the one for the venv that is active), and
whether the tool had done anything yet. The exit code stays Python's 1.

This file must stay standard library only and keep parsing on Python 3.8: the rig tools
and the volunteer probe import `app` on a bare `python3` (`bare-python-v1`).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import TracebackType
from typing import Callable, Dict, FrozenSet, Optional, Type

RULE = "missing-packages-v1"

PROTOTYPE = Path(__file__).resolve().parent.parent
LOCK_FILE = PROTOTYPE / "requirements.lock"
APP_DIR = PROTOTYPE / "app"

# Locked distribution name (normalised) -> the module it is imported as, where the two
# differ by more than case and "-"/"_". tests/test_missing_packages.py checks every locked
# package against this table, so a new package with an odd module name fails a test.
IMPORT_NAMES: Dict[str, str] = {
    "python-dotenv": "dotenv",
    "pyyaml": "yaml",
    "opentelemetry-api": "opentelemetry",
}
# Modules a locked package installs besides the one named after it.
EXTRA_MODULES: Dict[str, str] = {
    "_pytest": "pytest",
    "_cffi_backend": "cffi",
}

_LOCK_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==")
_MAX_LOCK_BYTES = 1 << 20

_installed = False
_previous: Optional[Callable[..., object]] = None


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_packages(lock_file: Path = LOCK_FILE) -> Dict[str, str]:
    """Module name -> locked distribution name, read from `requirements.lock`.

    Empty when the file can't be read (the hook then stays out of the way)."""
    try:
        with open(lock_file, "rb") as handle:
            raw = handle.read(_MAX_LOCK_BYTES + 1)
    except OSError:
        return {}
    if len(raw) > _MAX_LOCK_BYTES:
        return {}
    text = raw.decode("utf-8", "replace")
    modules: Dict[str, str] = {}
    for line in text.splitlines():
        match = _LOCK_LINE.match(line)
        if not match:
            continue
        dist = normalise(match.group(1))
        module = IMPORT_NAMES.get(dist, dist.replace("-", "_"))
        modules[module] = dist
    for module, dist in EXTRA_MODULES.items():
        if dist in modules.values():
            modules[module] = dist
    return modules


def _stdlib_names() -> FrozenSet[str]:
    return frozenset(getattr(sys, "stdlib_module_names", ()))


def _main_file_from(tb: Optional[TracebackType], main: object) -> Optional[str]:
    """The file the main program's own code came from, read off the traceback.

    `main-file-313-v1`: Python 3.13 removes `__main__.__file__` (and `__cached__`) when a
    script ends, BEFORE it calls `sys.excepthook` for an error the script didn't catch;
    3.8 to 3.12 still have it there. So on 3.13, `python3 demo_worker.py` on a fresh clone
    showed the bare traceback this file exists to replace. The script's own top-level
    frame still knows its file: it is the frame running module code (`<module>`) in the
    main module's own namespace, and since 3.9 Python gives a script's code its absolute path."""
    namespace = getattr(main, "__dict__", None)
    if namespace is None:
        return None
    while tb is not None:
        frame = tb.tb_frame
        if frame.f_globals is namespace and frame.f_code.co_name == "<module>":
            return frame.f_code.co_filename
        tb = tb.tb_next
    return None


def running_tool(tb: Optional[TracebackType] = None) -> Optional[str]:
    """How the running program was started, if it is one of this project's tools.

    `tb` is the uncaught error's traceback, used when `__main__.__file__` is already gone
    (Python 3.13, see `_main_file_from`)."""
    main = sys.modules.get("__main__")
    if main is None:
        return None
    spec = getattr(main, "__spec__", None)
    name = getattr(spec, "name", None) or ""
    if name == "app" or name.startswith("app."):
        return "python -m " + (name[:-len(".__main__")] if name.endswith(".__main__") else name)
    path = getattr(main, "__file__", None)
    if not path and spec is None:
        path = _main_file_from(tb, main)
    if path:
        try:
            here = Path(path).resolve()
        except (OSError, RuntimeError):
            return None
        if here.parent == PROTOTYPE and here.suffix == ".py":
            return "python " + here.name
    return None


def _ours(filename: str) -> bool:
    # Frozen and generated code ("<frozen runpy>", "<string>") is never ours.
    if not filename.endswith(".py") or not os.path.isabs(filename):
        return False
    try:
        here = Path(filename).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return here == PROTOTYPE / here.name or APP_DIR in here.parents


def stopped_while_loading(tb: Optional[TracebackType]) -> bool:
    """True when every frame of this project's code in `tb` is a module body, i.e. the
    error came from an import at the top of a file and no function had run yet."""
    while tb is not None:
        code = tb.tb_frame.f_code
        if _ours(code.co_filename) and code.co_name != "<module>":
            return False
        tb = tb.tb_next
    return True


def explain(exc: BaseException, tb: Optional[TracebackType]) -> Optional[str]:
    """The plain message for `exc`, or None when this hook should stay out of the way."""
    if not isinstance(exc, ModuleNotFoundError):
        return None
    missing = (getattr(exc, "name", None) or "").split(".")[0]
    if not missing or missing == "app" or missing in _stdlib_names():
        return None
    tool = running_tool(tb)
    if tool is None:
        return None
    dist = locked_packages().get(missing)
    if dist is None:
        return None
    python = sys.executable or "python3"
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    lines = [
        "%s can't run here: the package %s isn't installed for this Python (%s)."
        % (tool, dist if dist == missing else "%s (imported as %s)" % (dist, missing), python),
    ]
    if getattr(sys.flags, "no_site", 0):
        lines.append("This Python was started with -S, which hides installed packages: if "
                     "they are installed, start it without -S. If not:")
    if in_venv:
        pip = os.path.join(sys.prefix, "bin", "pip")
        lines.append("This venv (%s) is missing it. Install the project's pinned packages "
                     "into it, from the prototype folder:" % sys.prefix)
        lines.append("    %s install --require-hashes -r requirements.lock" % pip)
    else:
        lines.append("Install the project's pinned packages once, from the prototype folder "
                     "(each file is checked against its sha256 in requirements.lock):")
        lines.append("    python3 -m venv .venv")
        lines.append("    .venv/bin/pip install --require-hashes -r requirements.lock")
        lines.append("then run it with .venv/bin/python instead of python3 "
                     "(or run '. .venv/bin/activate' first).")
    if stopped_while_loading(tb):
        lines.append("Nothing was run: it stopped while loading its code.")
    else:
        lines.append("It stopped partway, the first time it needed %s; what it printed "
                     "above is all it did." % missing)
    lines.append("[%s]" % RULE)
    return "\n".join(lines)


def _hook(exc_type: Type[BaseException], exc: BaseException,
          tb: Optional[TracebackType]) -> None:
    try:
        message = explain(exc, tb)
    except Exception:  # never let the helper hide the real error
        message = None
    if message is None:
        previous = _previous or sys.__excepthook__
        previous(exc_type, exc, tb)
        return
    try:
        sys.stdout.flush()
    except Exception:
        pass
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


def install() -> None:
    """Put the hook in front of the current `sys.excepthook` (once per process)."""
    global _installed, _previous
    if _installed:
        return
    _previous = sys.excepthook
    sys.excepthook = _hook
    _installed = True
