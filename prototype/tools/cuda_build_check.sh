#!/usr/bin/env bash
# CUDA build check without a GPU (`cuda-build-check-v1`).
#
# Compiles the exact llama.cpp commit the Kaggle notebook builds, with the notebook's exact
# CMake flags, against NVIDIA's CUDA 13.0 compiler (Kaggle's toolkit version), on any x86-64
# Linux machine. No GPU and no NVIDIA driver are needed, because compiling never touches the card.
#
# It runs two builds:
#   A. the v5 flags (no GGML_CUDA_NO_VMM): expected to stop at ggml-cuda/CMakeLists.txt:116,
#      the CUDA::cuda_driver link, which is the error Kaggle's real run showed;
#   B. the v6 flags the notebook uses now: expected to build llama-cli and llama-bench.
# A proves this machine fails the same way Kaggle did; B shows the fix gets past it.
#
# What it does NOT show: that the model runs, its speed, or anything about a real GPU, Kaggle's
# driver, or the AMD RX 470s (they use Vulkan, not CUDA).
#
# Downloads about 525 MB of NVIDIA wheels from PyPI (NVIDIA's proprietary license; used on your
# machine only, never added to this repository) plus llama.cpp's source from GitHub. Needs about
# 3 GB of disk and 10-15 minutes on 2 CPU cores. Nothing is downloaded unless you pass --yes.
#
#   bash prototype/tools/cuda_build_check.sh --yes [work-folder]     (default ./cuda-build-check)
set -euo pipefail

LLAMA_TAG="b6000"
LLAMA_COMMIT="4762ad7316dcdec20016ab5985fb46a27902204d"
CUDA_ARCH="75"   # Tesla T4, the card Kaggle gave the owner's runs
COMMON_FLAGS="-DBUILD_SHARED_LIBS=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF"
OLD_FLAGS="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=${CUDA_ARCH}"
NEW_FLAGS="-DGGML_CUDA=ON -DGGML_CUDA_NO_VMM=ON -DCMAKE_CUDA_ARCHITECTURES=${CUDA_ARCH}"

# Exact versions and file hashes: pip refuses any other file.
WHEELS="nvidia-cuda-nvcc==13.0.88 --hash=sha256:56fe502eb77625a12f25172caa3cdddb4e4c8ba2c8c17dba44b164761b380f03
nvidia-cuda-crt==13.0.88 --hash=sha256:2c8043c7c9e02492716426e9919fc78d2c5b3b2a7a768a88e952676b08aa55a4
nvidia-nvvm==13.0.88 --hash=sha256:c5f41ffeb6466944a026dfa5317d7d85355c119bbec279205d22f1869d1054e0
nvidia-cuda-runtime==13.0.96 --hash=sha256:7f82250d7782aa23b6cfe765ecc7db554bd3c2870c43f3d1821f1d18aebf0548
nvidia-cuda-cccl==13.0.85 --hash=sha256:e0da7ad981f3a8aff08241b5bfc1af868742a63e2762f53a5171c492ef242649
nvidia-cublas==13.0.2.14 --hash=sha256:0cf238ffdbe46c00cb9aa98e7bca745c223a5ca5a53e686ac8b3e5a08fe80d6c"

if [ "${1:-}" != "--yes" ]; then
  sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'
  echo
  echo "Nothing downloaded. Run again with --yes to start."
  exit 2
fi
shift
WORK="${1:-./cuda-build-check}"
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) ;;
  *) echo "needs x86-64 Linux (the NVIDIA wheels are built for it)"; exit 2 ;;
esac
for tool in git cmake g++ python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool"; exit 2; }
done
mkdir -p "$WORK"
WORK="$(cd "$WORK" && pwd)"
echo "work folder: $WORK"

# 1. CUDA 13.0 from PyPI, hash-checked, in its own virtualenv.
VENV="$WORK/venv"
if [ ! -x "$VENV/bin/pip" ]; then
  python3 -m venv "$VENV" 2>/dev/null || python3 -m virtualenv -q "$VENV"
