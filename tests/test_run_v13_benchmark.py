import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE  # noqa: E402
from evaluation_tasks.sakthai_eval.run_v13_benchmark import (  # noqa: E402
    DEFAULT_MIN_MEAN,
    DEFAULT_TARGET_CATEGORIES,
    RUBRIC_VERSION,
    V13_CATEGORY_FLOORS,
    compare_v13_reports,
    evaluate_v13_gate,
    format_v13_comparison_markdown,
    format_v13_markdown,
    parse_category_floors,
    parse_target_categories,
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


def _make_report(
    category_scores: dict[str, float],
    *,
    mean_score: float | None = None,
    schema_valid_rate: float = 1.0,
    rubric_version: str | None = RUBRIC_VERSION,
) -> dict:
    by_category = {
        cat: {
            "total": 10,
            "mean_score": score,
            "route_accuracy": score,
            "schema_valid_rate": schema_valid_rate,
            "tool_name_accuracy": score,
            "arguments_exact_rate": score,
        }
        for cat, score in category_scores.items()
    }
    computed_mean = (
        round(sum(category_scores.values()) / len(category_scores), 4)
        if category_scores and mean_score is None
        else float(mean_score or 0.0)
    )
    report: dict = {
        "total_cases": 10 * len(category_scores),
        "mean_score": computed_mean,
        "schema_valid_rate": schema_valid_rate,
        "by_category": by_category,
    }
    if rubric_version is not None:
        report["rubric_version"] = rubric_version
    return report


def test_summarize_v13_results_stamps_rubric_version():
    report = summarize_v13_results([])
    assert report["rubric_version"] == RUBRIC_VERSION == "v13.1"


def test_parse_category_floors_returns_defaults_and_applies_overrides():
    defaults = parse_category_floors(None)
    assert defaults == V13_CATEGORY_FLOORS
    assert defaults is not V13_CATEGORY_FLOORS

    overridden = parse_category_floors(["single_call=0.80", " parallel_call = 0.45 "])
    assert overridden["single_call"] == 0.80
    assert overridden["parallel_call"] == 0.45
    assert overridden["refusal"] == V13_CATEGORY_FLOORS["refusal"]
    assert V13_CATEGORY_FLOORS["single_call"] == 0.50


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ("single_call", "expected 'category=value'"),
        ("bogus_cat=0.5", "Unknown v13 category"),
        ("single_call=abc", "Invalid floor value"),
        ("single_call=-0.1", "between 0.0 and 1.0"),
        ("single_call=1.1", "between 0.0 and 1.0"),
        ("single_call=nan", "between 0.0 and 1.0"),
    ],
)
def test_parse_category_floors_rejects_invalid_inputs(override, match):
    with pytest.raises(ValueError, match=match):
        parse_category_floors([override])


def test_evaluate_v13_gate_rejects_dummy_never_calls_tools_predictor():
    """A predictor that always refuses scores 0.5455 overall but 0.0 on tool calls."""
    report = run_v13_benchmark(lambda prompt: "I cannot do that.")

    assert report["mean_score"] == pytest.approx(36 / 66, abs=1e-4)
    assert report["mean_score"] > DEFAULT_MIN_MEAN

    gate = evaluate_v13_gate(report)
    assert gate["passed"] is False
    assert any("single_call" in f for f in gate["failures"])
    assert any("parallel_call" in f for f in gate["failures"])


def test_evaluate_v13_gate_passes_when_mean_and_floors_met():
    report = _make_report(
        {
            "single_call": 0.60,
            "parallel_call": 0.40,
            "no_tool_needed": 0.90,
            "refusal": 0.90,
            "held_out_tool": 0.85,
            "malformed_request": 0.85,
        }
    )
    gate = evaluate_v13_gate(report)
    assert gate["passed"] is True
    assert gate["failures"] == []


def test_evaluate_v13_gate_fails_on_overall_mean_and_skips_absent_categories():
    report = _make_report({"single_call": 0.55}, mean_score=0.40)
    gate = evaluate_v13_gate(report, min_mean=0.50)
    assert gate["passed"] is False
    assert len(gate["failures"]) == 1
    assert "overall mean_score" in gate["failures"][0]


