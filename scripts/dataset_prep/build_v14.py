"""Build the ``sakthai-combined-v14`` dataset with hard dedupe and leakage gates.

``build_v13.py`` stays untouched for v13 reproducibility. ``build_v14.py``
reuses its normalization, repair, quality-report, category-inference, and
benchmark-leakage helpers and adds two hard gates required for v14:

* **Deterministic exact-row deduplication** using the canonical JSON key
  ``json.dumps(row, sort_keys=True, ensure_ascii=False)``, preserving
  first-seen order and recording ``duplicates_dropped`` and
  ``duplicate_groups`` in the build manifest.
* **Default-on benchmark target-leakage filtering** (with a post-filter
  fail-closed verification that zero residual target overlaps remain), plus
  ``--fail-on-raw-target-overlap`` strict mode to reject raw overlaps before
  filtering.
* **Fail-closed prompt-leakage and min-counts gates**: when any gate fails,
  the report is written for inspection but ``out`` is left untouched.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

# Scripts need sys.path: this file must run as a standalone script as well as
# an importable module (AGENTS.md convention).
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.dataset_prep.build_v13 import (  # noqa: E402
    _drop_undeclared_calls,
    _strip_placeholder_tools,
    check_benchmark_leakage,
    check_benchmark_target_leakage,
    infer_category,
    load_jsonl,
    quality_report,
)
from scripts.dataset_prep.normalize import (  # noqa: E402
    normalize_rows,
    sanitize_row_control_tokens,
    scan_row_secrets_and_pii,
)

__all__ = [
    "build_v14",
    "check_benchmark_leakage",
    "check_benchmark_target_leakage",
    "deduplicate_rows",
    "filter_target_overlaps",
    "infer_category",
    "load_jsonl",
    "main",
    "quality_report",
]


def _canonical_row_key(row: dict[str, Any], ignore_keys: frozenset[str] = frozenset()) -> str:
    """Return the deterministic canonical JSON key for exact-row dedupe."""
    payload = {k: v for k, v in row.items() if k not in ignore_keys} if ignore_keys else row
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _validate_min_counts(min_counts: Any) -> dict[str, int]:
    """Validate that ``min_counts`` is a mapping of category -> non-negative int."""
    if min_counts is None:
        return {}
    if not isinstance(min_counts, dict):
        raise ValueError(
            f"min_counts must be a JSON object mapping category to int, got {type(min_counts).__name__}."
        )
    validated: dict[str, int] = {}
    for key, value in min_counts.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"min_counts keys must be non-empty strings, got {key!r}.")
        normalized_key = key.strip()
        if normalized_key in validated:
            raise ValueError(
                f"min_counts has duplicate category {normalized_key!r} after stripping whitespace."
            )
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"min_counts[{key!r}] must be a non-negative integer, got {value!r}.")
        validated[normalized_key] = value
    return validated


def deduplicate_rows(
    rows: Iterable[dict[str, Any]],
    *,
    ignore_keys: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], int, int]:
    """Deterministically drop exact duplicate rows, preserving first-seen order.

    Returns ``(unique_rows, duplicates_dropped, duplicate_groups)`` where
    ``duplicate_groups`` is the count of distinct canonical keys that appeared
    more than once.
    """
    ignored = frozenset(ignore_keys)
    unique: list[dict[str, Any]] = []
    key_counts: Counter[str] = Counter()
    total = 0

    for row in rows:
        total += 1
        key = _canonical_row_key(row, ignored)
        key_counts[key] += 1
        if key_counts[key] == 1:
            unique.append(row)

    duplicates_dropped = total - len(unique)
    duplicate_groups = sum(1 for count in key_counts.values() if count > 1)
    return unique, duplicates_dropped, duplicate_groups


def filter_target_overlaps(
    rows: Iterable[dict[str, Any]],
    suite: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Drop rows whose index appears in ``check_benchmark_target_leakage``.

    Returns ``(filtered_rows, raw_hits, target_overlaps_dropped)``.
    """
    row_list = list(rows)
    suite_list = list(suite)
    raw_hits = check_benchmark_target_leakage(row_list, suite_list)
    overlap_indices = {int(hit["row"]) for hit in raw_hits}
    filtered = [row for idx, row in enumerate(row_list) if idx not in overlap_indices]
    return filtered, raw_hits, len(overlap_indices)


