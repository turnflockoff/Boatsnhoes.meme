# Kaggle GPU test

`boatsnhoes-gpu-test.ipynb` runs the project's own code on Kaggle's free NVIDIA GPU:
the test suite, the hardware inventory, a CUDA build of llama.cpp (b6000), the pinned
Qwen2.5 0.5B model (hash-checked and pinned through `app.model_registry`), the repeat
check (10 runs of one `llm:generate` job through the worker's code) and `llama-bench`.

It says nothing about the RX 470s or Vulkan; that still needs the real rig.

Open it on Kaggle: Create → New Notebook → File → Import Notebook → paste
`https://github.com/turnflockoff/Boatsnhoes.meme/blob/Saved-folder-/-Boatsnhoes-drafts/kaggle/boatsnhoes-gpu-test.ipynb`
(after the merge, use `main` in place of the drafts branch name, and set `BRANCH = "main"` in cell 2).
