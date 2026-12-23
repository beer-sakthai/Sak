# Eval artifact pipeline

How a model gets from "no published score" to a `model-index` on its card, and what breaks
along the way.

## The chain

```
notebook (Kaggle/Colab GPU) -> bench payload -> results/<UTC>.json -> model-index on the card
```

Each arrow has broken at least once. The failures are recorded here so the next run does not
rediscover them.

## 1. The payload's `model` field must be a bare repo id

`publish_model_index.py` does `ModelCard.load(repo)` on the payload's `model` field. A
decorated label raises `HFValidationError: Repo id must use alphanumeric chars`, and the card
never gets a `model-index`.

Wrong:

```json
{"model": "sakthai-context-0.5b-tools-sft-v9 (0.5b-v9 v1.7.0, Kaggle T4, zero-leak ...)"}
```

Right:

```json
{"model": "Nanthasit/sakthai-context-0.5b-tools-sft-v9", "note": "0.5b-v9 v1.7.0, Kaggle T4, zero-leak ..."}
```

The description goes in its own key. Merge models were unaffected because their payload
already used the bare id.

## 2. Pin the bench by revision

The deployed scorer calls `load_dataset(BENCH, split="test")`. That call takes no revision,
so a dataset id cannot pin the data.

Fetch the data file at a known commit and point the loader at the local copy:

```bash
hf download Nanthasit/sakthai-bench-v2 data/test.jsonl --revision 0c749edb973aaa186fd784b4ffd3ea7408add8e1 --local-dir ./bench
```

`load_dataset("./bench", split="test")` infers the split from the file name and returns the
rows. Assert the count — 500 for bench-v2 — so a silently truncated bench cannot produce a
plausible-looking score.

Two library traps:

- `datasets` 4.x cannot read this bench at all (`Feature type 'Json' not found`). Pin
  `datasets>=5.0.0`.
- If the local-directory route does not infer the split, patch the single `load_dataset` call
  to pass `revision=` instead. Say which path the notebook took.

## 3. Check the adapter learned something

A LoRA delta is `B @ A`. If every `lora_B` matrix is zero, the delta is the zero matrix and
merging reproduces the base model exactly. Scoring it publishes the base model's numbers
under the adapter's name — a wrong number that looks right.

```python
from safetensors import safe_open

with safe_open("adapter_model.safetensors", "pt") as f:
    b = [k for k in f.keys() if "lora_B" in k]
    non_zero = sum(1 for k in b if f.get_tensor(k).abs().sum().item() > 0)
print(f"{non_zero}/{len(b)} lora_B matrices non-zero")
if non_zero == 0:
    raise SystemExit("adapter holds no learned delta — retrain before scoring")
```

An adapter with non-zero `lora_A` but zero `lora_B` is the signature of this bug: `lora_A`
is randomly initialized and stays that way when training never moves `lora_B`.

## 4. Merge, then score the merged artifact

The deployed scorer loads with `AutoModelForCausalLM.from_pretrained`, so it cannot load an
adapter repo. Merge first:

```python
from peft import PeftModel
from transformers import AutoModelForCausalLM

base = AutoModelForCausalLM.from_pretrained(base_repo)
merged = PeftModel.from_pretrained(base, adapter_repo).merge_and_unload()
merged.save_pretrained(local_dir)
```

Watch the base. An adapter's `base_model_name_or_path` is not always the raw upstream model —
one 0.5B adapter is based on a full merged SakThai model, not on Qwen directly. Read
`adapter_config.json` and use the base it names.

Assert the merged artefact reloads before spending GPU time on it.

## 5. One model per cell

The scorer uploads once, at the very end of a run. Scoring several models in one invocation
means a reclaimed session loses every one of them. Split it, and every model that finishes is
already saved.

## 6. Publish

```bash
hf download Nanthasit/sakthai-bench-v2 publish_model_index.py --local-dir .
python publish_model_index.py results/<UTC>.json          # dry run first
python publish_model_index.py results/<UTC>.json --push
```

The script refuses a payload with no `scorer` field and refuses to mix scorer versions, so
one card never ends up scored by the old rule beside another scored by the new one.

## 7. Record

Write the payload path, the run directory and the published card into the maintenance record
under `Nanthasit/hub-maintenance/logs/`.

## Self-checks for embedding models

An embedding model has no tool-calling score. What it can have is a live inference self-check:
a cosine for a semantically near pair, a cosine for a deliberately unrelated pair, and a
cross-lingual cosine. The gap between the first two is what distinguishes a working model
from a broken one.

Publish it as a self-check, not a benchmark. Mirror the sibling card's shape: task
`sentence-similarity`, dataset type `local-cron`, `verified: false`, and a note naming the
artifact and saying it is not a formal MTEB run.

Replicate the module chain from the repo's own configs — mean pooling over
`last_hidden_state`, then each `Dense` layer in `modules.json` order, then the final
normalise — and record the sentences so the numbers are reproducible.

## After the push

- [publish-verify-loop.md](./publish-verify-loop.md) — the recipe
- [artifact-placement.md](./artifact-placement.md) — where the artifact belongs