fi
printf '%s\n' "$WHEELS" > "$WORK/cuda-wheels.txt"
"$VENV/bin/pip" install -q --no-deps --require-hashes -r "$WORK/cuda-wheels.txt"
CUDA="$("$VENV/bin/python" -c 'import os, nvidia; print(os.path.join(list(nvidia.__path__)[0], "cu13"))')"
# The wheels put libraries in lib/ without the plain .so names; CMake and nvcc look in lib64/.
[ -e "$CUDA/lib64" ] || ln -s lib "$CUDA/lib64"
for lib in cudart cublas cublasLt; do
  [ -e "$CUDA/lib/lib$lib.so" ] || ln -s "lib$lib.so.13" "$CUDA/lib/lib$lib.so"
done
NVCC_VERSION="$("$CUDA/bin/nvcc" --version | tail -2 | head -1)"
echo "nvcc: $NVCC_VERSION"

# 2. llama.cpp at the exact commit, checked before building (same as the notebook).
SRC="$WORK/llama.cpp"
if [ -d "$SRC" ] && [ "$(git -C "$SRC" rev-parse HEAD 2>/dev/null)" != "$LLAMA_COMMIT" ]; then
  rm -rf "$SRC"
fi
if [ ! -d "$SRC" ]; then
  git init -q "$SRC"
  git -C "$SRC" fetch -q --depth 1 https://github.com/ggml-org/llama.cpp.git "$LLAMA_COMMIT"
  git -C "$SRC" checkout -q --detach FETCH_HEAD
fi
GOT="$(git -C "$SRC" rev-parse HEAD)"
if [ "$GOT" != "$LLAMA_COMMIT" ]; then
  echo "llama.cpp is at $GOT, not $LLAMA_TAG = $LLAMA_COMMIT; not built"
  exit 1
fi

configure() {  # build-folder flags...
  rm -rf "$SRC/$1"
  # shellcheck disable=SC2086
  cmake -S "$SRC" -B "$SRC/$1" $COMMON_FLAGS $2 \
    -DCMAKE_CUDA_COMPILER="$CUDA/bin/nvcc" -DCUDAToolkit_ROOT="$CUDA" > "$WORK/$1-cmake.log" 2>&1
}

# 3. Build A: the v5 flags should fail exactly where Kaggle failed.
if configure build-v5 "$OLD_FLAGS"; then
  A="NOT REPRODUCED (v5 flags configured; this machine differs from Kaggle)"
elif grep -q "CMakeLists.txt:116" "$WORK/build-v5-cmake.log" && grep -q "CUDA::cuda_driver" "$WORK/build-v5-cmake.log"; then
  A="reproduced (ggml-cuda/CMakeLists.txt:116, CUDA::cuda_driver not found)"
else
  A="FAILED some other way, see $WORK/build-v5-cmake.log"
fi

# 4. Build B: the notebook's v6 flags.
START=$(date +%s)
if ! configure build-v6 "$NEW_FLAGS"; then
  B="FAILED at cmake, see $WORK/build-v6-cmake.log"
elif ! cmake --build "$SRC/build-v6" --config Release -j "$(nproc)" --target llama-cli llama-bench \
      > "$WORK/build-v6-build.log" 2>&1; then
  B="FAILED while compiling, see $WORK/build-v6-build.log"
else
  VERSION="$("$SRC/build-v6/bin/llama-cli" --version 2>&1 | grep '^version' || true)"
  case "$VERSION" in
    *"(${LLAMA_COMMIT:0:7})"*) B="built llama-cli and llama-bench in $(( $(date +%s) - START )) s; llama-cli says: $VERSION" ;;
    *) B="FAILED: llama-cli built but reports '$VERSION', not ${LLAMA_COMMIT:0:7}" ;;
  esac
fi

echo
echo "===== cuda-build-check-v1 ====="
echo "llama.cpp:  $LLAMA_TAG = $GOT"
echo "nvcc:       $NVCC_VERSION"
echo "cmake:      $(cmake --version | head -1)"
echo "CUDA arch:  $CUDA_ARCH (compile only, no GPU used)"
echo "A, v5 flags: $A"
echo "B, v6 flags: $B"
echo "==============================="
case "$A$B" in
  *FAILED*|*NOT\ REPRODUCED*) exit 1 ;;
esac
