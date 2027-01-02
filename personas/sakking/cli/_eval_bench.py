"""The v13 tool-calling benchmark runner and lm-eval task listing for ``sak eval``."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import math
import tempfile
from pathlib import Path
from typing import Any

import click
import yaml

from .. import config
from ..agent.tools import Tool
from ..memory.store import MemoryStore
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext


class _LmEvalYamlLoader(yaml.SafeLoader):  # type: ignore[misc]
    """A safe loader that reads lm-eval's custom tags (``!function``) as ``None``."""


_LmEvalYamlLoader.add_multi_constructor("", lambda loader, tag, node: None)


def require_suites(out: OutputContext) -> None:
    """Stop with a clear error when ``evaluation_tasks/`` is not there to import.

    The package does not contain it, so only a repository checkout has it.
    """
    if importlib.util.find_spec("evaluation_tasks") is None:
        out.error(
            "The benchmark suites are not part of the installed package. "
            "Run this from a checkout of the Sak repository.",
            code="SUITE_UNAVAILABLE",
        )


def list_eval_tasks() -> list[dict[str, Any]]:
    """Return the lm-eval tasks defined in ``evaluation_tasks/``, with dataset row counts."""
    tasks_dir = config.REPO_ROOT / "evaluation_tasks"
    tasks: list[dict[str, Any]] = []
    if tasks_dir.is_dir():
        for path in sorted(tasks_dir.glob("*.yaml")):
            try:
                data = (
                    yaml.load(path.read_text(encoding="utf-8"), Loader=_LmEvalYamlLoader)  # nosec B506
                    or {}
                )
            except Exception:
                data = {}
            task_name = data.get("task", path.stem)
            dataset_file = data.get("dataset_kwargs", {}).get("data_files")
            rows = 0
            if dataset_file:
                dpath = config.REPO_ROOT / str(dataset_file)
                if dpath.is_file():
                    with contextlib.suppress(OSError):
                        rows = sum(
                            1
                            for line in dpath.read_text(encoding="utf-8").splitlines()
                            if line.strip()
                        )
            tasks.append(
                {
                    "task": task_name,
                    "file": path.name,
                    "dataset_file": dataset_file or "",
                    "rows": rows,
                }
            )
    return tasks


def _bench_tool_handler(args: dict[str, Any], store: MemoryStore) -> str:
    """Answer a benchmark tool call without touching anything real.

    The v13 suite ships synthetic tools (weather, stocks, HF search, …). They
    exist only so the model is *shown* the right schema; none of them may
    reach the filesystem, the network or the live tool registry.
    """
    return "(sakthai v13 benchmark: tool call recorded, no side effect)"


