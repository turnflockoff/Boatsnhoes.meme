"""The one-tap Kaggle GPU notebook stays runnable cell by cell (`kaggle-notebook-v1`).

`kaggle/boatsnhoes-gpu-test.ipynb` is run by the owner on Kaggle's free GPU, so nobody sees it
break until a 25-minute run is wasted. The second real run (0.5.207) ended with
`NameError: name 'time' is not defined` in the results cell: that cell used an import made in
cell 1, which had not run in that kernel. 0.5.208 gave every cell the same setup block. These
tests keep that true without a GPU:

* the file is a clean notebook (nbformat 4, Kaggle GPU and internet asked for, no saved outputs
  that could carry a past run's results or paths);
* every code cell compiles, starts with the identical setup block, and uses no name it does not
  define itself (the check that would have caught the 0.5.207 `NameError`);
* the results cell runs alone in a fresh interpreter, with or without earlier results saved, and
  a failing step is written into the results instead of stopping Run All;
* the model, repository, branch and llama.cpp release it uses match the model registry and the
  Kaggle README, so the notebook can't quietly test something other than what the project pins.
"""
from __future__ import annotations

import ast
import builtins
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NOTEBOOK = REPO / "kaggle" / "boatsnhoes-gpu-test.ipynb"
KAGGLE_README = REPO / "kaggle" / "README.md"
REGISTRY = REPO / "prototype" / "models" / "registry.json"

SETUP_START = "# --- same setup in every cell, so any cell can run on its own ---"
SETUP_END = "# --- end of setup ---"
WORKDIR = "/kaggle/working"


def _cells(nb: dict | None = None) -> list[dict]:
    nb = nb if nb is not None else json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    return nb["cells"]


def _src(cell: dict) -> str:
    s = cell["source"]
    return "".join(s) if isinstance(s, list) else s


def _code_cells(nb: dict | None = None) -> list[str]:
    return [_src(c) for c in _cells(nb) if c["cell_type"] == "code"]


def _setup_block(src: str) -> str:
    start, end = src.find(SETUP_START), src.find(SETUP_END)
    assert start != -1 and end > start, "cell has no setup block"
    return src[start:end + len(SETUP_END)]


def undefined_names(src: str) -> set[str]:
    """Names a cell reads but never defines itself (order-free, scope-light on purpose).

    Run on a cell alone, any name left over would raise NameError in a fresh kernel.
    """
    tree = ast.parse(src)
    defined: set[str] = set(dir(builtins))
    loaded: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (loaded if isinstance(node.ctx, ast.Load) else defined).add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                defined.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
    return loaded - defined


def _run_alone(src: str, tmp_path: Path) -> subprocess.CompletedProcess:
    """Run one cell's code in a fresh, isolated interpreter with /kaggle/working moved to tmp."""
    work = tmp_path / "working"
    code = src.replace(WORKDIR, str(work))
    return subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )


def _results_block(stdout: str) -> dict:
    m = re.search(r"copy from here =+\n(.*)\n=+ copy to here", stdout, re.S)
    assert m, f"no results block in output:\n{stdout[-2000:]}"
    return json.loads(m.group(1))


# --- the file itself -----------------------------------------------------------------------


def test_notebook_is_clean_nbformat4_for_kaggle_gpu():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert nb["metadata"]["kernelspec"]["name"] == "python3"
    kaggle = nb["metadata"]["kaggle"]
    assert kaggle["accelerator"] == "gpu" and kaggle["isInternetEnabled"] is True
    assert _cells(nb)[0]["cell_type"] == "markdown", "first cell should be the plain instructions"


def test_no_saved_outputs_in_the_committed_notebook():
    # A saved output could carry a past run's results, a hostname or a path into the repo.
    for i, cell in enumerate(_cells()):
        if cell["cell_type"] == "code":
            assert cell.get("outputs") == [], f"cell {i} has saved outputs"
            assert cell.get("execution_count") is None, f"cell {i} has an execution count"


def test_every_code_cell_compiles():
    for i, src in enumerate(_code_cells(), 1):
        compile(src, f"<cell {i}>", "exec")


def test_cells_are_numbered_in_order():
    nums = [int(re.match(r"# (\d+)\. ", src).group(1)) for src in _code_cells()]
    assert nums == list(range(1, len(nums) + 1))


# --- every cell stands alone ----------------------------------------------------------------


def test_every_code_cell_starts_with_the_same_setup_block():
    blocks = [_setup_block(src) for src in _code_cells()]
    assert len(blocks) >= 2
    assert all(b == blocks[0] for b in blocks), "a cell's setup block differs from cell 1's"
    for src in _code_cells():
        first, rest = src.split("\n", 1)
        assert first.startswith("# ") and rest.startswith(SETUP_START), "setup must come first"


