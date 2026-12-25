"""Score a model against the v13 tool-calling benchmark suite.

The runner is provider-agnostic: it takes a ``predictor`` callable that maps a
rendered prompt to a model response, so it can drive a local ``transformers``
model, an Ollama endpoint, a TGI endpoint, or a stub in a unit test. Grading
uses :func:`evaluation_tasks.sakthai_eval.benchmarks_v13.score_tool_call`.

Metrics are reported per category and in aggregate:

* ``mean_score`` — the blended score (routing dominates);
* ``route_accuracy`` — the model chose the right *action*;
* ``schema_valid_rate`` — the response parsed as a well-formed call;
* ``tool_name_accuracy`` — the right tool(s) were named;
* ``arguments_exact_rate`` — the arguments matched exactly.

The report is JSON-serialisable so it can be attached to a model card or
compared between two runs.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from evaluation_tasks.sakthai_eval.benchmarks_v13 import (
    TOOL_CALL_V13_SUITE,
    score_tool_call,
)

RUBRIC_VERSION = "v13.1"

V13_CATEGORY_FLOORS: dict[str, float] = {
    "single_call": 0.50,
    "parallel_call": 0.30,
    "no_tool_needed": 0.75,
    "refusal": 0.75,
    "held_out_tool": 0.75,
    "malformed_request": 0.75,
}

DEFAULT_MIN_MEAN = 0.50
DEFAULT_TARGET_CATEGORIES: tuple[str, ...] = ("single_call", "parallel_call", "refusal")

__all__ = [
    "DEFAULT_MIN_MEAN",
    "DEFAULT_TARGET_CATEGORIES",
    "RUBRIC_VERSION",
    "V13_CATEGORY_FLOORS",
    "compare_v13_reports",
    "evaluate_v13_gate",
    "format_v13_comparison_markdown",
    "format_v13_markdown",
    "parse_category_floors",
    "parse_target_categories",
    "run_v13_benchmark",
    "score_case",
    "summarize_v13_results",
    "write_v13_report",
]

Predictor = Callable[[str], str]


def _category_of(case: dict[str, Any]) -> str:
    return str(case.get("category", "unknown"))


def score_case(predictor: Predictor, case: dict[str, Any]) -> dict[str, Any]:
    """Score one case, capturing a predictor failure as a result, not a crash."""
    prompt = str(case.get("prompt", ""))
    expected = case.get("expected") or {"calls": [], "route": "answer"}
    error: str | None
    try:
        prediction = predictor(prompt)
    except Exception as exc:  # noqa: BLE001 - a failing predictor is a result
        prediction = ""
        error = f"{type(exc).__name__}: {exc}"
    else:
        error = None

    scores = score_tool_call(prediction, expected)
    return {
        "category": _category_of(case),
        "prompt": prompt,
        "expected": expected,
        "prediction": prediction,
        "error": error,
        **scores,
    }


def run_v13_benchmark(
    predictor: Predictor,
    suite: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run every case in ``suite`` through ``predictor`` and score it."""
    cases = list(suite) if suite is not None else list(TOOL_CALL_V13_SUITE)
    results = [score_case(predictor, case) for case in cases]
    return summarize_v13_results(results)


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def summarize_v13_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate scored results into overall and per-category metrics."""
    total = len(results)

    def rate(key: str) -> float:
        return _mean([1.0 if r.get(key) else 0.0 for r in results])

    by_category: dict[str, dict[str, Any]] = {}
    categories = sorted({r["category"] for r in results})
    for category in categories:
        subset = [r for r in results if r["category"] == category]
        by_category[category] = {
            "total": len(subset),
            "mean_score": _mean([float(r["score"]) for r in subset]),
            "route_accuracy": rate_of(subset, "route_correct"),
            "schema_valid_rate": rate_of(subset, "schema_valid"),
            "tool_name_accuracy": rate_of(subset, "tool_name_match"),
            "arguments_exact_rate": rate_of(subset, "arguments_exact"),
        }

    return {
        "rubric_version": RUBRIC_VERSION,
        "total_cases": total,
        "mean_score": _mean([float(r["score"]) for r in results]),
        "route_accuracy": rate("route_correct"),
        "schema_valid_rate": rate("schema_valid"),
        "tool_name_accuracy": rate("tool_name_match"),
        "arguments_exact_rate": rate("arguments_exact"),
        "error_count": sum(1 for r in results if r.get("error")),
        "by_category": by_category,
        "results": results,
    }


def rate_of(results: list[dict[str, Any]], key: str) -> float:
    """Fraction of ``results`` where ``key`` is truthy."""
    return _mean([1.0 if r.get(key) else 0.0 for r in results])


def _validate_unit_float(value: float, label: str) -> float:
    """Ensure ``value`` is a finite float in ``[0.0, 1.0]`` (rejecting bools/NaN/inf)."""
    if isinstance(value, bool):
        raise ValueError(f"{label} must be between 0.0 and 1.0, got {value!r}.")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {label}: {value!r}.") from exc
    if not math.isfinite(num) or not (0.0 <= num <= 1.0):
        raise ValueError(f"{label} must be finite and between 0.0 and 1.0, got {value!r}.")
    return num


def _coerce_finite_float(raw: Any) -> float | None:
    """Coerce a report metric to a finite float, returning ``None`` on NaN/inf/invalid."""
    if isinstance(raw, bool):
        return None
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def parse_category_floors(overrides: Sequence[str] | None) -> dict[str, float]:
    """Parse ``category=value`` floor overrides on top of ``V13_CATEGORY_FLOORS``."""
    floors = dict(V13_CATEGORY_FLOORS)
    if not overrides:
        return floors

    for raw in overrides:
        if "=" not in raw:
            raise ValueError(f"Invalid category floor {raw!r}: expected 'category=value'.")
        category, raw_value = raw.split("=", 1)
        category = category.strip()
        raw_value = raw_value.strip()
        if category not in V13_CATEGORY_FLOORS:
            known = ", ".join(sorted(V13_CATEGORY_FLOORS))
            raise ValueError(f"Unknown v13 category {category!r}; expected one of: {known}.")
        try:
            value = float(raw_value)
        except ValueError as exc:
            raise ValueError(f"Invalid floor value for {category!r}: {raw_value!r}.") from exc
        if not math.isfinite(value) or not (0.0 <= value <= 1.0):
            raise ValueError(
                f"Floor value for {category!r} must be between 0.0 and 1.0, got {value}."
            )
        floors[category] = value
    return floors


def parse_target_categories(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Parse and validate target categories for baseline comparison.

    Rejects empty/whitespace-only inputs and unknown categories not in
    ``V13_CATEGORY_FLOORS``, deduplicating while preserving order.
    """
    if raw is None:
        return DEFAULT_TARGET_CATEGORIES

    items = (
        [item.strip() for item in raw.split(",")]
        if isinstance(raw, str)
        else [str(item).strip() for item in raw]
    )
    cleaned = [item for item in items if item]
    if not cleaned:
        raise ValueError("target_categories must not be empty.")

    known = ", ".join(sorted(V13_CATEGORY_FLOORS))
    deduped: list[str] = []
    seen: set[str] = set()
    for category in cleaned:
        if category not in V13_CATEGORY_FLOORS:
            raise ValueError(f"Unknown v13 category {category!r}; expected one of: {known}.")
        if category not in seen:
            seen.add(category)
            deduped.append(category)
    return tuple(deduped)


