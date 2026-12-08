"""Phase 4 coverage tests for guardrails, orchestrator, loop, providers, capability, MCP, memory, client."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import sakthai.agent.capability as capability
import sakthai.agent.guardrails as guardrails
import sakthai.agent.loop as agent_loop
import sakthai.agent.providers as providers
import sakthai.mcp.manager as mcp_manager
import sakthai.memory.session_search as session_search
import sakthai.team.orchestrator as orchestrator
from sakthai.client.models import ClientConfig
from sakthai.mcp.servers import MCPServerSpec
from sakthai.team.handoff import AgentName, HandoffValidationError


def test_guardrails_remaining_wildcard_parser_chroot_and_find_branches() -> None:
    assert guardrails._is_sensitive_path("/etc/foo*") is True
    assert guardrails._is_sensitive_path("*.txt", allow_local=False) is True

    spans = guardrails._split_unquoted_pipes("! echo hi | cat")
    assert len(spans) == 2

    inner_p, _ = guardrails._unwrap_shell_group("( (echo a) && echo b )")
    assert inner_p is not None and "(echo a)" in inner_p
    inner_b, _ = guardrails._unwrap_shell_group("{ { echo a; } && echo b; }")
    assert inner_b is not None and "{ echo a; }" in inner_b
    inner_bang, _ = guardrails._unwrap_shell_group("{ ! echo a; }")
    assert inner_bang is not None and "! echo a" in inner_bang

    res_chroot = guardrails._check_destructive_tokens(["chroot", "/etc", "ls"])
    assert res_chroot is not None and res_chroot.action == guardrails.GuardrailAction.DENY
    assert "chroot" in (res_chroot.reason or "")

    paths = guardrails._extract_find_starting_paths(
        ["find", "-f", "/etc", "-exec", "rm", "{}", ";"], 1, 3
    )
    assert paths == ["/etc"]


def test_team_orchestrator_beer_lookup_unknown_agent_and_multi_recipient_dispatch() -> None:
    beer = orchestrator._record_for(AgentName.BEER.value)
    assert beer.name == AgentName.BEER

    with pytest.raises(HandoffValidationError, match="Unknown registered agent"):
        orchestrator._record_for("nonexistent-agent")

    orch = orchestrator.HandoffOrchestrator()
    env = SimpleNamespace(recipient=(AgentName.SAKJULES, AgentName.SAKSEE))
    with pytest.raises(HandoffValidationError, match="dispatch_parallel"):
        orch.dispatch(env)  # type: ignore[arg-type]


def test_loop_and_providers_codex_and_opencode_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (
        agent_loop._resolve_model_name(agent_loop.DEFAULT_MODEL, "codex")
        == agent_loop.DEFAULT_CODEX_MODEL
    )
    assert (
        agent_loop._resolve_model_name(agent_loop.DEFAULT_MODEL, "opencode")
        == agent_loop.DEFAULT_OPENCODE_MODEL
    )

    monkeypatch.setattr(agent_loop, "anthropic_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "gemini_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "openai_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "gateway_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "huggingface_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "codex_credential_source", lambda: "codex_cli")
    monkeypatch.setattr(agent_loop, "opencode_credential_source", lambda: None)
    assert agent_loop.resolve_run_model(model=None, provider=None) == (
        "codex",
        agent_loop.DEFAULT_CODEX_MODEL,
    )

    monkeypatch.setattr(agent_loop, "codex_credential_source", lambda: None)
    monkeypatch.setattr(agent_loop, "opencode_credential_source", lambda: "opencode_cli")
    assert agent_loop.resolve_run_model(model=None, provider=None) == (
        "opencode",
        agent_loop.DEFAULT_OPENCODE_MODEL,
    )

    for var in ("OLLAMA_HOST", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(providers, "anthropic_credential_source", lambda: None)
    monkeypatch.setattr(providers, "openai_credential_source", lambda: None)
    monkeypatch.setattr(providers, "gateway_credential_source", lambda: None)
    monkeypatch.setattr(providers, "huggingface_credential_source", lambda: None)
    monkeypatch.setattr(providers, "local_credential_source", lambda: None)
    monkeypatch.setattr(providers, "codex_credential_source", lambda: "codex_cli")
    monkeypatch.setattr(providers, "opencode_credential_source", lambda: None)
    assert providers._detect_from_credentials() == "codex"

    monkeypatch.setattr(providers, "codex_credential_source", lambda: None)
    monkeypatch.setattr(providers, "opencode_credential_source", lambda: "opencode_cli")
    assert providers._detect_from_credentials() == "opencode"


def test_capability_missed_pattern_and_persist_oserror(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    probe = capability.CapabilityProbeTask(
        task_id="p1",
        domain=capability.CapabilityDomain.TRAINING_INFERENCE,
        target_level=capability.CapabilityLevel.ASSISTED,
        description="Gradient clipping probe",
        prompt="Explain gradient clipping",
        required_keywords=["gradient"],
        expected_patterns=[r"norm\s+clipping"],
    )
    res = capability.evaluate_probe_response(
        probe,
        "gradient descent optimization discussion with plenty of detail to exceed the minimum response length threshold.",
    )
    assert any("Missed pattern:" in item for item in res.failed_criteria)

    assessment = capability.CapabilityAssessment(
        model_or_persona="sakthai",
        phase=list(capability.LifecyclePhase)[0],
        timestamp=1700000000.0,
        domains={},
        overall_highest_level=capability.CapabilityLevel.ASSISTED,
        alert_triggered=False,
    )
    monkeypatch.setattr(capability, "sakthai_home", lambda: tmp_path)
    (tmp_path / "evals").mkdir(parents=True, exist_ok=True)
    (tmp_path / "evals" / "capability_history.jsonl").mkdir()
    capability._record_capability_assessment(assessment)


def test_session_search_snippet_miss_and_non_dict_json(tmp_path: Path) -> None:
    snippet = session_search._snippet("line1\nline2", "absent")
    assert snippet == "line1 line2"

    (tmp_path / "list.json").write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    (tmp_path / "valid.json").write_text(
        json.dumps({"id": "s1", "task": "hello world", "result": {"text": "done"}}),
        encoding="utf-8",
    )
    hits = session_search.search_sessions("hello", sessions_dir=tmp_path)
    assert len(hits) == 1


def test_client_config_validation_tuple_users_and_short_token_masking() -> None:
    with pytest.raises(ValueError, match="client_id cannot be empty"):
        ClientConfig(client_id="!!!", company_name="Acme")

    cfg = ClientConfig.from_dict(
        {
            "client_id": "acme",
            "company_name": "Acme",
            "telegram_allowed_user_ids": (101, 202),
            "telegram_bot_token": "short",
        }
    )
    assert cfg.telegram_allowed_user_ids == (101, 202)
    masked = cfg.mask_sensitive()
    assert masked["telegram_bot_token"] == "***"


def test_mcp_manager_skips_missing_command_and_applies_allowed_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_allowed: list[Any] = []

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.name = kwargs.get("name", "fake")

        def start(self) -> None:
            return None

        def close(self) -> None:
            return None

        def as_tools(self, prefix: str = "", allowed_tools: Any = None) -> list[Any]:
            seen_allowed.append((prefix, allowed_tools))
            return []

    monkeypatch.setattr(mcp_manager, "StdioMCPClient", _FakeClient)
    monkeypatch.setattr(
        mcp_manager.MCPServerValidator, "validate_server_config", lambda cfg, lvl: (True, "")
    )
    specs = [
        MCPServerSpec(name="empty-cmd", transport="stdio", command=None, args=[]),
        MCPServerSpec(
            name="scoped",
            transport="stdio",
            command="echo",
            args=["ok"],
            tools=["only_one"],
        ),
    ]
    with mcp_manager.connect_servers(specs):
        pass
    assert seen_allowed == [("scoped__", ["only_one"])]
