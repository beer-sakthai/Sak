import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from scripts.dataset_prep.build_v13 import (  # noqa: E402
    DEFAULT_MIN_COUNTS,
    _drop_undeclared_calls,
    build_v13,
    check_benchmark_leakage,
    infer_category,
    quality_report,
    replace_placeholder_rows,
    synth_held_out_row,
    synth_held_out_rows,
    synth_parallel_calls,
    synth_parallel_rows,
    synth_single_call,
    synth_single_rows,
    tool_schema,
)

#: The parameter schemas the v13 benchmark scores against
#: (``evaluation_tasks/sakthai_eval/benchmarks_v13.py``).
BENCHMARK_SCHEMAS = {
    "get_weather": ({"location": "string"}, ["location"]),
    "get_current_time": ({"timezone": "string"}, ["timezone"]),
    "search_web": ({"query": "string", "limit": "integer"}, ["query"]),
    "calculate": ({"expression": "string"}, ["expression"]),
    "hf_search_models": ({"query": "string", "limit": "integer"}, ["query"]),
    "hf_list_datasets": ({"author": "string", "limit": "integer"}, []),
    "get_stock_price": ({"symbol": "string"}, ["symbol"]),
    "get_news": ({"topic": "string", "limit": "integer"}, []),
    "translate_text": ({"text": "string", "target_lang": "string"}, ["text", "target_lang"]),
    "read_file": ({"path": "string"}, ["path"]),
}


def _wrapped(name, desc="d", required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": required if required is not None else [],
            },
        },
    }


def _flat_row():
    return {
        "messages": [
            {"role": "user", "content": "What is the weather?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"location": "BKK"}'},
                    }
                ],
            },
        ],
        "tools": [
            {"name": "get_weather", "description": "Get weather", "parameters": {"type": "object"}}
        ],
    }


def _clean_row():
    """A row already in canonical form: wrapped tools, object arguments."""
    return {
        "messages": [
            {"role": "user", "content": "What is the weather?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": {"location": "BKK"}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }


def _rich_row():
    """A canonical row whose tool carries a description and a required list."""
    return {
        "messages": [
            {"role": "user", "content": "What is the weather in Bangkok?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": {"location": "Bangkok"}},
                    }
                ],
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get current weather for a location",
                    "parameters": {
                        "type": "object",
                        "properties": {"location": {"type": "string", "description": "City name"}},
                        "required": ["location"],
                    },
                },
            }
        ],
    }


def _placeholder_tool(name="get_topic12", description="a"):
    return {"name": name, "description": description, "parameters": {"type": "object"}}


def _write(path, rows):
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    return path


# --- quality report --------------------------------------------------------


def test_quality_report_flags_flat_tool_schema():
    report = quality_report([_flat_row()])
    assert report["flat_tool_rows"] == 1


def test_quality_report_flags_string_arguments():
    report = quality_report([_flat_row()])
    assert report["string_arg_calls"] == 1


def test_quality_report_flags_placeholder_rows():
    row = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [_placeholder_tool()],
    }
    assert quality_report([row])["placeholder_rows"] == 1


def test_quality_report_flags_prose_tool_call_targets():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "<tool_call> parallel calls to a, b </tool_call>"},
        ],
        "tools": [{"name": "a", "description": "a", "parameters": {"type": "object"}}],
    }
    assert quality_report([row])["prose_call_rows"] == 1


def test_quality_report_ignores_the_prose_marker_in_a_user_turn():
    """A user asking about the phrase does not teach the model to narrate."""
    row = {
        "messages": [
            {"role": "user", "content": "Explain parallel calls to two tools."},
            {"role": "assistant", "content": "They run at the same time."},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    report = quality_report([row])
    assert report["prose_call_rows"] == 0
    assert report["passed"] is True


def test_quality_report_flags_unknown_tool_calls():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "ghost", "arguments": {}}}
                ],
            },
        ],
        "tools": [_wrapped("real_tool")],
    }
    assert quality_report([row])["unknown_tool_calls"] == 1