def test_no_cell_reads_a_name_it_does_not_define():
    for i, src in enumerate(_code_cells(), 1):
        assert undefined_names(src) == set(), f"cell {i} would raise NameError run alone"


def test_name_check_catches_the_0_5_207_bug():
    # The 0.5.207 results cell: no imports of its own, `time` came from cell 1.
    old_results_cell = (
        'RESULTS["finished_utc"] = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())\n'
        "print(json.dumps(RESULTS, indent=1))\n"
    )
    assert undefined_names(old_results_cell) == {"time", "json", "RESULTS"}
    # ...and a cell that only calls the shared helpers without the setup block.
    assert undefined_names('with step("x"):\n    sh("true")\n') == {"step", "sh"}


def test_every_results_key_is_written_through_a_step_guard():
    # A step that isn't wrapped in `with step(...)` stops Run All on its first error.
    for i, src in enumerate(_code_cells(), 1):
        body = src.split(SETUP_END, 1)[1]
        tree = ast.parse(body)
        top = [n for n in tree.body if not isinstance(n, ast.Expr)]
        withs = [n for n in tree.body if isinstance(n, ast.With)]
        assert withs, f"cell {i} has no `with step(...)` block"
        for n in top:
            assert isinstance(n, ast.With), f"cell {i} has work outside its step guard (line {n.lineno})"


def test_results_cell_runs_alone_with_nothing_saved(tmp_path):
    p = _run_alone(_code_cells()[-1], tmp_path)
    assert p.returncode == 0, p.stderr
    res = _results_block(p.stdout)
    assert res["note"] == "earlier cells did not run in this session"
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", res["finished_utc"])
    assert (tmp_path / "working" / "results-summary.json").is_file()


def test_results_cell_runs_alone_and_reads_saved_results(tmp_path):
    work = tmp_path / "working"
    work.mkdir()
    saved = {"notebook": "earlier run", "gpu": ["Tesla T4, 15360 MiB, 550.0, 7.5"], "tests": "5103 passed"}
    (work / "results-summary.json").write_text(json.dumps(saved), encoding="utf-8")
    p = _run_alone(_code_cells()[-1], tmp_path)
    assert p.returncode == 0, p.stderr
    res = _results_block(p.stdout)
    assert res["gpu"] == saved["gpu"] and res["tests"] == "5103 passed"
    assert "finished_utc" in res


def test_a_failing_step_is_recorded_and_the_cell_carries_on(tmp_path):
    setup = _code_cells()[0].split(SETUP_END, 1)[0] + SETUP_END + "\n"
    code = setup + (
        "with step('boom'):\n"
        "    [][0]\n"
        "print('carried on')\n"
    )
    p = _run_alone(code, tmp_path)
    assert p.returncode == 0, p.stderr
    assert "carried on" in p.stdout
    saved = json.loads((tmp_path / "working" / "results-summary.json").read_text(encoding="utf-8"))
    assert saved["boom"].startswith("FAILED: IndexError")


def test_step_guard_still_lets_a_manual_stop_through(tmp_path):
    setup = _code_cells()[0].split(SETUP_END, 1)[0] + SETUP_END + "\n"
    p = _run_alone(setup + "with step('stop'):\n    raise KeyboardInterrupt\n", tmp_path)
    assert p.returncode != 0 and "KeyboardInterrupt" in p.stderr


# --- it tests what the project pins -----------------------------------------------------------


def _setup_value(name: str) -> str:
    m = re.search(rf'^{name} = "([^"]+)"', _setup_block(_code_cells()[0]), re.M)
    assert m, f"{name} not set in the setup block"
    return m.group(1)


def test_model_matches_the_registry():
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    by_id = {m["model_id"]: m for m in reg["models"]}
    model = _setup_value("MODEL")
    assert model in by_id, f"notebook model {model!r} is not in models/registry.json"
    entry = by_id[model]
    assert Path(_setup_value("GGUF")).name == entry["file_name"]
    hf_repo = re.search(r"huggingface\.co/([^/]+/[^/]+)/resolve/", entry["source_url"]).group(1)
    model_cell = next(s for s in _code_cells() if "app.model_registry download" in s)
    assert f"huggingface.co/api/models/{hf_repo}/tree/main" in model_cell
    # Download and pin both go through the project's tool and both check the hash.
    assert model_cell.count("--expect-sha256") == 2 and "--yes-download" in model_cell


def test_clones_this_repository_from_main():
    clone = next(s for s in _code_cells() if "git clone" in s and "Boatsnhoes" in s)
    assert 'BRANCH = "main"' in clone
    assert "https://github.com/turnflockoff/Boatsnhoes.meme.git" in clone


