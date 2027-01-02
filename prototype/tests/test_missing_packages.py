"""`missing-packages-v1`: a tool started without the project's packages says how to get them.

Found on 0.5.236 by running every `python -m app.<tool>` and `demo_worker.py` the way a
fresh clone runs them (Python's `-S`: no installed packages): 19 of 35 tools stopped with a
traceback ending `ModuleNotFoundError: No module named 'packaging'` ('dotenv', 'httpx',
'httpcore', 'cryptography', 'yaml'), among them `release verify`, which the Stay Safe page
asks strangers to run on a download, and `release keygen`, which USER_TODO asks the second
release signer to run on their own computer, neither with an install step before it.

The rule: no tool shows a traceback for a missing locked package; it prints which package,
which Python, the install commands (or the one for the active venv) and whether it had done
anything; every other error keeps Python's normal traceback.
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.metadata
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from app import missing_packages as mp

PROTO = Path(__file__).resolve().parents[1]
REPO = PROTO.parent
APP = PROTO / "app"


def _tools() -> list[str]:
    found = []
    for path in sorted(APP.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"""if __name__ == ["']__main__["']""", text):
            found.append(path.stem)
    return found


TOOLS = _tools()


def _fresh_python() -> str:
    """The Python a fresh clone runs `python3` with: the one this venv was made from, if any.

    `-S` stands in for "no packages installed". Up to Python 3.13 a venv's Python started
    with `-S` also forgot it was in a venv (that was `site`'s job), so the tests could run
    from a venv and still see what a fresh clone sees. Python 3.14 finds the venv while it
    starts, `-S` or not, so from a 3.14 venv every bare run was told "this venv is missing
    it" (true there) instead of the fresh-clone steps the tests check (found at 0.5.251).
    """
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        base = getattr(sys, "_base_executable", None)
        if base and base != sys.executable and os.path.isfile(base):
            return base
    return sys.executable


FRESH_PYTHON = _fresh_python()


def _bare(*args: str, cwd: Path = PROTO, python: str = FRESH_PYTHON
          ) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PYTHON") and k != "VIRTUAL_ENV"}
    return subprocess.run([python, *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def _s_mode_hides_packages() -> bool:
    probe = _bare("-S", "-c", "import httpx")
    return probe.returncode != 0 and "No module named 'httpx'" in probe.stderr


needs_s_mode = pytest.mark.skipif(not _s_mode_hides_packages(),
                                  reason="python -S still finds httpx on this machine")


def _assert_explained(proc: subprocess.CompletedProcess[str], tool: str) -> None:
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 1, (proc.returncode, proc.stderr)
    err = proc.stderr
    assert f"{tool} can't run here: the package " in err
    assert "isn't installed for this Python" in err
    assert "pip install --require-hashes -r requirements.lock" in err
    assert "python3 -m venv .venv" in err
    assert "-S" in err  # it says -S hides installed packages
    assert ("Nothing was run: it stopped while loading its code." in err
            or "It stopped partway, the first time it needed " in err)
    assert err.rstrip().endswith("[missing-packages-v1]")


def test_there_are_tools_to_check():
    assert len(TOOLS) >= 30
    assert {"release", "gpu_run", "workers", "signing"} <= set(TOOLS)


@needs_s_mode
@pytest.mark.parametrize("tool", TOOLS)
def test_no_tool_shows_a_traceback_without_packages(tool):
    proc = _bare("-S", "-m", f"app.{tool}", "--help")
    if proc.returncode == 0:
        assert "Traceback" not in proc.stderr
        return
    _assert_explained(proc, f"python -m app.{tool}")


@needs_s_mode
def test_most_tools_really_need_packages():
    """Guards the sweep above against passing because nothing needs a package."""
    explained = [t for t in ("release", "signing", "workers", "workflow_check", "submit")
                 if _bare("-S", "-m", f"app.{t}", "--help").returncode == 1]
    assert len(explained) == 5


@needs_s_mode
def test_release_verify_as_the_stay_safe_page_writes_it(tmp_path):
    proc = _bare("-S", "-m", "app.release", "verify", str(tmp_path / "release.json"),
                 "--signers", "../release-signers.json", "--root", str(tmp_path))
    _assert_explained(proc, "python -m app.release")
    assert "Nothing was run" in proc.stderr


@needs_s_mode
def test_the_worker_script_explains_too():
    proc = _bare("-S", "demo_worker.py", "--help")
    _assert_explained(proc, "python demo_worker.py")
    assert "httpx" in proc.stderr and "Nothing was run" in proc.stderr


@needs_s_mode
def test_bare_tools_still_run_bare():
    for tool in ("kaggle_results", "gpu_probe_cli", "hw_inventory", "phase3_check"):
        proc = _bare("-S", "-m", f"app.{tool}", "--help")
        assert proc.returncode == 0, (tool, proc.stderr)


@needs_s_mode
def test_other_programs_importing_app_keep_the_normal_traceback():
    proc = _bare("-S", "-c", "import app; import httpx")
    assert "Traceback" in proc.stderr
    assert "ModuleNotFoundError: No module named 'httpx'" in proc.stderr
    assert "missing-packages-v1" not in proc.stderr


def test_a_venv_without_packages_is_told_its_own_pip(tmp_path):
    venv = tmp_path / "v"
    made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)],
                          capture_output=True, text=True, timeout=120)
    if made.returncode != 0:
        pytest.skip("can't make a venv here: " + made.stderr[-200:])
    python = venv / "bin" / "python"
    proc = _bare("-m", "app.release", "--help", python=str(python))
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 1
    assert f"This venv ({venv}) is missing it." in proc.stderr
    assert f"{venv}/bin/pip install --require-hashes -r requirements.lock" in proc.stderr
    assert "python3 -m venv .venv" not in proc.stderr
    assert "started with -S" not in proc.stderr