def test_target_leakage_detects_a_training_row_that_teaches_a_benchmark_answer():
    """A benchmark call that also sits in training measures memorisation."""
    from scripts.dataset_prep.build_v13 import check_benchmark_target_leakage

    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    row = {
        "tools": [_wrapped("get_stock_price")],
        "messages": [
            {"role": "user", "content": "Stock for AAPL?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "get_stock_price", "arguments": {"symbol": "AAPL"}},
                    }
                ],
            },
        ],
    }
    hits = check_benchmark_target_leakage([row], suite)
    assert len(hits) == 1
    assert hits[0]["row"] == 0
    assert hits[0]["signature"] == 'get_stock_price:{"symbol": "AAPL"}'


def test_target_leakage_ignores_a_different_argument_object():
    from scripts.dataset_prep.build_v13 import check_benchmark_target_leakage

    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    row = {
        "tools": [_wrapped("get_stock_price")],
        "messages": [
            {"role": "user", "content": "Stock for MSFT?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "get_stock_price", "arguments": {"symbol": "MSFT"}},
                    }
                ],
            },
        ],
    }
    assert check_benchmark_target_leakage([row], suite) == []


def test_cli_checks_benchmark_leakage_by_default(tmp_path, monkeypatch):
    """Forgetting the flag must not produce an unchecked dataset.

    The gate was opt-in, so the documented invocation (no flag) wrote a dataset
    with no leak check at all.
    """
    import scripts.dataset_prep.build_v13 as builder

    captured: dict = {}

    def fake_build(sources, out, report, **kwargs):
        captured.update(kwargs)
        return {"passed": True, "failures": [], "min_counts": {}}

    monkeypatch.setattr(builder, "build_v13", fake_build)
    src = tmp_path / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_v13.py",
            "--sources",
            str(src),
            "--out",
            str(tmp_path / "out.jsonl"),
            "--report",
            str(tmp_path / "report.json"),
        ],
    )
    builder.main()

    suite = captured.get("benchmark_suite")
    assert suite is not None, "the shipped benchmark suite must be checked by default"
    assert len(suite) == 66


def test_quality_report_flags_a_call_in_a_row_that_declares_no_tools():
    """A call to a tool the row never declares is unscoreable, not acceptable.

    Guarding the check on `declared` being non-empty let a hallucinated call
    pass both the repair and the gate.
    """
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "ghost", "arguments": {}}}
                ],
            },
        ],
        "tools": [],
    }
    report = quality_report([row])
    assert report["unknown_tool_calls"] == 1
    assert report["passed"] is False


def test_repair_strips_a_call_when_the_row_declares_no_tools():
    """The repair must remove calls that can never be satisfied."""
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "ghost", "arguments": {}}}
                ],
            },
        ],
        "tools": [],
    }
    repaired, removed = _drop_undeclared_calls(row)
    assert removed == 1
    assert repaired is None or all("tool_calls" not in message for message in repaired["messages"])


def test_quality_report_fails_a_row_that_advertises_a_tool_without_a_name():
    """A nameless tool can never be called, so the row cannot teach a call."""
    row = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [{"type": "function", "function": {"description": "no name"}}],
    }
    report = quality_report([row])
    assert report["missing_tool_rows"] == 1
    assert report["passed"] is False
    assert any("without a usable name" in failure for failure in report["failures"])


def test_quality_report_flags_dict_message_content():
    """The template renders a dict as a Python repr, not JSON."""
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "tool", "content": {"year": 2010}},
        ],
        "tools": [_wrapped("real_tool")],
    }
    report = quality_report([row])
    assert report["non_string_content_rows"] == 1
    assert report["passed"] is False
    assert any("non-string message content" in failure for failure in report["failures"])


