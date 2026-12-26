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
SakThai tool-calling QLoRA fine-tune.

Teaches a Qwen2.5-Instruct base to call SakThai-Agent's 8 BUILTIN_TOOLS (and to
answer directly when no tool is needed), by SFT on the messages+tools dataset
`Nanthasit/sakthai-toolcalling-v1`. Each row is rendered with the model's own
chat template via `tokenizer.apply_chat_template(..., tools=...)`, so the model
learns the exact `<tool_call>` serialization Qwen emits at inference time.

Unlike train_persona_lora.py (which only teaches voice/style on the hermes data),
this run teaches *behaviour*: when and how to emit a tool call.

Run on HF Jobs (no local GPU needed):
    hf jobs uv run --flavor l4x1 --secrets HF_TOKEN --timeout 1h train_toolcalling_lora.py

`--secrets HF_TOKEN` forwards your local token so the job can pull the (private)
base/dataset and `push_to_hub`. Monitor with `hf jobs logs -f <id>`.

Knobs via env (all optional):
    BASE_MODEL   default Qwen/Qwen2.5-1.5B-Instruct  (set Qwen/Qwen2.5-3B-Instruct for more capacity)
    OUTPUT_REPO  default Nanthasit/sakthai-toolcalling-1.5b-lora
    DATASET_ID   default Nanthasit/sakthai-toolcalling-v1
    EPOCHS       default 4
    SAK_DTYPE    default auto: bf16 on Ampere and newer, fp16 on Turing
        (T4/sm_75) and older. Set "bf16" or "fp16" to pin it.
    OUTPUT_DIR   default sakthai-toolcalling-output: where the adapter lands.
    PUSH_TO_HUB  default 1: upload the adapter and tokenizer to OUTPUT_REPO.
        Set "0" to keep the adapter on local disk without a Hub write token.
        Private model or dataset inputs still require read access unless cached.
    REQUIRE_CANONICAL_DATASET  default 1: refuse a dataset that teaches the
        wrong tool-calling wire format (see below). Set it to 0 only to
        reproduce a historical run - the v12 dataset ships a wire format the
        runtime never sends, so training on it bakes the defect into the
        adapter.
