# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "torch==2.14.1",
#     "transformers==5.25.1",
#     "peft==0.21.2",
#     "accelerate==1.15.0",
#     "huggingface_hub==2.8.0",
# ]
# ///
"""Merge a SakThai LoRA adapter into its base model and publish the result.

``train_toolcalling_lora.py`` pushes a *adapter*. The Hub repos the family
publishes (``sakthai-context-0.5b-merged-v3`` and friends) are *merged* full
weights, so downstream users can ``from_pretrained`` them without loading PEFT.

Run on HF Jobs (no local GPU needed):
    hf jobs uv run --flavor cpu-basic --secrets HF_TOKEN training/hf-jobs/merge_lora.py

Knobs via env (all optional):
    BASE_MODEL    default Qwen/Qwen2.5-0.5B-Instruct
    BASE_REVISION default 989aa7980e4cf806f80c7fef2b1adb7bc71aa306 (the immutable
                  commit of the base model the adapter was trained on)
    ADAPTER_REPO     default Nanthasit/sakthai-context-0.5b-lora-v4
    ADAPTER_REVISION required 40-char hex commit SHA for ADAPTER_REPO (or REVISION / --revision)
    OUTPUT_REPO      default Nanthasit/sakthai-context-0.5b-merged-v4
    PRIVATE          default 1 — set to 0 for a public repo
    EVAL_REPORT      default "" — path to a v13-suite JSON report to embed in the
                     repo's ``model-index`` metadata
"""

import argparse
import json
import os
import re
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
_DEFAULT_BASE_REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
BASE_MODEL = os.environ.get("BASE_MODEL", _DEFAULT_BASE_MODEL)
BASE_REVISION = os.environ.get("BASE_REVISION", _DEFAULT_BASE_REVISION)
ADAPTER_REPO = os.environ.get("ADAPTER_REPO", "Nanthasit/sakthai-context-0.5b-lora-v4")
ADAPTER_REVISION = os.environ.get("ADAPTER_REVISION") or os.environ.get("REVISION")
OUTPUT_REPO = os.environ.get("OUTPUT_REPO", "Nanthasit/sakthai-context-0.5b-merged-v4")
PRIVATE = os.environ.get("PRIVATE", "1") == "1"
EVAL_REPORT = os.environ.get("EVAL_REPORT", "")


def validate_revision(revision: str | None, label: str = "revision") -> str:
    """Validate that a Hugging Face revision is a 40-character hex commit SHA."""
    if not revision or not _COMMIT_SHA_RE.fullmatch(revision):
        raise ValueError(f"{label} must be a 40-character hexadecimal commit SHA.")
    return revision


def build_model_index() -> dict:
    """Build the ``model-index`` metadata block from a v13-suite report.

    The block is what the Hub renders in the "Evaluation" panel of the model
    page. Empty when no report is supplied — an absent metric is honest; a
    fabricated one is not.
    """
    if not EVAL_REPORT:
        return {}
    path = Path(EVAL_REPORT)
    if not path.is_file():
        print(f"== EVAL_REPORT {path} not found; skipping model-index")
        return {}
    report = json.loads(path.read_text(encoding="utf-8"))
    by_category = report.get("by_category", {})
    metrics = [
        {
            "type": "v13_tool_calling",
            "value": {
                "name": "SakThai v13 tool-calling suite",
                "version": "13",
                "url": (
                    "https://github.com/beer-sakthai/Sak/blob/main/"
                    "evaluation_tasks/sakthai_eval/benchmarks_v13.py"
                ),
                "dataset_name": "SakThai v13 held-out tool-calling suite",
                "dataset_type": "curated",
                "dataset_config": "default",
                "dataset_split": "test",
                "dataset_revision": "v13",
                "dataset_num_samples": report.get("total_cases", 0),
                "metric_name": "mean_score",
                "metric_value": report.get("mean_score", 0.0),
                "metric_config": "blended (schema + tool name + arguments + route)",
                "higher_is_better": True,
                "per_category": {
                    name: {
                        "cases": metrics.get("total", 0),
                        "mean_score": metrics.get("mean_score", 0.0),
                        "route_accuracy": metrics.get("route_accuracy", 0.0),
                        "schema_valid_rate": metrics.get("schema_valid_rate", 0.0),
                        "tool_name_accuracy": metrics.get("tool_name_accuracy", 0.0),
                        "arguments_exact_rate": metrics.get("arguments_exact_rate", 0.0),
                    }
                    for name, metrics in sorted(by_category.items())
                },
            },
        }
    ]
    return {"model-index": metrics}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base-revision",
        default=BASE_REVISION,
        help="immutable 40-char hex commit SHA for BASE_MODEL",
    )
    ap.add_argument(
        "--revision",
        "--adapter-revision",
        dest="adapter_revision",
        default=ADAPTER_REVISION,
        help="immutable 40-char hex commit SHA for ADAPTER_REPO (or set ADAPTER_REVISION/REVISION)",
    )
    args = ap.parse_args()
    try:
        base_revision = validate_revision(args.base_revision, "base_revision")
        adapter_revision = validate_revision(args.adapter_revision, "adapter_revision")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    print(f"== Base model: {BASE_MODEL} @ {base_revision}")
    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, revision=base_revision)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    # The merged model must be full precision: a 4-bit base merged with an
    # adapter and then saved would publish quantized weights under a
    # "merged" name, which is not what the family publishes.
    model = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL,
        revision=base_revision,
        dtype=torch.bfloat16,
        device_map="auto",
    )

    print(f"== Adapter: {ADAPTER_REPO} @ {adapter_revision}")
    model = PeftModel.from_pretrained(model, ADAPTER_REPO, revision=adapter_revision)
    print("== Merging adapter into base weights")
    merged = model.merge_and_unload()
    merged.config.use_cache = True

    print(f"== Pushing merged model to {OUTPUT_REPO}")
    merged.push_to_hub(OUTPUT_REPO, private=PRIVATE)
    tokenizer.push_to_hub(OUTPUT_REPO, private=PRIVATE)

    model_index = build_model_index()
    if model_index:
        from huggingface_hub import HfApi

        print("== Attaching model-index metadata")
        HfApi().upload_file(
            path_or_fileobj=json.dumps(model_index, indent=2).encode("utf-8"),
            path_in_repo="model-index.json",
            repo_id=OUTPUT_REPO,
            repo_type="model",
        )

    print("== Done.")


if __name__ == "__main__":
    main()