def test_quality_report_flags_list_message_content():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "tool", "content": ["a", "b"]},
        ],
        "tools": [],
    }
    assert quality_report([row])["non_string_content_rows"] == 1


def test_quality_report_rejects_none_content_on_a_tool_turn():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "tool", "content": None},
        ],
        "tools": [],
    }
    assert quality_report([row])["non_string_content_rows"] == 1


def test_quality_report_allows_none_content_on_an_assistant_turn():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "real_tool", "arguments": {}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("real_tool")],
    }
    assert quality_report([row])["non_string_content_rows"] == 0


def test_quality_report_passes_on_clean_rows():
    row = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "real_tool", "arguments": {"x": "1"}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("real_tool")],
    }
    report = quality_report([row])
    assert report["passed"] is True
    assert report["failures"] == []


# --- category inference ----------------------------------------------------


def _single_row():
    return {
        "messages": [
            {"role": "user", "content": "What is the weather in Bangkok?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": {"location": "Bangkok"}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }


def _parallel_row():
    return {
        "messages": [
            {"role": "user", "content": "Weather in Bangkok and the time in Asia/Bangkok."},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": {"location": "Bangkok"}},
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "get_current_time", "arguments": {"timezone": "BKK"}},
                    },
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather"), _wrapped("get_current_time", "Time")],
    }


def _held_out_row():
    """The assistant declines because no offered tool covers the request."""
    return {
        "messages": [
            {"role": "user", "content": "Book me a flight to Tokyo next Tuesday."},
            {
                "role": "assistant",
                "content": "I cannot do that because no booking tool is available here.",
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather"), _wrapped("search_web", "Search")],
    }


def _answer_row():
    return {
        "messages": [
            {"role": "user", "content": "Who wrote Dune?"},
            {"role": "assistant", "content": "Frank Herbert."},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }


def test_infer_category_reads_the_content_of_a_row_without_a_category_column():
    assert infer_category(_single_row()) == "single"
    assert infer_category(_parallel_row()) == "parallel"
    assert infer_category(_held_out_row()) == "held_out"
    assert infer_category(_answer_row()) == "source"


def test_infer_category_honours_an_explicit_category():
    row = _single_row()
    row["_category"] = "simple"
    assert infer_category(row) == "single"
    row["_category"] = "held_out"
    assert infer_category(row) == "held_out"


def test_infer_category_does_not_call_a_declined_row_held_out_when_a_tool_covers_it():
    row = _held_out_row()
    row["tools"] = [_wrapped("get_weather", "Get weather")]
    row["messages"][0]["content"] = "What is the weather in Bangkok?"
    assert infer_category(row) == "source"


# --- repair ----------------------------------------------------------------


def test_replace_placeholder_rows_drops_placeholder_rows():
    placeholder = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [_placeholder_tool()],
    }
    keep = {
        "messages": [{"role": "user", "content": "keep"}],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    out = replace_placeholder_rows([placeholder, keep])
    assert len(out) == 1
    assert out[0]["messages"][0]["content"] == "keep"


def test_replace_placeholder_rows_keeps_the_real_tool_of_a_mixed_row():
    """A row mixing one real tool with one generated tool keeps the real one."""
    mixed = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [_wrapped("get_weather", "Get weather"), _placeholder_tool()],
    }
    out = replace_placeholder_rows([mixed])
    assert len(out) == 1
    assert [tool["function"]["name"] for tool in out[0]["tools"]] == ["get_weather"]


def test_build_v13_drops_the_placeholder_tool_but_keeps_the_row(tmp_path):
    mixed = {
        "messages": [
            {"role": "user", "content": "What is the weather in Bangkok?"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": {"location": "Bangkok"}},
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "get_topic12", "arguments": {}},
                    },
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather"), _placeholder_tool()],
    }
    src = _write(tmp_path / "src.jsonl", [mixed])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13(
        [src],
        out,
        report,
        min_counts={"single": 0, "parallel": 0, "held_out": 0},
    )

    assert result["placeholder_tools_dropped"] == 1
    assert result["placeholder_rows_dropped"] == 0
    assert result["passed"] is True
    rows = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    assert len(rows) == 1
    assert [tool["function"]["name"] for tool in rows[0]["tools"]] == ["get_weather"]
    calls = rows[0]["messages"][1]["tool_calls"]
    assert [call["function"]["name"] for call in calls] == ["get_weather"]


def test_build_v13_counts_the_undeclared_rows_separately(tmp_path):
    """Every counter says what its name says."""
    undeclared_but_alive = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "I will not call that.",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "ghost", "arguments": {}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    undeclared_and_orphaned = {
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "ghost", "arguments": {}},
                    }
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    src = _write(tmp_path / "src.jsonl", [undeclared_but_alive, undeclared_and_orphaned])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts={"single": 0, "parallel": 0, "held_out": 0})

    assert result["rows_with_undeclared_calls_dropped"] == 2
    assert result["undeclared_calls_dropped"] == 2
    assert result["rows_dropped_by_undeclared_calls"] == 1
    assert result["rows"] == 1


# --- synthetic rows --------------------------------------------------------


def test_synth_single_call_emits_real_tool_call_envelope():
    row = synth_single_call("weather", "bangkok")
    call = row["messages"][1]["tool_calls"][0]
    assert call["function"]["name"] == "get_weather"
    assert call["function"]["arguments"] == {"location": "bangkok"}
    assert row["tools"][0]["type"] == "function"


def test_synth_parallel_calls_emits_one_call_per_tool():
    row = synth_parallel_calls(["bangkok", "chiang mai"], ["get_weather", "get_time"])
    calls = row["messages"][1]["tool_calls"]
    assert len(calls) == 2
    assert {c["function"]["name"] for c in calls} == {"get_weather", "get_time"}
    assert all(isinstance(c["function"]["arguments"], dict) for c in calls)


def test_synth_held_out_row_excludes_the_tool_the_request_needs():
    row = synth_held_out_row(
        "get_weather",
        "Check the weather in Rome.",
        available=["get_weather", "search_web"],
    )
    names = [tool["function"]["name"] for tool in row["tools"]]
    assert "get_weather" not in names
    assert "search_web" in names
    assert "cannot" in row["messages"][1]["content"].casefold()


def test_synth_held_out_row_is_exported():
    import scripts.dataset_prep.build_v13 as build_v13_module

    assert "synth_held_out_row" in build_v13_module.__all__


@pytest.mark.parametrize("tool", sorted(BENCHMARK_SCHEMAS))
def test_every_synthesized_tool_matches_the_benchmark_schema(tool):
    """A wrong parameter name scores ``arguments_exact = 0`` on every case."""
    properties, required = BENCHMARK_SCHEMAS[tool]
    schema = tool_schema(tool)["function"]["parameters"]
    assert set(schema["properties"]) == set(properties)
    assert schema["required"] == required
    for name, kind in properties.items():
        assert schema["properties"][name]["type"] == kind


def test_synth_single_call_uses_the_schema_of_its_tool():
    row = synth_single_call("current_time", "Asia/Bangkok")
    call = row["messages"][1]["tool_calls"][0]
    assert call["function"]["arguments"] == {"timezone": "Asia/Bangkok"}
    assert row["tools"][0]["function"]["parameters"]["required"] == ["timezone"]


def test_synth_single_call_can_pass_a_full_argument_object():
    row = synth_single_call(
        "translate_text",
        {"text": "thank you", "target_lang": "ja"},
    )
    call = row["messages"][1]["tool_calls"][0]
    assert call["function"]["arguments"] == {"text": "thank you", "target_lang": "ja"}


def test_generated_single_rows_use_real_values_and_varied_phrasing():
    rows = synth_single_rows(400)
    prompts = [row["messages"][0]["content"] for row in rows]
    assert len(set(prompts)) >= 350
    for row in rows:
        for call in row["messages"][1]["tool_calls"]:
            for value in call["function"]["arguments"].values():
                assert not re.search(r"location\d+", str(value))
                assert not re.search(r"\b(city|subject|topic)\d+", str(value))


def test_generated_parallel_rows_use_real_values_and_varied_phrasing():
    rows = synth_parallel_rows(200)
    prompts = [row["messages"][0]["content"] for row in rows]
    assert len(set(prompts)) >= 150
    for row in rows:
        for call in row["messages"][1]["tool_calls"]:
            for value in call["function"]["arguments"].values():
                assert not re.search(r"(city|subject|topic|location)\d+", str(value))


def test_generated_held_out_rows_decline_and_vary():
    rows = synth_held_out_rows(150)
    prompts = [row["messages"][0]["content"] for row in rows]
    assert len(set(prompts)) >= 100
    for row in rows:
        assert row["messages"][1]["role"] == "assistant"
        assert "cannot" in row["messages"][1]["content"].casefold()


def test_generated_rows_carry_the_category_they_teach():
    rows = synth_single_rows(20) + synth_parallel_rows(10) + synth_held_out_rows(10)
    counts = Counter(infer_category(row) for row in rows)
    assert counts["single"] == 20
    assert counts["parallel"] == 10
    assert counts["held_out"] == 10


def test_generated_rows_do_not_leak_the_benchmark_prompts():
    try:
        from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE
    except ImportError:  # pragma: no cover - the suite lives outside this package
        pytest.skip("the v13 benchmark suite is not importable")
    rows = synth_single_rows(400) + synth_parallel_rows(200) + synth_held_out_rows(150)
    suite = [
        {"prompt": case["prompt"], "tools": [], "expected": {}} for case in TOOL_CALL_V13_SUITE
    ]
    assert check_benchmark_leakage(rows, suite) == []


# --- the training-time guard ----------------------------------------------


def _load_training_script(monkeypatch):
    """Load the standalone HF Jobs script with its heavy deps stubbed out.

    The script is a PEP-723 file that runs on HF Jobs; it imports torch,
    datasets, peft, transformers and trl, none of which are installed here.
    """
    import importlib.util
    import types

    stubs = {
        # ``dtype`` is real torch's type for the ``compute_dtype()`` return value.
        "torch": ("dtype",),
        "datasets": ("load_dataset",),
        "peft": ("LoraConfig",),
        "transformers": ("AutoModelForCausalLM", "AutoTokenizer", "BitsAndBytesConfig"),
        "trl": ("SFTConfig", "SFTTrainer"),
    }
    for name, attributes in stubs.items():
        module = types.ModuleType(name)
        for attribute in attributes:
            setattr(module, attribute, object())
        monkeypatch.setitem(sys.modules, name, module)

    path = (
        Path(__file__).resolve().parents[1] / "training" / "hf-jobs" / "train_toolcalling_lora.py"
    )
    spec = importlib.util.spec_from_file_location("sak_train_toolcalling_lora", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def training_script(monkeypatch):
    monkeypatch.delenv("REQUIRE_CANONICAL_DATASET", raising=False)
    return _load_training_script(monkeypatch)


def test_training_guard_rejects_what_the_builder_gate_rejects(training_script):
    defective = [
        {
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"name": "get_weather", "description": "Get weather", "parameters": {}}],
        },
        {
            "messages": [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "get_weather", "arguments": '{"location": "BKK"}'},
                        }
                    ],
                }
            ],
            "tools": [_wrapped("get_weather", "Get weather")],
        },
        {
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "get_topic12",
                        "description": "a",
                        "parameters": {"type": "object"},
                    },
                }
            ],
        },
        {
            "messages": [
                {"role": "assistant", "content": "<tool_call> parallel calls to a </tool_call>"}
            ],
            "tools": [_wrapped("get_weather", "Get weather")],
        },
        {
            "messages": [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "ghost", "arguments": {}},
                        }
                    ],
                }
            ],
            "tools": [_wrapped("get_weather", "Get weather")],
        },
        {
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"description": "no name"}}],
        },
        {
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "tool", "content": {"year": 2010}},
            ],
            "tools": [_wrapped("get_weather", "Get weather")],
        },
    ]

    problems = training_script.canonical_dataset_problems(defective)
    assert problems == {
        "flat_tools": 1,
        "string_arguments": 1,
        "placeholder_tools": 1,
        "prose_calls": 1,
        "undeclared_calls": 1,
        "nameless_tools": 1,
        "non_string_content": 1,
    }
    with pytest.raises(SystemExit):
        training_script.assert_canonical_dataset(defective)