def test_a_venv_started_with_s_gets_steps_that_fit_its_python(tmp_path):
    """Python 3.14 knows it is in a venv even with -S, so it is told to fix that venv; 3.13
    and older forget the venv under -S and get the fresh-clone steps. Both say -S hides
    installed packages, and neither shows a traceback."""
    venv = tmp_path / "v"
    made = subprocess.run([FRESH_PYTHON, "-m", "venv", "--without-pip", str(venv)],
                          capture_output=True, text=True, timeout=120)
    if made.returncode != 0:
        pytest.skip("can't make a venv here: " + made.stderr[-200:])
    proc = _bare("-S", "-m", "app.release", "--help", python=str(venv / "bin" / "python"))
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 1
    assert "started with -S, which hides installed packages" in proc.stderr
    if sys.version_info >= (3, 14):
        assert f"This venv ({venv}) is missing it." in proc.stderr
        assert "python3 -m venv .venv" not in proc.stderr
    else:
        assert "python3 -m venv .venv" in proc.stderr
        assert "This venv (" not in proc.stderr


def test_the_fresh_clone_runs_use_a_python_outside_any_venv():
    probe = _bare("-c", "import sys; print(sys.prefix == sys.base_prefix)")
    assert probe.stdout.strip() == "True", probe.stderr


# --- the decision, in-process -------------------------------------------------------------

def _error(name: str, raised_in: str = "<module>", filename: Path = APP / "release.py"):
    """A ModuleNotFoundError raised by code that claims to be `filename`'s `raised_in`."""
    if raised_in == "<module>":
        src = f"raise ModuleNotFoundError(\"No module named {name!r}\", name={name!r})\n"
    else:
        src = (f"def {raised_in}():\n"
               f"    raise ModuleNotFoundError(\"No module named {name!r}\", name={name!r})\n"
               f"{raised_in}()\n")
    try:
        exec(compile(src, str(filename), "exec"), {})
    except ModuleNotFoundError as exc:
        return exc
    raise AssertionError("not raised")


