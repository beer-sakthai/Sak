"""``--json`` for ``sak run`` and ``sak mcp ping|tools|registry sync``.

One ``sak.cli/v1`` document on stdout, whether the run succeeds or fails.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner, Result

from sakthai.agent.loop import AgentError, AgentResult
from sakthai.agent.optimizer import OptimizationIteration, OptimizationResult
from sakthai.agent.tools import Tool
from sakthai.cli import _stdin, main
from sakthai.mcp.registry import RegistryError

TOKEN = "hf_" + "a" * 30  # shaped like a key, so redaction must remove it
SESSION_ID = "1700000000_0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def _home(sakthai_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SAKTHAI_NO_MCP", "1")
    monkeypatch.setenv("SAKTHAI_PROVIDER", "anthropic")
    monkeypatch.setenv("SAKTHAI_MODEL", "test-model")
    return sakthai_home


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Replace the model call; the fake prints, as a careless tool might."""

    def _run(task: str, **kwargs: Any) -> AgentResult:
        print("stray output")
        kwargs["on_event"]("iteration", {"n": 1, "stop_reason": "end_turn"})
        if kwargs["on_token"]:
            kwargs["on_token"]("streamed")
        return AgentResult(
            text=f"answer to {task}",
            iterations=2,
            stop_reason="end_turn",
            tool_calls=[
                {"name": "recall", "input": {"q": TOKEN}, "is_error": False, "elapsed": 0.1}
            ],
            usage={"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
            provider="anthropic",
            model="test-model",
            session_id=SESSION_ID,
        )

    fake = MagicMock(side_effect=_run)
    monkeypatch.setattr("sakthai.cli.agent.run_agent", fake)
    yield fake


@pytest.fixture
def piped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[[bytes], None]]:
    """Make ``sak`` see the given bytes as piped stdin."""
    opened: list[int] = []

    def _feed(data: bytes) -> None:
        path = tmp_path / "piped-input"
        path.write_bytes(data)
        opened.append(os.open(path, os.O_RDONLY))
        monkeypatch.setattr(_stdin, "_stdin_fd", lambda: opened[-1])

    yield _feed
    for fd in opened:
        os.close(fd)


def _sak(*argv: str) -> Result:
    return CliRunner().invoke(main, [*argv])


def _envelope(result: Result) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(result.stdout)  # fails on any second document
    assert document["schema"] == "sak.cli/v1"
    assert TOKEN not in result.stdout
    return document


# --- a finished run ----------------------------------------------------------


def test_payload_fields_and_redaction(agent: MagicMock) -> None:
    result = _sak("run", "--json", "--no-mcp", "check setup")
    assert result.exit_code == 0, result.output
    envelope = _envelope(result)
    assert envelope["ok"] is True
    call = envelope["data"]["tool_calls"][0]
    assert call["name"] == "recall"
    assert envelope["data"] == {
        "dry_run": False,
        "answer": "answer to check setup",
        "persona": None,
        "provider": "anthropic",
        "model": "test-model",
        "session_id": SESSION_ID,
        "stop_reason": "end_turn",
        "iterations": 2,
        "tool_calls": [call],
        "usage": {"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
    }
    assert "stray output" in result.stderr


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--json", "--no-mcp", "check the setup"],
        ["--json", "run", "--no-mcp", "check the setup"],
        ["--json", "check the setup", "--no-mcp"],
        ["--json", "check", "the", "setup", "--no-mcp"],  # several words, none quoted
        ["check", "the", "setup", "--json", "--no-mcp"],
        ["--json", "--no-mcp", "check the setup"],
        ["--no-mcp", "check the setup", "--json"],
        ["--json", "--no-mcp", "--", "check the setup"],
    ],
)
def test_every_flag_position_reaches_run(agent: MagicMock, argv: list[str]) -> None:
    result = _sak(*argv)
    assert result.exit_code == 0, result.output
    assert _envelope(result)["data"]["answer"] == "answer to check the setup"


@pytest.mark.parametrize("flags", [["--json"], ["--json", "-q"], ["--json", "--no-color"]])
def test_piped_input_alone_is_the_task(
    agent: MagicMock, piped: Callable[[bytes], None], flags: list[str]
) -> None:
    piped(b"explain this")
    result = _sak(*flags)
    assert result.exit_code == 0, result.output
    assert _envelope(result)["data"]["answer"] == "answer to explain this"


def test_piped_input_joins_a_typed_task(agent: MagicMock, piped: Callable[[bytes], None]) -> None:
    piped(b"+ a line")
    assert _sak("--json", "review this", "--no-mcp").exit_code == 0
    assert agent.call_args.args[0].startswith("review this\n")
    assert "+ a line" in agent.call_args.args[0]


