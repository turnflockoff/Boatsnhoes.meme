"""`run-env-v1`: what a `gpu_run` test program inherits from your shell (code audit, 93rd pass).

Before 0.5.168 `gpu_run` handed the program under test its whole environment. Shown on 0.5.167:
an OPERATOR_TOKEN exported in the shell reached the program, and a program that prints its
environment put the token into the report's output lines, a file made to be shared as Phase 3
evidence. Its own copy of the "looks like a secret" rule had no CODE, so
`--env BNH_ENROLLMENT_CODE=...` was accepted and written into the report. And LD_PRELOAD or
GGML_VK_VISIBLE_DEVICES set in the shell changed which code ran and on which card, with no trace
in a report that says it names exactly which files were used.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from app import gpu_run as gr
from app import llm_runner, settings_names
from tests.test_gpu_run import FAST, child
from tests.test_gpu_sensors import make_card

TOKEN = "op_SECRET-OPERATOR-TOKEN"
CODE = "bnhe_SECRET-ONE-TIME-CODE"

PRINT_ENV = child("""
    import json, os
    print(json.dumps(dict(os.environ), sort_keys=True))
""")


@pytest.fixture
def rig(tmp_path):
    """Two idle AMD cards (as in test_gpu_run)."""
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    return make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)


_HOME: list[str] = []


@pytest.fixture(autouse=True)
def private_home(tmp_path):
    """A HOME of the test's own (mode 700): since 0.5.185 (`record-files-v1`) a recording
    refuses a HOME that doesn't exist or others could change, like the worker."""
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    _HOME[:] = [str(home)]
    yield home
    _HOME.clear()


