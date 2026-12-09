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
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from evaluation_tasks.sakthai_eval.benchmarks_v13 import (
    TOOL_CALL_V13_SUITE,
    score_tool_call,
)

__all__ = [
    "format_v13_markdown",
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