@pytest.fixture
def as_tool(monkeypatch):
    def use(spec_name: str | None = "app.release", file: str | None = None):
        main = types.ModuleType("__main__")
        if spec_name is not None:
            main.__spec__ = importlib.machinery.ModuleSpec(spec_name, None)
        else:
            main.__spec__ = None
        if file is not None:
            main.__file__ = file
        monkeypatch.setitem(sys.modules, "__main__", main)
    return use


def test_explains_a_locked_package_missing_at_load(as_tool):
    as_tool()
    exc = _error("packaging")
    text = mp.explain(exc, exc.__traceback__)
    assert text is not None
    assert text.startswith("python -m app.release can't run here: the package packaging ")
    assert "Nothing was run" in text


def test_names_the_pip_package_when_it_differs(as_tool):
    as_tool()
    exc = _error("dotenv.parser")
    text = mp.explain(exc, exc.__traceback__)
    assert "python-dotenv (imported as dotenv)" in text
    exc = _error("yaml")
    assert "pyyaml (imported as yaml)" in mp.explain(exc, exc.__traceback__)


def test_a_venv_python_started_with_s_is_told_both_things(as_tool, monkeypatch):
    """What Python 3.14 sees in a venv started with -S, faked so CI's 3.11 checks it too."""
    as_tool()
    exc = _error("httpx")
    monkeypatch.setattr(sys, "prefix", "/home/v/.venv")
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    monkeypatch.setattr(sys, "flags", types.SimpleNamespace(no_site=1))
    text = mp.explain(exc, exc.__traceback__)
    monkeypatch.undo()
    assert text is not None
    lines = text.splitlines()
    s_line = next(i for i, line in enumerate(lines) if "started with -S" in line)
    venv_line = next(i for i, line in enumerate(lines) if "This venv (/home/v/.venv)" in line)
    assert s_line < venv_line  # "if they are installed, drop -S. If not:" then the fix
    assert "    /home/v/.venv/bin/pip install --require-hashes -r requirements.lock" in lines
    assert "python3 -m venv .venv" not in text


def test_says_when_it_stopped_partway(as_tool):
    as_tool()
    exc = _error("httpx", raised_in="main")
    text = mp.explain(exc, exc.__traceback__)
    assert "It stopped partway, the first time it needed httpx" in text
    assert "Nothing was run" not in text


@pytest.mark.parametrize("name", ["_sqlite3", "sqlite3", "ssl", "app", "app.nope",
                                  "not_a_locked_package", ""])
def test_stays_out_of_the_way_for_other_missing_modules(as_tool, name):
    as_tool()
    exc = _error(name or "x")
    if not name:
        exc.name = None
    if name in ("_sqlite3", "sqlite3", "ssl") and not hasattr(sys, "stdlib_module_names"):
        pytest.skip("Python older than 3.10 has no list of standard-library names")
    assert mp.explain(exc, exc.__traceback__) is None


def test_stays_out_of_the_way_for_other_errors(as_tool):
    as_tool()
    try:
        raise ImportError("cannot import name 'x' from 'packaging'", name="packaging")
    except ImportError as exc:
        assert mp.explain(exc, exc.__traceback__) is None
    try:
        raise ValueError("packaging")
    except ValueError as exc:
        assert mp.explain(exc, exc.__traceback__) is None


@pytest.mark.parametrize("spec,file,expected", [
    ("app.release", None, "python -m app.release"),
    ("app.gpu_run", None, "python -m app.gpu_run"),
    (None, str(PROTO / "demo_worker.py"), "python demo_worker.py"),
    (None, "/elsewhere/script.py", None),
    ("pytest", None, None),
    ("application.release", None, None),
    (None, None, None),
])
def test_only_this_projects_programs_count(as_tool, spec, file, expected):
    as_tool(spec, file)
    assert mp.running_tool() == expected


