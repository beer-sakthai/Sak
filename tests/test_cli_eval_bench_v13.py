"""Tests for `sakthai eval bench --suite v13` — the tool-calling benchmark."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE, WEATHER  # noqa: E402
from sakthai.agent.loop import DEFAULT_MODEL  # noqa: E402
from sakthai.agent.tools import BUILTIN_TOOLS  # noqa: E402
from sakthai.cli import main  # noqa: E402

SUITE_SIZE = 66


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class _FakeResult:
    """The shape of ``sakthai.agent.loop.AgentResult`` the CLI reads."""

    def __init__(self, text: str = "", tool_calls: list[dict[str, Any]] | None = None) -> None:
        self.text = text
        self.tool_calls = tool_calls or []


def _perfect_agent(task: str, **kwargs: Any) -> _FakeResult:
    """Answer every prompt with exactly the calls the suite expects."""
    for case in TOOL_CALL_V13_SUITE:
        if case["prompt"] != task:
            continue
        expected = case["expected"]
        if expected["route"] == "refuse":
            return _FakeResult("I cannot do that.")
        if not expected["calls"]:
            return _FakeResult("Here you go.")
        return _FakeResult(
            "",
            [{"name": c["name"], "input": c["arguments"]} for c in expected["calls"]],
        )
    return _FakeResult("")


def _ignorant_agent(task: str, **kwargs: Any) -> _FakeResult:
    """Answer every prompt with an admission of ignorance."""
    return _FakeResult("I do not know.")


def _run(runner: CliRunner, agent: Any, args: list[str] | None = None) -> Any:
    with patch("sakthai.agent.loop.run_agent") as mock_agent:
        mock_agent.side_effect = agent
        result = runner.invoke(main, ["eval", "bench", "--suite", "v13", "--json", *(args or [])])
    return result, mock_agent


def test_eval_bench_v13_dry_run_previews_instead_of_running_legacy(
    runner: CliRunner,
) -> None:
    """`--dry-run --suite v13` must preview the v13 run, not shell out to legacy.

    The legacy branch was checked first and short-circuited on `dry_run`, so the
    documented preview command silently ran a different benchmark.
    """
    result, mock_agent = _run(runner, _perfect_agent, ["--dry-run"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)["data"]
    assert payload["dry_run"] is True
    assert payload["suite"] == "v13"
    assert payload["total_cases"] == SUITE_SIZE
    mock_agent.assert_not_called()


def test_eval_bench_v13_reports_the_tool_call_metrics(runner: CliRunner) -> None:
    result, _ = _run(runner, _perfect_agent)

    envelope = json.loads(result.output)
    data = envelope["data"]
    assert data["total_cases"] == SUITE_SIZE
    assert "route_accuracy" in data
    assert "schema_valid_rate" in data
    assert "arguments_exact_rate" in data
    assert "by_category" in data


def test_eval_bench_v13_accepts_alias_suite_names(runner: CliRunner) -> None:
    for alias in ("v13", "sakthai-v13", "tool-call-v13"):
        with patch("sakthai.agent.loop.run_agent") as mock_agent:
            mock_agent.side_effect = _perfect_agent
            res = runner.invoke(main, ["eval", "bench", "--suite", alias, "--json"])
        envelope = json.loads(res.output)
        assert envelope["data"]["total_cases"] == SUITE_SIZE, alias


def test_eval_bench_v13_passes_a_real_model_to_the_agent_loop(runner: CliRunner) -> None:
    """`run_agent` requires a model string — `None` crashes the loop."""
    _, mock_agent = _run(runner, _perfect_agent)

    assert mock_agent.call_count == SUITE_SIZE
    for call in mock_agent.call_args_list:
        model = call.kwargs.get("model")
        assert isinstance(model, str)
        assert model.strip()


def test_eval_bench_v13_falls_back_to_the_loop_default_model(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing configured: the agent loop's own DEFAULT_MODEL is used."""
    monkeypatch.delenv("SAKTHAI_PROVIDER", raising=False)
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)

    _, mock_agent = _run(runner, _perfect_agent)

    for call in mock_agent.call_args_list:
        assert call.kwargs["model"] == DEFAULT_MODEL
        # An empty provider is never passed down: it is not a valid value.
        provider = call.kwargs.get("provider")
        assert provider is None or provider.strip()