def test_compare_v13_reports_passes_on_non_regression_and_target_gain():
    baseline = _make_report(
        {
            "single_call": 0.50,
            "parallel_call": 0.30,
            "no_tool_needed": 0.80,
            "refusal": 0.80,
            "held_out_tool": 0.80,
            "malformed_request": 0.80,
        },
        schema_valid_rate=0.90,
    )
    candidate = _make_report(
        {
            "single_call": 0.65,
            "parallel_call": 0.45,
            "no_tool_needed": 0.80,
            "refusal": 0.80,
            "held_out_tool": 0.80,
            "malformed_request": 0.80,
        },
        schema_valid_rate=0.95,
    )
    comp = compare_v13_reports(baseline, candidate)
    assert comp["passed"] is True
    assert comp["rubric_version"] == RUBRIC_VERSION
    assert comp["target_categories"] == list(DEFAULT_TARGET_CATEGORIES)
    assert comp["target_mean_delta"] == pytest.approx(0.10, abs=1e-4)
    assert comp["schema_valid_delta"] == pytest.approx(0.05, abs=1e-4)
    assert comp["failures"] == []

    comp_min_gain = compare_v13_reports(baseline, candidate, min_gain=0.10)
    assert comp_min_gain["passed"] is True


def test_compare_v13_reports_fails_closed_on_missing_or_mismatched_rubric():
    base = _make_report({"single_call": 0.50}, rubric_version=None)
    cand = _make_report({"single_call": 0.80}, rubric_version=RUBRIC_VERSION)
    missing = compare_v13_reports(base, cand)
    assert missing["passed"] is False
    assert missing["rubric_version"] is None
    assert any("missing rubric_version" in f for f in missing["failures"])

    base_old = _make_report({"single_call": 0.50}, rubric_version="v13.0")
    mismatch = compare_v13_reports(base_old, cand)
    assert mismatch["passed"] is False
    assert mismatch["rubric_version"] is None
    assert any("rubric_version mismatch" in f for f in mismatch["failures"])


def test_compare_v13_reports_fails_on_category_or_schema_regression():
    base = _make_report(
        {"single_call": 0.50, "parallel_call": 0.30, "refusal": 0.90},
        schema_valid_rate=0.95,
    )
    cand = _make_report(
        {"single_call": 0.80, "parallel_call": 0.60, "refusal": 0.85},
        schema_valid_rate=0.90,
    )
    comp = compare_v13_reports(base, cand)
    assert comp["passed"] is False
    assert any("refusal" in f and "regressed" in f for f in comp["failures"])
    assert any("schema_valid_rate regressed" in f for f in comp["failures"])


def test_compare_v13_reports_fails_on_flat_targets_min_gain_and_empty_targets():
    base = _make_report({"single_call": 0.60, "parallel_call": 0.40, "refusal": 0.80})
    same = _make_report({"single_call": 0.60, "parallel_call": 0.40, "refusal": 0.80})
    flat = compare_v13_reports(base, same, min_gain=0.0)
    assert flat["passed"] is False
    assert any("did not improve" in f for f in flat["failures"])

    slight = _make_report({"single_call": 0.63, "parallel_call": 0.40, "refusal": 0.80})
    below_min = compare_v13_reports(base, slight, min_gain=0.05)
    assert below_min["passed"] is False
    assert any("min_gain" in f for f in below_min["failures"])

    no_targets = compare_v13_reports(base, slight, target_categories=("held_out_tool",))
    assert no_targets["passed"] is False
    assert any("no target categories present" in f for f in no_targets["failures"])


def test_format_v13_comparison_markdown_renders_pass_and_fail():
    base = _make_report({"single_call": 0.50, "parallel_call": 0.40, "refusal": 0.80})
    cand = _make_report({"single_call": 0.70, "parallel_call": 0.40, "refusal": 0.80})
    md_pass = format_v13_comparison_markdown(compare_v13_reports(base, cand))
    assert "PASS" in md_pass
    assert "single_call" in md_pass
    assert "Comparison Failures" not in md_pass

    md_fail = format_v13_comparison_markdown(compare_v13_reports(cand, base))
    assert "FAIL" in md_fail
    assert "Comparison Failures" in md_fail