def _bench_suite_tools(specs: list[dict[str, Any]]) -> tuple[Tool, ...]:
    """Convert the suite's tool schemas into agent ``Tool`` objects.

    The suite ships schemas in the canonical wrapped form
    (``{"type": "function", "function": {...}}``). The agent loop's OpenAI
    provider renders ``Tool.input_schema`` straight into the ``parameters``
    field, so a suite schema round-trips to the wire unchanged — the model
    sees exactly the schema the suite expects it to see.
    """
    tools: list[Tool] = []
    for spec in specs:
        function = spec.get("function") or {}
        parameters = function.get("parameters") or {"type": "object", "properties": {}}
        tools.append(
            Tool(
                name=str(function.get("name") or ""),
                description=str(function.get("description") or ""),
                input_schema=parameters,
                handler=_bench_tool_handler,
                annotations={
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            )
        )
    return tuple(tools)


def _bench_prediction(result: Any) -> str:
    """Render an agent result as the prediction string the suite grades.

    The loop reports dispatched tool calls separately from the final text, so
    the calls are re-serialized into the ``<tool_call>`` blocks the grader
    parses. The final text is kept so the "answer" and "refuse" routes read
    what the model actually said.
    """
    text = str(getattr(result, "text", "") or "")
    raw_calls = getattr(result, "tool_calls", None)
    calls = raw_calls if isinstance(raw_calls, list) else []
    blocks: list[str] = []
    for call in calls:
        name = str(call.get("name") or "")
        if not name:
            continue
        payload = {"name": name, "arguments": call.get("input") or {}}
        blocks.append("<tool_call>" + json.dumps(payload, ensure_ascii=False) + "</tool_call>")
    if not blocks:
        return text
    return "\n".join([*blocks, text])


def _eval_bench_v13(
    persona: str | None,
    out: OutputContext,
    dry_run: bool = False,
    *,
    min_mean: float = 0.50,
    min_category: tuple[str, ...] = (),
    baseline: Path | None = None,
    target_categories: str | None = None,
    min_gain: float = 0.0,
) -> None:
    """Run the v13 tool-calling suite against the configured provider.

    The suite grades four axes — schema validity, tool-name match, argument
    exactness and route correctness — over 66 held-out cases.

    The run is deliberately hermetic. Every case is answered with the
    suite's *own* synthetic tool schemas, never the production tool set, so
    an adversarial prompt ("delete the file…", "send an email…", "run the
    shell command…") cannot reach ``write_file``, ``run_command`` or the
    Telegram sender. The agent loop runs ``stateless`` with a throwaway
    in-memory store, so no prompt is written into the agent's memory DB.
    """
    require_suites(out)
    from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE
    from evaluation_tasks.sakthai_eval.run_v13_benchmark import (
        compare_v13_reports,
        evaluate_v13_gate,
        format_v13_comparison_markdown,
        format_v13_markdown,
        parse_category_floors,
        parse_target_categories,
        run_v13_benchmark,
    )

    from ..agent.loop import DEFAULT_MODEL, run_agent

    if not math.isfinite(min_mean) or not (0.0 <= min_mean <= 1.0):
        out.error(
            f"--min-mean must be finite and between 0.0 and 1.0, got {min_mean!r}.",
            code="INVALID_MIN_MEAN",
            exit_code=EXIT_USAGE,
        )

    if not math.isfinite(min_gain) or not (0.0 <= min_gain <= 1.0):
        out.error(
            f"--min-gain must be finite and between 0.0 and 1.0, got {min_gain!r}.",
            code="INVALID_MIN_GAIN",
            exit_code=EXIT_USAGE,
        )

    try:
        category_floors = parse_category_floors(min_category)
    except ValueError as exc:
        out.error(str(exc), code="INVALID_CATEGORY_FLOOR", exit_code=EXIT_USAGE)

    try:
        targets = parse_target_categories(target_categories)
    except ValueError as exc:
        out.error(str(exc), code="INVALID_TARGET_CATEGORIES", exit_code=EXIT_USAGE)

    baseline_report: dict[str, Any] | None = None
    if baseline is not None:
        try:
            loaded_baseline = json.loads(baseline.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            out.error(
                f"Could not read baseline report {baseline}: {exc}",
                code="INVALID_BASELINE",
                exit_code=EXIT_ERROR,
            )
        if not isinstance(loaded_baseline, dict):
            out.error(
                f"Baseline report {baseline} must be a JSON object.",
                code="INVALID_BASELINE",
                exit_code=EXIT_ERROR,
            )
        baseline_report = loaded_baseline

    provider_name, model_name = _resolve_bench_model(persona)
    # `run_agent` requires a real model string: `None` raises inside the
    # loop and every case would silently score zero.
    model_name = model_name or DEFAULT_MODEL

    if dry_run:
        # Preview only: no model load, no spend. `--dry-run` used to fall
        # through to the legacy benchmark, which answered a different question.
        out.emit(
            {
                "dry_run": True,
                "suite": "v13",
                "persona": persona,
                "provider": provider_name,
                "model": model_name,
                "total_cases": len(TOOL_CALL_V13_SUITE),
                "min_mean": min_mean,
                "category_floors": category_floors,
                "baseline": str(baseline) if baseline is not None else None,
                "target_categories": list(targets),
                "min_gain": min_gain,
            }
        )
        return

    tools_by_prompt = {
        case["prompt"]: _bench_suite_tools(case["tools"]) for case in TOOL_CALL_V13_SUITE
    }

    with tempfile.TemporaryDirectory(prefix="sakthai-bench-") as tmp_dir:
        # A throwaway memory store: the benchmark must not touch the
        # persona's real memory DB.
        store = MemoryStore(Path(tmp_dir) / "memory.db")
        try:

            def predict(prompt: str) -> str:
                kwargs: dict[str, Any] = {
                    "model": model_name,
                    "tools": tools_by_prompt.get(prompt, ()),
                    "stateless": True,
                    "store": store,
                }
                if provider_name:
                    kwargs["provider"] = provider_name
                if persona:
                    kwargs["persona"] = persona
                return _bench_prediction(run_agent(prompt, **kwargs))

            report = run_v13_benchmark(predict)
        finally:
            store.close()

    report["persona"] = persona
    report["provider"] = provider_name
    report["model"] = model_name

    gate = evaluate_v13_gate(report, min_mean=min_mean, category_floors=category_floors)
    report["gate"] = gate

    comparison: dict[str, Any] | None = None
    if baseline_report is not None:
        comparison = compare_v13_reports(
            baseline_report,
            report,
            target_categories=targets,
            min_gain=min_gain,
        )
        report["comparison"] = comparison

    passed = bool(gate["passed"]) and (comparison is None or bool(comparison["passed"]))
    exit_code = EXIT_OK if passed else EXIT_ERROR

    def _render() -> None:
        click.echo(format_v13_markdown(report))
        if not gate["passed"]:
            click.echo("\n## Gate Failures")
            for failure in gate["failures"]:
                click.echo(f"- {failure}")
        if comparison is not None:
            click.echo("\n" + format_v13_comparison_markdown(comparison))

    out.emit(
        report,
        text_fn=_render,
        exit_code=exit_code,
    )


def _resolve_bench_model(persona: str | None) -> tuple[str, str]:
    """Return the ``(provider, model)`` pair the benchmark should use.

    Environment overrides win, then the persona's own ``config.yaml``. Either
    piece may come back empty: the caller owns the fallback (the agent loop's
    ``DEFAULT_MODEL`` for the model), because ``run_agent`` needs a real
    model string — it does *not* resolve a default when handed ``None``.
    """
    provider_name = config.sakthai_default_provider() or ""
    model_name = config.sakthai_default_model() or ""

    if persona:
        try:
            persona_provider, persona_model = config.persona_model_defaults(persona)
        except ValueError:
            persona_provider, persona_model = None, None
        provider_name = provider_name or (persona_provider or "")
        model_name = model_name or (persona_model or "")

    return provider_name, model_name
