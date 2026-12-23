# Artifact placement

## The rule

Put the new artifact beside the siblings it belongs with. Two scorers in one repo is two
sources of truth, and the next reader cannot tell which one is live.

## The map

| Artifact | Repo | Path |
|---|---|---|
| Eval notebook and its helpers | `Nanthasit/sakthai-bench-v2` | `eval_packs/<pack-name>/` |
| The deployed bench scorer | `Nanthasit/sakthai-bench-v2` | `eval_bench.py` (repo root) |
| The model-index publisher | `Nanthasit/sakthai-bench-v2` | `publish_model_index.py` (repo root) |
| Benchmark payload, one per run | `Nanthasit/eval_results` | `<run-dir>/` |
| Family leaderboard data | `Nanthasit/eval_results` | `sakthai-family/leaderboard.json` |
| Card-maintenance record | `Nanthasit/hub-maintenance` | `logs/YYYY-MM-DD-<slug>.json` |
| Self-check artifact | the model repo itself | `.eval_results/<name>.yaml` |
| Training notebook | `Nanthasit/sakthai-kaggle-notebooks` | repo root or a folder |
| Live leaderboard | `Nanthasit/sakthai-leaderboard` (Space) | `index.html` |

`Nanthasit/eval_results` holds one folder per run. A payload that lands outside that shape
breaks the tools that read it.

## What not to upload

- **A local copy of a deployed script.** Fetch from `resolve/main` at run time. If a local
  copy is byte-identical, skip it. If it differs, the deployed one wins and the local copy
  is a bug.
- **A private dataset's payload.** A private dataset has no viewer on a free account, so
  anything meant to be read by a colleague belongs in a public repo from the start.
- **Anything containing a credential.** See [secret-and-scanner-rules.md](./secret-and-scanner-rules.md).
- **Scratch files.** A `/tmp` file with no home is not an artifact yet.

## Naming

- `logs/YYYY-MM-DD-<slug>.json` — maintenance records, date first so the folder sorts.
- `eval_packs/<pack-name>/` — one folder per pack, so a second pack does not overwrite the
  first.
- `<run-dir>/` under `eval_results` — named after the run, for example
  `sakthai-0.5b-v9/` or `20261217T014258Z_v53_kaggle_t4_fp16.json`.
- `.eval_results/<name>.yaml` — inside the model repo, so the card can point at it.

## Maintenance records

A record is JSON with a stable shape so entries diff cleanly over time.

```json
{
  "date": "2026-07-04",
  "scope": "models, datasets",
  "actor": "who made the change",
  "summary": "one paragraph",
  "actions": [
    {"repo": "Nanthasit/some-repo", "kind": "link-fix", "detail": "what changed", "verified": true}
  ],
  "known_gaps": [
    {"gap": "what is still open", "detail": "why", "next": "what closes it"}
  ],
  "deletions": [
    {"repo": "Nanthasit/old", "type": "model", "reason": "why", "undo": "api.undo_delete_repo(...)"}
  ],
  "final_state": {"models": 49, "datasets": 24}
}
```

`verified` is not decoration. A record that claims verification of a push nobody re-downloaded
is worse than no record.

Every deletion carries its undo command. Hub deletes are recoverable for 30 days through
`api.undo_delete_repo(repo_id, repo_type=...)`.

## Model cards

A card artifact is a README edit, and it has its own ownership rules:

- `<!-- sak-status-bar -->` belongs to the user's card pipeline. It rewrites the block on its
  next run, so a hand edit is wasted work. Report a stale download count instead.
- `<!-- sak-highlight -->`, `<!-- sak-sections -->` and `<!-- sak-note -->` belong to this
  workspace. Replace the whole block between its markers so a rerun stays idempotent.

## After the push

- [publish-verify-loop.md](./publish-verify-loop.md) — the recipe
- [eval-artifact-pipeline.md](./eval-artifact-pipeline.md) — payloads and model-index