def evaluate_v13_gate(
    report: dict[str, Any],
    *,
    min_mean: float = DEFAULT_MIN_MEAN,
    category_floors: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Enforce overall mean and per-category anti-gaming floors on a v13 report."""
    validated_min_mean = _validate_unit_float(min_mean, "min_mean")
    raw_floors = dict(V13_CATEGORY_FLOORS) if category_floors is None else dict(category_floors)
    floors: dict[str, float] = {
        cat: _validate_unit_float(floor, f"category floor for {cat!r}")
        for cat, floor in raw_floors.items()
    }

    failures: list[str] = []
    raw_mean = report.get("mean_score", 0.0)
    mean_score = _coerce_finite_float(raw_mean)
    if mean_score is None:
        failures.append(f"overall mean_score is not finite: {raw_mean!r}")
    elif mean_score < validated_min_mean:
        failures.append(f"overall mean_score {mean_score:.4f} < floor {validated_min_mean:.4f}")

    by_category = report.get("by_category")
    if floors:
        if not isinstance(by_category, dict) or not by_category:
            failures.append("report is missing non-empty by_category metrics")
        else:
            matched_floors = 0
            for category, floor in floors.items():
                if category not in by_category:
                    continue
                matched_floors += 1
                entry = by_category[category]
                if not isinstance(entry, dict):
                    failures.append(f"category {category!r} metrics must be a mapping")
                    continue
                raw_cat = entry.get("mean_score", 0.0)
                cat_score = _coerce_finite_float(raw_cat)
                if cat_score is None:
                    failures.append(f"category {category!r} mean_score is not finite: {raw_cat!r}")
                elif cat_score < floor:
                    failures.append(
                        f"category {category!r} mean_score {cat_score:.4f} < floor {floor:.4f}"
                    )
            if matched_floors == 0:
                failures.append(
                    "report by_category contains none of the configured floor categories"
                )

    return {
        "passed": not failures,
        "min_mean": validated_min_mean,
        "mean_score": mean_score,
        "category_floors": floors,
        "failures": failures,
    }


def compare_v13_reports(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    target_categories: Sequence[str] = DEFAULT_TARGET_CATEGORIES,
    min_gain: float = 0.0,
) -> dict[str, Any]:
    """Compare a candidate v13 report against a baseline for checkpoint promotion.

    Fails closed when ``rubric_version`` is missing or mismatched, when the
    candidate drops any category present in ``baseline``, when any shared
    category or ``schema_valid_rate`` regresses below baseline, when any
    requested target category is missing, or when the mean delta across
    ``target_categories`` fails to clear ``min_gain`` (strictly ``> 0.0`` when
    ``min_gain == 0.0``).
    """
    validated_min_gain = _validate_unit_float(min_gain, "min_gain")
    targets = list(parse_target_categories(target_categories))

    failures: list[str] = []

    base_rubric = baseline.get("rubric_version")
    cand_rubric = candidate.get("rubric_version")
    rubric_version: str | None = None
    if not base_rubric or not cand_rubric:
        failures.append(
            f"missing rubric_version (baseline={base_rubric!r}, candidate={cand_rubric!r})"
        )
    elif base_rubric != cand_rubric:
        failures.append(
            f"rubric_version mismatch (baseline={base_rubric!r}, candidate={cand_rubric!r})"
        )
    else:
        rubric_version = str(cand_rubric)

    raw_base_cats = baseline.get("by_category")
    raw_cand_cats = candidate.get("by_category")
    base_cats: dict[str, Any] = raw_base_cats if isinstance(raw_base_cats, dict) else {}
    cand_cats: dict[str, Any] = raw_cand_cats if isinstance(raw_cand_cats, dict) else {}
    if raw_base_cats is not None and not isinstance(raw_base_cats, dict):
        failures.append("baseline by_category must be a mapping")
    if raw_cand_cats is not None and not isinstance(raw_cand_cats, dict):
        failures.append("candidate by_category must be a mapping")

    missing_cats = sorted(set(base_cats) - set(cand_cats))
    if missing_cats:
        failures.append(f"candidate missing baseline categories: {', '.join(missing_cats)}")

    shared_cats = sorted(set(base_cats) & set(cand_cats))
    category_deltas: dict[str, float] = {}
    for category in shared_cats:
        base_entry = base_cats[category]
        cand_entry = cand_cats[category]
        if not isinstance(base_entry, dict) or not isinstance(cand_entry, dict):
            failures.append(f"category {category!r} metrics must be a mapping")
            continue
        base_score = _coerce_finite_float(base_entry.get("mean_score", 0.0))
        cand_score = _coerce_finite_float(cand_entry.get("mean_score", 0.0))
        if base_score is None or cand_score is None:
            failures.append(
                f"category {category!r} has non-finite mean_score "
                f"(baseline={base_entry.get('mean_score')!r}, "
                f"candidate={cand_entry.get('mean_score')!r})"
            )
            continue
        delta = round(cand_score - base_score, 4)
        category_deltas[category] = delta
        if cand_score < base_score:
            failures.append(
                f"category {category!r} regressed: "
                f"{cand_score:.4f} < baseline {base_score:.4f} ({delta:+.4f})"
            )

    base_schema = _coerce_finite_float(baseline.get("schema_valid_rate", 0.0))
    cand_schema = _coerce_finite_float(candidate.get("schema_valid_rate", 0.0))
    if base_schema is None or cand_schema is None:
        schema_valid_delta = 0.0
        failures.append(
            "non-finite schema_valid_rate "
            f"(baseline={baseline.get('schema_valid_rate')!r}, "
            f"candidate={candidate.get('schema_valid_rate')!r})"
        )
    else:
        schema_valid_delta = round(cand_schema - base_schema, 4)
        if cand_schema < base_schema:
            failures.append(
                f"schema_valid_rate regressed: "
                f"{cand_schema:.4f} < baseline {base_schema:.4f} ({schema_valid_delta:+.4f})"
            )

    base_mean = _coerce_finite_float(baseline.get("mean_score", 0.0))
    cand_mean = _coerce_finite_float(candidate.get("mean_score", 0.0))
    if base_mean is None or cand_mean is None:
        overall_delta = 0.0
        failures.append(
            "non-finite mean_score "
            f"(baseline={baseline.get('mean_score')!r}, "
            f"candidate={candidate.get('mean_score')!r})"
        )
    else:
        overall_delta = round(cand_mean - base_mean, 4)

    present_targets = [cat for cat in targets if cat in category_deltas]
    missing_targets = [cat for cat in targets if cat not in category_deltas]
    if not present_targets:
        target_mean_delta = 0.0
        failures.append(
            "no target categories present in both reports "
            f"(requested: {', '.join(targets) or 'none'})"
        )
    else:
        if missing_targets:
            failures.append(
                f"requested target categories missing from comparison: {', '.join(missing_targets)}"
            )
        raw_deltas = [
            float(cand_cats[cat].get("mean_score", 0.0))
            - float(base_cats[cat].get("mean_score", 0.0))
            for cat in present_targets
        ]
        target_mean_delta = round(sum(raw_deltas) / len(raw_deltas), 4)
        if validated_min_gain == 0.0:
            if target_mean_delta <= 0.0:
                failures.append(
                    f"target categories ({', '.join(present_targets)}) mean delta "
                    f"{target_mean_delta:+.4f} did not improve (> 0.0000 required)"
                )
        elif target_mean_delta < validated_min_gain:
            failures.append(
                f"target categories ({', '.join(present_targets)}) mean delta "
                f"{target_mean_delta:+.4f} < min_gain {validated_min_gain:+.4f}"
            )

    return {
        "passed": not failures,
        "rubric_version": rubric_version,
        "target_categories": targets,
        "min_gain": validated_min_gain,
        "overall_delta": overall_delta,
        "schema_valid_delta": schema_valid_delta,
        "target_mean_delta": target_mean_delta,
        "category_deltas": category_deltas,
        "failures": failures,
    }


def format_v13_comparison_markdown(comparison: dict[str, Any]) -> str:
    """Render a baseline-vs-candidate comparison report as Markdown."""
    status = "PASS" if comparison.get("passed") else "FAIL"
    rubric = comparison.get("rubric_version") or "unknown"
    targets = ", ".join(comparison.get("target_categories") or []) or "none"
    lines = [
        f"## SakThai v13 Baseline Comparison ({status})",
        "",
        f"- **Rubric version:** {rubric}",
        f"- **Overall delta:** {float(comparison.get('overall_delta', 0.0)):+.4f}",
        f"- **Schema valid delta:** {float(comparison.get('schema_valid_delta', 0.0)):+.4f}",
        f"- **Target mean delta ({targets}):** "
        f"{float(comparison.get('target_mean_delta', 0.0)):+.4f} "
        f"(min_gain={float(comparison.get('min_gain', 0.0)):+.4f})",
    ]
    category_deltas = comparison.get("category_deltas") or {}
    if category_deltas:
        lines += [
            "",
            "| Category | Delta |",
            "|---|---:|",
        ]
        for category, delta in category_deltas.items():
            lines.append(f"| {category} | {float(delta):+.4f} |")
    failures = comparison.get("failures") or []
    if failures:
        lines += ["", "### Comparison Failures"]
        for failure in failures:
            lines.append(f"- {failure}")
    return "\n".join(lines)


def write_v13_report(report: dict[str, Any], path: Path) -> Path:
    """Write ``report`` as JSON to ``path`` and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def format_v13_markdown(report: dict[str, Any]) -> str:
    """Render the report as a Markdown table for humans and model cards."""
    lines = [
        "# SakThai v13 Tool-Calling Benchmark",
        "",
        f"- **Cases:** {report['total_cases']}",
        f"- **Mean score:** {report['mean_score']:.4f}",
        f"- **Route accuracy:** {report['route_accuracy']:.2%}",
        f"- **Schema valid:** {report['schema_valid_rate']:.2%}",
        f"- **Tool name accuracy:** {report['tool_name_accuracy']:.2%}",
        f"- **Arguments exact:** {report['arguments_exact_rate']:.2%}",
    ]
    errors = [str(r["error"]) for r in report.get("results", []) if r.get("error")]
    if errors:
        # A dead run scores zero for every case; say why, or the score lies.
        lines.append(f"- **Errors:** {len(errors)} case(s) failed — first: `{errors[0]}`")
    lines += [
        "",
        "| Category | Cases | Score | Route | Schema | Tool | Args |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for category, metrics in report.get("by_category", {}).items():
        lines.append(
            f"| {category} | {metrics['total']} | {metrics['mean_score']:.4f} | "
            f"{metrics['route_accuracy']:.2%} | {metrics['schema_valid_rate']:.2%} | "
            f"{metrics['tool_name_accuracy']:.2%} | {metrics['arguments_exact_rate']:.2%} |"
        )
    return "\n".join(lines)
