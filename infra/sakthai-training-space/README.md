---
title: SakThai Training Space
emoji: 🚀
colorFrom: blue
colorTo: purple
sdk: docker
app_port: 7860
pinned: false
---

# SakThai Training Space

GPU-backed Docker Space for reinforcement-learning / post-training of Sak family agents.

Pre-installed stack:

- PyTorch 2.14.1 (CUDA 13.0)
- Transformers 5.x, Datasets, Accelerate, PEFT
- DeepSpeed 0.19.7
- TRL 1.15.x with `trl[deepspeed]`
- Optional: vLLM, Weights & Biases, TensorBoard

Every Python package is installed from a hash-pinned lock. To change a
version, edit `requirements.in` and regenerate `requirements.lock` and
`deepspeed.lock` with the command in their headers (`build-requirements.lock`
has its own); pip refuses any file the locks do not list. Base Docker image digests
and toolchain actions are checked daily via Dependabot automation (`interval: "daily"`).

## How to use

1. Set secrets/variables in the Space settings:
   - `HF_TOKEN` (secret) — for pushing/pulling models and datasets
   - `WANDB_API_KEY` (secret) — optional experiment tracking
   - `SAKTHAI_TRAIN_SCRIPT` (variable) — e.g. `scripts/grpo.py`
   - `SAKTHAI_TRAIN_ARGS` (variable) — optional extra CLI args

2. Rebuild/restart the Space; training starts automatically if `SAKTHAI_TRAIN_SCRIPT` is set.

3. Alternatively, enable **Dev Mode** or use **HF Jobs** to run training manually inside the container.

## Local Container Build & Run

To test the container image locally:

```bash
docker build -t sakthai-training-space .
docker run --gpus all -it --rm \
  -e HF_TOKEN="$HF_TOKEN" \
  -p 7860:7860 \
  sakthai-training-space
```

## Directories

- `/workspace/scripts` — training scripts
- `/workspace/configs` — deepspeed / accelerate configs
- `/workspace/outputs` — local checkpoints (ephemeral; push to Hub)
- `/workspace/data` — datasets (ephemeral; stream from Hub when possible)
