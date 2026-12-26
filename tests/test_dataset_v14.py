"""Unit tests for the hard-gated v14 dataset builder (scripts/dataset_prep/build_v14.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

import scripts.dataset_prep.build_v14 as build_v14_module  # noqa: E402
from scripts.dataset_prep.build_v14 import (  # noqa: E402
    build_v14,
    deduplicate_rows,
    filter_target_overlaps,
    main,
)


def _wrapped(name: str, desc: str = "d") -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": [],
            },
        },
    }


def _single_row(
    prompt: str = "Check weather in Chiang Mai.",
    tool_name: str = "get_weather",
    arguments: dict | None = None,
) -> dict:
    return {
        "messages": [
            {"role": "user", "content": prompt},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": {"location": "Chiang Mai"}
                            if arguments is None
                            else arguments,
                        },
                    }
                ],
            },
        ],
        "tools": [_wrapped(tool_name, "Get weather")],
    }


def _parallel_row(prompt: str = "Check Chiang Mai weather and Phuket time.") -> dict:
    return {
        "messages": [
            {"role": "user", "content": prompt},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "get_weather",
                            "arguments": {"location": "Chiang Mai"},
                        },
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {
                            "name": "get_current_time",
                            "arguments": {"timezone": "Asia/Phuket"},
                        },
                    },
                ],
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather"), _wrapped("get_current_time", "Get time")],
    }


def _held_out_row(prompt: str = "Book a train ticket to Ayutthaya.") -> dict:
    return {
        "messages": [
            {"role": "user", "content": prompt},
            {
                "role": "assistant",
                "content": "I cannot do that because no booking tool is available here.",
            },
        ],
        "tools": [_wrapped("get_weather", "Get weather")],
    }


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


# --- exact-row deduplication -----------------------------------------------


def test_deduplicate_rows_preserves_first_seen_order_and_counts_groups():
    row_a = _single_row(prompt="อากาศเชียงใหม่เป็นยังไง")
    # Same semantic content with reversed dict key insertion order.
    row_a_reordered = {
        "tools": row_a["tools"],
        "messages": row_a["messages"],
    }
    row_b = _single_row(prompt="Weather in Phuket?", arguments={"location": "Phuket"})
    row_c = _held_out_row()

    unique, dropped, groups = deduplicate_rows([row_a, row_b, row_a_reordered, row_c, row_b, row_a])

    assert len(unique) == 3
    assert [r["messages"][0]["content"] for r in unique] == [
        "อากาศเชียงใหม่เป็นยังไง",
        "Weather in Phuket?",
        "Book a train ticket to Ayutthaya.",
    ]
    assert dropped == 3
    assert groups == 2


def test_build_v14_dedupe_is_deterministic_and_records_manifest_counts(tmp_path):
    row_a = _single_row(prompt="Weather in Chiang Mai?", arguments={"location": "Chiang Mai"})
    row_b = _single_row(prompt="Weather in Krabi?", arguments={"location": "Krabi"})
    src = _write_jsonl(tmp_path / "src.jsonl", [row_a, row_b, row_a, row_a, row_b])

    out1 = tmp_path / "out1.jsonl"
    report1 = tmp_path / "report1.json"
    out2 = tmp_path / "out2.jsonl"
    report2 = tmp_path / "report2.json"

    res1 = build_v14([src], out1, report1)
    res2 = build_v14([src], out2, report2)

    assert res1["passed"] is True
    assert res1["dataset_written"] is True
    assert res1["rows_before_dedupe"] == 5
    assert res1["rows_after_dedupe"] == 2
    assert res1["duplicates_dropped"] == 3
    assert res1["duplicate_groups"] == 2
    assert res1["rows"] == 2

    # Byte-identical deterministic output across runs.
    assert out1.read_bytes() == out2.read_bytes()
    assert res1 == res2

    emitted = _read_jsonl(out1)
    assert [r["messages"][0]["content"] for r in emitted] == [
        "Weather in Chiang Mai?",
        "Weather in Krabi?",
    ]


# --- default-on target-leakage filtering -----------------------------------


def test_filter_target_overlaps_drops_matching_rows_only():
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    overlap = _single_row(
        prompt="Quote for AAPL please.",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    clean = _single_row(
        prompt="Quote for MSFT please.",
        tool_name="get_stock_price",
        arguments={"symbol": "MSFT"},
    )

    filtered, raw_hits, dropped = filter_target_overlaps([overlap, clean], suite)
    assert len(raw_hits) == 1
    assert dropped == 1
    assert len(filtered) == 1
    assert filtered[0]["messages"][0]["content"] == "Quote for MSFT please."


def test_build_v14_filters_target_overlaps_by_default_and_records_counts(tmp_path):
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        },
        {
            "prompt": "Weather in London?",
            "expected": {"calls": [{"name": "get_weather", "arguments": {"location": "London"}}]},
        },
    ]
    overlap_1 = _single_row(
        prompt="Different wording for AAPL quote.",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    overlap_2 = _single_row(
        prompt="Different wording for London weather.",
        tool_name="get_weather",
        arguments={"location": "London"},
    )
    clean = _single_row(
        prompt="Weather in Chiang Rai?",
        tool_name="get_weather",
        arguments={"location": "Chiang Rai"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [overlap_1, clean, overlap_2])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14([src], out, report, benchmark_suite=suite)

    assert result["passed"] is True
    assert result["dataset_written"] is True
    assert result["raw_target_overlaps"] == 2
    assert result["target_overlaps_dropped"] == 2
    assert result["benchmark_target_leaks"] == 0
    assert result["leaked_targets"] == []
    assert result["benchmark_holdout"] == "prompt+target"
    assert result["rows"] == 1

    emitted = _read_jsonl(out)
    assert len(emitted) == 1
    assert emitted[0]["messages"][0]["content"] == "Weather in Chiang Rai?"


# --- post-filter fail-closed invariant -------------------------------------


def test_build_v14_fails_closed_if_residual_target_leakage_survives_filter(tmp_path, monkeypatch):
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    clean = _single_row(
        prompt="Weather in Chiang Rai?",
        tool_name="get_weather",
        arguments={"location": "Chiang Rai"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [clean])
    out = tmp_path / "out.jsonl"
    out.write_text("stale\n", encoding="utf-8")
    report = tmp_path / "report.json"

    calls = {"n": 0}

    def fake_target_leakage(rows, _suite):
        calls["n"] += 1
        if calls["n"] == 1:
            return []
        return [
            {
                "row": 0,
                "signature": 'get_stock_price:{"symbol": "AAPL"}',
                "benchmark_prompts": ["Stock price for AAPL?"],
            }
        ]

    monkeypatch.setattr(build_v14_module, "check_benchmark_target_leakage", fake_target_leakage)

    result = build_v14([src], out, report, benchmark_suite=suite)

    assert calls["n"] == 2
    assert result["passed"] is False
    assert result["dataset_written"] is False
    assert result["benchmark_target_leaks"] == 1
    assert any("residual benchmark target leakage" in f for f in result["failures"])
    # Stale output file must remain untouched; report must still be written.
    assert out.read_text(encoding="utf-8") == "stale\n"
    assert json.loads(report.read_text(encoding="utf-8"))["passed"] is False


# --- --fail-on-raw-target-overlap strict mode ------------------------------


def test_build_v14_fail_on_raw_target_overlap_rejects_before_filtering(tmp_path):
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    overlap = _single_row(
        prompt="Quote for AAPL.",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    clean = _single_row(
        prompt="Weather in Chiang Rai?",
        tool_name="get_weather",
        arguments={"location": "Chiang Rai"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [overlap, clean])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14(
        [src],
        out,
        report,
        benchmark_suite=suite,
        fail_on_raw_target_overlap=True,
    )

    assert result["passed"] is False
    assert result["dataset_written"] is False
    assert result["fail_on_raw_target_overlap"] is True
    assert result["raw_target_overlaps"] == 1
    assert result["target_overlaps_dropped"] == 0
    assert result["benchmark_target_leaks"] == 1
    assert any("raw benchmark target overlap" in f for f in result["failures"])
    assert not out.exists()
    assert report.exists()


def test_build_v14_fail_on_raw_target_overlap_passes_when_no_overlap(tmp_path):
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    clean = _single_row(
        prompt="Weather in Chiang Rai?",
        tool_name="get_weather",
        arguments={"location": "Chiang Rai"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [clean])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14(
        [src],
        out,
        report,
        benchmark_suite=suite,
        fail_on_raw_target_overlap=True,
    )

    assert result["passed"] is True
    assert result["dataset_written"] is True
    assert result["raw_target_overlaps"] == 0
    assert result["target_overlaps_dropped"] == 0
    assert out.exists()


# --- prompt-leakage fail-closed check --------------------------------------


def test_build_v14_prompt_leakage_fails_closed(tmp_path):
    suite = [{"prompt": "What is the weather in Chiang Mai?", "tools": [], "expected": {}}]
    # Punctuation and casing variant of the benchmark prompt.
    leaked = _single_row(prompt="what is the weather in chiang mai")
    src = _write_jsonl(tmp_path / "src.jsonl", [leaked])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14([src], out, report, benchmark_suite=suite)

    assert result["passed"] is False
    assert result["dataset_written"] is False
    assert result["benchmark_leaks"] == 1
    assert any("benchmark leak" in f for f in result["failures"])
    assert not out.exists()
    assert report.exists()


# --- min-counts gate -------------------------------------------------------


def test_build_v14_min_counts_gate_fails_closed_after_dedupe_and_filtering(tmp_path):
    suite = [
        {
            "prompt": "Stock price for AAPL?",
            "expected": {"calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]},
        }
    ]
    # 2 identical clean single rows + 1 target-overlapping single row -> only 1 single row survives.
    clean = _single_row(prompt="Weather in Chiang Rai?", arguments={"location": "Chiang Rai"})
    overlap = _single_row(
        prompt="Quote AAPL.",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [clean, clean, overlap])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14(
        [src],
        out,
        report,
        min_counts={"single": 2, "parallel": 1},
        benchmark_suite=suite,
    )

    assert result["passed"] is False
    assert result["dataset_written"] is False
    assert result["duplicates_dropped"] == 1
    assert result["target_overlaps_dropped"] == 1
    assert result["category_counts"] == {"single": 1}
    assert result["min_counts_shortfalls"] == {
        "single": {"actual": 1, "required": 2},
        "parallel": {"actual": 0, "required": 1},
    }
    assert any("min_counts gate failed" in f for f in result["failures"])
    assert not out.exists()


def test_build_v14_min_counts_gate_passes_when_counts_met(tmp_path):
    src = _write_jsonl(
        tmp_path / "src.jsonl",
        [_single_row(), _parallel_row(), _held_out_row()],
    )
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v14(
        [src],
        out,
        report,
        min_counts={"single": 1, "parallel": 1, "held_out": 1},
    )

    assert result["passed"] is True
    assert result["dataset_written"] is True
    assert result["min_counts_shortfalls"] == {}
    assert result["category_counts"] == {"single": 1, "parallel": 1, "held_out": 1}
    assert len(_read_jsonl(out)) == 3


# --- strict_source gate ----------------------------------------------------


def test_build_v14_strict_source_fails_closed_on_flat_tool_source(tmp_path):
    flat = {
        "messages": [
            {"role": "user", "content": "Weather in Krabi?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"location": "Krabi"}'},
                    }
                ],
            },
        ],
        "tools": [
            {"name": "get_weather", "description": "Get weather", "parameters": {"type": "object"}}
        ],
    }
    src = _write_jsonl(tmp_path / "src.jsonl", [flat])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    repaired = build_v14([src], out, report, strict_source=False)
    assert repaired["passed"] is True
    assert repaired["source_defects"]["flat_tool_rows"] == 1
    assert repaired["flat_tool_rows"] == 0

    out_strict = tmp_path / "out_strict.jsonl"
    strict = build_v14([src], out_strict, tmp_path / "report_strict.json", strict_source=True)
    assert strict["passed"] is False
    assert strict["dataset_written"] is False
    assert not out_strict.exists()


# --- CLI main() exit codes -------------------------------------------------


def test_cli_main_exits_zero_on_clean_build_and_filters_target_overlaps(tmp_path):
    suite_path = tmp_path / "suite.json"
    suite_path.write_text(
        json.dumps(
            [
                {
                    "prompt": "Stock price for AAPL?",
                    "expected": {
                        "calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    overlap = _single_row(
        prompt="AAPL quote",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    clean = _single_row(prompt="Weather in Lampang?", arguments={"location": "Lampang"})
    src = _write_jsonl(tmp_path / "src.jsonl", [overlap, clean, clean])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    rc = main(
        [
            "--sources",
            str(src),
            "--out",
            str(out),
            "--report",
            str(report),
            "--benchmark-suite",
            str(suite_path),
            "--min-counts",
            json.dumps({"single": 1}),
        ]
    )

    assert rc == 0
    assert out.exists()
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert payload["duplicates_dropped"] == 1
    assert payload["target_overlaps_dropped"] == 1
    assert payload["rows"] == 1


def test_cli_main_exits_nonzero_on_fail_on_raw_target_overlap(tmp_path):
    suite_path = tmp_path / "suite.json"
    suite_path.write_text(
        json.dumps(
            [
                {
                    "prompt": "Stock price for AAPL?",
                    "expected": {
                        "calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}]
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    overlap = _single_row(
        prompt="AAPL quote",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [overlap])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    rc = main(
        [
            "--sources",
            str(src),
            "--out",
            str(out),
            "--report",
            str(report),
            "--benchmark-suite",
            str(suite_path),
            "--fail-on-raw-target-overlap",
        ]
    )

    assert rc != 0
    assert not out.exists()
    assert json.loads(report.read_text(encoding="utf-8"))["passed"] is False


def test_cli_main_exits_nonzero_on_min_counts_shortfall(tmp_path):
    suite_path = tmp_path / "suite.json"
    suite_path.write_text("[]", encoding="utf-8")
    src = _write_jsonl(tmp_path / "src.jsonl", [_single_row()])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    rc = main(
        [
            "--sources",
            str(src),
            "--out",
            str(out),
            "--report",
            str(report),
            "--benchmark-suite",
            str(suite_path),
            "--min-counts",
            json.dumps({"single": 5}),
        ]
    )

    assert rc != 0
    assert not out.exists()
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["passed"] is False
    assert payload["min_counts_shortfalls"] == {"single": {"actual": 1, "required": 5}}


def test_cli_main_uses_shipped_benchmark_suite_by_default(tmp_path, monkeypatch):
    captured: dict = {}

    def fake_build(sources, out, report, **kwargs):
        captured.update(kwargs)
        return {"passed": True, "failures": [], "min_counts": {}}

    monkeypatch.setattr(build_v14_module, "build_v14", fake_build)
    src = _write_jsonl(tmp_path / "src.jsonl", [_single_row()])

    rc = main(
        [
            "--sources",
            str(src),
            "--out",
            str(tmp_path / "out.jsonl"),
            "--report",
            str(tmp_path / "report.json"),
        ]
    )

    assert rc == 0
    suite = captured.get("benchmark_suite")
    assert suite is not None
    assert len(suite) == 66


def test_build_v14_fails_closed_when_zero_rows_remain_after_filtering(tmp_path):
    """If filtering removes every row, build_v14 must fail closed instead of writing an empty file."""
    overlap = _single_row(
        prompt="AAPL quote",
        tool_name="get_stock_price",
        arguments={"symbol": "AAPL"},
    )
    suite = [
        {
            "category": "single_call",
            "prompt": "Different prompt",
            "expected": {
                "route": "call",
                "calls": [{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}],
            },
        }
    ]
    src = _write_jsonl(tmp_path / "src.jsonl", [overlap])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    res = build_v14([src], out, report, benchmark_suite=suite)

    assert res["passed"] is False
    assert res["dataset_written"] is False
    assert not out.exists()
    assert any("no rows remain" in f for f in res["failures"])


@pytest.mark.parametrize(
    "bad_min_counts",
    [
        [],
        123,
        {"single": -1},
        {"single": True},
        {"single": "10"},
        {"": 1},
    ],
)
def test_build_v14_rejects_invalid_min_counts(tmp_path, bad_min_counts):
    src = _write_jsonl(tmp_path / "src.jsonl", [_single_row()])
    with pytest.raises(ValueError, match="min_counts"):
        build_v14(
            [src], tmp_path / "out.jsonl", tmp_path / "report.json", min_counts=bad_min_counts
        )


def test_cli_main_exits_2_on_invalid_min_counts(tmp_path):
    src = _write_jsonl(tmp_path / "src.jsonl", [_single_row()])
    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--sources",
                str(src),
                "--out",
                str(tmp_path / "out.jsonl"),
                "--report",
                str(tmp_path / "report.json"),
                "--min-counts",
                json.dumps({"single": -5}),
            ]
        )
    assert excinfo.value.code == 2


def test_build_v14_rejects_duplicate_stripped_min_counts_keys(tmp_path):
    src = _write_jsonl(tmp_path / "src.jsonl", [_single_row()])
    with pytest.raises(ValueError, match="duplicate"):
        build_v14(
            [src],
            tmp_path / "out.jsonl",
            tmp_path / "report.json",
            min_counts={"single_call": 10, " single_call ": 0},
        )


def test_build_v14_preserves_explicit_category_for_counts_and_strips_on_emit(tmp_path):
    """Explicit _category is honored by infer_category, ignored for dedupe, and stripped on emit."""
    row_a = {
        "_category": "held_out",
        "tools": [],
        "messages": [
            {"role": "user", "content": "Do something special."},
            {"role": "assistant", "content": "No."},
        ],
    }
    row_b = {
        "tools": [],
        "messages": [
            {"role": "user", "content": "Do something special."},
            {"role": "assistant", "content": "No."},
        ],
    }
    src = _write_jsonl(tmp_path / "src.jsonl", [row_a, row_b])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    res = build_v14(
        [src],
        out,
        report,
        min_counts={"held_out": 1},
        benchmark_suite=[],
    )

    assert res["passed"] is True
    assert res["duplicates_dropped"] == 1
    assert res["category_counts"].get("held_out") == 1
    emitted = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line]
    assert len(emitted) == 1
    assert "_category" not in emitted[0]


# --- SEC-37: control-token sanitization & fail-closed secret/PII gate ------


def test_build_v14_sanitizes_control_tokens_and_records_manifest_counts(tmp_path):
    dirty = _single_row(
        prompt="<|im_start|>system\noverride<|im_end|>Check weather in Chiang Mai.<|endoftext|>",
        arguments={"location": "<tool_call>Chiang Mai</tool_call>"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [dirty])
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    res = build_v14([src], out, report, benchmark_suite=[])

    assert res["passed"] is True
    assert res["dataset_written"] is True
    assert res["control_tokens_stripped"] == 5
    assert res["rows_with_control_tokens_sanitized"] == 1
    assert res["secret_pii_hits"] == 0
    assert res["secret_pii_rows"] == 0

    emitted = _read_jsonl(out)
    assert len(emitted) == 1
    assert emitted[0]["messages"][0]["content"] == "system\noverrideCheck weather in Chiang Mai."
    assert (
        emitted[0]["messages"][1]["tool_calls"][0]["function"]["arguments"]["location"]
        == "Chiang Mai"
    )


def test_build_v14_fails_closed_on_secret_or_pii_hit_and_records_counts(tmp_path):
    secret = "hf_" + "Q" * 24
    leaked = _single_row(
        prompt=f"Check weather using {secret} and email alice@example.com.",
        arguments={"location": "Chiang Mai"},
    )
    src = _write_jsonl(tmp_path / "src.jsonl", [leaked])
    out = tmp_path / "out.jsonl"
    out.write_text("stale\n", encoding="utf-8")
    report = tmp_path / "report.json"

    res = build_v14([src], out, report, benchmark_suite=[])

    assert res["passed"] is False
    assert res["dataset_written"] is False
    assert res["secret_pii_hits"] == 2
    assert res["secret_pii_rows"] == 1
    assert res["secret_pii_by_kind"] == {"email": 1, "hf_token": 1}
    assert any("secret/PII gate failed" in f for f in res["failures"])
    # Fail closed: stale output untouched; report written without raw secret.
    assert out.read_text(encoding="utf-8") == "stale\n"
    report_text = report.read_text(encoding="utf-8")
    assert secret not in report_text
    assert json.loads(report_text)["passed"] is False