def build_v14(
    sources: Sequence[Path],
    out: Path,
    report: Path,
    *,
    min_counts: dict[str, int] | None = None,
    strict_source: bool = False,
    benchmark_suite: Iterable[dict[str, Any]] | None = None,
    fail_on_raw_target_overlap: bool = False,
) -> dict[str, Any]:
    """Build the v14 dataset with dedupe, target-leakage filtering, and hard gates.

    When any gate fails, ``report`` is written with ``passed: False`` and
    detailed ``failures``, while ``out`` is left untouched (fail-closed).
    """
    effective_min_counts = _validate_min_counts(min_counts)

    raw: list[dict[str, Any]] = []
    for source in sources:
        raw.extend(load_jsonl(source))

    source_report = quality_report(raw)

    # Repair pipeline reused from build_v13.
    placeholder_tools_dropped = 0
    placeholder_rows_dropped = 0
    repaired: list[dict[str, Any]] = []
    for row in raw:
        new_row, removed = _strip_placeholder_tools(row)
        placeholder_tools_dropped += removed
        if new_row is None:
            placeholder_rows_dropped += 1
            continue
        repaired.append(new_row)

    undeclared_calls_dropped = 0
    rows_with_undeclared_calls = 0
    rows_dropped_by_undeclared_calls = 0
    kept: list[dict[str, Any]] = []
    for row in repaired:
        new_row, removed = _drop_undeclared_calls(row)
        if removed:
            undeclared_calls_dropped += removed
            rows_with_undeclared_calls += 1
        if new_row is None:
            rows_dropped_by_undeclared_calls += 1
            continue
        kept.append(new_row)

    # Normalize while keeping internal _category until infer_category runs
    # (matching build_v13), but ignore _category in the canonical dedupe key.
    normalized = normalize_rows(kept)

    # SEC-37: strip Qwen/ChatML control tokens from untrusted text before dedupe.
    control_tokens_stripped = 0
    rows_with_control_tokens_sanitized = 0
    sanitized: list[dict[str, Any]] = []
    for row in normalized:
        cleaned_row, stripped = sanitize_row_control_tokens(row)
        if stripped:
            control_tokens_stripped += stripped
            rows_with_control_tokens_sanitized += 1
        sanitized.append(cleaned_row)

    # Deterministic exact-row deduplication preserving first-seen order.
    deduped, duplicates_dropped, duplicate_groups = deduplicate_rows(
        sanitized, ignore_keys=("_category",)
    )

    # Benchmark target-leakage filtering & fail-closed checks.
    suite_list = list(benchmark_suite) if benchmark_suite is not None else None
    raw_target_overlaps = 0
    target_overlaps_dropped = 0
    post_target_hits: list[dict[str, Any]] = []
    extra_failures: list[str] = []

    if suite_list is not None:
        if fail_on_raw_target_overlap:
            raw_hits = check_benchmark_target_leakage(deduped, suite_list)
            raw_target_overlaps = len(raw_hits)
            final_with_category = deduped
            post_target_hits = raw_hits
            if raw_hits:
                affected_rows = len({int(hit["row"]) for hit in raw_hits})
                extra_failures.append(
                    "raw benchmark target overlap: "
                    f"{len(raw_hits)} overlap(s) across {affected_rows} row(s) "
                    "(--fail-on-raw-target-overlap)"
                )
        else:
            final_with_category, raw_hits, target_overlaps_dropped = filter_target_overlaps(
                deduped, suite_list
            )
            raw_target_overlaps = len(raw_hits)
            # Re-run target-leakage check post-filter and fail closed on any residual.
            post_target_hits = check_benchmark_target_leakage(final_with_category, suite_list)
            if post_target_hits:
                extra_failures.append(
                    "residual benchmark target leakage: "
                    f"{len(post_target_hits)} overlap(s) remained after filtering"
                )
    else:
        final_with_category = deduped

    category_counts = dict(Counter(infer_category(row) for row in final_with_category))
    final_rows = [{k: v for k, v in row.items() if k != "_category"} for row in final_with_category]

    result = quality_report(final_rows)

    result["version"] = "v14"
    result["source_rows"] = len(raw)
    result["source_defects"] = {
        key: source_report[key]
        for key in (
            "flat_tool_rows",
            "string_arg_calls",
            "placeholder_rows",
            "prose_call_rows",
            "unknown_tool_calls",
            "missing_tool_rows",
            "non_string_content_rows",
        )
    }
    result["source_failures"] = source_report["failures"]
    result["placeholder_rows_dropped"] = placeholder_rows_dropped
    result["placeholder_tools_dropped"] = placeholder_tools_dropped
    result["rows_with_undeclared_calls_dropped"] = rows_with_undeclared_calls
    result["undeclared_calls_dropped"] = undeclared_calls_dropped
    result["rows_dropped_by_undeclared_calls"] = rows_dropped_by_undeclared_calls
    result["control_tokens_stripped"] = control_tokens_stripped
    result["rows_with_control_tokens_sanitized"] = rows_with_control_tokens_sanitized
    result["rows_before_dedupe"] = len(normalized)
    result["duplicates_dropped"] = duplicates_dropped
    result["duplicate_groups"] = duplicate_groups
    result["rows_after_dedupe"] = len(deduped)
    result["raw_target_overlaps"] = raw_target_overlaps
    result["target_overlaps_dropped"] = target_overlaps_dropped
    result["category_counts"] = category_counts
    result["min_counts"] = effective_min_counts
    result["strict_source"] = strict_source
    result["fail_on_raw_target_overlap"] = fail_on_raw_target_overlap

    # SEC-37: fail closed on any secret or PII detected in emitted rows.
    secret_pii_findings: list[dict[str, Any]] = []
    secret_pii_by_kind: Counter[str] = Counter()
    secret_pii_rows = 0
    for idx, row in enumerate(final_rows):
        row_hits = scan_row_secrets_and_pii(row)
        if row_hits:
            secret_pii_rows += 1
            for hit in row_hits:
                secret_pii_by_kind[hit["kind"]] += 1
                secret_pii_findings.append({"row": idx, "field": hit["field"], "kind": hit["kind"]})
    result["secret_pii_hits"] = len(secret_pii_findings)
    result["secret_pii_rows"] = secret_pii_rows
    result["secret_pii_by_kind"] = dict(sorted(secret_pii_by_kind.items()))
    result["secret_pii_findings"] = secret_pii_findings[:50]
    if secret_pii_findings:
        kind_summary = ", ".join(f"{k}={v}" for k, v in sorted(secret_pii_by_kind.items()))
        result["passed"] = False
        result["failures"] = result["failures"] + [
            f"secret/PII gate failed: {len(secret_pii_findings)} hit(s) across "
            f"{secret_pii_rows} row(s) ({kind_summary})"
        ]

    if not final_rows:
        result["passed"] = False
        result["failures"] = result["failures"] + ["no rows remain after filtering"]

    if extra_failures:
        result["passed"] = False
        result["failures"] = result["failures"] + extra_failures

    if suite_list is not None:
        leaks = check_benchmark_leakage(final_rows, suite_list)
        result["benchmark_leaks"] = len(leaks)
        result["leaked_prompts"] = leaks
        result["benchmark_target_leaks"] = len(post_target_hits)
        result["leaked_targets"] = post_target_hits
        result["benchmark_holdout"] = "prompt+target"
        if leaks:
            result["passed"] = False
            result["failures"] = result["failures"] + [
                f"benchmark leak: {len(leaks)} benchmark prompts also appear in the training set"
            ]

    # Enforce per-category min_counts gate on the final emitted rows.
    shortfalls: dict[str, dict[str, int]] = {}
    for category, minimum in effective_min_counts.items():
        actual = category_counts.get(category, 0)
        if actual < minimum:
            shortfalls[category] = {"actual": actual, "required": minimum}
    result["min_counts_shortfalls"] = shortfalls
    if shortfalls:
        result["passed"] = False
        details = ", ".join(
            f"{cat}={info['actual']}<{info['required']}" for cat, info in sorted(shortfalls.items())
        )
        result["failures"] = result["failures"] + [f"min_counts gate failed: {details}"]

    # Fail closed on defective source if requested.
    if strict_source and source_report["failures"]:
        result["passed"] = False
        result["failures"] = result["failures"] + [
            f"source dataset carries defects: {item}" for item in source_report["failures"]
        ]

    # Fail-closed output write: only write dataset when every gate passes.
    result["dataset_written"] = bool(result["passed"])
    if result["passed"]:
        out.parent.mkdir(parents=True, exist_ok=True)
        content = "\n".join(json.dumps(row, ensure_ascii=False) for row in final_rows)
        out.write_text((content + "\n") if content else "", encoding="utf-8")

    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build sakthai-combined-v14 rows.")
    parser.add_argument("--sources", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument(
        "--min-counts",
        type=json.loads,
        default=None,
        help="JSON object of minimum post-filter row counts per category, e.g. '{\"single\": 10}'.",
    )
    parser.add_argument(
        "--strict-source",
        action="store_true",
        help="fail closed when the source dataset carries defects, even if repaired",
    )
    parser.add_argument(
        "--benchmark-suite",
        type=Path,
        nargs="?",
        const=Path("-"),
        default=Path("-"),
        help=(
            "benchmark suite to check for prompt and target leakage. "
            "Defaults to the shipped 66-case suite; pass a JSON file path to "
            "use a custom suite."
        ),
    )
    parser.add_argument(
        "--fail-on-raw-target-overlap",
        action="store_true",
        help=(
            "fail closed before filtering if any raw target overlap with the "
            "benchmark suite is detected."
        ),
    )
    args = parser.parse_args(argv)

    try:
        validated_min_counts = _validate_min_counts(args.min_counts)
    except ValueError as exc:
        parser.error(str(exc))

    suite: list[dict[str, Any]] | None = None
    if args.benchmark_suite is not None:
        if str(args.benchmark_suite) == "-":
            if str(_REPO_ROOT) not in sys.path:
                sys.path.insert(0, str(_REPO_ROOT))
            from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE

            suite = list(TOOL_CALL_V13_SUITE)
            print(f"== Checking leakage against the shipped suite ({len(suite)} cases)")
        else:
            cases = json.loads(args.benchmark_suite.read_text(encoding="utf-8"))
            suite = list(cases)
            print(f"== Checking leakage against {args.benchmark_suite} ({len(suite)} cases)")

    result = build_v14(
        args.sources,
        args.out,
        args.report,
        min_counts=validated_min_counts,
        strict_source=args.strict_source,
        benchmark_suite=suite,
        fail_on_raw_target_overlap=args.fail_on_raw_target_overlap,
    )
    if not result["passed"]:
        print(
            "v14 quality gate failed:\n  - " + "\n  - ".join(result["failures"]),
            file=sys.stderr,
        )
        return 1

    print(f"v14 dataset written: {args.out}")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key not in {"failures", "min_counts"}},
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