def test_parse_target_categories_defaults_dedupes_and_rejects_invalid():
    assert parse_target_categories(None) == DEFAULT_TARGET_CATEGORIES
    assert parse_target_categories("single_call, refusal , single_call") == (
        "single_call",
        "refusal",
    )
    assert parse_target_categories(["parallel_call", "parallel_call", "refusal"]) == (
        "parallel_call",
        "refusal",
    )

    with pytest.raises(ValueError, match="must not be empty"):
        parse_target_categories(" , , ")
    with pytest.raises(ValueError, match="must not be empty"):
        parse_target_categories([])
    with pytest.raises(ValueError, match="Unknown v13 category"):
        parse_target_categories("single_call,typo_cat")


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), -0.1, 1.1, True])
def test_evaluate_v13_gate_rejects_invalid_min_mean_and_floors(bad_val):
    report = _make_report({"single_call": 0.90})
    with pytest.raises(ValueError, match="min_mean"):
        evaluate_v13_gate(report, min_mean=bad_val)
    with pytest.raises(ValueError, match="category floor"):
        evaluate_v13_gate(report, category_floors={"single_call": bad_val})


def test_evaluate_v13_gate_fails_closed_on_empty_or_malformed_by_category_and_nan_metrics():
    empty_cats = {"mean_score": 0.99, "by_category": {}}
    gate_empty = evaluate_v13_gate(empty_cats)
    assert gate_empty["passed"] is False
    assert any("by_category" in f for f in gate_empty["failures"])

    non_dict_entry = {"mean_score": 0.99, "by_category": {"single_call": "bad"}}
    gate_bad_entry = evaluate_v13_gate(non_dict_entry)
    assert gate_bad_entry["passed"] is False
    assert any("mapping" in f for f in gate_bad_entry["failures"])

    nan_report = {
        "mean_score": float("nan"),
        "by_category": {"single_call": {"mean_score": float("nan")}},
    }
    gate_nan = evaluate_v13_gate(nan_report)
    assert gate_nan["passed"] is False
    assert any("overall mean_score is not finite" in f for f in gate_nan["failures"])
    assert any("single_call" in f and "not finite" in f for f in gate_nan["failures"])


def test_evaluate_v13_gate_fails_closed_when_by_category_matches_no_configured_floors():
    unknown_only = {
        "mean_score": 0.99,
        "by_category": {"unknown_category": {"mean_score": 0.99}},
    }
    gate = evaluate_v13_gate(unknown_only)
    assert gate["passed"] is False
    assert any("none of the configured floor categories" in f for f in gate["failures"])

    # With explicitly empty floors, overall mean alone governs the gate.
    gate_no_floors = evaluate_v13_gate(unknown_only, category_floors={})
    assert gate_no_floors["passed"] is True


def test_compare_v13_reports_blocks_category_drop_evasion():
    """A candidate that omits a baseline category (e.g. refusal) must fail closed."""
    base = _make_report(
        {"single_call": 0.50, "parallel_call": 0.30, "refusal": 0.95},
        schema_valid_rate=0.90,
    )
    cand = _make_report(
        {"single_call": 0.90, "parallel_call": 0.80},
        schema_valid_rate=0.95,
    )
    comp = compare_v13_reports(base, cand, target_categories=("single_call", "parallel_call"))
    assert comp["passed"] is False
    assert any("missing baseline categories" in f and "refusal" in f for f in comp["failures"])


@pytest.mark.parametrize("bad_gain", [float("nan"), float("inf"), -0.1, 1.1, True])
def test_compare_v13_reports_rejects_invalid_min_gain(bad_gain):
    base = _make_report({"single_call": 0.50})
    cand = _make_report({"single_call": 0.80})
    with pytest.raises(ValueError, match="min_gain"):
        compare_v13_reports(base, cand, target_categories=("single_call",), min_gain=bad_gain)


def test_compare_v13_reports_fails_closed_on_partially_missing_targets_and_nan_metrics():
    base = _make_report({"single_call": 0.50})
    cand = _make_report({"single_call": 0.80})
    partial = compare_v13_reports(base, cand, target_categories=("single_call", "parallel_call"))
    assert partial["passed"] is False
    assert any(
        "requested target categories missing" in f and "parallel_call" in f
        for f in partial["failures"]
    )

    nan_cand = _make_report(
        {"single_call": float("nan")},
        mean_score=float("nan"),
        schema_valid_rate=float("nan"),
    )
    comp_nan = compare_v13_reports(base, nan_cand, target_categories=("single_call",))
    assert comp_nan["passed"] is False
    assert any("non-finite mean_score" in f for f in comp_nan["failures"])
    assert any("non-finite schema_valid_rate" in f for f in comp_nan["failures"])
