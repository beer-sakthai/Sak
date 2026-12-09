import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from scripts.dataset_prep.build_v13 import (  # noqa: E402
    build_v13,
    check_benchmark_leakage,
)


def test_check_benchmark_leakage_detects_an_overlapping_prompt():
    suite = [{"prompt": "What's the weather in Bangkok?", "tools": [], "expected": {}}]
    rows = [{"messages": [{"role": "user", "content": "What's the weather in Bangkok?"}]}]
    leaks = check_benchmark_leakage(rows, suite)
    assert leaks


def test_check_benchmark_leakage_detects_a_punctuation_variant():
    """A leak must not hide behind a missing question mark."""
    suite = [{"prompt": "What is 2 + 2?", "tools": [], "expected": {}}]
    rows = [{"messages": [{"role": "user", "content": "What is 2 + 2"}]}]
    assert check_benchmark_leakage(rows, suite)


def test_check_benchmark_leakage_detects_a_case_variant():
    suite = [{"prompt": "What is the weather in Bangkok?", "tools": [], "expected": {}}]
    rows = [{"messages": [{"role": "user", "content": "what is the weather in bangkok"}]}]
    assert check_benchmark_leakage(rows, suite)


def test_check_benchmark_leakage_passes_for_disjoint_rows():
    suite = [{"prompt": "What's the weather in Bangkok?", "tools": [], "expected": {}}]
    rows = [{"messages": [{"role": "user", "content": "Write a todo file for today."}]}]
    assert check_benchmark_leakage(rows, suite) == []


def test_check_benchmark_leakage_ignores_empty_prompts():
    suite = [{"prompt": "", "tools": [], "expected": {}}]
    rows = [{"messages": [{"role": "user", "content": "anything"}]}]
    assert check_benchmark_leakage(rows, suite) == []


def test_build_v13_reports_leakage_in_the_report(tmp_path):
    src = tmp_path / "src.jsonl"
    clean = {
        "messages": [{"role": "user", "content": "Write a todo file."}],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Write content to a file.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            }
        ],
    }
    src.write_text(json.dumps(clean) + "\n")
    out = tmp_path / "out.jsonl"
    report = tmp_path / "report.json"

    result = build_v13(
        [src],
        out,
        report,
        min_counts={"single": 0, "parallel": 0, "held_out": 0},
        benchmark_suite=[{"prompt": "Write a todo file.", "tools": [], "expected": {}}],
    )

    assert result["benchmark_leaks"] == 1
    assert result["passed"] is False
    assert any("leak" in failure for failure in result["failures"])