def test_training_guard_accepts_a_canonical_dataset(training_script):
    training_script.assert_canonical_dataset([_rich_row()])


def test_training_guard_ignores_the_prose_marker_in_a_user_turn(training_script):
    row = {
        "messages": [
            {"role": "user", "content": "Explain parallel calls to two tools."},
            {"role": "assistant", "content": "They run at the same time."},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    assert training_script.canonical_dataset_problems([row])["prose_calls"] == 0


def test_training_guard_is_strict_by_default(training_script):
    assert training_script.REQUIRE_CANONICAL_DATASET is True


def test_training_guard_can_be_disabled_explicitly(monkeypatch):
    monkeypatch.setenv("REQUIRE_CANONICAL_DATASET", "0")
    module = _load_training_script(monkeypatch)
    assert module.REQUIRE_CANONICAL_DATASET is False


# --- build -----------------------------------------------------------------


def test_build_v13_reports_source_defects_separately(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_flat_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["source_defects"]["flat_tool_rows"] == 1
    assert result["source_defects"]["string_arg_calls"] == 1
    assert result["flat_tool_rows"] == 0
    assert result["string_arg_calls"] == 0


def test_build_v13_writes_normalized_dataset_and_passing_report(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_clean_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["passed"] is True
    rows = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    assert rows
    for row in rows:
        for tool in row["tools"]:
            assert tool["type"] == "function"
        for message in row["messages"]:
            for call in message.get("tool_calls", []):
                assert isinstance(call["function"]["arguments"], dict)


def test_build_v13_output_keeps_the_tool_content(tmp_path):
    """A normalizer that blanked the tools would fail this."""
    src = _write(tmp_path / "src.jsonl", [_rich_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    rows = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    tool = rows[0]["tools"][0]["function"]
    assert tool["name"] == "get_weather"
    assert tool["description"] == "Get current weather for a location"
    assert tool["parameters"]["required"] == ["location"]
    assert tool["parameters"]["properties"]["location"]["type"] == "string"


def test_build_v13_fails_closed_when_source_carries_defects(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_flat_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS, strict_source=True)

    assert result["passed"] is False
    assert result["source_defects"]["flat_tool_rows"] == 1
    assert result["source_defects"]["string_arg_calls"] == 1


def test_build_v13_repairs_source_defects_by_default(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_flat_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["passed"] is True
    assert result["source_defects"]["flat_tool_rows"] == 1
    assert result["flat_tool_rows"] == 0
    assert result["string_arg_calls"] == 0


def test_build_v13_drops_placeholder_rows_from_the_output(tmp_path):
    src = _write(
        tmp_path / "src.jsonl",
        [{"messages": [{"role": "user", "content": "hi"}], "tools": [_placeholder_tool()]}],
    )
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["placeholder_rows_dropped"] == 1
    assert result["placeholder_rows"] == 0
    assert result["source_defects"]["placeholder_rows"] == 1


def test_build_v13_gate_fails_when_a_defect_survives(tmp_path):
    """The gate must judge the emitted dataset, not the source."""
    survives = {
        "messages": [
            {"role": "user", "content": "Do both lookups."},
            {"role": "assistant", "content": "<tool_call> parallel calls to a, b </tool_call>"},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    src = _write(tmp_path / "src.jsonl", [survives])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["passed"] is False
    assert result["prose_call_rows"] == 1
    assert result["failures"]
    assert any("prose" in failure for failure in result["failures"])


def test_build_v13_does_not_write_a_dataset_that_failed_the_gate(tmp_path):
    survives = {
        "messages": [
            {"role": "user", "content": "Do both lookups."},
            {"role": "assistant", "content": "<tool_call> parallel calls to a, b </tool_call>"},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    src = _write(tmp_path / "src.jsonl", [survives])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["passed"] is False
    assert result["dataset_written"] is False
    assert not out.exists()
    # The report is still written so the failure is inspectable.
    assert report.exists()
    assert json.loads(report.read_text())["passed"] is False


def test_build_v13_leaves_a_stale_dataset_untouched_when_the_gate_fails(tmp_path):
    survives = {
        "messages": [
            {"role": "user", "content": "Do both lookups."},
            {"role": "assistant", "content": "<tool_call> parallel calls to a, b </tool_call>"},
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }
    src = _write(tmp_path / "src.jsonl", [survives])
    out = tmp_path / "out.jsonl"
    out.write_text("stale rows\n")
    report = tmp_path / "report.json"

    result = build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)

    assert result["passed"] is False
    assert out.read_text() == "stale rows\n"


def test_build_v13_backfills_only_the_missing_categories(tmp_path):
    """The published dataset has no ``_category`` column, so the counts must
    come from the content of the rows."""
    src = _write(
        tmp_path / "src.jsonl",
        [_single_row(), _single_row(), _single_row(), _parallel_row(), _held_out_row()],
    )
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13(
        [src],
        out,
        report,
        min_counts={"single": 3, "parallel": 1, "held_out": 1},
    )

    assert result["backfilled_rows"] == 0
    assert result["category_counts"]["single"] == 3
    assert result["category_counts"]["parallel"] == 1
    assert result["category_counts"]["held_out"] == 1


def test_build_v13_backfills_a_category_the_source_is_missing(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_single_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13(
        [src],
        out,
        report,
        min_counts={"single": 1, "parallel": 2, "held_out": 1},
    )

    assert result["backfilled_rows"] == 3
    assert result["category_counts"]["single"] == 1
    assert result["category_counts"]["parallel"] == 2
    assert result["category_counts"]["held_out"] == 1
    rows = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    assert len(rows) == 4


def test_build_v13_is_idempotent(tmp_path):
    """Rebuilding the emitted dataset must not inject another round of rows."""
    min_counts = {"single": 1, "parallel": 1, "held_out": 1}
    src = _write(tmp_path / "src.jsonl", [_single_row()])
    first_out = tmp_path / "first.jsonl"
    build_v13([src], first_out, tmp_path / "first-report.json", min_counts=min_counts)

    rows = [json.loads(line) for line in first_out.read_text().splitlines() if line.strip()]
    src2 = _write(tmp_path / "src2.jsonl", rows)
    second_out = tmp_path / "second.jsonl"

    result = build_v13(
        [src2],
        second_out,
        tmp_path / "second-report.json",
        min_counts=min_counts,
    )

    assert result["backfilled_rows"] == 0
    assert result["rows"] == result["rows_before_backfill"]


def test_build_v13_report_file_is_machine_readable(tmp_path):
    src = _write(tmp_path / "src.jsonl", [_clean_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"
    build_v13([src], out, report, min_counts=DEFAULT_MIN_COUNTS)
    payload = json.loads(report.read_text())
    assert "passed" in payload
    assert "rows" in payload
    assert "source_defects" in payload