def _build_cell() -> str:
    return next(s for s in _code_cells() if "ggml-org/llama.cpp" in s)


def _llama_pin() -> tuple[str, str]:
    m = re.search(r'^\s*LLAMA_TAG, LLAMA_COMMIT = "(b\d+)", "([0-9a-f]+)"$', _build_cell(), re.M)
    assert m, "the build cell must name the llama.cpp release and its exact commit"
    return m.group(1), m.group(2)


def test_llama_cpp_release_matches_the_kaggle_readme():
    tag, commit = _llama_pin()
    text = KAGGLE_README.read_text(encoding="utf-8")
    assert f"llama.cpp ({tag}" in text and commit in text


# --- llama.cpp is built from one exact commit (`llama-pin-v1`, 0.5.210) ------------------------
# Before, the notebook ran `git clone --depth 1 -b b6000 ...` and built whatever the tag named on
# the day. A tag is a movable label: whoever controls the repository can point `b6000` at other
# code later, and the notebook would compile and run it with nobody noticing. A commit hash names
# the code itself. Now the source is fetched by its commit, checked, and a folder left over from
# another commit (an earlier session) is fetched again instead of reused.


def test_llama_cpp_is_pinned_to_a_full_commit_hash():
    tag, commit = _llama_pin()
    assert re.fullmatch(r"[0-9a-f]{40}", commit), "a short or upper-case hash is not a pin"


def test_llama_cpp_is_fetched_by_commit_not_by_tag():
    build = _build_cell()
    assert not re.search(r"git clone[^\n]* -b ", build), "cloning by tag builds whatever the tag names"
    assert "fetch -q --depth 1 https://github.com/ggml-org/llama.cpp.git {LLAMA_COMMIT}" in build
    # The check comes before the first cmake call.
    assert build.index("!= LLAMA_COMMIT") < build.index("cmake -B build")


FAKE_GIT = r"""#!/bin/sh
# Stand-in git for the notebook test: logs every call, keeps "HEAD" in <dir>/.git/head.
echo "git $*" >> "$FAKE_LOG"
case "$1" in
  init) [ "$2" = "-q" ] && shift; mkdir -p "$2/.git"; exit 0;;
  -C) dir="$2"; shift 2;;
  *) exit 1;;
esac
case "$1" in
  fetch) [ -n "$FAKE_FETCH_FAILS" ] && { echo "fatal: remote error" >&2; exit 128; }
         printf %s "$FAKE_FETCHED" > "$dir/.git/fetched"; exit 0;;
  checkout) cp "$dir/.git/fetched" "$dir/.git/head"; exit 0;;
  rev-parse) [ -f "$dir/.git/head" ] || { echo "fatal: not a git repository" >&2; exit 128; }
             cat "$dir/.git/head"; echo; exit 0;;
esac
exit 1
"""


FAKE_CMAKE = r"""#!/bin/sh
# Stand-in cmake that builds: configure makes build/ (or fails for $FAKE_FAIL_ROOT's
# toolkit), and --build makes build/bin/llama-cli.
echo "cmake $*" >> "$FAKE_LOG"
case "$1" in
  -B) case "$*" in *"$FAKE_FAIL_ROOT "*) [ -n "$FAKE_FAIL_ROOT" ] && { echo "CMake Error: no CUDA"; exit 1; };; esac
      mkdir -p build; exit 0;;
  --build) mkdir -p build/bin; echo built > build/bin/llama-cli; exit 0;;
esac
exit 0
"""


def _built(calls: list[str]) -> bool:
    """A configure or build call (the `cmake --version` probe doesn't count)."""
    return any(c.startswith(("cmake -B ", "cmake --build ")) for c in calls)


