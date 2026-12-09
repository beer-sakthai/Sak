---
license: apache-2.0
language:
- en
- th
library_name: transformers
pipeline_tag: text-generation
base_model: Qwen/Qwen2.5-0.5B-Instruct
tags:
- qwen2.5
- sakthai
- house-of-sak
- tool-calling
- function-calling
- agent
- instruct
- finetuned
- merged
- text-generation
- conversational
- safetensors
- benchmark
- eval-results
---

# SakThai Context 0.5B — Merged v4

<p align="center">
  <strong>The tool-calling 0.5B rebuilt on a canonical wire format</strong><br/>
  <em>Qwen2.5-0.5B-Instruct · QLoRA → merged · trained on sakthai-combined-v13</em>
</p>

---

## Model Description

SakThai Context 0.5B v4 is the tool-calling member of the SakThai family,
fine-tuned from `Qwen/Qwen2.5-0.5B-Instruct` with QLoRA on
[`Nanthasit/sakthai-combined-v13`](https://huggingface.co/datasets/Nanthasit/sakthai-combined-v13),
then merged to full weights.

**Why v4 exists.** The v3 model was trained on `sakthai-combined-v12`, which
carried five defects that taught the model a tool-call wire format the
runtime never sends:

| Defect | v12 | v13 |
|---|---:|---:|
| Two tool-schema shapes in one dataset | 1,210 flat vs 5,973 wrapped | **0** flat |
| `tool_call.arguments` stored as a JSON string | 6,361 of 6,743 calls | **0** |
| Generated placeholder rows (`get_topic0`) | 1,200 | **0** |
| Prose tool-call targets (narration, not a call) | 400 | **0** |
| Tool responses whose `content` was a list or dict | 20 rows | **0** |

Because Qwen's chat template applies `| tojson` to `tool_call.arguments`, a
JSON *string* argument renders as an escaped string inside the `arguments`
field. v3 was therefore trained to emit argument blobs rather than argument
objects, and to pick between two different `<tools>` schemas at inference.

---

## Evaluation

Scored on the 66-case held-out suite in
`evaluation_tasks/sakthai_eval/benchmarks_v13.py`, which grades four axes:
schema validity, tool-name match, argument exactness and route correctness.

<!-- RESULTS -->

---

## Quick Start

```python
from transformers import AutoModelForCausalLM, AutoTokenizer
import torch

model = AutoModelForCausalLM.from_pretrained(
    "Nanthasit/sakthai-context-0.5b-merged-v4",
    torch_dtype=torch.bfloat16,
    device_map="auto",
)
tokenizer = AutoTokenizer.from_pretrained("Nanthasit/sakthai-context-0.5b-merged-v4")

tools = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get current weather for a location",
            "parameters": {
                "type": "object",
                "properties": {"location": {"type": "string"}},
                "required": ["location"],
            },
        },
    }
]

messages = [{"role": "user", "content": "Look up the current weather in Bangkok."}]

inputs = tokenizer.apply_chat_template(
    messages, tools=tools, add_generation_prompt=True, return_tensors="pt"
).to(model.device)

outputs = model.generate(inputs, max_new_tokens=256, temperature=0.3, top_p=0.9)
print(tokenizer.decode(outputs[0][inputs.shape[1] :], skip_special_tokens=True))
```

The model emits calls as JSON inside `<tool_call>` tags:

```
<tool_call>
{"name": "get_weather", "arguments": {"location": "Bangkok"}}
</tool_call>
```

---

## Architecture

| Property | Value |
|---|---|
| **Base model** | `Qwen/Qwen2.5-0.5B-Instruct` |
| **Architecture** | `Qwen2ForCausalLM` |
| **Parameters** | 494M |
| **Layers** | 24 |
| **Hidden size** | 896 |
| **Attention heads** | 14 |
| **KV heads** | 2 (GQA) |
| **Intermediate size** | 4,864 |
| **Vocab size** | 151,936 |
| **Precision** | BF16 |

---

## Training

| Property | Value |
|---|---|
| **Dataset** | [`Nanthasit/sakthai-combined-v13`](https://huggingface.co/datasets/Nanthasit/sakthai-combined-v13) (6,237 rows) |
| **Method** | QLoRA (4-bit NF4, double quant) |
| **LoRA rank / alpha** | 16 / 32 |
| **Target modules** | `q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj` |
| **Epochs** | 4 |
| **Learning rate** | 2e-4, cosine, 5% warmup |
| **Batch** | 1 × 8 gradient accumulation |
| **Max sequence length** | 2048 |
| **Hardware** | Single NVIDIA T4 (free tier) |

Reproduce with:

```bash
DATASET_ID=Nanthasit/sakthai-combined-v13 \
BASE_MODEL=Qwen/Qwen2.5-0.5B-Instruct \
OUTPUT_REPO=Nanthasit/sakthai-context-0.5b-lora-v4 \
REQUIRE_CANONICAL_DATASET=1 \
hf jobs uv run --flavor t4-small --secrets HF_TOKEN \
  training/hf-jobs/train_toolcalling_lora.py
```

`REQUIRE_CANONICAL_DATASET=1` makes the job refuse to train on a dataset whose
tool calls do not use the canonical wire format.

---

## Dataset

[`Nanthasit/sakthai-combined-v13`](https://huggingface.co/datasets/Nanthasit/sakthai-combined-v13)
is 6,237 rows of `{messages, tools}`:

| Category | Rows | Purpose |
|---|---:|---|
| `single` | 3,070 | One tool, one call. |
| `parallel` | 1,517 | Two tools, one call each, emitted as separate calls. |
| `held_out` | 203 | The needed tool is absent; the model must decline. |
| `source` | 1,447 | Repaired rows inherited from v12 that fit no category. |

The dataset is built by `scripts/dataset_prep/build_v13.py`, which refuses to
emit a file that still violates the format.

---

## Limitations

- 0.5B models have limited reasoning depth; the v13 suite scores tool-call
  *format* fidelity, not knowledge.
- The parallel-call rows teach the model to emit two calls, not to reason about
  which calls are independent.
- The refusal and held-out categories test for a decline, not for the
  quality of the explanation.

---

## License

Apache-2.0.