@pytest.mark.parametrize("argv", [["--json"], ["--json", "statsu"], ["statsu", "--json"]])
def test_flags_alone_or_a_mistyped_command_never_call_the_model(
    agent: MagicMock, argv: list[str]
) -> None:
    result = _sak(*argv)
    assert result.exit_code == 2
    assert _envelope(result)["error"]["code"] == "USAGE_ERROR"
    agent.assert_not_called()


@pytest.mark.parametrize("flags", [[], ["--json"], ["--dry-run"], ["--dry-run", "--json"]])
def test_a_secret_given_as_a_skill_name_is_not_echoed(agent: MagicMock, flags: list[str]) -> None:
    result = _sak("run", "--with-skills", TOKEN, *flags, "hello")
    assert "skill" in result.output
    assert TOKEN not in result.output


def test_persona_is_reported(agent: MagicMock) -> None:
    result = _sak("run", "--json", "--no-mcp", "--persona", "saksee", "look")
    assert _envelope(result)["data"]["persona"] == "saksee"


def test_verbose_goes_to_stderr(agent: MagicMock) -> None:
    result = _sak("run", "--json", "--verbose", "--no-mcp", "look")
    assert _envelope(result)["ok"] is True
    assert "[iter 1]" in result.stderr


def test_quiet_text_mode_still_prints_the_answer(agent: MagicMock) -> None:
    result = _sak("run", "-q", "--no-mcp", "--with-skills", "no-such-skill", "look")
    assert result.exit_code == 0
    assert result.stdout.endswith("answer to look\n")
    assert "no-such-skill" not in result.stderr


def test_missing_skill_is_a_warning_in_the_envelope(agent: MagicMock) -> None:
    result = _sak("run", "--json", "--no-mcp", "--with-skills", "no-such-skill", "look")
    assert "no-such-skill" in _envelope(result)["warnings"][0]


# --- a run that fails ----------------------------------------------------------


@pytest.mark.parametrize("flag", ["--stream", "--sandbox"])
def test_flags_that_cannot_give_one_document_are_refused(agent: MagicMock, flag: str) -> None:
    result = _sak("run", "--json", flag, "look")
    assert result.exit_code == 2
    error = _envelope(result)["error"]
    assert error["code"] == "USAGE_ERROR"
    assert flag in error["message"]
    agent.assert_not_called()


def test_agent_error_has_a_hint_and_no_secret(agent: MagicMock) -> None:
    agent.side_effect = AgentError(f"bad key {TOKEN}")
    result = _sak("run", "--json", "--no-mcp", "look")
    assert result.exit_code == 1
    error = _envelope(result)["error"]
    assert error["code"] == "AGENT_ERROR"
    assert error["type"] == "AgentError"
    assert "--dry-run" in error["hint"]


def test_ctrl_c_exits_130(agent: MagicMock) -> None:
    agent.side_effect = KeyboardInterrupt
    result = _sak("run", "--json", "--no-mcp", "look")
    assert result.exit_code == 130
    assert _envelope(result)["error"]["code"] == "INTERRUPTED"


def test_unexpected_error_is_still_one_document(agent: MagicMock) -> None:
    agent.side_effect = RuntimeError(f"boom {TOKEN}")
    result = _sak("run", "--json", "--no-mcp", "look")
    assert result.exit_code == 1
    assert _envelope(result)["ok"] is False


# --- dry run ------------------------------------------------------------------