def test_a_program_elsewhere_gets_no_message(as_tool):
    as_tool("somebody.else")
    exc = _error("packaging")
    assert mp.explain(exc, exc.__traceback__) is None


def test_hook_hands_everything_else_to_the_previous_hook(monkeypatch, as_tool, capsys):
    as_tool()
    seen = []
    monkeypatch.setattr(mp, "_previous", lambda *a: seen.append(a))
    try:
        raise ValueError("boom")
    except ValueError as exc:
        mp._hook(ValueError, exc, exc.__traceback__)
    assert len(seen) == 1 and seen[0][0] is ValueError
    exc = _error("packaging")
    mp._hook(ModuleNotFoundError, exc, exc.__traceback__)
    assert len(seen) == 1
    assert "[missing-packages-v1]" in capsys.readouterr().err


def test_a_broken_helper_never_hides_the_real_error(monkeypatch, as_tool):
    as_tool()
    seen = []
    monkeypatch.setattr(mp, "_previous", lambda *a: seen.append(a))

    def broken(*_a):
        raise RuntimeError("helper bug")
    monkeypatch.setattr(mp, "explain", broken)
    exc = _error("packaging")
    mp._hook(ModuleNotFoundError, exc, exc.__traceback__)
    assert seen and seen[0][1] is exc


def test_installed_once_and_chained():
    assert sys.excepthook is mp._hook
    assert mp._previous is not mp._hook
    mp.install()
    assert sys.excepthook is mp._hook and mp._previous is not mp._hook


def test_an_unreadable_lock_file_means_no_message(tmp_path):
    assert mp.locked_packages(tmp_path / "missing.lock") == {}
    big = tmp_path / "big.lock"
    big.write_bytes(b"x" * (mp._MAX_LOCK_BYTES + 1))
    assert mp.locked_packages(big) == {}


# --- the lock file and the code agree -----------------------------------------------------

def test_every_installed_locked_package_imports_under_the_name_we_give_it():
    modules = mp.locked_packages()
    dists = set(modules.values())
    assert {"httpx", "packaging", "cryptography", "python-dotenv", "pyyaml"} <= dists
    checked = 0
    for module, dist in modules.items():
        try:
            importlib.metadata.distribution(dist)
        except importlib.metadata.PackageNotFoundError:
            continue  # platform-only (colorama on Windows) or not in this environment
        assert importlib.util.find_spec(module) is not None, (dist, module)
        checked += 1
    assert checked >= 25


def _third_party_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names.add(node.module.split(".")[0])
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    own = {p.stem for p in PROTO.glob("*.py")}  # demo_worker, imported by the rehearsal
    return {n for n in names if n not in stdlib and n not in own | {"app", "__future__"}}


@pytest.mark.skipif(not hasattr(sys, "stdlib_module_names"), reason="needs Python 3.10+")
def test_every_package_the_tools_import_gets_the_message():
    """A new import of a package missing from the table would bring the traceback back."""
    modules = mp.locked_packages()
    for path in [*APP.glob("*.py"), PROTO / "demo_worker.py"]:
        for name in _third_party_imports(path):
            assert name in modules, (path.name, name)


def test_helper_is_standard_library_only_and_parses_as_python_3_8():
    for path in (APP / "missing_packages.py", APP / "__init__.py"):
        source = path.read_text(encoding="utf-8")
        ast.parse(source, feature_version=(3, 8))
        if hasattr(sys, "stdlib_module_names"):
            assert _third_party_imports(path) == set(), path.name


def test_the_worker_imports_app_before_any_package():
    tree = ast.parse((PROTO / "demo_worker.py").read_text(encoding="utf-8"))
    order = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            order.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            order.append(node.module)
    assert "app" in order
    assert order.index("app") < order.index("httpx") < order.index("dotenv")


# --- the docs give the install step before the release commands ---------------------------

