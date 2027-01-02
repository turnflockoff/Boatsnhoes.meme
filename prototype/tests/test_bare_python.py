"""`bare-python-v1`: the rig tools and the volunteer probe run on a plain `python3`.

These five are the first things anyone runs on a GPU machine, right after `git clone`, with
nothing installed: /contribute gives volunteers `python3 -m app.gpu_probe_cli`, and
USER_TODO's Phase 3 steps give the owner `hw_inventory`, `gpu_sensors`, `gpu_run` and
`phase3_check` on the rig, with no venv or `pip install` step before them. Found on
0.5.235 with Ubuntu 24.04's own Python 3.12 and no packages:

  * `python3 -m app.gpu_run --card card1 ...` stopped with a traceback ending
    "No module named 'httpx'" (card_lock -> secret_file -> worker_guard, only for `say`),
    and once that was fixed, "No module named 'dotenv'" (settings_names, only for
    `looks_secret`).
  * `python3 -m app.phase3_check ...` stopped with "No module named 'fastapi'"
    (json_file -> input_limits, the coordinator's web middleware, only for the bracket
    counter), then "No module named 'httpx'" (`say` again).
  * On Python 3.8-3.10 (Ubuntu 20.04/22.04, Debian 11) `gpu_run` died with a traceback
    about `datetime.UTC`; the other four already worked there.

The rule: every module these five import at module level is standard library only; each
runs `--help` and a real run under `python -S` (no site-packages, like a fresh machine);
the probe and the three other rig tools keep parsing as Python 3.8; `gpu_run` refuses
older Pythons with one line instead of a traceback; and USER_TODO writes them as
`python3 -m` (Ubuntu has no `python` command outside a venv).
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROTO = Path(__file__).resolve().parents[1]
REPO = PROTO.parent
APP = PROTO / "app"

TOOLS = ("gpu_probe_cli", "hw_inventory", "gpu_sensors", "gpu_run", "phase3_check")
# Run on Python 3.8+ (what a volunteer's or rig's Linux may ship). gpu_run itself must
# still *parse* as 3.8 so its version check can speak; what it imports may not.
OLD_PYTHON_TOOLS = ("gpu_probe_cli", "hw_inventory", "gpu_sensors", "phase3_check")
# Third-party imports allowed inside a function a bare tool never calls.
FUNCTION_LEVEL_OK = {("settings_names", "dotenv"), ("settings_names", "dotenv.parser")}


def _app_name(node: ast.ImportFrom, alias: ast.alias) -> str | None:
    if node.level:
        return node.module or alias.name
    if node.module == "app":
        return alias.name
    if node.module and node.module.startswith("app."):
        return node.module.split(".")[1]
    return None


def _closure(start: str) -> tuple[set[str], list[tuple[str, str, int, bool]]]:
    """Every app module `start` can import (at any level), and every non-app import in
    them as (module, name, line, at_module_level)."""
    seen: set[str] = set()
    todo = [start]
    outside: list[tuple[str, str, int, bool]] = []
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        tree = ast.parse((APP / f"{mod}.py").read_text(encoding="utf-8"))
        in_function = {id(n) for f in ast.walk(tree)
                       if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                       for n in ast.walk(f)}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    sub = _app_name(node, alias)
                    if sub is not None:
                        if (APP / f"{sub}.py").exists():
                            todo.append(sub)
                    elif node.module != "__future__":
                        outside.append((mod, node.module or "", node.lineno,
                                        id(node) not in in_function))
                        break
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "app" or alias.name.startswith("app."):
                        sub = alias.name.split(".")[1] if "." in alias.name else ""
                        if sub and (APP / f"{sub}.py").exists():
                            todo.append(sub)
                    else:
                        outside.append((mod, alias.name, node.lineno,
                                        id(node) not in in_function))
    return seen, outside


def _not_stdlib(name: str) -> bool:
    return name.split(".")[0] not in sys.stdlib_module_names


@pytest.mark.parametrize("tool", TOOLS)
def test_everything_the_tool_imports_is_standard_library(tool: str) -> None:
    _, outside = _closure(tool)
    module_level = [(m, n, line) for m, n, line, top in outside if top and _not_stdlib(n)]
    assert not module_level, f"{tool} needs installed packages: {module_level}"
    in_functions = {(m, n) for m, n, _line, top in outside if not top and _not_stdlib(n)}
    assert in_functions <= FUNCTION_LEVEL_OK, in_functions - FUNCTION_LEVEL_OK


@pytest.mark.parametrize("tool", OLD_PYTHON_TOOLS)
def test_the_tool_still_parses_as_python_3_8(tool: str) -> None:
    mods, _ = _closure(tool)
    for mod in sorted(mods):
        ast.parse((APP / f"{mod}.py").read_text(encoding="utf-8"), feature_version=(3, 8))


def test_gpu_run_parses_as_3_8_so_its_version_line_can_speak() -> None:
    source = (APP / "gpu_run.py").read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 8))
    guard = source.index("if sys.version_info < (3, 11):")
    assert guard < source.index("from datetime import UTC"), "the check must come first"
    assert guard < source.index("from app import ("), "the check must come first"


@pytest.mark.parametrize("pretend,answer", [((3, 10, 20), 2), ((3, 8, 20), 2),
                                            ((3, 11, 0), None), ((3, 12, 3), None)])
def test_gpu_run_version_check_alone(pretend: tuple[int, int, int], answer: int | None,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # The check, cut from the real file and run with a pretend `sys`, so CI (one Python)
    # sees what an old Python sees.
    tree = ast.parse((APP / "gpu_run.py").read_text(encoding="utf-8"))
    guard = next(n for n in tree.body if isinstance(n, ast.If)
                 and "version_info" in ast.unparse(n.test))

    class FakeSys:
        version_info = pretend
        version = ".".join(map(str, pretend)) + " (main, Jan 1 2026) [GCC 13]"
        stderr = sys.stderr

    code = compile(ast.Module(body=[guard], type_ignores=[]), "gpu_run.py", "exec")
    if answer is None:
        exec(code, {"sys": FakeSys})
        assert capsys.readouterr().err == ""
        return
    with pytest.raises(SystemExit) as stop:
        exec(code, {"sys": FakeSys})
    assert stop.value.code == answer
    shown = ".".join(map(str, pretend))
    assert capsys.readouterr().err == (
        f"python3 -m app.gpu_run needs Python 3.11 or newer; this is Python {shown}. "
        "Ubuntu 24.04's python3 is 3.12. Nothing was run.\n")


def _bare(python: str, *args: str, cwd: Path = PROTO,
          timeout: float = 120) -> subprocess.CompletedProcess[str]:
    """Run like a fresh machine: no site-packages (`-S`), no PYTHON* settings."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    return subprocess.run([python, "-S", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def test_bare_mode_really_has_no_installed_packages() -> None:
    # Otherwise every test below would pass for the wrong reason.
    for name in ("httpx", "fastapi", "dotenv"):
        assert _bare(sys.executable, "-c", f"import {name}").returncode != 0, name


