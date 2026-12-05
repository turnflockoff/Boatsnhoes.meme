"""`repeat-check-v1`: measuring how much honest `llm:generate` answers differ.

`collect` runs a fake llama-cli (a Python script written into tmp_path) through the worker's
own executor; nothing here runs a model or touches a GPU. `compare` only reads files.
"""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from app import model_registry, repeat_check, tasks
from app.repeat_check import Refused

MODEL_ID = "tiny-test-model"
PROMPT = "Name a boat for a sunny day."


@pytest.fixture
def pinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"models": [
        {"model_id": MODEL_ID, "file_name": "tiny.gguf", "source_url": "https://example.invalid/t",
         "license": "Apache-2.0", "sha256": None, "size_bytes": None, "min_vram_mb": 1}]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    models = tmp_path / "models"
    models.mkdir()
    model = models / "tiny.gguf"
    model.write_bytes(b"GGUF fake weights for tests")
    model_registry.pin(MODEL_ID, model)
    monkeypatch.setenv("MODEL_DIR", str(models))
    for name in ("LLM_VK_DEVICE", "LLM_GPU_LAYERS", "LLM_THREADS", "GGML_VK_VISIBLE_DEVICES"):
        monkeypatch.delenv(name, raising=False)
    return model


def fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: list[str],
             name: str = "llama-cli") -> Path:
    """A fake llama-cli that prints answers[k] on its k-th call (the last one after that),
    and records each prompt it was given."""
    counter = tmp_path / f"{name}.count"
    prompts = tmp_path / f"{name}.prompts"
    script = tmp_path / name
    script.write_text(f"""#!{sys.executable}
import sys
argv = sys.argv[1:]
prompt = open(argv[argv.index("-f") + 1], encoding="utf-8").read()
open({str(prompts)!r}, "a", encoding="utf-8").write(prompt + "\\n---\\n")
try:
    k = int(open({str(counter)!r}).read())
except FileNotFoundError:
    k = 0
open({str(counter)!r}, "w").write(str(k + 1))
answers = {answers!r}
ans = answers[min(k, len(answers) - 1)]
if ans == "FAIL":
    sys.exit(3)
print(ans)
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("LLAMA_CLI", str(script))
    return prompts


def payload(**overrides) -> str:
    return json.dumps({"model_id": MODEL_ID, "prompt": PROMPT, "max_tokens": 16, "seed": 0,
                       "timeout_s": 30} | overrides)


def run_collect(tmp_path, monkeypatch, answers, label="card0", runs=3, card=None, job=None):
    fake_cli(tmp_path, monkeypatch, answers, name=f"llama-{label}")
    if card is None:
        monkeypatch.delenv("LLM_VK_DEVICE", raising=False)
    else:
        monkeypatch.setenv("LLM_VK_DEVICE", str(card))
    out = tmp_path / f"repeat-{label}"
    manifest = repeat_check.collect(job or payload(), runs, out, label)
    return out, manifest


# ----------------------------------------------------------------- collect


def test_collect_uses_the_workers_own_path_and_writes_each_answer(
        pinned, tmp_path, monkeypatch) -> None:
    prompts = fake_cli(tmp_path, monkeypatch, ["  The Salty Gull  "])
    monkeypatch.setenv("LLM_VK_DEVICE", "1")
    out = tmp_path / "repeat-card1"
    m = repeat_check.collect(payload(), 3, out, "card1")
    assert m["schema"] == "bnh-repeat-runs/1" and m["rule"] == "repeat-check-v1"
    assert m["card_setting"]["LLM_VK_DEVICE"] == 1
    assert m["model_sha256"] == model_registry.file_sha256(pinned)
    assert m["proves_inference"] is False
    assert [r["file"] for r in m["runs"]] == ["run-001.txt", "run-002.txt", "run-003.txt"]
    # exactly what a worker would send: the executor strips the output
    assert (out / "run-002.txt").read_text() == "The Salty Gull"
    assert prompts.read_text().count(PROMPT) == 3
    on_disk = json.loads((out / "repeat-runs.json").read_text())
    assert on_disk == m


def test_collect_records_the_job_hash_never_the_prompt(pinned, tmp_path, monkeypatch) -> None:
    out, m = run_collect(tmp_path, monkeypatch, ["ok"])
    text = (out / "repeat-runs.json").read_text()
    assert PROMPT not in text and "sunny" not in text
    fixed = json.dumps({"model_id": MODEL_ID, "prompt": PROMPT, "max_tokens": 16, "seed": 0},
                       separators=(",", ":"))
    assert m["payload_sha256"] == repeat_check._sha(fixed.encode())
    assert m["payload_sha256"] == repeat_check.job_sha256(tasks.EXECUTORS["llm:generate"],
                                                          payload(timeout_s=99))


def test_same_job_written_differently_gets_the_same_hash(pinned, tmp_path, monkeypatch) -> None:
    _, a = run_collect(tmp_path, monkeypatch, ["ok"], label="a")
    spaced = ('{ "prompt": ' + json.dumps(PROMPT) + ', "model_id": "' + MODEL_ID
              + '", "max_tokens": 16 }')
    _, b = run_collect(tmp_path, monkeypatch, ["ok"], label="b", job=spaced)
    assert a["payload_sha256"] == b["payload_sha256"]


def test_collect_folder_and_files_are_owner_only(pinned, tmp_path, monkeypatch) -> None:
    out, _ = run_collect(tmp_path, monkeypatch, ["ok"])
    if os.name == "posix":
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
        for f in out.iterdir():
            assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_failed_runs_are_recorded_not_fatal(pinned, tmp_path, monkeypatch) -> None:
    out, m = run_collect(tmp_path, monkeypatch, ["one", "FAIL", "one"])
    assert [r["ok"] for r in m["runs"]] == [True, False, True]
    assert m["runs"][1]["file"] is None and "exit" in m["runs"][1]["error"].lower()
    assert sorted(p.name for p in out.iterdir()) == ["repeat-runs.json", "run-001.txt",
                                                    "run-003.txt"]
    assert PROMPT not in m["runs"][1]["error"]


@pytest.mark.parametrize("bad", ["Card0", "", "a" * 33, "card 0", "../x", "-x"])
def test_collect_refuses_bad_labels(pinned, tmp_path, monkeypatch, bad) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    with pytest.raises(Refused, match="label"):
        repeat_check.collect(payload(), 2, tmp_path / "x", bad)
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("runs", [0, -1, 101])
def test_collect_refuses_bad_run_counts(pinned, tmp_path, monkeypatch, runs) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    with pytest.raises(Refused, match="runs"):
        repeat_check.collect(payload(), runs, tmp_path / "x", "card0")


def test_collect_refuses_an_existing_folder(pinned, tmp_path, monkeypatch) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    (tmp_path / "x").mkdir()
    with pytest.raises(Refused, match="already exists"):
        repeat_check.collect(payload(), 2, tmp_path / "x", "card0")


def test_collect_refuses_a_bad_job_before_running_anything(pinned, tmp_path, monkeypatch) -> None:
    prompts = fake_cli(tmp_path, monkeypatch, ["ok"])
    with pytest.raises(Refused, match="temperature"):
        repeat_check.collect(payload(temperature=0.8), 2, tmp_path / "x", "card0")
    with pytest.raises(Refused, match="refused"):
        repeat_check.collect(payload(model_id="not-pinned"), 2, tmp_path / "y", "card0")
    assert not prompts.exists() and not (tmp_path / "x").exists()


def test_collect_refuses_when_llama_cli_is_missing(pinned, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LLAMA_CLI", str(tmp_path / "nope"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    with pytest.raises(Refused, match="can't run"):
        repeat_check.collect(payload(), 2, tmp_path / "x", "card0")
    assert not (tmp_path / "x").exists()


def test_collect_refuses_a_bad_card_setting(pinned, tmp_path, monkeypatch) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    monkeypatch.setenv("LLM_VK_DEVICE", "one")
    with pytest.raises(Refused, match="LLM_VK_DEVICE"):
        repeat_check.collect(payload(), 2, tmp_path / "x", "card0")


def test_collect_refuses_a_model_file_that_changed(pinned, tmp_path, monkeypatch) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    pinned.write_bytes(b"GGUF something else")
    out = tmp_path / "x"
    m = repeat_check.collect(payload(), 2, out, "card0")
    # the worker's own check refuses every run, so nothing is compared by mistake
    assert not any(r["ok"] for r in m["runs"])
    assert "sha256" in m["runs"][0]["error"].lower() or "match" in m["runs"][0]["error"].lower()


# ----------------------------------------------------------------- compare


def folders(*paths: Path) -> list[repeat_check.Folder]:
    return [repeat_check.load_folder(p) for p in paths]


def test_identical_answers_hold(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull"], label="card0", card=0)
    b, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull"], label="card1", card=1)
    r = repeat_check.compare(folders(a, b))
    assert r["current_rule_holds"] is True
    assert r["answers"] == 6 and r["distinct_exact"] == 1 and r["distinct_under_rule"] == 1
    assert r["folder_pairs"] == [{"folders": ["card0", "card1"], "agree": True,
                                  "vs": {"kind": "exact"}}]
    assert r["variants"][0]["folders"] == {"card0": 3, "card1": 3}
    assert "identical" in r["findings"][0]
    assert r["proves_inference"] is False


def test_report_names_the_rule_it_measured_against(pinned, tmp_path, monkeypatch) -> None:
    # `agree-rule-v1`: the same name the coordinator records next to each comparison, so a
    # report can be matched to the rule a later build uses.
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull"])
    r = repeat_check.compare(folders(a))
    assert r["current_rule_id"] == "collapse-whitespace-v1"
    assert r["current_rule"] == "equal after collapsing whitespace"


def test_spacing_only_differences_hold_under_the_current_rule(
        pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty\nGull", "The Salty Gull"])
    r = repeat_check.compare(folders(a))
    assert r["current_rule_holds"] is True
    assert r["distinct_exact"] == 2 and r["distinct_under_rule"] == 1
    assert r["variants"][1]["vs_variant_1"] == {"kind": "spacing"}
    assert r["variants"][1]["agrees_with_variant_1"] is True


def test_word_differences_break_the_rule_and_say_where(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull sails at dawn"], label="card0")
    b, _ = run_collect(tmp_path, monkeypatch,
                       ["The Salty Gull sails at noon", "The Salty Gull sails at noon",
                        "The Salty Gull sails at dawn"], label="card1")
    r = repeat_check.compare(folders(a, b))
    assert r["current_rule_holds"] is False
    assert r["distinct_under_rule"] == 2
    top, other = r["variants"]
    assert top["count"] == 4 and top["folders"] == {"card0": 3, "card1": 1}
    assert other["vs_variant_1"] == {"kind": "words", "first_diff_word": 6, "words": [6, 6],
                                     "same_before": 0.833}
    assert other["agrees_with_variant_1"] is False
    per = {f["label"]: f for f in r["folders"]}
    assert per["card0"]["distinct_under_rule"] == 1
    assert per["card1"]["distinct_under_rule"] == 2
    assert r["folder_pairs"][0]["agree"] is False
    text = " ".join(r["findings"])
    assert "card1 doesn't repeat itself" in text and "can't re-check the other" in text


def test_letter_case_is_named(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull", "the salty gull",
                                               "The Salty Gull"])
    r = repeat_check.compare(folders(a))
    assert r["current_rule_holds"] is False
    assert r["variants"][1]["vs_variant_1"] == {"kind": "letter-case"}
    assert any("capital" in f for f in r["findings"])


def test_report_never_holds_answer_text(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["Zebra Wakeboard", "Quokka Sloop"])
    r = repeat_check.compare(folders(a))
    blob = json.dumps(r)
    for word in ("Zebra", "Wakeboard", "Quokka", "Sloop", "sunny"):
        assert word not in blob


def test_one_answer_is_not_enough(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"], runs=1)
    r = repeat_check.compare(folders(a))
    assert r["current_rule_holds"] is False and "at least 2" in r["findings"][0]


def test_failed_runs_are_counted(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok", "FAIL", "ok"])
    r = repeat_check.compare(folders(a))
    assert r["failed_runs"] == 1 and r["answers"] == 2
    assert any("failed" in f for f in r["findings"])


def test_compare_refuses_different_jobs(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card0")
    b, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card1", job=payload(seed=1))
    with pytest.raises(Refused, match="different jobs"):
        repeat_check.compare(folders(a, b))
    c, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card2", job=payload(max_tokens=17))
    with pytest.raises(Refused, match="different jobs"):
        repeat_check.compare(folders(a, c))


def test_compare_refuses_different_model_files(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card0")
    b, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card1")
    m = json.loads((b / "repeat-runs.json").read_text())
    m["model_sha256"] = "0" * 64
    (b / "repeat-runs.json").write_text(json.dumps(m))
    with pytest.raises(Refused, match="different model files"):
        repeat_check.compare(folders(a, b))


def test_compare_refuses_a_label_used_twice(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"], label="card0")
    with pytest.raises(Refused, match="two folders"):
        repeat_check.compare(folders(a, a))


def test_an_edited_answer_is_refused(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["The Salty Gull", "The Salty Gull sank"])
    (a / "run-002.txt").write_text("The Salty Gull")  # make the repeats look perfect
    with pytest.raises(Refused, match="edited or swapped"):
        repeat_check.load_folder(a)


def test_a_missing_answer_is_refused(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["x"])
    (a / "run-003.txt").unlink()
    with pytest.raises(Refused, match="missing"):
        repeat_check.load_folder(a)


@pytest.mark.parametrize("edit,match", [
    (lambda m: m.update(schema="bnh-gpu-run/1"), "not a bnh-repeat-runs"),
    (lambda m: m.update(proves_inference=True), "edited"),
    (lambda m: m.update(proves_inference="false"), "edited"),
    (lambda m: m.update(label="Card 0"), "label"),
    (lambda m: m.update(task_type="mine:coins"), "task type"),
    (lambda m: m.update(payload_sha256="xyz"), "payload_sha256"),
    (lambda m: m.update(model_sha256=5), "model_sha256"),
    (lambda m: m.update(runs=[]), "runs"),
    (lambda m: m.update(runs="lots"), "runs"),
    (lambda m: m["runs"][0].update(ok="true"), "ok"),
    (lambda m: m["runs"][0].update(file="../../etc/passwd"), "file name"),
    (lambda m: m["runs"][0].update(file="/tmp/run-001.txt"), "file name"),
    (lambda m: m["runs"][1].update(file="run-001.txt"), "twice"),
    (lambda m: m["runs"][0].update(sha256=None), "sha256"),
])
def test_bad_records_are_refused_in_one_line(pinned, tmp_path, monkeypatch, edit, match) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"])
    m = json.loads((a / "repeat-runs.json").read_text())
    edit(m)
    (a / "repeat-runs.json").write_text(json.dumps(m))
    with pytest.raises(Refused, match=match):
        repeat_check.load_folder(a)


def test_unsafe_json_and_odd_files_are_refused(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"])
    (a / "repeat-runs.json").write_text('{"schema": "x", "schema": "bnh-repeat-runs/1"}')
    with pytest.raises(Refused, match="not plain JSON"):
        repeat_check.load_folder(a)
    with pytest.raises(Refused, match="not a folder"):
        repeat_check.load_folder(tmp_path / "nowhere")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(Refused, match="collect"):
        repeat_check.load_folder(empty)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_pipe_in_place_of_an_answer_does_not_hang(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"])
    (a / "run-001.txt").unlink()
    os.mkfifo(a / "run-001.txt")
    with pytest.raises(Refused, match="regular file"):
        repeat_check.load_folder(a)


def test_a_huge_answer_file_is_refused(pinned, tmp_path, monkeypatch) -> None:
    a, _ = run_collect(tmp_path, monkeypatch, ["ok"])
    (a / "run-001.txt").write_bytes(b"x" * (repeat_check.MAX_ANSWER_BYTES + 1))
    with pytest.raises(Refused, match="too big"):
        repeat_check.load_folder(a)


# ----------------------------------------------------------------- CLI


def test_cli_round_trip(pinned, tmp_path, monkeypatch, capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["The Salty Gull sails at dawn",
                                     "The Salty Gull sails at noon"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    out = tmp_path / "repeat-card0"
    assert repeat_check.main(["collect", "--payload", str(job), "--runs", "2",
                              "--label", "card0", "--out-dir", str(out)]) == 0
    assert "2 of 2 runs answered" in capsys.readouterr().out
    report = tmp_path / "report.json"
    code = repeat_check.main(["compare", str(out), "--out", str(report), "--show"])
    printed = capsys.readouterr().out
    assert code == 1
    assert "does not hold" in printed
    assert "from word 6" in printed and "noon" in printed  # --show is terminal only
    saved = json.loads(report.read_text())
    assert saved["schema"] == "bnh-repeat-check/1" and "noon" not in report.read_text()
    # the report file is never overwritten
    assert repeat_check.main(["compare", str(out), "--out", str(report)]) == 2
    assert "already exists" in capsys.readouterr().err


def test_cli_without_show_prints_no_answer_text(pinned, tmp_path, monkeypatch, capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["Zebra Wakeboard", "Quokka Sloop"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    out = tmp_path / "r"
    repeat_check.main(["collect", "--payload", str(job), "--runs", "2", "--label", "c",
                       "--out-dir", str(out)])
    repeat_check.main(["compare", str(out)])
    printed = capsys.readouterr().out
    assert "Zebra" not in printed and "Quokka" not in printed


def test_cli_holds_exit_zero(pinned, tmp_path, monkeypatch, capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["same"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    out = tmp_path / "r"
    repeat_check.main(["collect", "--payload", str(job), "--runs", "3", "--label", "c",
                       "--out-dir", str(out)])
    assert repeat_check.main(["compare", str(out)]) == 0
    assert "Current rule holds." in capsys.readouterr().out


def test_cli_refusals_exit_two(pinned, tmp_path, monkeypatch, capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["ok"])
    assert repeat_check.main(["collect", "--payload", str(tmp_path / "none.json"),
                              "--label", "c", "--out-dir", str(tmp_path / "r")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"\xff\xfe not text")
    assert repeat_check.main(["collect", "--payload", str(bad), "--label", "c",
                              "--out-dir", str(tmp_path / "r")]) == 2
    assert repeat_check.main(["compare", str(tmp_path / "nowhere")]) == 2
    err = capsys.readouterr().err
    assert err.count("refused:") == 3
    assert not (tmp_path / "r").exists()


def test_terminal_codes_in_answers_are_defused(pinned, tmp_path, monkeypatch, capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["safe answer here", "safe answer \x1b[2Jgone"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    out = tmp_path / "r"
    repeat_check.main(["collect", "--payload", str(job), "--runs", "2", "--label", "c",
                       "--out-dir", str(out)])
    repeat_check.main(["compare", str(out), "--show"])
    assert "\x1b" not in capsys.readouterr().out


def test_cli_a_failed_run_keeps_the_exit_code_at_one(pinned, tmp_path, monkeypatch,
                                                     capsys) -> None:
    fake_cli(tmp_path, monkeypatch, ["same", "FAIL", "same"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    out = tmp_path / "r"
    assert repeat_check.main(["collect", "--payload", str(job), "--runs", "3", "--label", "c",
                              "--out-dir", str(out)]) == 1
    assert "run 2 failed" in capsys.readouterr().out
    # the two answers agree, but a run that failed is not a clean repeat
    assert repeat_check.main(["compare", str(out)]) == 1
    assert "does not hold yet" in capsys.readouterr().out