def test_stay_safe_page_gives_the_install_step_before_step_two():
    page = (REPO / "stay-safe.html").read_text(encoding="utf-8")
    assert "pip install --require-hashes -r requirements.lock" in page
    assert "python3 -m venv .venv" in page


def test_user_todo_signer_step_gives_the_install_step_first():
    todo = (REPO / "docs/plan/USER_TODO.md").read_text(encoding="utf-8")
    line = next(l for l in todo.splitlines() if "release keygen" in l)
    assert line.index("requirements.lock") < line.index("release keygen")


def test_standard_library_and_own_names_win_over_the_lock_file(as_tool, monkeypatch):
    """Even a lock file that listed them never turns a real bug into an install hint."""
    monkeypatch.setattr(mp, "locked_packages", lambda *a: {"ssl": "ssl", "app": "app"})
    as_tool()
    for name in ("ssl", "app", "app.ledger"):
        if name == "ssl" and not hasattr(sys, "stdlib_module_names"):
            continue
        exc = _error(name)
        assert mp.explain(exc, exc.__traceback__) is None, name


def test_an_oversized_lock_file_is_not_read(tmp_path):
    big = tmp_path / "big.lock"
    big.write_text("httpx==1.0\n" * (mp._MAX_LOCK_BYTES // 10 + 1))
    assert mp.locked_packages(big) == {}
    small = tmp_path / "small.lock"
    small.write_text("httpx==1.0\nPyYAML==6.0 ; python_version >= '3.8' \\\n")
    assert mp.locked_packages(small) == {"httpx": "httpx", "yaml": "pyyaml"}


def test_a_hook_set_before_app_is_imported_still_gets_other_errors():
    code = ("import sys\n"
            "sys.excepthook = lambda t, e, tb: print('MINE', t.__name__)\n"
            "import app\n"
            "raise ValueError('x')\n")
    proc = _bare("-c", code)
    assert proc.stdout.strip() == "MINE ValueError", (proc.stdout, proc.stderr)


# --- `main-file-313-v1`: Python 3.13 drops `__main__.__file__` before the hook runs ------
#
# Found on 0.5.249: `python3 -S demo_worker.py` printed the bare traceback on Python 3.13
# (Debian 13, Ubuntu 25.04, Fedora 41 and newer ship it), while CI's 3.11 passed. 3.13
# removes `__main__.__file__` when a script ends and only then calls `sys.excepthook`, so the
# hook couldn't tell the worker was one of ours. The script's own top-level frame still
# knows its file.

def _raise_in(namespace: dict, name: str, filename: Path, raised_in: str = "<module>"):
    """`_error`, but the code runs in `namespace` (a main module's own globals)."""
    if raised_in == "<module>":
        src = f"raise ModuleNotFoundError(\"No module named {name!r}\", name={name!r})\n"
    else:
        src = (f"def {raised_in}():\n"
               f"    raise ModuleNotFoundError(\"No module named {name!r}\", name={name!r})\n"
               f"{raised_in}()\n")
    try:
        exec(compile(src, str(filename), "exec"), namespace)
    except ModuleNotFoundError as exc:
        return exc
    raise AssertionError("not raised")


def _main_without_file(as_tool) -> dict:
    as_tool(None, None)  # a script (no spec) whose __file__ is gone, as on 3.13
    main = sys.modules["__main__"]
    assert not hasattr(main, "__file__")
    return main.__dict__


def test_a_script_whose_file_python_313_removed_is_still_named(as_tool):
    namespace = _main_without_file(as_tool)
    exc = _raise_in(namespace, "httpx", PROTO / "demo_worker.py")
    text = mp.explain(exc, exc.__traceback__)
    assert text is not None
    assert text.startswith("python demo_worker.py can't run here: the package httpx ")
    assert "Nothing was run" in text
    assert mp.running_tool(exc.__traceback__) == "python demo_worker.py"
    assert mp.running_tool() is None  # without the traceback there is nothing to go on


def test_a_script_python_313_forgot_that_stopped_partway(as_tool):
    namespace = _main_without_file(as_tool)
    exc = _raise_in(namespace, "httpx", PROTO / "demo_worker.py", raised_in="main")
    text = mp.explain(exc, exc.__traceback__)
    assert text is not None and text.startswith("python demo_worker.py can't run here")
    assert "It stopped partway, the first time it needed httpx" in text


def test_only_the_main_modules_own_frame_names_the_script(as_tool):
    """A frame that merely claims to be demo_worker.py, in some other namespace (a module
    imported under that file name, code run with exec), never counts."""
    _main_without_file(as_tool)
    exc = _raise_in({}, "httpx", PROTO / "demo_worker.py")
    assert mp.explain(exc, exc.__traceback__) is None


def test_a_script_elsewhere_python_313_forgot_gets_no_message(as_tool):
    namespace = _main_without_file(as_tool)
    exc = _raise_in(namespace, "httpx", Path("/elsewhere/demo_worker.py"))
    assert mp.explain(exc, exc.__traceback__) is None


def test_a_function_frame_alone_never_names_the_script(as_tool):
    namespace = _main_without_file(as_tool)
    exec(compile("def main():\n    raise ModuleNotFoundError('x', name='httpx')\n",
                 str(PROTO / "demo_worker.py"), "exec"), namespace)
    try:
        namespace["main"]()
    except ModuleNotFoundError as exc:
        tb = exc.__traceback__
        while tb is not None and tb.tb_frame.f_code.co_name != "main":
            tb = tb.tb_next  # start at the function: no <module> frame of the script left
        assert mp.running_tool(tb) is None


def test_another_programs_module_run_never_reads_the_traceback(as_tool):
    """`python -m somebody.else` has a spec, so a frame named demo_worker.py changes nothing."""
    as_tool("somebody.else")
    namespace = sys.modules["__main__"].__dict__
    exc = _raise_in(namespace, "httpx", PROTO / "demo_worker.py")
    assert mp.explain(exc, exc.__traceback__) is None


def test_a_file_that_is_still_there_wins(as_tool):
    """3.8 to 3.12 keep __file__; the traceback is only read when it is gone."""
    as_tool(None, "/elsewhere/script.py")
    namespace = sys.modules["__main__"].__dict__
    exc = _raise_in(namespace, "httpx", PROTO / "demo_worker.py")
    assert mp.explain(exc, exc.__traceback__) is None


def _other_pythons() -> list[str]:
    found: dict[str, str] = {}
    for minor in range(8, 16):
        path = shutil.which(f"python3.{minor}")
        if path:
            found.setdefault(os.path.realpath(path), path)
    return sorted(found.values())


@pytest.mark.parametrize("python", _other_pythons() or [None])
def test_the_worker_script_explains_on_every_python_here(python):
    """The real thing, on every python3.N this machine has (3.11 to 3.14 in the sandbox
    this was found in; GitHub's runner has fewer, so the in-process tests above are the
    guard there)."""
    if python is None:
        pytest.skip("no python3.N on PATH")
    probe = _bare("-S", "-c", "import httpx", python=python)
    if probe.returncode == 0 or "No module named 'httpx'" not in probe.stderr:
        pytest.skip(f"{python} -S still finds httpx")
    if _bare("-c", "import sys; assert sys.version_info >= (3, 8)",
             python=python).returncode != 0:
        pytest.skip(f"{python} is older than the oldest Python the tools support")
    proc = _bare("-S", "demo_worker.py", "--help", python=python)
    _assert_explained(proc, "python demo_worker.py")
    assert "httpx" in proc.stderr and "Nothing was run" in proc.stderr
    # and from another folder, the way a volunteer might start it
    proc = _bare("-S", str(PROTO / "demo_worker.py"), "--help", cwd=REPO, python=python)
    _assert_explained(proc, "python demo_worker.py")