@pytest.mark.parametrize("tool", TOOLS)
def test_help_works_with_nothing_installed(tool: str) -> None:
    result = _bare(sys.executable, "-m", f"app.{tool}", "--help")
    assert result.returncode == 0, result.stderr[-2000:]
    assert "usage:" in result.stdout and "Traceback" not in result.stderr


def _real_runs(python: str, tmp: Path) -> dict[str, subprocess.CompletedProcess[str]]:
    """The four rig tools in USER_TODO's order, then the probe. No GPU needed: on a machine
    without cards they record that, which is what a run here should say."""
    runs = {"hw_inventory": _bare(python, "-m", "app.hw_inventory", "--out",
                                  str(tmp / "inventory.json")),
            "gpu_sensors": _bare(python, "-m", "app.gpu_sensors")}
    echo = shutil.which("echo") or "/bin/echo"
    runs["gpu_run"] = _bare(python, "-m", "app.gpu_run", "--card", "card0", "--out",
                            str(tmp / "run0.json"), "--", echo, "hello")
    run_file = tmp / "run0.json"
    runs["phase3_check"] = _bare(python, "-m", "app.phase3_check", "--inventory",
                                 str(tmp / "inventory.json"),
                                 *([str(run_file)] if run_file.exists() else []))
    runs["gpu_probe_cli"] = _bare(python, "-m", "app.gpu_probe_cli")
    return runs