def _run_build_cell(tmp_path: Path, fetched: str = "", fetch_fails: bool = False,
                    existing_head: str | None = None, existing_binary: bool = False,
                    driver_cuda: str | None = None, toolkits: dict[str, str] | None = None,
                    cmake_builds: bool = False, fail_root: str | None = None,
                    stamp: str | None = None, saved: dict | None = None,
                    smi: str | None = None):
    """Run the real build cell alone, with stand-in git, cmake and nvidia-smi on PATH.

    `driver_cuda` is what plain `nvidia-smi` names in its header ("CUDA Version: 12.4");
    `toolkits` maps folder names (`cuda`, `cuda-12.4`) to the release their nvcc reports,
    and stands in for /usr/local/cuda*. With `cmake_builds` the stand-in cmake makes a
    llama-cli (except when configured with the toolkit folder `fail_root`); `stamp` is the
    note a build kept from an earlier run carries; `smi` replaces the stand-in nvidia-smi."""
    work = tmp_path / "working"
    (work / "bnh" / "prototype").mkdir(parents=True)
    if existing_head is not None:
        (work / "llama.cpp" / ".git").mkdir(parents=True)
        (work / "llama.cpp" / ".git" / "head").write_text(existing_head + "\n")
        if existing_binary:
            (work / "llama.cpp" / "build" / "bin").mkdir(parents=True)
            (work / "llama.cpp" / "build" / "bin" / "llama-cli").write_text("old build")
            if stamp is not None:
                (work / "llama.cpp" / "build" / "bnh-built-with.txt").write_text(stamp + "\n")
    if saved is not None:  # what an earlier Run All saved
        (work / "results-summary.json").write_text(json.dumps(saved))
    fake = tmp_path / "fakebin"
    fake.mkdir()
    smi_script = "#!/bin/sh\necho 7.5\n"
    if driver_cuda:
        smi_script = ('#!/bin/sh\n[ -n "$1" ] && { echo 7.5; exit 0; }\n'
                      f'echo "| NVIDIA-SMI 570.00   Driver Version: 570.00   CUDA Version: {driver_cuda} |"\n')
    if smi is not None:
        smi_script = smi
    for name, body in (("git", FAKE_GIT),
                       ("cmake", FAKE_CMAKE if cmake_builds else
                        '#!/bin/sh\necho "cmake $*" >> "$FAKE_LOG"\nexit 0\n'),
                       ("nvidia-smi", smi_script)):
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    cuda_base = tmp_path / "usr-local"
    for folder, release in (toolkits or {}).items():
        nvcc = cuda_base / folder / "bin" / "nvcc"
        nvcc.parent.mkdir(parents=True)
        nvcc.write_text(f'#!/bin/sh\necho "Cuda compilation tools, release {release}, V{release}.0"\n')
        nvcc.chmod(0o755)
    log = tmp_path / "calls.log"
    log.touch()
    env = {"PATH": f"{fake}:/usr/bin:/bin", "FAKE_LOG": str(log), "FAKE_FETCHED": fetched,
           "HOME": str(tmp_path)}
    if fetch_fails:
        env["FAKE_FETCH_FAILS"] = "1"
    if fail_root:
        env["FAKE_FAIL_ROOT"] = f"/{fail_root}/bin/nvcc"
    code = _build_cell().replace(WORKDIR, str(work))
    if toolkits is not None:
        code = code.replace("/usr/local/cuda", str(cuda_base / "cuda"))
    p = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                       timeout=60, cwd=tmp_path, env=env)
    assert p.returncode == 0, p.stderr
    saved = json.loads((work / "results-summary.json").read_text(encoding="utf-8"))
    return saved, log.read_text().splitlines(), work


def test_build_runs_on_the_pinned_commit(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit)
    fetch = [c for c in calls if " fetch " in c]
    assert fetch and fetch[0].endswith(f"https://github.com/ggml-org/llama.cpp.git {commit}")
    assert any(c.startswith("cmake -B build") for c in calls)
    assert saved["llama_commit"] == commit[:12]


def test_other_code_than_the_pin_is_never_built(tmp_path):
    # What a moved tag, a swapped mirror or a man in the middle would hand over.
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched="f" * 40)
    assert not _built(calls), "built code that is not the pinned commit"
    assert saved["llama_build"].startswith("FAILED: RuntimeError")
    assert commit[:12] in saved["llama_build"] and "not built" in saved["llama_build"]


def test_a_failed_fetch_is_recorded_and_nothing_is_built(tmp_path):
    saved, calls, _ = _run_build_cell(tmp_path, fetch_fails=True)
    assert not _built(calls)
    assert saved["llama_build"].startswith("FAILED: RuntimeError") and "nothing" in saved["llama_build"]


def test_a_leftover_folder_from_another_commit_is_fetched_again(tmp_path):
    # An earlier session's folder (and its llama-cli) must not be reused as if it were the pin.
    tag, commit = _llama_pin()
    saved, calls, work = _run_build_cell(tmp_path, fetched=commit, existing_head="a" * 40,
                                         existing_binary=True)
    assert any(c.startswith("git init") for c in calls), "old folder was reused"
    assert any(c.startswith("cmake -B build") for c in calls), "old llama-cli was reused"
    assert (work / "llama.cpp" / ".git" / "head").read_text().strip() == commit
    assert saved["llama_commit"] == commit[:12]


