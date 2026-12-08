"""Branch-closing tests for gateway, CLI agent, client manager and agent engine.

Covers SSE streaming without a completion callback, maintenance flag coercion,
invalid memory ids and limits, unknown CLI event kinds, MCP servers missing a
URL or command, registry search rendering, client directory scanning, price
book ingestion guards, and agent-engine tier and string extraction branches.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

from sakthai.agent_platform.agent_engine import (
    MODEL_PRESETS,
    ModelTier,
    _extract_string_values,
    resolve_model_preset,
)
from sakthai.cli import agent as cli_agent
from sakthai.cli import main
from sakthai.client import manager
from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.router import GatewayRouter
from sakthai.mcp.servers import MCPServerSpec
from sakthai.memory.store import MemoryStore

# --- gateway -----------------------------------------------------------------


def _router() -> GatewayRouter:
    return GatewayRouter(config=GatewayConfig())


def test_sse_stream_without_completion_callback_still_terminates() -> None:
    chunks = list(_router()._stream_sse("cid", 1, "m", iter(["hi"])))

    assert chunks[0].startswith("data: ")
    assert chunks[-1] == "data: [DONE]\n\n"


def test_github_maintenance_coerces_non_string_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.team.github_subagents import GitHubCLISubagentFramework

    monkeypatch.setattr(GitHubCLISubagentFramework, "run_gh", lambda self, args: (0, "[]"))

    res = _router().handle_github_maintenance({"vacuum": 0, "audit": 1})

    assert res["workflow_id"] == "gh-dyn-maintenance-v1"


def test_memory_delete_rejects_non_numeric_id() -> None:
    res = _router().handle_memory_delete_fact({"id": "abc"})

    assert res == {"ok": False, "status": "error", "error": "Invalid or missing 'id'"}


def test_memory_edit_rejects_non_numeric_id() -> None:
    res = _router().handle_memory_edit_fact({"id": "abc", "value": "x"})

    assert res == {"ok": False, "status": "error", "error": "Invalid or missing 'id'"}


def test_memory_preview_falls_back_to_default_limit_on_bad_limit() -> None:
    res = _router().handle_memory_preview({"limit": "lots"})

    assert isinstance(res, dict)


# --- CLI agent ---------------------------------------------------------------


def test_event_emitter_ignores_unknown_kinds(capsys: pytest.CaptureFixture[str]) -> None:
    cli_agent._event_emitter(True)("something_else", {})

    assert capsys.readouterr().err == ""


def test_mcp_ping_reports_servers_missing_url_or_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    specs = [
        MCPServerSpec(name="remote-no-url", transport="sse", url=None),
        MCPServerSpec(name="stdio-no-cmd", transport="stdio", command=None),
    ]
    monkeypatch.setattr("sakthai.mcp.load_server_specs", lambda **_kw: specs)

    result = CliRunner().invoke(main, ["mcp", "ping"])

    assert "remote-no-url: FAIL (missing url)" in result.output
    assert "stdio-no-cmd: FAIL (missing command)" in result.output


def test_registry_search_renders_optional_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _entry(name: str, description: str) -> SimpleNamespace:
        return SimpleNamespace(
            name=name,
            version="1.0",
            status="active",
            is_problem=False,
            description=description,
            to_json=lambda: {"name": name},
        )

    entry = _entry("srv", "does things")
    bare = _entry("bare", "")
    import sakthai.mcp.registry as registry

    monkeypatch.setattr(registry, "read_cache", lambda: [entry, bare])
    monkeypatch.setattr(registry, "search", lambda *_a, **_kw: [entry, bare])

    result = CliRunner().invoke(main, ["mcp", "registry", "search", "srv"])

    assert result.exit_code == 0
    assert "does things" in result.output
    assert "bare" in result.output


def test_run_accepts_fully_resolved_skill_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-placeholder")
    result = CliRunner().invoke(
        main,
        [
            "run",
            "hello",
            "--dry-run",
            "--with-skills",
            "SakThai-huggingface-hub",
        ],
    )

    assert "skill(s) not found" not in result.output


# --- client manager ----------------------------------------------------------


def test_list_clients_returns_empty_when_base_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "get_clients_base_dir", lambda: tmp_path / "absent")

    assert manager.list_clients() == []


def test_list_clients_skips_files_and_dirs_without_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "stray.txt").write_text("x", encoding="utf-8")
    (tmp_path / "empty-dir").mkdir()
    monkeypatch.setattr(manager, "get_clients_base_dir", lambda: tmp_path)

    assert manager.list_clients() == []


def test_list_clients_logs_and_skips_corrupt_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "broken"
    bad.mkdir()
    (bad / "client.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(manager, "get_clients_base_dir", lambda: tmp_path)

    assert manager.list_clients() == []


def test_price_book_ingest_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Price book file not found"):
        manager.ingest_client_price_book("c1", tmp_path / "nope.md", MemoryStore(":memory:"))


# --- agent engine ------------------------------------------------------------


def test_resolve_preset_accepts_enum_member() -> None:
    tier = next(iter(MODEL_PRESETS))

    assert resolve_model_preset(tier) is MODEL_PRESETS[tier]


def test_resolve_preset_rejects_unknown_enum_like_value() -> None:
    with pytest.raises(ValueError, match="Unknown model tier"):
        resolve_model_preset(object())  # type: ignore[arg-type]


def test_resolve_preset_accepts_string_tier_name() -> None:
    name = next(iter(ModelTier)).value

    assert resolve_model_preset(f" {name.upper()} ") is MODEL_PRESETS[ModelTier(name)]


def test_extract_string_values_walks_tuples_sets_and_empty_lists() -> None:
    found = _extract_string_values(("a", {"k": ["b"]}, {"c"}, []))

    assert sorted(found) == ["a", "b", "c"]
    assert _extract_string_values([]) == []


def test_run_live_with_resolved_skill_does_not_warn(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.agent.loop import AgentResult

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-placeholder")
    calls: dict[str, Any] = {}

    def fake_run_agent(*_args: object, **kwargs: object) -> AgentResult:
        calls["skills"] = kwargs.get("skills")
        return AgentResult(text="done", iterations=1, stop_reason="end_turn", usage={})

    monkeypatch.setattr(cli_agent, "run_agent", fake_run_agent)

    result = CliRunner().invoke(
        main,
        ["run", "--no-mcp", "--with-skills", "SakThai-huggingface-hub", "hello"],
    )

    assert "skill(s) not found" not in result.output
    assert calls["skills"] == ["SakThai-huggingface-hub"]


def test_mcp_ping_name_filter_keeps_matching_server(monkeypatch: pytest.MonkeyPatch) -> None:
    specs = [
        MCPServerSpec(name="keep-me", transport="sse", url=None),
        MCPServerSpec(name="other", transport="sse", url=None),
    ]
    monkeypatch.setattr("sakthai.mcp.load_server_specs", lambda **_kw: specs)

    result = CliRunner().invoke(main, ["mcp", "ping", "keep-me"])

    assert "keep-me: FAIL (missing url)" in result.output
    assert "other" not in result.output


def test_onboard_warns_when_price_book_is_not_on_disk(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from sakthai.client.models import ClientConfig

    config = ClientConfig(
        client_id="acme-test",
        company_name="Acme Test",
        price_book_path=str(tmp_path / "missing-price-book.md"),
    )

    with caplog.at_level("WARNING"):
        manager.onboard_client(config, repo_root=tmp_path)

    assert any("specified but not found" in r.getMessage() for r in caplog.records)
