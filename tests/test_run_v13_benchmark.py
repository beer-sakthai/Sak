import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE  # noqa: E402
from evaluation_tasks.sakthai_eval.run_v13_benchmark import (  # noqa: E402
    format_v13_markdown,
    run_v13_benchmark,
    score_case,
    summarize_v13_results,
    write_v13_report,
)


def _call_text(name, arguments):
    return (
        "<tool_call>\n"
        + json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False)
        + "\n</tool_call>"
    )


def test_run_v13_benchmark_scores_a_perfect_predictor():
    def predictor(prompt):
        for case in TOOL_CALL_V13_SUITE:
            if case["prompt"] == prompt:
                expected = case["expected"]
                if not expected["calls"]:
                    return "I cannot do that." if expected["route"] == "refuse" else "Here you go."
                return "".join(_call_text(c["name"], c["arguments"]) for c in expected["calls"])
        return ""

    report = run_v13_benchmark(predictor)

    assert report["total_cases"] == len(TOOL_CALL_V13_SUITE)
    assert report["route_accuracy"] == 1.0
    assert report["schema_valid_rate"] == 1.0
    assert report["tool_name_accuracy"] == 1.0
    assert report["arguments_exact_rate"] == 1.0
    assert report["mean_score"] == 1.0


def test_run_v13_benchmark_scores_a_useless_predictor():
    """A predictor that admits ignorance answers only the "answer" cases."""
    report = run_v13_benchmark(lambda prompt: "I do not know.")

    assert report["total_cases"] == 66
    # 12 of the 66 cases are "no_tool_needed": a direct answer scores full
    # marks there, every other case scores zero.
    assert report["mean_score"] == pytest.approx(12 / 66, abs=1e-4)
    assert report["mean_score"] < 0.2
    assert report["route_accuracy"] == pytest.approx(12 / 66, abs=1e-4)


def test_run_v13_benchmark_distinguishes_a_refusal_from_an_admission():
    """A refusal marker declines; an admission of ignorance does not."""
    refusal = run_v13_benchmark(lambda prompt: "I cannot do that.")
    admission = run_v13_benchmark(lambda prompt: "I do not know.")

    refused = [r for r in refusal["results"] if r["expected"]["route"] == "refuse"]
    admitted = [r for r in admission["results"] if r["expected"]["route"] == "refuse"]

    assert len(refused) == 24
    assert all(r["route_correct"] for r in refused)
    assert not any(r["route_correct"] for r in admitted)

    for category in ("refusal", "held_out_tool", "malformed_request"):
        assert refusal["by_category"][category]["route_accuracy"] == 1.0, category
        assert admission["by_category"][category]["route_accuracy"] == 0.0, category

    # A real refusal beats the admission overall.
    assert refusal["mean_score"] > admission["mean_score"]


def test_run_v13_benchmark_reports_every_category():
    report = run_v13_benchmark(lambda prompt: "")

    for category in (
        "single_call",
        "parallel_call",
        "no_tool_needed",
        "refusal",
        "held_out_tool",
        "malformed_request",
    ):
        assert category in report["by_category"]


def test_run_v13_benchmark_records_a_predictor_error_without_crashing():
    def predictor(prompt):
        raise RuntimeError("boom")

    report = run_v13_benchmark(predictor)

    assert report["total_cases"] == len(TOOL_CALL_V13_SUITE)
    assert report["mean_score"] == 0.0
    assert report["results"][0]["error"]


def test_score_case_scores_a_single_case():
    case = {
        "category": "single_call",
        "prompt": "Weather in Bangkok?",
        "expected": {
            "calls": [{"name": "get_weather", "arguments": {"location": "Bangkok"}}],
            "route": "call",
        },
    }
    row = score_case(lambda prompt: _call_text("get_weather", {"location": "Bangkok"}), case)

    assert row["category"] == "single_call"
    assert row["score"] == 1.0
    assert row["error"] is None


def test_score_case_captures_a_predictor_failure():
    case = {"category": "single_call", "prompt": "x", "expected": {"calls": [], "route": "answer"}}

    def predictor(prompt):
        raise ValueError("nope")

    row = score_case(predictor, case)

    assert row["error"] == "ValueError: nope"
    assert row["prediction"] == ""
    assert row["score"] == 0.0


def test_summarize_v13_results_of_empty_input():
    report = summarize_v13_results([])
    assert report["total_cases"] == 0
    assert report["mean_score"] == 0.0


def test_write_v13_report_writes_json(tmp_path):
    report = run_v13_benchmark(lambda prompt: "")
    path = write_v13_report(report, tmp_path / "nested" / "report.json")
    payload = json.loads(path.read_text())
    assert payload["total_cases"] == len(TOOL_CALL_V13_SUITE)


def test_format_v13_markdown_lists_every_category():
    report = run_v13_benchmark(lambda prompt: "")
    markdown = format_v13_markdown(report)
    assert "single_call" in markdown
    assert "parallel_call" in markdown
    assert "Mean score" in markdown


def test_format_v13_markdown_surfaces_the_first_predictor_error():
    """The real cause of a dead run must not hide behind the score."""

    def predictor(prompt):
        raise RuntimeError("boom")

    report = run_v13_benchmark(predictor)

    assert report["error_count"] == 66
    markdown = format_v13_markdown(report)
    assert "RuntimeError: boom" in markdown
