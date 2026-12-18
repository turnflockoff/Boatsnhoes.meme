"""The off-GPU CUDA build check stays in step with the Kaggle notebook (`cuda-build-check-v1`).

`prototype/tools/cuda_build_check.sh` compiles llama.cpp with CUDA 13.0 on a machine without a
GPU, to see whether the notebook's build would get past the error Kaggle showed before anyone
spends a 25-minute Kaggle run on it. That is only worth something while it builds the same
commit with the same flags as the notebook, so these tests tie the two together, check every
download is pinned to one exact file, and check nothing is downloaded without `--yes`.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "prototype" / "tools" / "cuda_build_check.sh"
NOTEBOOK = REPO / "kaggle" / "boatsnhoes-gpu-test.ipynb"

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _var(name: str) -> str:
    m = re.search(rf'^{name}="([^"]*)"', _script(), re.M)
    assert m, f"{name} not set in the script"
    value = m.group(1)
    return value.replace("${CUDA_ARCH}", _var("CUDA_ARCH")) if name != "CUDA_ARCH" else value


def _build_cell() -> str:
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    return next("".join(c["source"]) for c in nb["cells"]
                if c["cell_type"] == "code" and "with step('llama_build')" in "".join(c["source"]))


def test_script_is_valid_bash():
    subprocess.run([BASH, "-n", str(SCRIPT)], check=True)


def test_same_llama_cpp_commit_as_the_notebook():
    m = re.search(r'LLAMA_TAG, LLAMA_COMMIT = "([^"]+)", "([0-9a-f]{40})"', _build_cell())
    assert m, "notebook build cell lost its pinned commit"
    assert (_var("LLAMA_TAG"), _var("LLAMA_COMMIT")) == (m.group(1), m.group(2))


def test_fixed_flags_are_the_notebooks_flags():
    cell = _build_cell()
    assert _var("COMMON_FLAGS") in cell
    new = _var("NEW_FLAGS")
    assert "-DGGML_CUDA_NO_VMM=ON" in new
    # The notebook puts the card's own compute capability where the script names the T4's.
    assert new.replace("=75", "={cap}") in cell


def test_old_flags_are_the_v5_flags_that_failed_on_kaggle():
    old, new = _var("OLD_FLAGS"), _var("NEW_FLAGS")
    assert "NO_VMM" not in old
    assert old.split() == [f for f in new.split() if "NO_VMM" not in f]


def test_every_download_is_one_exact_hash_checked_file():
    m = re.search(r'^WHEELS="(.*?)"$', _script(), re.M | re.S)
    assert m
    lines = m.group(1).splitlines()
    assert len(lines) == 6
    versions = {}
    for line in lines:
        w = re.fullmatch(r"(nvidia-[a-z-]+)==([0-9.]+) --hash=sha256:([0-9a-f]{64})", line)
        assert w, f"not pinned to one file: {line!r}"
        versions[w.group(1)] = w.group(2)
    assert all(v.startswith("13.0.") for v in versions.values())
    # The compiler's three parts must come from one release, or nvcc mixes versions.
    assert versions["nvidia-cuda-nvcc"] == versions["nvidia-cuda-crt"] == versions["nvidia-nvvm"]
    assert "--require-hashes" in _script() and "--no-deps" in _script()


def test_nothing_is_downloaded_without_yes(tmp_path):
    for args in ([], ["--no"], ["yes"]):
        p = subprocess.run([BASH, str(SCRIPT), *args], cwd=tmp_path, capture_output=True,
                           text=True, timeout=30)
        assert p.returncode == 2
        assert "Nothing downloaded" in p.stdout
        assert "cuda-build-check-v1" in p.stdout
        assert list(tmp_path.iterdir()) == []


def test_says_what_it_does_not_prove():
    text = _script()
    assert "No GPU and no NVIDIA driver are needed" in text
    assert "does NOT show" in text and "RX 470s" in text
    assert "never added to this repository" in text


def test_lives_where_the_website_does_not_serve_it():
    # netlify.toml sends /prototype/* to the 404 page; kaggle/ is published.
    assert SCRIPT.parent.parent.name == "prototype"
    assert 'from = "/prototype/*"' in (REPO / "netlify.toml").read_text(encoding="utf-8")
