# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "torch==2.14.1",
#     "transformers==5.25.1",
#     "accelerate==1.15.0",
# ]
# ///
"""Score a SakThai model against the v13 tool-calling benchmark suite.

Runs the held-out suite in `evaluation_tasks/sakthai_eval/benchmarks_v13.py`
against a local model directory or a Hub repo id, and writes a JSON report.

Local (CPU works, slowly):
    uv run training/serving/eval_v13_suite.py --model /path/to/model

Re-score a stored run with the current rubric, no model and no torch needed:
    uv run training/serving/eval_v13_suite.py --rescore --out .eval_results/v13-suite.json

On HF Jobs (GPU):
    hf jobs uv run --flavor t4-small --secrets HF_TOKEN \
        training/serving/eval_v13_suite.py --model Nanthasit/sakthai-context-0.5b-merged-v3

Knobs via env:
    MODEL       default Nanthasit/sakthai-context-0.5b-merged-v3
    REVISION    Hub commit to load; default is a pinned commit for the default MODEL
    MAX_NEW_TOKENS  default 192
    OUT         default .eval_results/v13-suite.json
    DTYPE       CPU weight dtype: float32 (default), float16, bfloat16
"""

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE  # noqa: E402
from evaluation_tasks.sakthai_eval.run_v13_benchmark import (  # noqa: E402
    DEFAULT_MIN_MEAN,
    RUBRIC_VERSION,
    compare_v13_reports,
    evaluate_v13_gate,
    format_v13_comparison_markdown,
    format_v13_markdown,
    parse_category_floors,
    parse_target_categories,
    score_case,
    summarize_v13_results,
    write_v13_report,
)

# torch and transformers are only needed to *generate* predictions. They are
# imported lazily so `--rescore` runs in a plain venv with no ML stack
# installed — re-grading a stored run should not cost a 2 GB download.

PINNED_MODEL = "Nanthasit/sakthai-context-0.5b-merged-v3"
#: Immutable commit for `PINNED_MODEL` (bandit B615). Only that model carries
#: the pin; any other Hub model must supply a 40-char hex commit SHA via
#: `--revision` / `REVISION` (SEC-38).
PINNED_REVISION = "1286ace5627094471c93be29ab7053be9580643a"
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
DEFAULT_MODEL = os.environ.get("MODEL", PINNED_MODEL)
MAX_NEW_TOKENS = int(os.environ.get("MAX_NEW_TOKENS", "192"))
#: CPU weight dtype. ``float32`` is the default because it is the most
#: portable; a 0.5B model in fp32 needs ~2 GB, which a small host may not have,
#: so ``DTYPE=float16`` halves the footprint at some CPU speed cost.
DTYPE = os.environ.get("DTYPE", "").strip().lower()
SYSTEM_PROMPT = (
    "You are SakThai-Agent, Beer's Growth Partner — sharp, calm, and direct. "
    "Call tools when needed, answer directly otherwise."
)


def _validate_hub_revision(
    repo_id: str,
    revision: str | None,
    *,
    label: str = "model",
    required: bool = True,
) -> str | None:
    """Require a 40-char hex commit SHA for Hub repo IDs (SEC-38)."""
    if Path(repo_id).is_dir():
        return revision.strip() if isinstance(revision, str) and revision.strip() else None
    cleaned = revision.strip() if isinstance(revision, str) else ""
    if not cleaned:
        if required:
            raise SystemExit(
                f"Refusing to load Hub {label} {repo_id!r} without a pinned 40-char hex commit SHA "
                f"(pass --revision / REVISION with a full commit hash, or point to an existing local directory)."
            )
        return None
    if not _COMMIT_SHA_RE.fullmatch(cleaned):
        raise SystemExit(
            f"Refusing to load Hub {label} {repo_id!r} with non-SHA revision {cleaned!r}: "
            "expected a 40-char hexadecimal commit SHA."
        )
    return cleaned


def _resolve_dtype(torch) -> tuple[object, bool]:
    """Return ``(dtype, use_device_map)`` for the requested hardware."""
    if torch.cuda.is_available():
        return torch.bfloat16, True
    if DTYPE in {"float16", "fp16", "half"}:
        return torch.float16, False
    if DTYPE in {"bfloat16", "bf16"}:
        return torch.bfloat16, False
    return torch.float32, False


