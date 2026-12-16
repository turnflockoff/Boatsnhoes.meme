"""`docs-commands-v1`: every command written in the docs is one the code really accepts.

The owner and volunteers copy commands from USER_TODO, the prototype README, the incident
plan and the site pages. `help-text-v1` (0.5.157) checks what `--help` says; nothing
checked the other direction: that a command written in the docs names a tool, a
subcommand and flags that exist. Found on 0.5.157:

  * `prototype/README.md` (the release-folder section) and the changelog said planted code
    ran "when the worker started (`python -m app.worker`)". There is no `app.worker`; the
    worker is `python demo_worker.py`. Copying it fails with "No module named app.worker".
  * `python demo_worker.py --help` said `--coordinator-key` defaults to "pin it on first
    contact". Since 0.5.118 (`first-contact-v1`) that is only true for a coordinator on
    this machine; on another machine the first run stops unless it is given the key,
    `--expect-fingerprint` or `--trust-first-contact`. `--url` and `--worker-id` had no
    help at all.

The scan found every other one of ~400 written commands and ~290 flags correct; this test
keeps it that way. It reads every `.md`, `.html`, `.yml` and `.sh` file in the repo except
the history files (build log, roadmap, task list and changelog, which describe how things
were), finds `python -m app.<name> ...` and `python demo_worker.py ...`, and checks:
the tool exists, a lowercase word where a subcommand goes is one of its subcommands, and
every `--flag` before a bare `--` appears in that tool's (or subcommand's) `--help`.
"""
from __future__ import annotations

import contextlib
import html
import importlib
import io
import re
import sys
from pathlib import Path

import pytest

PROTO = Path(__file__).resolve().parents[1]
REPO = PROTO.parent

# History: these describe what was true at the time; old flags there are not instructions.
HISTORY = {
    Path("docs/BUILD-LOG.md"),
    Path("docs/ROADMAP.md"),
    Path("docs/plan/README.md"),
    Path("docs/plan/TASKS.md"),
}
SUFFIXES = {".md", ".html", ".yml", ".yaml", ".sh"}
SKIP_PARTS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}

# `python -m app.x ...` or `python demo_worker.py ...`, to the end of the line, a backtick,
# a pipe, `;`, `&`, `)` or `#`. A trailing backslash continues onto the next line.
COMMAND = re.compile(
    r"python3? (?:-m app\.(?P<mod>[a-z_0-9]+)|(?P<script>demo_worker)\.py)"
    r"(?P<rest>(?:\\\n|[^`\n|;&)#])*)"
)
PLACEHOLDER = re.compile(r"<[^>]*>")
TAG = re.compile(r"</?[A-Za-z][^<>]*>")
SUBCOMMANDS = re.compile(r"^\s*\{([a-z0-9_,-]+)\}", re.MULTILINE)
WORD = re.compile(r"[a-z][a-z-]+")


def doc_files() -> list[Path]:
    out = []
    for path in REPO.rglob("*"):
        rel = path.relative_to(REPO)
        if (path.suffix in SUFFIXES and path.is_file() and rel not in HISTORY
                and not SKIP_PARTS.intersection(rel.parts)):
            out.append(path)
    return sorted(out)


def written_commands(text: str, html_page: bool = False) -> list[tuple[str, list[str], str]]:
    """(tool, tokens, the command as written) for every command in `text`."""
    if html_page:  # a tag ends a command (`</code>`), like a backtick does in Markdown
        text = TAG.sub("`", text)
    found = []
    for m in COMMAND.finditer(html.unescape(text)):
        tool = m.group("mod") or m.group("script")
        rest = PLACEHOLDER.sub("X", m.group("rest").replace("\\\n", " "))
        tokens = rest.split()
        if "--" in tokens:  # what follows a bare `--` belongs to another program
            tokens = tokens[:tokens.index("--")]
        found.append((tool, tokens, " ".join(m.group(0).split())))
    return found


_HELP: dict[tuple[str, str | None], str] = {}


def help_text(tool: str, sub: str | None = None) -> str:
    key = (tool, sub)
    if key not in _HELP:
        if tool == "demo_worker":
            if str(PROTO) not in sys.path:
                sys.path.insert(0, str(PROTO))
            mod = importlib.import_module("demo_worker")
        else:
            mod = importlib.import_module(f"app.{tool}")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = mod.main(([sub] if sub else []) + ["--help"])
            except SystemExit as exc:
                code = exc.code
        assert code in (0, None), f"{tool} {sub or ''} --help: exit {code}: {err.getvalue()}"
        _HELP[key] = out.getvalue()
    return _HELP[key]