def test_a_folder_already_on_the_pin_is_reused(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(
        tmp_path, existing_head=commit, existing_binary=True,
        stamp="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DCUDAToolkit_ROOT=/usr/local/cuda")
    assert not any(" fetch " in c for c in calls) and not _built(calls)
    assert saved["llama_build"].startswith("ok") and saved["llama_commit"] == commit[:12]


def test_one_version_name_throughout():
    names = set(re.findall(r"boatsnhoes-gpu-test v\d+", NOTEBOOK.read_text(encoding="utf-8")))
    assert len(names) == 1, names


def test_kaggle_readme_import_link_points_at_this_file_on_main():
    text = KAGGLE_README.read_text(encoding="utf-8")
    assert "https://github.com/turnflockoff/Boatsnhoes.meme/blob/main/kaggle/boatsnhoes-gpu-test.ipynb" in text


def test_notebook_makes_no_gpu_or_speed_claim_in_its_instructions():
    intro = _src(_cells()[0]).lower()
    assert "says nothing about the amd rx 470s" in intro
    for word in ("guaranteed", "profit", "moon", "earn"):
        assert word not in intro


def test_cuda_build_skips_the_driver_link_and_tries_cuda_12_first():
    # Kaggle's first real build stopped at ggml-cuda/CMakeLists.txt:116, the link to
    # CUDA::cuda_driver that CMake could not find with CUDA 13. Every attempt must skip that
    # link, and a CUDA 12 toolkit (which llama.cpp b6000 was written for) comes first.
    nb = json.loads(NOTEBOOK.read_text())
    build = next("".join(c["source"]) for c in nb["cells"]
                 if c["cell_type"] == "code" and "with step('llama_build')" in "".join(c["source"]))
    assert "-DGGML_CUDA_NO_VMM=ON" in build
    assert 'glob.glob("/usr/local/cuda-12*")' in build
    assert build.index('"/usr/local/cuda-12*"') < build.index('["/usr/local/cuda"]')


# --- 0.5.213: the driver's CUDA version, and did llama-cli really use the GPU? ------------


def _cmake_compilers(calls: list[str]) -> list[str]:
    return [re.search(r"-DCMAKE_CUDA_COMPILER=(\S+)", c).group(1) for c in calls
            if c.startswith("cmake -B ")]


def test_driver_cuda_version_is_recorded(tmp_path):
    tag, commit = _llama_pin()
    saved, _, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="12.4")
    assert saved["driver_cuda"] == "12.4"
    (tmp_path / "b").mkdir()
    saved, _, _ = _run_build_cell(tmp_path / "b", fetched=commit)  # nvidia-smi without a header
    assert saved["driver_cuda"] == "unknown"


def test_a_toolkit_newer_than_the_driver_is_flagged_and_tried_last(tmp_path):
    # A CUDA 13 build can't start on a CUDA 12 driver; llama.cpp would then run on the CPU.
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="12.8",
                                      toolkits={"cuda": "13.0", "cuda-12.4": "12.4"})
    assert saved["cuda_toolkits"][0].endswith("cuda-12.4 (12.4)")
    assert saved["cuda_toolkits"][1].endswith("cuda (13.0, newer than the driver)")
    assert _cmake_compilers(calls)[0].endswith("cuda-12.4/bin/nvcc")


def test_only_a_too_new_toolkit_is_still_tried_and_flagged(tmp_path):
    # Nothing better to try; the device check after the build says where it really ran.
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="12.4",
                                      toolkits={"cuda": "13.0"})
    assert saved["cuda_toolkits"] == [f"{tmp_path / 'usr-local' / 'cuda'} (13.0, newer than the driver)"]
    assert _cmake_compilers(calls)[0].endswith("/cuda/bin/nvcc")


def test_a_toolkit_the_driver_supports_is_not_flagged(tmp_path):
    tag, commit = _llama_pin()
    saved, _, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="13.0",
                                  toolkits={"cuda": "13.0"})
    assert saved["cuda_toolkits"][0].endswith("cuda (13.0)")


def test_device_check_runs_like_the_worker_before_the_repeat_check():
    cell = next(s for s in _code_cells() if "with step('repeat_check')" in s)
    assert cell.index("with step('device_check')") < cell.index("with step('repeat_check')")
    assert "-m app.llm_device_check --llama-cli {LLAMA}/llama-cli --model {GGUF}" in cell
    # The repeat check says which device the same program and settings used.
    assert 'RESULTS["repeat_check_ran_on"]' in cell


def test_an_older_driver_gets_the_toolkit_it_can_run_first(tmp_path):
    # A CUDA 11 driver can't run a CUDA 12 build, so the 11.8 default goes ahead of the
    # cuda-12.4 folder that would otherwise come first.
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="11.8",
                                      toolkits={"cuda": "11.8", "cuda-12.4": "12.4"})
    assert saved["cuda_toolkits"][0].endswith("cuda (11.8)")
    assert saved["cuda_toolkits"][1].endswith("cuda-12.4 (12.4, newer than the driver)")
    assert _cmake_compilers(calls)[0].endswith("/cuda/bin/nvcc")


