# SakThai fine-tuning on HF Jobs

Scripts for fine-tuning small SakThai models on Hugging Face Jobs (GPU compute),
driven from a machine without a local GPU.

## Files

| File | Purpose |
|---|---|
| `train_persona_lora.py` | PEP 723 uv script. QLoRA SFT of `Qwen/Qwen2.5-0.5B-Instruct` on the persona/doc data (`Nanthasit/hermes-dataset`). Teaches **voice/style only** — not tool-calling. Pushes the adapter to the Hub. |
| `train_toolcalling_lora.py` | PEP 723 uv script. QLoRA SFT of `Qwen/Qwen2.5-1.5B-Instruct` (configurable) on `Nanthasit/sakthai-toolcalling-v1`. Renders each row with the model's own chat template (`apply_chat_template(..., tools=...)`) so it learns **when and how to emit a tool call**. Pushes the adapter to the Hub. |
| `train_eval_coder_lora.py` | PEP 723 uv script. QLoRA SFT of `Qwen/Qwen2.5-Coder-1.5B-Instruct` for coder and evaluator-optimizer fine-tuning. Pushes the adapter to the Hub. |
| `build_toolcalling_dataset.py` | Generates synthetic tool-calling examples for SakThai's 8 `BUILTIN_TOOLS` (+ "no-tool" negatives) in Qwen `messages`+`tools` format. Pure stdlib. |
| `fetch_public_toolcalling.py` | Pulls + reformats a slice of `glaiveai/glaive-function-calling-v2` (via the datasets-server rows API) into the same schema, for general function-calling competence. |

## Run a training job

```bash
# Persona / voice (small, fast):
hf jobs uv run --flavor t4-small --secrets HF_TOKEN --timeout 30m train_persona_lora.py

# Tool-calling behaviour (Qwen2.5-1.5B base, the capable run):
hf jobs uv run --flavor l4x1 --secrets HF_TOKEN --timeout 1h train_toolcalling_lora.py

# Bigger base — set env on the job (3B needs more VRAM; use a24g/a100):
hf jobs uv run --flavor a10g-large --secrets HF_TOKEN --timeout 2h \
  -e BASE_MODEL=Qwen/Qwen2.5-3B-Instruct \
  -e OUTPUT_REPO=Nanthasit/sakthai-toolcalling-3b-lora \
  train_toolcalling_lora.py
```

`--secrets HF_TOKEN` forwards your local token so the job can pull the private
dataset and `push_to_hub`. The token is **never** baked into the image or
committed — it lives only as a job secret. Monitor with
`hf jobs logs -f <id>` / `hf jobs inspect <id>`.

For `train_toolcalling_lora.py`, `PUSH_TO_HUB=0` saves the adapter locally
without requiring a Hub write token. Private model or dataset inputs still
require read access unless they are cached. Tokenless runs require public or
cached inputs.

Suggested GPU flavor per base model (QLoRA 4-bit, seq 2048):

| Base model | Flavor | Notes |
|---|---|---|
| Qwen2.5-0.5B | `t4-small` | persona run |
| Qwen2.5-1.5B | `l4x1` | default tool-calling run |
| Qwen2.5-3B | `a10g-large` / `a100-large` | set `BASE_MODEL` + `OUTPUT_REPO` env |

`train_toolcalling_lora.py` chooses its mixed-precision dtype from the GPU's
compute capability: fp16 on Turing (T4, sm_75) and older, bf16 on Ampere
(sm_80) and newer. A T4 advertises `bfloat16` support but has no bf16 tensor
cores, so a bf16 run there yields NaNs. Pin the choice with `SAK_DTYPE=fp16` or
`SAK_DTYPE=bf16` when a host reports the wrong capability. This trainer requires
a CUDA GPU and does not support CPU training.

## Build the tool-calling dataset

```bash
uv run python build_toolcalling_dataset.py     # -> sakthai_toolcalling_synthetic.jsonl
uv run python fetch_public_toolcalling.py       # -> glaive_converted.jsonl
# merge + dedup + split, then `hf upload <repo> train.jsonl --repo-type dataset`
```

## Artifacts (on the Hub)

- Model: `Nanthasit/sakthai-persona-0.5b-lora` (QLoRA adapter, Qwen2.5-0.5B base — voice only)
- Model: `Nanthasit/sakthai-toolcalling-1.5b-lora` (QLoRA adapter, Qwen2.5-1.5B base — tool-calling; produced by `train_toolcalling_lora.py`)
- Dataset: `Nanthasit/sakthai-toolcalling-v1` (167 examples: 151 train / 16 test, `messages`+`tools`)

## Using the trained model

Once the adapter exists on the Hub, see [`../serving/`](../serving/README.md) to
run the **SakThai agent** on it — locally via Ollama, on a cloud TGI endpoint,
or just to smoke-test the adapter.

## Notes

- `Nanthasit/sakthai-context-0.5b` is a stale LoRA adapter whose base path points at
  a dead local path; train from the public Qwen base instead.
- Generated `.jsonl` files are intentionally not committed — they live on the Hub.
- For managing dependencies and script execution via `uv`, see [`references/python-uv.md`](./references/python-uv.md).
