---
license: apache-2.0
pretty_name: SakThai Combined Tool-Calling Dataset v13
tags:
- instruction-tuning
- function-calling
- agent
- tool-calling
- sakthai
- house-of-sak
- qwen2.5
language:
- en
- th
size_categories:
- 1K<n<10K
task_categories:
- text-generation
config_names:
- default
---

<div align="center">

[![Hugging Face](https://img.shields.io/badge/Hugging%20Face-Nanthasit%2Fsakthai--combined--v13-orange)](https://huggingface.co/datasets/Nanthasit/sakthai-combined-v13)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

</div>

# SakThai Combined v13

Part of the SakThai model family: a combined tool-calling instruction dataset for
agentic tuning, rebuilt to teach **one** tool-calling wire format — the format
Qwen2.5's `apply_chat_template` emits and the SakThai agent loop sends at runtime.

- **Owner:** `Nanthasit`
- **Format:** JSONL with `messages` + `tools`
- **Rows:** 6,237
- **Schema:** `messages`, `tools`

## Why v13 exists

v12 was measured on 2026-12-09 and carried five defects that teach the model
the wrong wire format:

| Defect | v12 measurement | Consequence |
|---|---:|---|
| Two tool-schema shapes | 1,210 flat vs 5,973 wrapped | The model saw two `<tools>` renderings and could not know which the runtime would send. |
| `tool_call.arguments` stored as a JSON string | 6,361 of 6,743 | The template applies `\| tojson`, so a string argument renders double-encoded. The model learned to emit escaped argument blobs. |
| Generated placeholder rows | 1,200 | `get_topic12` / `get_a_163` tools with one-character descriptions taught the model to invent tool names. |
| Prose tool-call targets | 400 | The assistant target was the literal string `<tool_call> parallel calls to … </tool_call>` — narration, not a call. This is the failure mode that most damages an agent loop. |
| Non-string message content | 20 (12 list, 8 dict) | Jinja renders a list or dict with `str()`, so a tool response became `{'year': 2010}` — a Python repr, not JSON. The model learned to read a format no tool returns. |

v13 fixes all five and adds a machine-checked quality gate.

## What changed in v13

| Metric | v12 | v13 |
|---|---:|---:|
| Rows | 7,437 | 6,237 |
| Non-canonical tool schemas | 1,210 | **0** |
| Tool calls with string arguments | 6,361 | **0** |
| Placeholder-tool rows | 1,200 | **0** |
| Prose tool-call targets | 400 | **0** |
| Calls to undeclared tools | 10 | **0** |
| Messages with non-string content | 20 | **0** |
| Benchmark prompts leaked into training | — | **0** |

The v12 rows that carried these defects were **repaired**, not merely deleted:
the 400 prose parallel rows were replaced with real parallel tool calls (one
call per tool, each with an argument object). The 1,200 placeholder rows were
dropped — they carried no recoverable content — the 10 calls to undeclared
tools were removed from their rows, and the 20 list/dict message bodies were
re-encoded as JSON strings, which is what a tool actually returns.

**No synthetic filler.** The builder counts the categories that the repaired
source already contains and only backfills what is genuinely missing. Against
the published v12 it backfills **0** rows: every row in v13 is real v12
content, repaired.

## Quality gate

The builder refuses to emit a dataset that still violates the format:

```bash
uv run python scripts/dataset_prep/build_v13.py \
  --sources data/train.jsonl \
  --out data/train-v13.jsonl \
  --report data/v13-report.json \
  --benchmark-suite
```

It exits non-zero and lists every violation. **A failing build writes no
dataset**: `--out` is left untouched, so a stale file from an earlier build
can never be mistaken for this build's output. The report is still written,
so the failure is inspectable:

```json
{
  "passed": true,
  "rows": 6237,
  "flat_tool_rows": 0,
  "string_arg_calls": 0,
  "object_arg_calls": 6733,
  "placeholder_rows": 0,
  "prose_call_rows": 0,
  "unknown_tool_calls": 0,
  "missing_tool_rows": 0,
  "non_string_content_rows": 0,
  "benchmark_leaks": 0,
  "backfilled_rows": 0,
  "category_counts": {
    "single": 3070,
    "parallel": 1517,
    "held_out": 203,
    "source": 1447
  },
  "source_defects": {
    "flat_tool_rows": 1210,
    "string_arg_calls": 6361,
    "placeholder_rows": 1200,
    "prose_call_rows": 400,
    "unknown_tool_calls": 10,
    "non_string_content_rows": 20
  }
}
```

`source_defects` records what the *input* looked like, so the amount of repair
is auditable. Pass `--strict-source` to fail the gate when the source itself
carries defects, even if the builder repaired them. `--benchmark-suite` fails
the build when a benchmark prompt also appears in the training set — a leaked
case measures memorization, not capability.

## Canonical format

Every tool uses the wrapped envelope:

```json
{
  "type": "function",
  "function": {
    "name": "get_weather",
    "description": "Get current weather for a location",
    "parameters": {
      "type": "object",
      "properties": {"location": {"type": "string"}},
      "required": ["location"]
    }
  }
}
```

Every tool call carries an argument **object**, never a JSON string:

```json
{
  "id": "call_get_weather_Bangkok",
  "type": "function",
  "function": {"name": "get_weather", "arguments": {"location": "Bangkok"}}
}
```

## Composition

| Category | Rows | Purpose |
|---|---:|---|
| `single` | 3,070 | One tool, one call. |
| `parallel` | 1,517 | Two or more tools, one call each, emitted as separate calls. |
| `held_out` | 203 | The needed tool is absent; the model must decline. |
| `source` | 1,447 | Rows that fit no tool-call shape: answer, refuse, or no tools at all. |

Categories are **inferred from the row content**, not from a `_category`
column: the published v12 has no such column (`build_v12.py` strips it before
writing), so a builder that trusted it would count every source row as
"source" and backfill 750 synthetic rows on top of a dataset that already
had 3,070 single-call and 1,517 parallel-call rows.

## Evaluation

v13 is graded by the 66-case held-out suite in
`evaluation_tasks/sakthai_eval/benchmarks_v13.py`, which scores four axes —
schema validity, tool-name match, argument exactness and route correctness —
across six categories (single call, parallel call, no tool needed, refusal,
held-out tool, malformed request).

## Usage

```python
from datasets import load_dataset

ds = load_dataset("Nanthasit/sakthai-combined-v13", split="train")
```

Train with `training/hf-jobs/train_toolcalling_lora.py` against
`Qwen/Qwen2.5-0.5B-Instruct`.

## License

Apache-2.0.