# --- 0.5.217 (`kaggle-rerun-v1`): a second Run All in the same Kaggle session -------------
#
# Kaggle keeps /kaggle/working between Run Alls in one session. Every file a step leaves
# behind is still there next time, and the project's tools never write over a file. Each
# test below puts an earlier run's leftovers in place first, then runs the real cell alone.

FAKE_PY = r'''#!{python} -I
# Stand-in for the venv's python: logs each call and acts like the project's tools.
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(" ".join(args) + "\n")
how = json.loads(os.environ.get("FAKE_PY", "{{}}"))
def opt(name):
    return args[args.index(name) + 1] if name in args else None
def new_file(path, data):
    if os.path.lexists(path):  # like app/out_file.py: never over an existing file
        print(f"{{path}} already exists; pick another --out", file=sys.stderr)
        sys.exit(2)
    with open(path, "w") as f:
        json.dump(data, f)
if args[:1] == ["--version"]:
    print("Python 3.13.5"); sys.exit(0)
tool = args[1:3] if args[:1] == ["-m"] else []
if tool[:1] == ["app.hw_inventory"]:
    new_file(opt("--out"), {{}})
elif tool[:1] == ["app.llm_device_check"]:
    new_file(opt("--out"), {{"verdict": how.get("device", "gpu"), "reason": "stand-in"}})
elif tool == ["app.repeat_check", "collect"]:
    if not how.get("collect", True):
        print("collect: llama-cli failed", file=sys.stderr); sys.exit(1)
elif tool == ["app.repeat_check", "compare"]:
    if how.get("compare") == "nothing":
        print("compare: no answers to compare", file=sys.stderr); sys.exit(2)
    new_file(opt("--out"), {{"answers": 10, "failed_runs": 0, "distinct_exact": 1,
                            "distinct_under_rule": 1, "current_rule_holds": True,
                            "findings": ["this run"]}})
elif tool[:1] == ["app.model_registry"]:
    sys.exit(int(how.get(args[2], 0)))
'''

OLD_REPORT = {"answers": 10, "failed_runs": 0, "distinct_exact": 1, "distinct_under_rule": 1,
              "current_rule_holds": True, "findings": ["an earlier run"]}


def _step_cell(key: str) -> str:
    return next(s for s in _code_cells() if f"with step('{key}')" in s)


def _run_cell(key: str, tmp_path: Path, how: dict | None = None, saved: dict | None = None,
              prefix: str = "", extra_bin: dict[str, str] | None = None):
    """Run the real cell that holds step `key` alone, with a stand-in venv python (and any
    `extra_bin` programs) first on PATH. Returns the saved results and the logged calls."""
    work = tmp_path / "working"
    (work / "bnh" / "prototype").mkdir(parents=True, exist_ok=True)
    (work / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    py = work / "venv" / "bin" / "python"
    py.write_text(FAKE_PY.format(python=sys.executable))
    py.chmod(0o755)
    fake = tmp_path / "fakebin"
    fake.mkdir(exist_ok=True)
    for name, body in (extra_bin or {}).items():
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    if saved is not None:
        (work / "results-summary.json").write_text(json.dumps(saved))
    log = tmp_path / "calls.log"
    log.write_text("")
    env = {"PATH": f"{fake}:/usr/bin:/bin", "FAKE_LOG": str(log), "HOME": str(tmp_path),
           "FAKE_PY": json.dumps(how or {})}
    code = prefix + _step_cell(key).replace(WORKDIR, str(work))
    p = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                       timeout=60, cwd=tmp_path, env=env)
    assert p.returncode == 0, p.stderr
    out = json.loads((work / "results-summary.json").read_text(encoding="utf-8"))
    return out, log.read_text().splitlines(), work


def _leave(work: Path, name: str, data) -> None:
    work.mkdir(parents=True, exist_ok=True)
    (work / name).write_text(json.dumps(data))


def test_a_second_run_reads_its_own_repeat_report_not_the_last_one(tmp_path):
    # v7 left repeat-check.json from the run before; `compare --out` refused to write over
    # it, and the cell read the old report back as this run's answers.
    _leave(tmp_path / "working", "repeat-check.json", OLD_REPORT)
    out, calls, _ = _run_cell("repeat_check", tmp_path)
    assert out["repeat_check"]["findings"] == ["this run"]
    assert out["repeat_check_ran_on"] == "gpu"