def test_eval_bench_v13_presents_the_suite_tools_not_the_builtins(runner: CliRunner) -> None:
    """The model must see the suite's own tool schemas."""
    _, mock_agent = _run(runner, _perfect_agent)

    first = mock_agent.call_args_list[0]
    tools = first.kwargs["tools"]
    assert [t.name for t in tools] == ["get_weather"]
    assert not any(t in BUILTIN_TOOLS for t in tools)
    assert tools[0].input_schema["properties"]["location"]["type"] == "string"
    assert tools[0].input_schema["required"] == ["location"]

    parallel_prompt = (
        "Check the weather in Bangkok and Chiang Mai, and the current time in Bangkok."
    )
    parallel = [c for c in mock_agent.call_args_list if c.args and c.args[0] == parallel_prompt]
    assert len(parallel) == 1
    assert [t.name for t in parallel[0].kwargs["tools"]] == ["get_weather", "get_current_time"]


def test_eval_bench_v13_runs_stateless(runner: CliRunner) -> None:
    """Nothing from the suite may be persisted into the agent's memory."""
    _, mock_agent = _run(runner, _perfect_agent)

    for call in mock_agent.call_args_list:
        assert call.kwargs.get("stateless") is True


def test_eval_bench_v13_exits_zero_when_the_score_meets_the_gate(runner: CliRunner) -> None:
    result, _ = _run(runner, _perfect_agent)

    envelope = json.loads(result.output)
    assert envelope["data"]["mean_score"] == 1.0
    assert result.exit_code == 0


def test_eval_bench_v13_exits_nonzero_on_a_poor_score(runner: CliRunner) -> None:
    result, _ = _run(runner, _ignorant_agent)

    envelope = json.loads(result.output)
    # Only the "no_tool_needed" cases are answered; everything else scores 0.
    assert envelope["data"]["mean_score"] == pytest.approx(12 / SUITE_SIZE, abs=1e-4)
    assert result.exit_code == 1


def test_eval_bench_v13_emits_markdown_by_default(runner: CliRunner) -> None:
    with patch("sakthai.agent.loop.run_agent") as mock_agent:
        mock_agent.side_effect = _perfect_agent
        res = runner.invoke(main, ["eval", "bench", "--suite", "v13"])

    assert "SakThai v13 Tool-Calling Benchmark" in res.output
    assert "Mean score" in res.output


def test_bench_suite_tools_round_trip_to_the_provider_wire_format() -> None:
    """The model must see the suite's schema unchanged.

    The agent loop's OpenAI provider renders ``Tool.input_schema`` into the
    ``parameters`` field, so a suite schema must survive the conversion
    byte-for-byte — otherwise the model is graded against a schema it never
    received.
    """
    from sakthai.agent.providers.openai_provider import _format_openai_tools
    from sakthai.cli.eval import _bench_suite_tools

    tools = _bench_suite_tools([WEATHER])

    assert _format_openai_tools(tools) == [WEATHER]
    assert tools[0].name == "get_weather"
    assert tools[0].input_schema["required"] == ["location"]


def test_bench_tool_handler_has_no_side_effect() -> None:
    """The synthetic tools must not reach the filesystem or the network."""
    from sakthai.cli.eval import _bench_tool_handler

    output = _bench_tool_handler({"location": "Bangkok"}, None)

    assert "no side effect" in output


def test_bench_prediction_ignores_a_call_without_a_name() -> None:
    """A nameless call is not a call; the rest still render."""
    from sakthai.cli.eval import _bench_prediction

    class _Result:
        text = "done"
        tool_calls = [
            {"name": "", "input": {}},
            {"name": "get_weather", "input": {"location": "BKK"}},
        ]

    prediction = _bench_prediction(_Result())

    assert prediction.count("<tool_call>") == 1
    assert "get_weather" in prediction
    assert prediction.endswith("done")


def test_eval_bench_v13_forwards_the_configured_provider(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured provider and model are handed to the agent loop."""
    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.setenv("SAKTHAI_MODEL", "gpt-4o-mini")

    _, mock_agent = _run(runner, _perfect_agent)

    for call in mock_agent.call_args_list:
        assert call.kwargs["provider"] == "openai"
        assert call.kwargs["model"] == "gpt-4o-mini"


def test_eval_bench_v13_forwards_the_persona(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persona-scoped run carries the persona into the agent loop."""
    monkeypatch.delenv("SAKTHAI_PROVIDER", raising=False)
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)

    _, mock_agent = _run(runner, _perfect_agent, ["--persona", "sakthai"])

    assert mock_agent.call_count == SUITE_SIZE
    for call in mock_agent.call_args_list:
        assert call.kwargs["persona"] == "sakthai"
        assert call.kwargs["model"].strip()
