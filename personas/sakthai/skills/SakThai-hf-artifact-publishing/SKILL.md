---
name: SakThai-hf-artifact-publishing
version: 1.0.0
description: Publish every SakThai artifact to the Hugging Face Hub — notebooks, eval scripts,
  benchmark payloads, maintenance logs — then verify the push byte-for-byte. Use whenever
  something is produced for Nanthasit's repositories.
category: mlops
tags:
- hf
- huggingface
- publish
- artifacts
- verification
---

# HF Artifact Publishing

Rule: **a local-only artifact is unfinished work.** Produce it, publish it, verify it.

SakThai's assets live on the Hub, not on someone's laptop. A notebook that scored a model
lives in `Nanthasit/sakthai-bench-v2`. A maintenance record lives in
`Nanthasit/hub-maintenance/logs/`. A script that regenerates a notebook lives next to that
notebook. When the laptop dies, the work survives.

## When this applies

- You produced a notebook, script, eval payload, card artifact or report for SakThai.
- You changed a public card and the change needs an audit trail.
- A task ended with "it is in `/tmp`" and no push.

It does not apply to model weights already on the Hub, or to throwaway scratch files.

## Where each artifact goes

| Artifact | Repo | Path |
|---|---|---|
| Eval notebook, scorer helper, eval pack | `Nanthasit/sakthai-bench-v2` | `eval_packs/<name>/` |
| Benchmark payload, per run | `Nanthasit/eval_results` | `<run-dir>/` |
| Card-maintenance record | `Nanthasit/hub-maintenance` | `logs/YYYY-MM-DD-<slug>.json` |
| Self-check artifact for a model | the model repo | `.eval_results/<name>.yaml` |
| Training notebook | `Nanthasit/sakthai-kaggle-notebooks` | repo root or a folder |

Put the new artifact beside the siblings it belongs with. A second scorer copy in the same
repo is a second source of truth, and the next reader cannot tell which one is live.

## The loop

Three steps. Step 2 is not optional.

```bash
# 1. publish
hf upload Nanthasit/sakthai-bench-v2 eval_packs/0.5b-adapters/ eval_packs/0.5b-adapters/

# 2. verify — re-download and compare bytes
hf download Nanthasit/sakthai-bench-v2 eval_packs/0.5b-adapters/README.md --local-dir /tmp/check
sha256sum /tmp/check/eval_packs/0.5b-adapters/README.md

# 3. record
hf upload Nanthasit/hub-maintenance logs/2026-07-04-eval-pack.json logs/2026-07-04-eval-pack.json
```

A push that was not verified did not happen. `scripts/hf_publish_verify.py` does both halves
and exits non-zero on any mismatch:

Full recipe, including multi-file uploads and the API variant: [publish-verify-loop.md](./references/publish-verify-loop.md).

`--file` lands the file at the repo root under its own basename. Pass `--remote-path` to
keep a folder:

```bash
python3 scripts/hf_publish_verify.py --repo Nanthasit/hub-maintenance \
    --file logs/2026-07-04-eval-pack.json --remote-path logs/2026-07-04-eval-pack.json
```

`--remote-path` names the prefix for a `--dir`. Do not give one prefix to a `--file` and a
`--dir` together — the file lands at the prefix path itself and the Hub rejects the commit.

## Rules that bite

Each of these cost a real debugging cycle. Check the list before you push.

- **Never let a secret ride along.** `HF_TOKEN` goes in `os.environ` or a secret store. Never
  in an uploaded file, never in a variable named like a token, never passed as `token=`. The
  upload scanner rejects that pattern and blocks the file. See
  [secret-and-scanner-rules.md](./references/secret-and-scanner-rules.md).
- **Do not upload a local copy of a deployed script.** Fetch it from `resolve/main` at run
  time instead. If a local copy is byte-identical, skip it; if it differs, the deployed one
  wins.
- **Never hand-edit the pipeline-owned card block.** `<!-- sak-status-bar -->` on a model card
  belongs to the user's card pipeline, which rewrites it on its next run. Report a stale
  download count instead of editing the block. Blocks this workspace owns:
  `<!-- sak-highlight -->`, `<!-- sak-sections -->`, `<!-- sak-note -->`.
- **A benchmark payload's `model` field must be the bare repo id.** `Nanthasit/<repo>`, not a
  decorated label. `publish_model_index.py` calls `ModelCard.load()` on that string, so a
  label makes it raise `HFValidationError` and the card never gets a `model-index`. Put the
  description in a separate key.
- **Pin a dataset by revision, not by id.** `load_dataset("id", split="test")` has no revision
  parameter. Fetch the data file at a known commit and point the loader at the local copy.
  Assert the row count — 500 for bench-v2.
- **Check the adapter actually learned something.** A LoRA delta is `B @ A`. If every `lora_B`
  is zero the delta is the zero matrix and merging reproduces the base model, so scoring it
  publishes the base model's numbers under the adapter's name. Check before scheduling a GPU
  run.
- **One model per scoring cell.** The deployed scorer uploads once at the end of a run, so a
  reclaimed session loses every model scored in that invocation.
- **Check where the file landed.** `hf upload <repo> <local> <path_in_repo>` keeps the path you
  give it. The helper script's `--file` mode uses the basename and lands the file at the repo
  root, so pass `--remote-path` when the artifact belongs in a folder. Verify the file list
  after the push, not just the bytes.

## What a record looks like

A maintenance record is JSON with a stable shape, so entries can be diffed over time:
`date`, `scope`, `actor`, `summary`, `actions[]` (repo, kind, detail, verified),
`known_gaps[]`, `deletions[]` (repo, reason, undo command), `final_state`.

State the undo for every deletion. Hub deletes are recoverable for 30 days through
`api.undo_delete_repo(repo_id, repo_type=...)`.

## References

- [publish-verify-loop.md](./references/publish-verify-loop.md) — the full recipe, CLI and API
- [artifact-placement.md](./references/artifact-placement.md) — where things go, naming, what not to upload
- [secret-and-scanner-rules.md](./references/secret-and-scanner-rules.md) — scanner-safe tokens and uploads
- [eval-artifact-pipeline.md](./references/eval-artifact-pipeline.md) — bench payloads, model-index publishing, adapters

## Scripts

- [hf_publish_verify.py](./scripts/hf_publish_verify.py) — publish then verify, byte-for-byte