def test_a_second_run_whose_repeat_check_fails_says_failed(tmp_path):
    _leave(tmp_path / "working", "repeat-check.json", OLD_REPORT)
    out, _, _ = _run_cell("repeat_check", tmp_path, how={"collect": False, "compare": "nothing"},
                          saved={"notebook": "x", "repeat_check_ran_on": "gpu"})
    assert isinstance(out["repeat_check"], str) and out["repeat_check"].startswith("FAILED")
    # ...and the earlier run's "ran on the GPU" tag doesn't stay behind either.
    assert "repeat_check_ran_on" not in out


def test_a_second_run_saves_its_own_hardware_report(tmp_path):
    _leave(tmp_path / "working", "inventory-kaggle.json", {"from": "an earlier run"})
    out, _, work = _run_cell("inventory", tmp_path)
    assert out["inventory"] == "saved"
    assert json.loads((work / "inventory-kaggle.json").read_text()) == {}


FAKE_CLONE_GIT = r"""#!/bin/sh
# Stand-in git for the code cell: `clone` makes a folder whose newest commit is $FAKE_NEW.
echo "git $*" >> "$FAKE_LOG"
case "$1" in
  clone) [ -n "$FAKE_CLONE_FAILS" ] && { echo "fatal: unable to access" >&2; exit 128; }
         for last; do :; done; mkdir -p "$last/.git"
         [ -n "$FAKE_CLONE_EMPTY" ] || echo "$FAKE_NEW" > "$last/.git/newest"; exit 0;;
  -C) [ -f "$2/.git/newest" ] || { echo "fatal: not a git repository" >&2; exit 128; }
      cat "$2/.git/newest"; exit 0;;
esac
exit 1
"""


def _run_code_cell(tmp_path: Path, old: str | None, clone_fails: bool = False,
                   clone_empty: bool = False):
    work = tmp_path / "working"
    work.mkdir(parents=True)  # always there on Kaggle
    if old is not None:  # the copy an earlier Run All downloaded
        (work / "bnh" / ".git").mkdir(parents=True)
        (work / "bnh" / ".git" / "newest").write_text(old + "\n")
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "git").write_text(FAKE_CLONE_GIT)
    (fake / "git").chmod(0o755)
    log = tmp_path / "calls.log"
    log.write_text("")
    env = {"PATH": f"{fake}:/usr/bin:/bin", "FAKE_LOG": str(log), "HOME": str(tmp_path),
           "FAKE_NEW": "abc1234 Drafts merged (0.5.217)"}
    if clone_fails:
        env["FAKE_CLONE_FAILS"] = "1"
    if clone_empty:
        env["FAKE_CLONE_EMPTY"] = "1"
    code = _step_cell("commit").replace(WORKDIR, str(work))
    p = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                       timeout=60, cwd=tmp_path, env=env)
    assert p.returncode == 0, p.stderr
    return json.loads((work / "results-summary.json").read_text(encoding="utf-8"))


def test_a_second_run_downloads_main_again(tmp_path):
    # v7 kept the folder from the first run, so a pull request merged in between (the
    # device check, say) never reached Kaggle, however often Run All was pressed.
    out = _run_code_cell(tmp_path, old="1111111 What main was an hour ago")
    assert out["commit"] == "abc1234 Drafts merged (0.5.217)"


def test_a_failed_download_is_failed_not_a_commit_line(tmp_path):
    out = _run_code_cell(tmp_path, old=None, clone_fails=True)
    assert out["commit"].startswith("FAILED") and "clone failed" in out["commit"]
    # ...and the old copy is gone, so later cells can't test it by mistake.
    (tmp_path / "b").mkdir()
    out = _run_code_cell(tmp_path / "b", old="1111111 old", clone_fails=True)
    assert out["commit"].startswith("FAILED")
    assert not (tmp_path / "b" / "working" / "bnh").exists()


def test_a_download_with_no_commit_in_it_is_failed(tmp_path):
    # git said the clone worked but `git log` finds nothing: its error is not a commit line.
    out = _run_code_cell(tmp_path, old=None, clone_empty=True)
    assert out["commit"].startswith("FAILED") and "no commit" in out["commit"]


HF_LISTING = ('import io, json as _j, urllib.request as _u\n'
              '_u.urlopen = lambda *a, **k: io.BytesIO(_j.dumps([{"path": '
              '"Qwen2.5-0.5B-Instruct-Q4_K_M.gguf", "lfs": {"oid": "' + "ab" * 32 + '"}}]).encode())\n')


