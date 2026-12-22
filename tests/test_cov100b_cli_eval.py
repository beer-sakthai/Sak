"""Branch-closing tests for ``cli/eval.py``.

Covers summary rendering when optional latency or per-model fields are absent,
soul-benchmark diagnostics, the legacy benchmark's JSON failure and non-mapping
YAML output, and the capability assessment's default mock evaluator.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.eval as cli_eval
from sakthai.cli import main


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


_BASE_SUMMARY: dict[str, Any] = {
    "count": 3,
    "error_rate": 0.0,
    "avg_latency_s": 1.5,
    "total_input_tokens": 10,
    "total_output_tokens": 20,
}


def test_summary_omits_rates_and_per_model_when_absent(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_eval, "summarize_evals", lambda **_kw: dict(_BASE_SUMMARY))

    result = runner.invoke(main, ["eval", "summary"])

    assert result.exit_code == 0
    assert "success rate" not in result.output
    assert "p50 / p95" not in result.output
    assert "# Per-model" not in result.output


def test_summary_renders_optional_rates_and_per_model(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = dict(_BASE_SUMMARY)
    data.update(
        {
            "success_rate": 0.5,
            "p50_latency_s": 1.0,
            "p95_latency_s": 2.0,
            "per_model": {
                "m1": {
                    "count": 3,
                    "avg_latency_s": 1.5,
                    "input_tokens": 10,
                    "output_tokens": 20,
                }
            },
        }
    )
    monkeypatch.setattr(cli_eval, "summarize_evals", lambda **_kw: data)

    result = runner.invoke(main, ["eval", "summary"])

    assert "success rate" in result.output
    assert "p50 / p95" in result.output
    assert "# Per-model" in result.output


def test_soul_benchmark_prints_diagnostics_for_each_persona(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = {
        "consistent": True,
        "all_trials_aligned": True,
        "avg_latency_ms": 1.0,
        "jitter_ms": 0.1,
        "latest_report": {
            "sakthai": {
                "aligned": True,
                "soul_score": 90.0,
                "checks_passed": 9,
                "checks_total": 10,
                "intro_line": "SakThai",
                "diagnostics": ["tone section is short"],
            }
        },
    }
    monkeypatch.setattr(cli_eval, "evaluate_soul_trials", lambda **_kw: bench)

    result = runner.invoke(main, ["eval", "soul", "--times", "2"])

    assert result.exit_code == 0
    assert "warning: tone section is short" in result.output


def _fake_bench(returncode: int, stdout: str, stderr: str = "") -> Any:
    def _run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)

    return _run


def test_legacy_bench_json_failure_reports_error_envelope(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_eval.subprocess, "run", _fake_bench(13, "", "model not found"))

    result = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])

    assert result.exit_code != 0
    assert "BENCHMARK_FAILED" in result.output
    assert "model not found" in result.output


def test_legacy_bench_json_ignores_scalar_yaml_output(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_eval.subprocess, "run", _fake_bench(0, "just a string\n"))

    result = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])

    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["data"]["report"] is None


def test_legacy_bench_json_honors_no_color(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, str] = {}

    def _run(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        env = kw["env"]
        assert isinstance(env, dict)
        seen["NO_COLOR"] = env.get("NO_COLOR", "")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(cli_eval.subprocess, "run", _run)

    result = runner.invoke(main, ["eval", "bench", "--legacy", "--json", "--no-color"])

    assert result.exit_code == 0
    assert seen["NO_COLOR"] == "1"


def test_tasks_listing_without_evaluation_tasks_dir(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli_eval.config, "REPO_ROOT", tmp_path)

    result = runner.invoke(main, ["eval", "tasks", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output)["data"] == []


def test_tasks_listing_reports_zero_rows_for_missing_dataset(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tasks = tmp_path / "evaluation_tasks"
    tasks.mkdir()
    (tasks / "demo.yaml").write_text(
        "task: demo\ndataset_kwargs:\n  data_files: missing/rows.jsonl\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli_eval.config, "REPO_ROOT", tmp_path)

    result = runner.invoke(main, ["eval", "tasks", "--json"])

    assert result.exit_code == 0
    [row] = json.loads(result.output)["data"]
    assert row["task"] == "demo"
    assert row["rows"] == 0


@pytest.mark.parametrize("phase", ["pretrain", "checkpoint", "evolution", "runtime"])
def test_capability_renders_each_lifecycle_phase(runner: CliRunner, phase: str) -> None:
    result = runner.invoke(main, ["eval", "capability", "--phase", phase])

    assert "Frontier AI R&D Capability Assessment" in result.output
    assert f"[{phase.upper()}]" in result.output


def test_legacy_bench_json_keeps_color_when_forced(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, str] = {}

    def _run(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        env = kw["env"]
        assert isinstance(env, dict)
        seen["NO_COLOR"] = env.get("NO_COLOR", "")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(cli_eval.subprocess, "run", _run)
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)

    result = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])

    assert result.exit_code == 0
    assert seen["NO_COLOR"] == ""


def test_resolve_bench_model_ignores_unknown_persona_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli_eval.config, "sakthai_default_provider", lambda: None)
    monkeypatch.setattr(cli_eval.config, "sakthai_default_model", lambda: None)

    assert cli_eval._resolve_bench_model("unknown-persona-name") == ("", "")


def test_capability_mock_evaluator_fallback_and_no_gate_token(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.capability import (
        CapabilityAssessment,
        CapabilityDomain,
        CapabilityLevel,
        CapabilityProbeTask,
        DomainAssessment,
        LifecyclePhase,
    )

    captured_response: list[str] = []

    def _fake_evaluate(
        *,
        model_or_persona: str,
        phase: LifecyclePhase,
        domains: list[CapabilityDomain] | None,
        probe_evaluator: Any,
    ) -> CapabilityAssessment:
        synthetic_probe = CapabilityProbeTask(
            task_id="custom-unlisted-probe",
            domain=CapabilityDomain.HARDWARE_DESIGN,
            target_level=CapabilityLevel.AUTONOMOUS,
            prompt="Design an ALU",
            description="Synthetic probe not in mock_probe_responses",
            expected_patterns=(r"(?i)verilog\s+module|rtl",),
            required_keywords=("alu", "adder"),
        )
        captured_response.append(probe_evaluator(synthetic_probe))
        return CapabilityAssessment(
            model_or_persona=model_or_persona,
            phase=phase,
            timestamp=1_700_000_000.0,
            domains={
                CapabilityDomain.HARDWARE_DESIGN.value: DomainAssessment(
                    domain=CapabilityDomain.HARDWARE_DESIGN,
                    highest_level_attained=CapabilityLevel.ASSISTED,
                    confidence=0.8,
                    probes_evaluated=1,
                    probes_passed=1,
                    requires_approval_gate=False,
                    findings=[],
                )
            },
            overall_highest_level=CapabilityLevel.ASSISTED,
            alert_triggered=False,
            approval_token_required=None,
        )

    monkeypatch.setattr("sakthai.agent.eval.evaluate_capability_lifecycle", _fake_evaluate)

    result = runner.invoke(main, ["eval", "capability", "--phase", "checkpoint"])

    assert result.exit_code == 0
    assert captured_response
    assert "custom-unlisted-probe" in captured_response[0]
    assert "alu adder" in captured_response[0]
    assert "verilog module rtl" in captured_response[0]
    assert "Required Gate Token" not in result.output
    assert "Domain Attainment Breakdown" in result.output
