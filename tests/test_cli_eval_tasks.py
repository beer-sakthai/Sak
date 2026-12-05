"""Tests for `sakthai eval tasks` and `sakthai eval bench` commands."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

import sakthai.cli.eval as eval_cli
from sakthai.cli import main


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_eval_tasks_text_and_json(runner: CliRunner) -> None:
    result = runner.invoke(main, ["eval", "tasks"])
    assert result.exit_code == 0
    assert "Registered lm-eval Tasks" in result.output
    assert "soul_following" in result.output

    result_json = runner.invoke(main, ["eval", "tasks", "--json"])
    assert result_json.exit_code == 0
    envelope = json.loads(result_json.output)
    assert envelope["schema"] == "sak.cli/v1"
    data = envelope["data"]
    assert isinstance(data, list)
    soul_task = next(item for item in data if item["task"] == "soul_following")
    assert soul_task["rows"] == 9
    assert soul_task["file"] == "soul_following.yaml"


def test_eval_bench_dry_run(runner: CliRunner) -> None:
    result = runner.invoke(main, ["eval", "bench", "--dry-run", "--", "--model", "test-model"])
    assert result.exit_code == 0
    assert "[dry-run]" in result.output
    assert "scripts/eval/run_bench.py" in result.output
    assert "--model test-model" in result.output


def test_eval_bench_exit_code_propagation(
    monkeypatch: pytest.MonkeyPatch, runner: CliRunner
) -> None:
    monkeypatch.setattr(eval_cli, "run_repo_argv", lambda argv, **kw: 13)
    result = runner.invoke(main, ["eval", "bench", "--legacy"])
    assert result.exit_code == 13


def test_eval_bench_legacy_json_live_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, runner: CliRunner
) -> None:
    import os
    from pathlib import Path

    import jsonschema

    schema = json.loads(
        (Path(__file__).resolve().parents[1] / "schemas" / "cli-envelope.schema.json").read_text(
            encoding="utf-8"
        )
    )
    monkeypatch.delenv("NO_COLOR", raising=False)
    captured_envs: list[dict[str, str]] = []

    def _make_fake_run(returncode: int, stdout: str, stderr: str = "") -> object:
        def _fake_run(argv: list[str], **kwargs: object) -> object:
            env = kwargs.get("env")
            assert isinstance(env, dict)
            captured_envs.append(dict(env))
            return type(
                "Proc",
                (),
                {"returncode": returncode, "stdout": stdout, "stderr": stderr},
            )()

        return _fake_run

    monkeypatch.setattr(
        eval_cli.subprocess,
        "run",
        _make_fake_run(0, "model: local-model\nscores:\n  tool_f1: 0.91\n", ""),
    )
    res_ok = runner.invoke(
        main,
        [
            "eval",
            "bench",
            "--legacy",
            "--json",
            "--no-color",
            "--",
            "--dataset",
            "tasks.jsonl",
            "--model",
            "local-model",
        ],
    )
    assert res_ok.exit_code == 0, res_ok.output
    env_ok = json.loads(res_ok.output)
    jsonschema.validate(instance=env_ok, schema=schema)
    assert env_ok["ok"] is True
    assert env_ok["data"]["legacy"] is True
    assert env_ok["data"]["report"] == {"model": "local-model", "scores": {"tool_f1": 0.91}}
    assert captured_envs[-1]["NO_COLOR"] == "1"
    assert "NO_COLOR" not in os.environ

    # Unparseable YAML report falls back cleanly to report=None in envelope
    monkeypatch.setattr(eval_cli.subprocess, "run", _make_fake_run(0, ":\n  - [unclosed", ""))
    res_bad_yaml = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])
    assert res_bad_yaml.exit_code == 0, res_bad_yaml.output
    env_bad_yaml = json.loads(res_bad_yaml.output)
    jsonschema.validate(instance=env_bad_yaml, schema=schema)
    assert env_bad_yaml["data"]["report"] is None

    # Non-zero runtime error maps to BENCHMARK_FAILED envelope
    monkeypatch.setattr(eval_cli.subprocess, "run", _make_fake_run(13, "", "model not found"))
    res_fail = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])
    assert res_fail.exit_code == 1, res_fail.output
    env_fail = json.loads(res_fail.output)
    jsonschema.validate(instance=env_fail, schema=schema)
    assert env_fail["ok"] is False
    assert env_fail["error"]["code"] == "BENCHMARK_FAILED"
    assert env_fail["error"]["details"]["returncode"] == 13
    assert "model not found" in env_fail["error"]["message"]

    # Usage exit code (2) preserves EXIT_USAGE
    monkeypatch.setattr(eval_cli.subprocess, "run", _make_fake_run(2, "", "bad arg"))
    res_usage = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])
    assert res_usage.exit_code == 2, res_usage.output
    env_usage = json.loads(res_usage.output)
    jsonschema.validate(instance=env_usage, schema=schema)
    assert env_usage["error"]["code"] == "USAGE_ERROR"

    # Interrupted exit code (130) preserves EXIT_INTERRUPTED
    monkeypatch.setattr(eval_cli.subprocess, "run", _make_fake_run(130, "", ""))
    res_int = runner.invoke(main, ["eval", "bench", "--legacy", "--json"])
    assert res_int.exit_code == 130, res_int.output
    env_int = json.loads(res_int.output)
    jsonschema.validate(instance=env_int, schema=schema)
    assert env_int["error"]["code"] == "INTERRUPTED"