def test_a_model_file_kept_from_an_earlier_run_is_hash_checked_and_pinned(tmp_path):
    models = tmp_path / "working" / "models"
    models.mkdir(parents=True)
    (models / "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf").write_bytes(b"GGUF")
    out, calls, _ = _run_cell("model", tmp_path, prefix=HF_LISTING)
    assert not any("model_registry download" in c for c in calls)
    pin = [c for c in calls if "model_registry pin" in c]
    assert len(pin) == 1 and pin[0].endswith("--expect-sha256 " + "ab" * 32)
    assert out["model"] == "already here, hash matched, pinned"


def test_a_kept_model_file_with_the_wrong_hash_fails(tmp_path):
    models = tmp_path / "working" / "models"
    models.mkdir(parents=True)
    (models / "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf").write_bytes(b"not the model")
    out, _, _ = _run_cell("model", tmp_path, how={"pin": 2}, prefix=HF_LISTING)
    assert out["model"].startswith("FAILED")


def test_a_fresh_model_is_downloaded_then_pinned(tmp_path):
    out, calls, _ = _run_cell("model", tmp_path, prefix=HF_LISTING)
    assert [c.split()[2] for c in calls if "model_registry" in c] == ["download", "pin"]
    assert out["model"] == "downloaded, hash matched, pinned"


# The build cell: which CUDA toolkit really built llama-cli.

def _stamp(work: Path, flags: str) -> None:
    (work / "llama.cpp" / "build" / "bnh-built-with.txt").write_text(flags + "\n")


def test_the_toolkit_that_built_llama_cli_is_recorded(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, work = _run_build_cell(tmp_path, fetched=commit, driver_cuda="12.8",
                                         toolkits={"cuda": "13.0", "cuda-12.4": "12.4"},
                                         cmake_builds=True)
    assert saved["llama_build"] == "ok (CUDA arch 75)"
    assert saved["llama_built_with"].endswith("/cuda-12.4")
    assert "-DCUDAToolkit_ROOT=" in (work / "llama.cpp" / "build" / "bnh-built-with.txt").read_text()


def test_when_the_first_toolkit_fails_the_one_that_built_it_is_recorded(tmp_path):
    # cuda-12.4 fails to configure; the CUDA 13 toolkit, newer than the driver, builds it.
    # The block must name CUDA 13, not the first one tried.
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, driver_cuda="12.8",
                                      toolkits={"cuda": "13.0", "cuda-12.4": "12.4"},
                                      cmake_builds=True, fail_root="cuda-12.4")
    assert saved["llama_built_with"].endswith("/usr-local/cuda")
    assert saved["cuda_toolkits"][0].endswith("cuda-12.4 (12.4)")


def test_a_build_kept_from_an_earlier_run_without_a_note_is_made_again(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, existing_head=commit, existing_binary=True,
                                      cmake_builds=True)
    assert _built(calls) and saved["llama_build"] == "ok (CUDA arch 75)"
    assert saved["llama_built_with"] == "/usr/local/cuda"


def test_a_build_kept_for_another_card_is_made_again(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(
        tmp_path, existing_head=commit, existing_binary=True, cmake_builds=True,
        stamp="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=60 -DCUDAToolkit_ROOT=/usr/local/cuda")
    assert _built(calls) and "kept" not in saved["llama_build"]


def test_a_build_kept_with_its_note_names_its_toolkit(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(
        tmp_path, existing_head=commit, existing_binary=True,
        stamp="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DCUDAToolkit_ROOT=/usr/local/cuda-12.4")
    assert not _built(calls)
    assert saved["llama_build"] == "ok (CUDA arch 75, kept from an earlier run)"
    assert saved["llama_built_with"] == "/usr/local/cuda-12.4"


def test_a_failed_build_names_no_toolkit_even_after_a_good_one_before(tmp_path):
    tag, commit = _llama_pin()
    saved, _, _ = _run_build_cell(tmp_path, fetched=commit,  # stand-in cmake makes nothing
                                  saved={"notebook": "x", "llama_built_with": "/usr/local/cuda-12.4"})
    assert "FAILED" in saved["llama_build"] and "llama_built_with" not in saved


def test_every_leftover_a_tool_refuses_to_write_over_is_cleared_first():
    # The rule behind this section: a cell that hands a tool an --out name it used in an
    # earlier run must delete that name first (the tools never write over a file).
    for key, name in (("inventory", "inventory-kaggle.json"), ("device_check", "device-check.json"),
                      ("repeat_check", "repeat-check.json")):
        cell = _step_cell(key)
        body = cell[cell.index(f"with step('{key}')"):]
        nxt = body.find("with step(", 10)
        body = body if nxt == -1 else body[:nxt]
        rm = re.search(rf"rm -(r)?f [^\"]*/kaggle/working/{re.escape(name)}", body)
        assert rm and rm.start() < body.index(f"--out /kaggle/working/{name}"), key