def tool_exists(tool: str) -> bool:
    if tool == "demo_worker":
        return (PROTO / "demo_worker.py").is_file()
    return (PROTO / "app" / f"{tool}.py").is_file()


def problems_in(tool: str, tokens: list[str]) -> list[str]:
    if not tool_exists(tool):
        return [f"there is no `app.{tool}`"]
    top = help_text(tool)
    found = SUBCOMMANDS.search(top)
    subs = found.group(1).split(",") if found else []
    sub = None
    if subs:
        sub = next((t for t in tokens if t in subs), None)
        first = next((t for t in tokens if not t.startswith("-")), None)
        if sub is None and first is not None and tokens and tokens[0] == first \
                and WORD.fullmatch(first):
            return [f"`{first}` is not a subcommand of app.{tool} ({', '.join(subs)})"]
    helps = top + (help_text(tool, sub) if sub else "")
    out = []
    for token in tokens:
        if token.startswith("--") and len(token) > 2:
            flag = token.split("=", 1)[0].rstrip(".,:")
            if not re.search(re.escape(flag) + r"(?![A-Za-z0-9_-])", helps):
                out.append(f"`{flag}` is not an option of app.{tool}{' ' + sub if sub else ''}")
    return out


def all_problems() -> list[str]:
    report = []
    for path in doc_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for tool, tokens, written in written_commands(text, path.suffix == ".html"):
            for problem in problems_in(tool, tokens):
                report.append(f"{path.relative_to(REPO)}: {problem}: {written[:160]}")
    return report


# --- the rule ---------------------------------------------------------------------------

def test_every_command_in_the_docs_is_one_the_code_accepts():
    assert all_problems() == []


def test_the_scan_really_reads_the_docs():
    # A guard against the scan quietly finding nothing (a renamed folder, a broken pattern).
    files = {p.relative_to(REPO) for p in doc_files()}
    for must in (Path("prototype/README.md"), Path("docs/plan/USER_TODO.md"),
                 Path("contribute.html"), Path("stay-safe.html")):
        assert must in files, must
    assert not HISTORY & files
    commands = [c for p in doc_files()
                for c in written_commands(p.read_text("utf-8"), p.suffix == ".html")]
    assert len(commands) >= 200
    assert sum(t.startswith("--") for _, toks, _ in commands for t in toks) >= 150
    assert {tool for tool, _, _ in commands} >= {"workers", "rewards", "demo_worker",
                                                  "model_registry", "gpu_probe_cli"}


# --- the checker catches what it should (each of these is a deliberate mistake) -------------

def _problems_for(text: str) -> list[str]:
    html_page = text.startswith("<")
    return [p for tool, toks, _ in written_commands(text, html_page)
            for p in problems_in(tool, toks)]


@pytest.mark.parametrize("markdown, expected", [
    ("Start it with `python -m app.worker --once`.", "no `app.worker`"),
    ("`python -m app.workers enrol --owner bob`", "`enrol` is not a subcommand"),
    ("`python -m app.model_registry pin <id> --expect-sha25 abc`", "`--expect-sha25`"),
    ("```\npython -m app.rewards report \\\n  --sign --outt x.json\n```", "`--outt`"),
    ("`python demo_worker.py --coordinator-ky abc`", "`--coordinator-ky`"),
    ("`python3 -m app.practice_ledger make --db=x --force`", "`--force`"),
    ("<code>python -m app.backup make --out &lt;file&gt; --overwrite</code>", "`--overwrite`"),
])
def test_a_wrong_command_is_caught(markdown, expected):
    found = _problems_for(markdown)
    assert any(expected in p for p in found), found


@pytest.mark.parametrize("markdown", [
    "`python -m app.model_registry pin <id> --expect-sha256 abc`",
    "```\npython -m app.rewards report \\\n  --sign --out x.json\n```",
    # after a bare `--` the words are another program's (llama-cli's --seed here)
    "`python -m app.gpu_run --card card0 --out r.json -- ./llama-cli --seed 1`",
    "`python demo_worker.py --url http://127.0.0.1:8000 --once`",
    "`python -m app.workers enroll --owner bob` then `python -m app.workers list`",
    "`python3 -m app.gpu_probe_cli`",
    "<p>Run <code>python3 -m app.gpu_probe_cli</code> and paste --everything it prints.</p>",
])
def test_a_right_command_passes(markdown):
    assert _problems_for(markdown) == []


def test_demo_worker_help_says_what_first_contact_really_does():
    text = help_text("demo_worker")
    flat = " ".join(text.split())
    assert "default: pin it on first contact" not in flat
    assert "on first contact only with a coordinator on this machine" in flat
    assert "--expect-fingerprint or --trust-first-contact" in flat
    assert "coordinator address" in flat
    assert "this rig's name" in flat