def test_real_runs_work_with_nothing_installed(tmp_path: Path) -> None:
    runs = _real_runs(sys.executable, tmp_path)
    for tool, result in runs.items():
        assert "Traceback" not in result.stderr, (tool, result.stderr[-2000:])
    assert runs["hw_inventory"].returncode == 0
    assert json.loads((tmp_path / "inventory.json").read_text())["schema_version"].startswith(
        "bnh-hw-inventory/")
    assert runs["gpu_sensors"].returncode == 0
    assert runs["gpu_run"].returncode in (0, 1), runs["gpu_run"].stderr[-2000:]
    assert json.loads((tmp_path / "run0.json").read_text())["proves_inference"] is False
    # 1 = items still missing (no cards here); 2 would mean a file was refused.
    assert runs["phase3_check"].returncode in (0, 1), runs["phase3_check"].stderr[-2000:]
    assert "Not proof of inference" in runs["phase3_check"].stdout
    assert runs["gpu_probe_cli"].returncode == 0
    assert json.loads(runs["gpu_probe_cli"].stdout)["rule"] == "probe-redact-v1"


def _other_pythons() -> list[tuple[tuple[int, int], str]]:
    """Other Python versions installed here (CI has only one; skipped there)."""
    found: dict[tuple[int, int], str] = {}
    uv_dir = Path.home() / ".local" / "share" / "uv" / "python"
    for minor in range(8, 16):
        version = (3, minor)
        if version == sys.version_info[:2]:
            continue
        candidates = [shutil.which(f"python3.{minor}")]
        candidates += [str(p) for p in sorted(uv_dir.glob(f"cpython-3.{minor}*/bin/python3.{minor}"))]
        for c in candidates:
            if c and os.access(c, os.X_OK):
                found[version] = c
                break
    return sorted(found.items())


# CI tests the one Python the workflow installs; a runner's own system Pythons aren't
# closed to other accounts (code-files-v1), so they'd refuse for reasons unrelated to this.
OTHER_PYTHONS = [] if os.environ.get("CI") else _other_pythons()


@pytest.mark.skipif(not OTHER_PYTHONS, reason="no other Python versions installed here")
@pytest.mark.parametrize("version,python", OTHER_PYTHONS,
                         ids=[f"{v[0]}.{v[1]}" for v, _ in OTHER_PYTHONS] or None)
def test_other_pythons(version: tuple[int, int], python: str, tmp_path: Path) -> None:
    runs = _real_runs(python, tmp_path)
    for tool in OLD_PYTHON_TOOLS:
        assert "Traceback" not in runs[tool].stderr, (version, tool, runs[tool].stderr[-2000:])
    assert runs["hw_inventory"].returncode == 0
    assert runs["gpu_sensors"].returncode == 0
    assert runs["gpu_probe_cli"].returncode == 0
    gpu_run = runs["gpu_run"]
    if version >= (3, 11):
        assert gpu_run.returncode in (0, 1) and "Traceback" not in gpu_run.stderr, gpu_run.stderr
        assert runs["phase3_check"].returncode in (0, 1), runs["phase3_check"].stderr
    else:
        assert gpu_run.returncode == 2, gpu_run.stderr
        assert gpu_run.stderr.strip().splitlines() == [
            f"python3 -m app.gpu_run needs Python 3.11 or newer; this is Python "
            f"{_bare(python, '-c', 'import platform; print(platform.python_version())').stdout.strip()}"
            f". Ubuntu 24.04's python3 is 3.12. Nothing was run."]
        assert not (tmp_path / "run0.json").exists()
        # No run file, so the check is handed the inventory alone and still answers.
        assert runs["phase3_check"].returncode in (0, 1), runs["phase3_check"].stderr


def test_user_todo_writes_the_bare_tools_as_python3() -> None:
    # Ubuntu ships `python3`, not `python`, unless you're inside a venv; these steps come
    # before any venv on the rig.
    text = (REPO / "docs" / "plan" / "USER_TODO.md").read_text(encoding="utf-8")
    pattern = r"\bpython3? -m app\.(?:" + "|".join(TOOLS) + r")\b"
    found = re.findall(pattern, text)
    assert found, "USER_TODO no longer mentions the rig tools; update this test"
    assert all(cmd.startswith("python3 ") for cmd in found), sorted(set(found))
    contribute = (REPO / "contribute.html").read_text(encoding="utf-8")
    assert "python3 -m app.gpu_probe_cli" in contribute
    assert "python -m app.gpu_probe_cli" not in contribute