"""

import json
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

_DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
_DEFAULT_BASE_REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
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
DATASET_ID = os.environ.get("DATASET_ID", "Nanthasit/sakthai-toolcalling-v1")
DATASET_REVISION = os.environ.get("DATASET_REVISION")
OUTPUT_REPO = os.environ.get("OUTPUT_REPO", "Nanthasit/sakthai-toolcalling-1.5b-lora")
EPOCHS = float(os.environ.get("EPOCHS", "4"))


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


#: When "0", the job trains even when the dataset is not in the canonical
#: wire format. The default is to refuse: a training run against the
#: defective v12 dataset silently teaches the model a format the runtime
#: never sends, and the GPU-hour is wasted baking that defect in.
REQUIRE_CANONICAL_DATASET = os.environ.get("REQUIRE_CANONICAL_DATASET", "1") != "0"
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "sakthai-toolcalling-output")
#: When "0", the adapter stays on local disk and nothing is uploaded.
#: Private model or dataset inputs still require read access unless cached.
PUSH_TO_HUB = os.environ.get("PUSH_TO_HUB", "1") != "0"

#: Generated placeholder tools of ``scripts/dataset_prep/build_v12.py``: an
#: indexed ``get_<stem>_<N>`` name plus a generated description. Vendored from
#: ``scripts/dataset_prep/normalize.py`` - keep the two in step.
_PLACEHOLDER_NAME = re.compile(r"^get_[a-z][a-z0-9]*_?\d+$")
_PLACEHOLDER_DESC = re.compile(r"^returns the [a-z][a-z0-9]*_?\d+$")
_PLACEHOLDER_DESC_MAX = 2

#: Marker of the v12 prose target ("<tool_call> parallel calls to ... ").
_PROSE_CALL_MARKER = "parallel calls to"


def _tool_names(tools) -> set:
    """The tool names a row declares."""
    names = set()
    for tool in tools:
        function = tool.get("function")
        source = function if isinstance(function, dict) else tool
        name = source.get("name")
        if isinstance(name, str) and name:
            names.add(name)
    return names


def _is_placeholder_tool(tool) -> bool:
    """True when a tool is a generated filler rather than a real schema."""
    function = tool.get("function")
    source = function if isinstance(function, dict) else tool
    name = str(source.get("name", ""))
    description = str(source.get("description", "")).strip()
    if not _PLACEHOLDER_NAME.match(name):
        return False
    if _PLACEHOLDER_DESC.match(description):
        return True
    return len(description) <= _PLACEHOLDER_DESC_MAX


def canonical_dataset_problems(ds) -> dict:
    """Count the defects the builder's quality gate rejects.

    Vendored on purpose: this file runs as a standalone PEP-723 script on HF
    Jobs, where the repository's ``scripts/`` directory is not on the path,
    so it cannot import ``scripts/dataset_prep/build_v13.py``. The canonical
    implementation is ``quality_report`` in that module; every rule below
    mirrors one of its checks:

    * a flat tool schema (``{"name": ...}`` instead of the wrapped envelope);
    * ``tool_call.arguments`` stored as a JSON string;
    * a generated placeholder tool (``get_topic0`` and friends);
    * an assistant turn that narrates a call instead of emitting one;
    * a call to a tool the row never declared;
    * a row whose tool list has no usable name.
    """
    problems = {
        "flat_tools": 0,
        "string_arguments": 0,
        "placeholder_tools": 0,
        "prose_calls": 0,
        "undeclared_calls": 0,
        "nameless_tools": 0,
        "non_string_content": 0,
    }
    rows = ds["train"] if "train" in ds else ds  # noqa: SIM401 - DatasetDict has no .get
    for row in rows:
        tools = row.get("tools") or []
        if any(not (isinstance(t, dict) and t.get("type") == "function") for t in tools):
            problems["flat_tools"] += 1
        if any(_is_placeholder_tool(t) for t in tools if isinstance(t, dict)):
            problems["placeholder_tools"] += 1
        declared = _tool_names(tools)
        if tools and not declared:
            problems["nameless_tools"] += 1
        for message in row.get("messages") or []:
            content = message.get("content")
            if content is None:
                if message.get("role") != "assistant":
                    problems["non_string_content"] += 1
            elif not isinstance(content, str):
                # Qwen's template renders a dict/list content as a Python repr
                # (``{'year': 2010}``), not JSON. Mirrors
                # ``_has_non_string_content`` in build_v13.py.
                problems["non_string_content"] += 1
            if (
                message.get("role") == "assistant"
                and isinstance(content, str)
                and _PROSE_CALL_MARKER in content
            ):
                problems["prose_calls"] += 1
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call.get("function"), dict) else call
                if isinstance(function.get("arguments"), str):
                    problems["string_arguments"] += 1
                name = function.get("name")
                if isinstance(name, str) and name and declared and name not in declared:
                    problems["undeclared_calls"] += 1
    return problems


def assert_canonical_dataset(ds) -> None:
    """Fail the job when the dataset teaches a non-canonical tool-call format.

    A dataset that stores ``tool_call.arguments`` as a JSON *string* renders as
    an escaped string inside the ``arguments`` field, and a flat tool schema
    renders without the ``{"type": "function", "function": {...}}`` envelope
    the runtime actually sends. Training on either teaches the model a wire
    format it will never be asked to produce.
    """
    problems = canonical_dataset_problems(ds)
    if any(problems.values()):
        raise SystemExit(
            "dataset is not in the canonical tool-call format: "
            + ", ".join(f"{k}={v}" for k, v in problems.items() if v)
            + ". Rebuild it with scripts/dataset_prep/build_v13.py."
        )


def compute_dtype() -> torch.dtype:
    """The mixed-precision dtype this host can actually use.

    A T4 is Turing (sm_75): it advertises ``bfloat16`` support to PyTorch but
    has no bf16 tensor cores, so a bf16 run there produces NaN losses instead
    of results. Only Ampere (sm_80) and newer compute bf16 natively, so the
    dtype is chosen from the compute capability, not from
    ``torch.cuda.is_bf16_supported()``, which reports True on a T4.

    ``SAK_DTYPE`` pins the choice - the same knob the Colab notebook uses.
    This training configuration requires a CUDA GPU.
    """
    if not torch.cuda.is_available():
        raise SystemExit("CUDA GPU required for 4-bit tool-calling training; CPU is not supported.")
    requested = os.environ.get("SAK_DTYPE", "").strip().lower()
    if requested in {"bf16", "bfloat16"}:
        return torch.bfloat16
    if requested in {"fp16", "float16", "half"}:
        return torch.float16
    if requested:
        raise SystemExit(f"SAK_DTYPE={requested!r} is not one of bf16/bfloat16, fp16/float16/half")
    major, _minor = torch.cuda.get_device_capability()
    return torch.bfloat16 if major >= 8 else torch.float16


def _normalize_messages(messages):
    """Coerce dataset rows back to the shape Qwen's chat template expects.

    The dataset stores tool-call `arguments` as a JSON object, but some loaders
    surface it as a JSON string. Qwen's template calls `arguments | tojson`, so
    we make sure it's always a dict.
    """
    out = []
    for m in messages:
        msg = {"role": m["role"], "content": m.get("content") or ""}
        calls = m.get("tool_calls")
        if calls:
            norm_calls = []
            for c in calls:
                fn = c["function"]
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                norm_calls.append(
                    {"type": "function", "function": {"name": fn["name"], "arguments": args}}
                )
            msg["tool_calls"] = norm_calls
        out.append(msg)
    return out


def main() -> None:
    dtype = compute_dtype()
    print(f"== Compute dtype: {dtype}")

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
        bnb_4bit_compute_dtype=dtype,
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
    ds = load_dataset(DATASET_ID, **dataset_kwargs)  # nosec B615
    print(f"   splits={list(ds.keys())}")
    if REQUIRE_CANONICAL_DATASET:
        assert_canonical_dataset(ds)
        print("   canonical tool-call format verified")

    def to_text(example):
        text = tokenizer.apply_chat_template(
            _normalize_messages(example["messages"]),
            tools=example["tools"],
            tokenize=False,
            add_generation_prompt=False,
        )
        return {"text": text}

    train_ds = ds["train"].map(to_text, remove_columns=ds["train"].column_names)
    eval_ds = (
        ds["test"].map(to_text, remove_columns=ds["test"].column_names) if "test" in ds else None
    )
    print(f"   train rows={len(train_ds)}", f"eval rows={len(eval_ds)}" if eval_ds else "")
    print("== Sample rendered example:\n", train_ds[0]["text"][:900], "\n...")

    # Wider target_modules than the persona run: tool-calling needs MLP capacity,
    # not just attention, to learn argument formatting reliably.
    peft_config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
    )

    sft_config = SFTConfig(
        output_dir=OUTPUT_DIR,
        dataset_text_field="text",
        max_length=2048,  # tool defs are long; don't truncate them away
        packing=False,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=8,
        learning_rate=2e-4,
        num_train_epochs=EPOCHS,
        warmup_steps=0.05,  # a float below 1 is a ratio of total steps
        lr_scheduler_type="cosine",
        logging_steps=1,
        bf16=dtype is torch.bfloat16,
        fp16=dtype is torch.float16,
        optim="paged_adamw_8bit",
        gradient_checkpointing=True,
        eval_strategy="epoch" if eval_ds else "no",
        save_strategy="epoch",
        save_total_limit=1,
        report_to="none",
        # A local-only output does not require Hub write access.
        push_to_hub=PUSH_TO_HUB,
        **({"hub_model_id": OUTPUT_REPO, "hub_private_repo": True} if PUSH_TO_HUB else {}),
    )

    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        peft_config=peft_config,
        processing_class=tokenizer,
    )

    print("== Training...")
    trainer.train()

    trainer.save_model(sft_config.output_dir)
    print(f"== Saved adapter to {sft_config.output_dir}")
    if PUSH_TO_HUB:
        print(f"== Pushing adapter to {OUTPUT_REPO}")
        trainer.push_to_hub()
        tokenizer.push_to_hub(OUTPUT_REPO, private=True)
    else:
        print("== PUSH_TO_HUB=0: adapter left on local disk, nothing uploaded")
    print("== Done.")


if __name__ == "__main__":
    main()