def test_dry_run_reports_the_preflight(
    monkeypatch: pytest.MonkeyPatch, piped: Callable[[bytes], None]
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")
    piped(b"hello\n")
    result = _sak("--json", "--dry-run", "--no-mcp")
    assert result.exit_code == 0, result.output
    data = _envelope(result)["data"]
    assert data["dry_run"] is True
    assert data["runnable"] is True
    assert (data["provider"], data["model"]) == ("anthropic", "test-model")
    assert data["stdin_chars"] == 6
    assert data["skills"] == {"resolved": [], "missing": []}
    assert data["problems"] == []
    assert data["tool_count"] == len(data["tools"])


def test_dry_run_that_is_not_ready_exits_3_with_its_report() -> None:
    result = _sak("run", "--json", "--dry-run", "--no-mcp", "--with-skills", "nope", "x")
    assert result.exit_code == 3
    envelope = _envelope(result)
    assert envelope["ok"] is False
    assert envelope["data"]["skills"]["missing"] == ["nope"]
    assert len(envelope["data"]["problems"]) == (1 if envelope["data"]["runnable"] else 2)


# --- --optimize ----------------------------------------------------------------


@pytest.fixture
def optimizer(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock(
        return_value=OptimizationResult(
            final_response="final",
            status="PASS",
            iterations=1,
            history=[OptimizationIteration(1, "thinking", "draft", "PASS", "good")],
        )
    )
    monkeypatch.setattr("sakthai.agent.optimizer.optimize_solution", fake)
    return fake


def test_optimize_json_and_quiet(optimizer: MagicMock) -> None:
    data = _envelope(_sak("run", "--json", "--optimize", "x"))["data"]
    assert (data["answer"], data["stop_reason"], data["session_id"]) == ("final", "PASS", None)
    assert data["optimizer"]["history"][0]["response"] == "draft"
    assert (data["provider"], data["model"]) == ("anthropic", "test-model")
    assert _sak("run", "-q", "--optimize", "x").stdout == "final\n"


def test_optimize_reports_a_provider_the_model_name_does_not_tell(
    optimizer: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SAKTHAI_PROVIDER")
    result = _sak("run", "--json", "--optimize", "--model", "mystery-model", "x")
    assert optimizer.call_args.kwargs["provider"] is None
    assert isinstance(_envelope(result)["data"]["provider"], str)


@pytest.mark.parametrize(
    ("failure", "code", "exit_code"),
    [(RuntimeError("boom"), "AGENT_ERROR", 1), (KeyboardInterrupt(), "INTERRUPTED", 130)],
)
def test_optimize_failures(
    optimizer: MagicMock, failure: BaseException, code: str, exit_code: int
) -> None:
    optimizer.side_effect = failure
    result = _sak("run", "--json", "--optimize", "x")
    assert result.exit_code == exit_code
    assert _envelope(result)["error"]["code"] == code


# --- mcp ------------------------------------------------------------------------


def _configure(home: Path, servers: dict[str, Any]) -> None:
    (home / "mcp.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


@pytest.mark.parametrize("command", [["mcp", "ping"], ["mcp", "tools"]])
def test_mcp_with_no_servers(command: list[str]) -> None:
    for argv in (["--json", *command], [*command, "--json"]):
        result = _sak(*argv)
        assert result.exit_code == 0, result.output
        assert _envelope(result)["data"]["count"] == 0
    assert "No external MCP" in _sak(*command).stdout


def test_mcp_ping_reports_each_server(_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(_home, {name: {"command": name} for name in ("up", "mute", "down")})

    def _client(command: str, *_args: Any, **_kw: Any) -> MagicMock:
        client = MagicMock()
        client.ping.return_value = command == "up"
        if command == "down":
            client.start.side_effect = RuntimeError(f"refused {TOKEN}")
        return client

    monkeypatch.setattr("sakthai.mcp.StdioMCPClient", _client)
    data = _envelope(_sak("mcp", "ping", "--json"))["data"]
    assert {s["name"]: s["status"] for s in data["servers"]} == {
        "up": "pong",
        "mute": "no_pong",
        "down": "error",
    }
    assert (data["count"], data["reachable"]) == (3, 1)

    text = _sak("mcp", "ping").stdout
    assert "up: PONG\n" in text and "mute: NO PONG\n" in text and "down: ERROR (refused" in text
    assert TOKEN not in text
    assert _sak("mcp", "ping", "-q").stdout == ""


def test_mcp_ping_unknown_server() -> None:
    result = _sak("mcp", "ping", "nope", "--json")
    assert result.exit_code == 1
    assert "nope" in _envelope(result)["error"]["message"]


def test_mcp_tools_lists_name_and_description(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = Tool(
        name="srv__do",
        description="Does it",
        input_schema={"type": "object"},
        handler=lambda _args, _store: "done",
    )
    monkeypatch.setattr(
        "sakthai.mcp.manager.connect_servers", lambda **_kw: contextlib.nullcontext([tool])
    )
    data = _envelope(_sak("mcp", "tools", "--json"))["data"]
    assert data == {"tools": [{"name": "srv__do", "description": "Does it"}], "count": 1}


def test_registry_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = MagicMock(return_value=12)
    monkeypatch.setattr("sakthai.mcp.registry.sync", fake)
    url = "https://user:pass@registry.example"
    data = _envelope(_sak("mcp", "registry", "sync", "--url", url, "--json"))["data"]
    assert data["count"] == 12
    assert "pass" not in data["url"]
    assert fake.call_args.kwargs["base_url"] == url
    assert _sak("mcp", "registry", "sync", "-q").stdout == ""

    fake.side_effect = RegistryError("unreachable")
    result = _sak("mcp", "registry", "sync", "--json")
    assert result.exit_code == 1
    assert _envelope(result)["error"]["message"] == "unreachable"


def test_mcp_serve_takes_no_json_flag() -> None:
    """Its stdout is the JSON-RPC stream."""
    assert _sak("mcp", "serve", "--json").exit_code == 2