def build_predictor(model, tokenizer):
    """Return a callable that renders each case and generates a response."""
    import torch

    def predict(prompt: str, tools: list | None = None) -> str:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        inputs = tokenizer.apply_chat_template(
            messages,
            tools=tools or None,
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=False,
        ).to(model.device)
        with torch.no_grad():
            out = model.generate(
                inputs,
                max_new_tokens=MAX_NEW_TOKENS,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            )
        completion = tokenizer.decode(out[0][inputs.shape[-1] :], skip_special_tokens=False)
        return completion

    return predict


def _load_resumable(out: Path, model: str, adopt_unversioned: bool) -> dict[str, dict]:
    """Return the already-scored cases from ``out``, or refuse to resume.

    A checkpoint is only reusable when it was produced by *this* model under
    *this* rubric. Without the check, `--resume` silently relabels another
    model's predictions and reuses scores from a formula that may no longer
    exist, so the final report proves nothing about the model it names.
    """
    if not out.is_file():
        return {}

    try:
        previous = json.loads(out.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        print("== Could not read the previous report; starting fresh")
        return {}

    previous_model = previous.get("model")
    if previous_model and previous_model != model:
        raise SystemExit(
            f"Refusing to resume: {out} holds a run of a different model "
            f"({previous_model!r}), not {model!r}. Use a new --out, or drop --resume."
        )

    previous_rubric = previous.get("rubric_version")
    if previous_rubric is None:
        if not adopt_unversioned:
            raise SystemExit(
                f"Refusing to resume: {out} records no rubric version, so its scores "
                "cannot be compared with the current formula. Re-run without --resume, "
                "or pass --adopt-unversioned to accept the current rubric for it."
            )
        print(f"== Adopting an unversioned checkpoint as rubric {RUBRIC_VERSION}")
    elif previous_rubric != RUBRIC_VERSION:
        raise SystemExit(
            f"Refusing to resume: {out} was scored under rubric {previous_rubric!r} "
            f"but this runner scores under {RUBRIC_VERSION!r}. Use a new --out, "
            "or --rescore the old report instead."
        )

    done: dict[str, dict] = {}
    for row in previous.get("results", []):
        try:
            done[row["prompt"]] = row
        except (KeyError, TypeError):
            continue
    print(f"== Resuming with {len(done)} case(s) already scored")
    return done


def rescore_report(path: Path, out: Path | None = None, *, write: bool = True) -> dict:
    """Re-score the predictions stored in ``path`` with the current formula.

    Generation is the expensive part; scoring is not. Keeping the raw
    prediction in the report lets a rubric change be applied to an existing
    run without touching a GPU — and, more importantly, lets two models be
    compared under one rubric instead of two.

    The result is written beside the source, never over it: overwriting would
    destroy the graded run and drop early, and there is no way to recover it.
    Pass ``write=False`` to return the re-scored summary without writing to disk.
    """
    report = json.loads(path.read_text(encoding="utf-8"))
    stored = report.get("results", [])
    predictions = {str(row.get("prompt", "")): str(row.get("prediction", "")) for row in stored}
    errors = {str(row.get("prompt", "")): row.get("error") for row in stored}

    results: list[dict] = []
    unscored = 0
    for case in TOOL_CALL_V13_SUITE:
        prompt = str(case.get("prompt", ""))
        if prompt not in predictions:
            unscored += 1
            continue
        row = score_case(lambda _p, text=predictions[prompt]: text, case)
        if errors.get(prompt) and not row.get("error"):
            row["error"] = errors[prompt]
        results.append(row)

    # Start from the source report so fields written by another tool (provider,
    # partial, provenance) survive the re-summary.
    summary = dict(report)
    summary.update(summarize_v13_results(results))
    summary["model"] = report.get("model")
    summary["rubric_version"] = RUBRIC_VERSION
    summary["rescored_from"] = str(path)
    summary["partial"] = False
    if unscored:
        summary["unscored_cases"] = unscored

    if write:
        target = out or path.with_name(f"{path.stem}.rescored{path.suffix}")
        write_v13_report(summary, target)
        print(format_v13_markdown(summary))
        print(f"\nRe-scored {len(results)} case(s) -> {target}")
        if unscored:
            print(
                f"WARNING: {unscored} case(s) were never scored in the source run and were skipped."
            )
    return summary


def _parse_target_categories(raw: str | None) -> tuple[str, ...]:
    return parse_target_categories(raw)


def _load_baseline(baseline_path: Path) -> dict:
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read baseline report {baseline_path}: {exc}") from exc
    if not isinstance(baseline, dict):
        raise SystemExit(f"Baseline report {baseline_path} must be a JSON object.")
    return baseline


def _evaluate_baseline(
    baseline: dict,
    candidate: dict,
    *,
    target_categories: tuple[str, ...],
    min_gain: float,
) -> dict:
    comparison = compare_v13_reports(
        baseline,
        candidate,
        target_categories=target_categories,
        min_gain=min_gain,
    )
    candidate["comparison"] = comparison
    return comparison


def _print_gate_failures(gate: dict) -> None:
    if not gate.get("passed"):
        print("\n## Gate Failures")
        for failure in gate.get("failures", []):
            print(f"- {failure}")


def main() -> None:
    global MAX_NEW_TOKENS

    parser = argparse.ArgumentParser(description="Score a model on the v13 suite.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--revision",
        default=os.environ.get("REVISION"),
        help="Hub commit to load (default: a pinned commit for the default model).",
    )
    parser.add_argument("--out", type=Path, default=Path(".eval_results/v13-suite.json"))
    parser.add_argument("--limit", type=int, default=0, help="Only score the first N cases.")
    parser.add_argument("--max-new-tokens", type=int, default=MAX_NEW_TOKENS)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from a partial report at --out, scoring only the missing cases.",
    )
    parser.add_argument(
        "--rescore",
        action="store_true",
        help=(
            "Re-score the predictions already stored in --out with the current "
            "scoring formula, without loading a model. Use this when the "
            "formula changes so every model is judged by the same rubric."
        ),
    )
    parser.add_argument(
        "--rescore-out",
        type=Path,
        default=None,
        help="Where to write the re-scored report (default: alongside --out).",
    )
    parser.add_argument(
        "--adopt-unversioned",
        action="store_true",
        help=(
            "Allow --resume on a checkpoint that records no rubric version, "
            "stamping it with the current one. Only for runs started before "
            "rubrics were versioned."
        ),
    )
    parser.add_argument(
        "--min-mean",
        type=float,
        default=DEFAULT_MIN_MEAN,
        help=f"Minimum overall mean score for the v13 gate (default: {DEFAULT_MIN_MEAN}).",
    )
    parser.add_argument(
        "--min-category",
        action="append",
        default=None,
        help="Override per-category floor for v13 (category=value, repeatable).",
    )
    parser.add_argument(
        "--enforce-gate",
        action="store_true",
        help="Exit non-zero if the anti-gaming v13 gate fails.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Path to a baseline v13 JSON report to compare against for checkpoint promotion.",
    )
    parser.add_argument(
        "--target-categories",
        default=None,
        help="Comma-separated target categories that must improve over --baseline.",
    )
    parser.add_argument(
        "--min-gain",
        type=float,
        default=0.0,
        help="Minimum mean delta required across target categories (default: 0.0).",
    )
    args = parser.parse_args()

    # Fail fast on invalid CLI thresholds, categories, or unreadable baseline
    # BEFORE touching --rescore output or loading a model.
    if not math.isfinite(args.min_mean) or not (0.0 <= args.min_mean <= 1.0):
        parser.error(f"--min-mean must be finite and between 0.0 and 1.0, got {args.min_mean!r}.")
    if not math.isfinite(args.min_gain) or not (0.0 <= args.min_gain <= 1.0):
        parser.error(f"--min-gain must be finite and between 0.0 and 1.0, got {args.min_gain!r}.")
    try:
        category_floors = parse_category_floors(args.min_category)
        target_categories = _parse_target_categories(args.target_categories)
    except ValueError as exc:
        parser.error(str(exc))

    baseline_report: dict | None = (
        _load_baseline(args.baseline) if args.baseline is not None else None
    )

    MAX_NEW_TOKENS = args.max_new_tokens

    if args.rescore:
        target = args.rescore_out or args.out.with_name(
            f"{args.out.stem}.rescored{args.out.suffix}"
        )
        summary = rescore_report(args.out, target, write=False)
        gate = evaluate_v13_gate(
            summary,
            min_mean=args.min_mean,
            category_floors=category_floors,
        )
        summary["gate"] = gate
        comparison: dict | None = None
        if baseline_report is not None:
            comparison = _evaluate_baseline(
                baseline_report,
                summary,
                target_categories=target_categories,
                min_gain=args.min_gain,
            )
        write_v13_report(summary, target)
        print(format_v13_markdown(summary))
        print(f"\nRe-scored {len(summary['results'])} case(s) -> {target}")
        if summary.get("unscored_cases"):
            print(
                f"WARNING: {summary['unscored_cases']} case(s) were never scored in the source run "
                "and were skipped."
            )
        if args.enforce_gate:
            _print_gate_failures(gate)
        if comparison is not None:
            print("\n" + format_v13_comparison_markdown(comparison))
        if (args.enforce_gate and not gate["passed"]) or (
            comparison is not None and not comparison["passed"]
        ):
            raise SystemExit(1)
        return

    raw_revision = args.revision or (PINNED_REVISION if args.model == PINNED_MODEL else None)
    revision = _validate_hub_revision(args.model, raw_revision, label="model", required=True)
    print(f"== Loading {args.model} @ {revision or 'local directory'}")
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(args.model, revision=revision)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    dtype, use_device_map = _resolve_dtype(torch)
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        revision=revision,
        dtype=dtype,
        device_map="auto" if use_device_map else None,
    )
    model.eval()

    suite = list(TOOL_CALL_V13_SUITE)
    if args.limit:
        suite = suite[: args.limit]

    generate = build_predictor(model, tokenizer)

    # Resume support: a CPU run of the full suite takes tens of minutes, so
    # each scored case is written to disk immediately and a later run picks up
    # where the previous one stopped. The checkpoint is only trusted when it
    # names the same model and rubric (see _load_resumable).
    done: dict[str, dict] = (
        _load_resumable(args.out, args.model, args.adopt_unversioned) if args.resume else {}
    )

    def predict(prompt: str) -> str:
        for case in suite:
            if case["prompt"] == prompt:
                return generate(prompt, case["tools"])
        return generate(prompt, [])

    print(f"== Scoring {len(suite)} cases")
    results: list[dict] = []
    for index, case in enumerate(suite, start=1):
        prompt = str(case.get("prompt", ""))
        if prompt in done:
            results.append(done[prompt])
            continue
        row = score_case(predict, case)
        results.append(row)
        done[prompt] = row
        # Checkpoint after every case.
        write_v13_report(
            {
                "model": args.model,
                "rubric_version": RUBRIC_VERSION,
                "total_cases": len(suite),
                "partial": True,
                "results": results,
            },
            args.out,
        )
        if index % 5 == 0 or index == len(suite):
            print(f"   {index}/{len(suite)} scored")

    report = summarize_v13_results(results)
    report["model"] = args.model
    report["rubric_version"] = RUBRIC_VERSION
    report["partial"] = False
    gate = evaluate_v13_gate(
        report,
        min_mean=args.min_mean,
        category_floors=category_floors,
    )
    report["gate"] = gate

    comparison = None
    if baseline_report is not None:
        comparison = _evaluate_baseline(
            baseline_report,
            report,
            target_categories=target_categories,
            min_gain=args.min_gain,
        )

    write_v13_report(report, args.out)
    print(format_v13_markdown(report))
    if args.enforce_gate:
        _print_gate_failures(gate)
    if comparison is not None:
        print("\n" + format_v13_comparison_markdown(comparison))
    print(f"\nReport written: {args.out}")
    if (args.enforce_gate and not gate["passed"]) or (
        comparison is not None and not comparison["passed"]
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