def base_env() -> dict[str, str]:
    """A plain environment for the program, without whatever the test machine has."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
            "HOME": _HOME[0]}


def seen(report) -> dict[str, str]:
    """The environment the program printed (see PRINT_ENV)."""
    return json.loads(report["output"]["stdout_tail"])


def texts(report) -> str:
    return " | ".join(f["msg"] for f in report["findings"])


# --- secrets in the shell stay out of the test and the report --------------------------------

def test_inherited_secrets_are_not_passed_to_the_program(rig):
    amb = {**base_env(), "OPERATOR_TOKEN": TOKEN, "BNH_ENROLLMENT_CODE": CODE,
           "HF_TOKEN": "hf_x", "SSH_AUTH_SOCK": "/tmp/agent.sock"}
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    env = seen(r)
    for name in ("OPERATOR_TOKEN", "BNH_ENROLLMENT_CODE", "HF_TOKEN", "SSH_AUTH_SOCK"):
        assert name not in env
    assert env["HOME"] == _HOME[0] and env["LANG"] == "C.UTF-8"  # the rest still passes


def test_a_program_that_prints_its_environment_puts_no_secret_in_the_report(rig):
    amb = {**base_env(), "OPERATOR_TOKEN": TOKEN, "BNH_ENROLLMENT_CODE": CODE}
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    dumped = json.dumps(r, ensure_ascii=False)
    assert TOKEN not in dumped and CODE not in dumped


def test_held_back_names_are_recorded_without_values(rig):
    amb = {**base_env(), "OPERATOR_TOKEN": TOKEN, "SUBMITTER_TOKEN": "sub_x",
           "MY-ODD-KEY": "v"}  # a name the shell allows but that isn't NAME-shaped
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    held = r["command"]["held_back_env"]
    assert held == {"count": 3, "names": ["OPERATOR_TOKEN", "SUBMITTER_TOKEN"]}
    assert r["command"]["env_rule"] == "run-env-v1"
    msg = texts(r)
    assert "3 variable(s) from your shell that look like secrets were not passed" in msg
    assert "(OPERATOR_TOKEN, SUBMITTER_TOKEN and 1 more; names in" in msg and TOKEN not in msg


def test_nothing_held_back_means_no_finding(rig):
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=base_env())
    assert r["command"]["held_back_env"] == {"count": 0, "names": []}
    assert "look like secrets" not in texts(r)


def test_held_back_names_list_is_bounded_and_the_projects_secrets_come_first():
    amb = {f"A{i:03d}_TOKEN": "x" for i in range(200)}
    amb.update({"OPERATOR_TOKEN": TOKEN, "BNH_ENROLLMENT_CODE": CODE})
    _, _, names, count = gr.child_environment(amb, {})
    assert count == 202 and len(names) == gr.MAX_HELD_BACK_NAMES
    assert names[:2] == ["BNH_ENROLLMENT_CODE", "OPERATOR_TOKEN"]


def test_the_screen_shows_a_few_names_and_a_count(rig):
    amb = {**base_env(), **{f"A{i:03d}_TOKEN": "x" for i in range(20)}, "OPERATOR_TOKEN": TOKEN}
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    msg = next(f["msg"] for f in r["findings"] if "look like secrets" in f["msg"])
    assert msg.startswith("21 variable(s)") and "(OPERATOR_TOKEN, A000_TOKEN," in msg
    assert "and 13 more; names in command.held_back_env" in msg and "A010_TOKEN" not in msg


# --- one secret rule for the whole project ----------------------------------------------------

@pytest.mark.parametrize("name", ["BNH_ENROLLMENT_CODE", "OPERATOR_TOKEN", "SUBMITTER_TOKEN",
                                  "HF_TOKEN", "INVITE_CODE"])
def test_secret_names_are_refused_as_env(rig, name):
    with pytest.raises(gr.RunRefused, match="look like secrets"):
        gr.parse_env([f"{name}=x"])
    with pytest.raises(gr.RunRefused):
        gr.run(child("pass"), card="card1", sysfs_root=rig, env={name: "x"}, ambient=base_env())


@pytest.mark.parametrize("name", ["BNH_ENROLLMENT_CODE", "OPERATOR_TOKEN", "HF_TOKEN",
                                  "API_KEY", "DB_PASSWORD", "SESSION_COOKIE", "MY_SECRET",
                                  "GGML_VK_VISIBLE_DEVICES", "LD_LIBRARY_PATH", "HOME"])
def test_gpu_run_and_llm_runner_share_one_rule(name):
    secret = settings_names.looks_secret(name)
    held_by_gpu_run = name not in gr.child_environment({name: "v"}, {})[0]
    held_by_llm_runner = name not in llm_runner.child_env(
        llm_runner.RunnerConfig(None, 0, None), {name: "v", "MESA_" + name: "v"})
    assert held_by_gpu_run == secret
    if secret:
        assert held_by_llm_runner  # llama-cli never gets a secret either


def test_no_private_copies_of_the_rule_are_left():
    assert not hasattr(gr, "_SECRET_NAME")
    assert not hasattr(llm_runner, "_SECRET_NAME")


# --- loader variables that add code the report can't hash -----------------------------------

@pytest.mark.parametrize("name", ["LD_PRELOAD", "LD_AUDIT"])
def test_inherited_loader_code_is_refused_before_anything_runs(rig, tmp_path, name):
    marker = tmp_path / "ran"
    prog = child(f"open({str(marker)!r}, 'w').write('x')")
    amb = {**base_env(), name: "/opt/x/libhook.so"}
    with pytest.raises(gr.RunRefused) as exc:
        gr.run(prog, card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    assert not marker.exists()
    assert name in str(exc.value) and f"unset {name}" in str(exc.value)
    assert "libhook" not in str(exc.value)  # names the setting, doesn't repeat its value


def test_both_loader_variables_are_named(rig):
    amb = {**base_env(), "LD_PRELOAD": "a.so", "LD_AUDIT": "b.so"}
    with pytest.raises(gr.RunRefused, match="LD_PRELOAD and LD_AUDIT"):
        gr.run(child("pass"), card="card1", sysfs_root=rig, ambient=amb)


@pytest.mark.parametrize("name", ["LD_PRELOAD", "LD_AUDIT"])
def test_loader_code_is_refused_as_env(rig, name):
    with pytest.raises(gr.RunRefused, match="can't hash"):
        gr.parse_env([f"{name}=/opt/x/libhook.so"])
    with pytest.raises(gr.RunRefused):
        gr.run(child("pass"), card="card1", sysfs_root=rig, env={name: "x.so"},
               ambient=base_env())


@pytest.mark.parametrize("value", ["", "  ", ":"])
def test_an_empty_loader_variable_loads_nothing_and_is_dropped(rig, value):
    amb = {**base_env(), "LD_PRELOAD": value}
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    assert "LD_PRELOAD" not in seen(r)
    assert "LD_PRELOAD" not in r["command"]["inherited_settings"]


def test_the_cards_are_free_after_a_loader_refusal(rig):
    with pytest.raises(gr.RunRefused):
        gr.run(child("pass"), card="card1", sysfs_root=rig,
               ambient={**base_env(), "LD_PRELOAD": "a.so"})
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=base_env())
    assert r["run"]["exit_code"] == 0


# --- settings that change what runs are recorded ---------------------------------------------

def test_settings_that_change_the_run_are_recorded_with_values(rig, private_home):
    # A driver manifest of your own (since 0.5.185 one that doesn't exist is refused).
    icd = private_home / "radeon_icd.x86_64.json"
    icd.write_text(json.dumps({"file_format_version": "1.0.0",
                               "ICD": {"library_path": "./libvk.so", "api_version": "1.3.0"}}))
    (private_home / "libvk.so").write_bytes(b"\x7fELF not really a driver")
    amb = {**base_env(), "GGML_VK_VISIBLE_DEVICES": "1", "LD_LIBRARY_PATH": "/opt/rocm/lib",
           "VK_ICD_FILENAMES": str(icd),
           "RADV_PERFTEST": "sam", "PYTHONPATH": "/opt/hook"}
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=amb)
    rec = r["command"]["inherited_settings"]
    assert rec == {"GGML_VK_VISIBLE_DEVICES": "1", "LD_LIBRARY_PATH": "/opt/rocm/lib",
                   "PYTHONPATH": "/opt/hook", "RADV_PERFTEST": "sam",
                   "VK_ICD_FILENAMES": str(icd)}
    assert list(rec) == sorted(rec)
    env = seen(r)
    assert env["GGML_VK_VISIBLE_DEVICES"] == "1" and env["LD_LIBRARY_PATH"] == "/opt/rocm/lib"
    assert "HOME" not in rec and "PATH" not in rec  # passed, not recorded
    assert "GGML_VK_VISIBLE_DEVICES" in texts(r) and "when you repeat this run" in texts(r)


def test_env_given_on_the_command_line_wins_and_is_recorded_once(rig):
    amb = {**base_env(), "GGML_VK_VISIBLE_DEVICES": "0"}
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=amb,
               env={"GGML_VK_VISIBLE_DEVICES": "1"})
    assert seen(r)["GGML_VK_VISIBLE_DEVICES"] == "1"
    assert r["command"]["env"] == {"GGML_VK_VISIBLE_DEVICES": "1"}
    assert "GGML_VK_VISIBLE_DEVICES" not in r["command"]["inherited_settings"]


def test_nothing_inherited_worth_recording_means_no_finding(rig):
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=base_env())
    assert r["command"]["inherited_settings"] == {}
    assert "when you repeat this run" not in texts(r)


def test_recorded_settings_are_bounded():
    amb = {f"GGML_X{i:03d}": "v" * 5000 for i in range(200)}
    env, rec, _, _ = gr.child_environment(amb, {})
    assert len(rec) == gr.MAX_RECORDED
    assert all(len(v) == gr.MAX_RECORDED_VALUE for v in rec.values())
    assert len(env["GGML_X000"]) == 5000  # the program still gets the whole value


def test_undecodable_value_is_recorded_as_text():
    raw = b"/opt/r\xffocm".decode("utf-8", "surrogateescape")
    _, rec, _, _ = gr.child_environment({"LD_LIBRARY_PATH": raw}, {})
    assert rec["LD_LIBRARY_PATH"] == "/opt/r�ocm"
    json.dumps(rec, ensure_ascii=False).encode("utf-8")  # writes like the report does


def test_recorded_values_are_redacted_like_the_rest(rig):
    amb = {**base_env(), "LD_LIBRARY_PATH": "/home/alice/llama/build/lib"}
    r = gr.run(child("pass"), card="card1", sysfs_root=rig, interval=FAST, ambient=amb,
               hostname="rigbox", username="alice")
    assert r["command"]["inherited_settings"]["LD_LIBRARY_PATH"] == "/home/[user]/llama/build/lib"
    assert "alice" not in json.dumps(r)


# --- the command line --------------------------------------------------------------------------

def test_cli_report_holds_no_secret_from_the_shell(rig, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("BNH_ENROLLMENT_CODE", CODE)
    monkeypatch.delenv("LD_PRELOAD", raising=False)
    monkeypatch.delenv("LD_AUDIT", raising=False)
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--", *PRINT_ENV],
                   sysfs_root=rig, min_interval=FAST)
    assert code == 0
    saved = out.read_text(encoding="utf-8")
    shown = capsys.readouterr()
    assert TOKEN not in saved and CODE not in saved
    assert TOKEN not in shown.out + shown.err and CODE not in shown.out + shown.err
    assert "BNH_ENROLLMENT_CODE" in shown.out and "OPERATOR_TOKEN" in shown.out


def test_cli_refuses_inherited_preload_and_writes_nothing(rig, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LD_PRELOAD", "/nonexistent/libhook.so")
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--", sys.executable, "-c", "pass"],
                   sysfs_root=rig, min_interval=FAST)
    assert code == 2 and not out.exists()
    assert "unset LD_PRELOAD" in capsys.readouterr().err


def test_cli_refuses_enrollment_code_as_env(rig, tmp_path, capsys):
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--env",
                    f"BNH_ENROLLMENT_CODE={CODE}", "--", sys.executable, "-c", "pass"],
                   sysfs_root=rig, min_interval=FAST)
    shown = capsys.readouterr()
    assert code == 2 and not out.exists()
    assert CODE not in shown.out + shown.err


def test_docs_describe_the_rule():
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "run-env-v1" in readme
    assert "run-env-v1" in (root / "app" / "gpu_run.py").read_text(encoding="utf-8")[:4000]
