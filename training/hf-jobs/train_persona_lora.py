# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "torch==2.14.1",
#     "transformers==5.25.1",
#     "trl==1.15.0",
#     "peft==0.21.2",
#     "accelerate==1.15.0",
#     "datasets==5.2.0",
#     "bitsandbytes==0.50.2",
#     "huggingface_hub==2.8.0",
# ]
# ///
"""
SakThai persona QLoRA fine-tune — pipeline-validation run.

Trains a fresh QLoRA adapter on Qwen/Qwen2.5-0.5B-Instruct using the 30-row
hermes persona/doc dataset, then pushes the adapter to the Hub.

NOTE: this is a SMALL persona/style run (≈24-30 examples). It validates the
full HF Jobs training pipeline and produces a model in SakThai's voice. It does
NOT teach tool-calling — there is no tool-calling data yet.

Run with:
    hf jobs uv run --flavor t4-small --secrets HF_TOKEN --timeout 30m train_persona_lora.py
"""

import os
import re
from pathlib import Path

import torch
from datasets import load_dataset
from peft import LoraConfig
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    BitsAndBytesConfig,
)
from trl import SFTConfig, SFTTrainer

_DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
_DEFAULT_BASE_REVISION = "7ae557604adf67be50417f59c2c2f167def9a775"
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
BASE_MODEL = os.environ.get("BASE_MODEL", _DEFAULT_BASE_MODEL)
# Pinned to an immutable commit (bandit B615 / SEC-38). A mutable branch ref
# lets an upstream force-push silently change what this job downloads, and an
# unpinned run is not reproducible. Any Hub BASE_MODEL override must supply a
# 40-char hex commit SHA via BASE_MODEL_REVISION (local directories excluded).
BASE_MODEL_REVISION = os.environ.get(
    "BASE_MODEL_REVISION",
    _DEFAULT_BASE_REVISION if BASE_MODEL == _DEFAULT_BASE_MODEL else None,
)
DATASET_ID = os.environ.get("DATASET_ID", "Nanthasit/hermes-dataset")
DATASET_REVISION = os.environ.get("DATASET_REVISION")
OUTPUT_REPO = os.environ.get("OUTPUT_REPO", "Nanthasit/sakthai-persona-0.5b-lora")

SYSTEM_PROMPT = (
    "You are SakThai-Agent, Beer's Growth Partner. You are sharp, calm, and "
    "direct. You operate within the 6-stage cycle: Dream, Hope, Care, Joy, "
    "Trust, and Growth. Always be helpful, honest, and protective. Skip filler "
    "and be concise."
)


def _validate_hub_revision(
    repo_id: str,
    revision: str | None,
    *,
    label: str,
    required: bool = True,
) -> str | None:
    """Require a 40-char hex commit SHA for Hub repo IDs (SEC-38)."""
    if Path(repo_id).is_dir():
        return revision.strip() if isinstance(revision, str) and revision.strip() else None
    cleaned = revision.strip() if isinstance(revision, str) else ""
    if not cleaned:
        if required:
            raise SystemExit(
                f"Refusing to load Hub {label} {repo_id!r} without a pinned 40-char hex commit SHA "
                f"(set {label.upper().replace(' ', '_')}_REVISION to a full commit hash, or point to an existing local directory)."
            )
        return None
    if not _COMMIT_SHA_RE.fullmatch(cleaned):
        raise SystemExit(
            f"Refusing to load Hub {label} {repo_id!r} with non-SHA revision {cleaned!r}: "
            "expected a 40-char hexadecimal commit SHA."
        )
    return cleaned


def main() -> None:
    base_revision = _validate_hub_revision(
        BASE_MODEL, BASE_MODEL_REVISION, label="base model", required=True
    )
    dataset_revision = _validate_hub_revision(
        DATASET_ID, DATASET_REVISION, label="dataset", required=False
    )

    print(f"== Loading tokenizer + base model: {BASE_MODEL}")
    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, revision=base_revision)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )
    model = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL,
        revision=base_revision,
        quantization_config=bnb_config,
        device_map="auto",
    )
    model.config.use_cache = False

    print(f"== Loading dataset: {DATASET_ID}")
    # Own-namespace dataset, republished by this project's own pipeline;
    # pinning it would train against a stale snapshot of our own data unless
    # DATASET_REVISION is explicitly supplied.
    dataset_kwargs = {"revision": dataset_revision} if dataset_revision else {}
    ds = load_dataset(DATASET_ID, split="train", **dataset_kwargs)  # nosec B615
    print(f"   rows={len(ds)} columns={ds.column_names}")

    def to_text(example):
        instruction = (example.get("instruction") or "").strip()
        user_input = (example.get("input") or "").strip()
        output = (example.get("output") or "").strip()
        user_content = instruction if not user_input else f"{instruction}\n\n{user_input}"
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
            {"role": "assistant", "content": output},
        ]
        return {
            "text": tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=False
            )
        }

    ds = ds.map(to_text, remove_columns=ds.column_names)
    print("== Sample rendered example:\n", ds[0]["text"][:600], "\n...")

    peft_config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    )

    sft_config = SFTConfig(
        output_dir="sakthai-persona-output",
        dataset_text_field="text",
        max_length=1024,
        per_device_train_batch_size=2,
        gradient_accumulation_steps=4,
        learning_rate=2e-4,
        num_train_epochs=8,
        warmup_steps=0.05,  # a float below 1 is a ratio of total steps
        lr_scheduler_type="cosine",
        logging_steps=1,
        fp16=True,
        optim="paged_adamw_8bit",
        report_to="none",
        push_to_hub=True,
        hub_model_id=OUTPUT_REPO,
        hub_private_repo=True,
    )

    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=ds,
        peft_config=peft_config,
        processing_class=tokenizer,
    )

    print("== Training...")
    trainer.train()

    print(f"== Pushing adapter to {OUTPUT_REPO}")
    trainer.save_model(sft_config.output_dir)
    trainer.push_to_hub()
    tokenizer.push_to_hub(OUTPUT_REPO, private=True)
    print("== Done.")


if __name__ == "__main__":
    main()
