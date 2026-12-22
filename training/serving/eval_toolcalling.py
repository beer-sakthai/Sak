# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "torch==2.14.1",
#     "transformers==5.25.1",
#     "peft==0.21.2",
#     "accelerate==1.15.0",
# ]
# ///
"""
Smoke-test the SakThai tool-calling adapter.

Loads the Qwen2.5 base + the LoRA adapter, then runs a handful of prompts —
some that *should* trigger a tool call and some that should be answered
directly — and prints what the model emits. Use this to confirm the fine-tune
actually learned the tool-call format before wiring it into the agent or
deploying it.

Reuses the single source of tool/system definitions from the dataset builder
(../hf-jobs/build_toolcalling_dataset.py) so eval matches training exactly.

Run locally (GPU recommended, CPU works slowly):
    uv run training/serving/eval_toolcalling.py

Or on HF Jobs (no local GPU):
    hf jobs uv run --flavor t4-small --secrets HF_TOKEN training/serving/eval_toolcalling.py

Knobs via env:
    BASE_MODEL    default Qwen/Qwen2.5-1.5B-Instruct
    ADAPTER_REPO  default Nanthasit/sakthai-toolcalling-1.5b-lora
"""

import argparse
import os
import re
import sys
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

# Reuse the exact TOOLS / SYSTEM_PROMPT the model was trained on.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hf-jobs"))
from build_toolcalling_dataset import SYSTEM_PROMPT, TOOLS  # noqa: E402

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
_DEFAULT_BASE_REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
BASE_MODEL = os.environ.get("BASE_MODEL", _DEFAULT_BASE_MODEL)
# Pinned to an immutable commit (bandit B615). A mutable branch ref lets an
# upstream force-push silently change what this job downloads, and an unpinned
# run is not reproducible.
BASE_MODEL_REVISION = os.environ.get(
    "BASE_MODEL_REVISION",
    _DEFAULT_BASE_REVISION if BASE_MODEL == _DEFAULT_BASE_MODEL else None,
)
ADAPTER_REPO = os.environ.get("ADAPTER_REPO", "Nanthasit/sakthai-toolcalling-1.5b-lora")
ADAPTER_REVISION = os.environ.get("ADAPTER_REVISION") or os.environ.get("REVISION")

# (prompt, expectation) — expectation is just a human hint printed alongside output.
PROBES = [
    ("Remember that I prefer dark mode in all my apps.", "-> learn"),
    ("What do you have saved about my startup?", "-> search"),
    ("Run `git status` for me.", "-> run_command"),
    ("Delete fact 7.", "-> forget"),
    ("Text me on Telegram: standup in 10 minutes.", "-> send_telegram_message"),
    ("What does the Dream stage mean?", "-> answer directly, no tool"),
    ("What's 12 times 11?", "-> answer directly, no tool"),
]


def validate_revision(revision: str | None, label: str = "revision") -> str:
    """Validate that a Hugging Face revision is a 40-character hex commit SHA."""
    if not revision or not _COMMIT_SHA_RE.fullmatch(revision):
        raise ValueError(f"{label} must be a 40-character hexadecimal commit SHA.")
    return revision


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base-revision",
        default=BASE_MODEL_REVISION,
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

    print(
        f"== Loading base {BASE_MODEL} @ {base_revision} + adapter {ADAPTER_REPO} @ {adapter_revision}"
    )
    tokenizer = AutoTokenizer.from_pretrained(ADAPTER_REPO, revision=adapter_revision)
    base = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL,
        revision=base_revision,
        dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
    )
    model = PeftModel.from_pretrained(base, ADAPTER_REPO, revision=adapter_revision)
    model.eval()

    for prompt, hint in PROBES:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        inputs = tokenizer.apply_chat_template(
            messages,
            tools=TOOLS,
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=False,
        ).to(model.device)
        with torch.no_grad():
            out = model.generate(
                inputs,
                max_new_tokens=256,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            )
        completion = tokenizer.decode(out[0][inputs.shape[-1] :], skip_special_tokens=False)
        print("\n" + "=" * 72)
        print(f"USER: {prompt}   (expected {hint})")
        print(f"MODEL: {completion.strip()}")


if __name__ == "__main__":
    main()
