"""Branch-closing tests for ``agent/coordinator.py`` and ``scripts/verify_hf_upload.py``.

Covers soul-prefix composition, token caps, unknown personas on the delegation
path, MCP connection fallback, intent-keyword tie-breaking, and the Hugging
Face asset verifier's URL, DNS and entry-point branches.
"""

from __future__ import annotations

import runpy
import socket
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sakthai.agent import coordinator
from sakthai.agent.loop import AgentResult
from sakthai.memory.store import MemoryStore
from sakthai.scripts import verify_hf_upload

# --- coordinator: kwargs resolution ------------------------------------------


def test_resolve_kwargs_joins_soul_prefix_with_system_prompt() -> None:
    kwargs = coordinator.resolve_persona_agent_kwargs(
        "sakthai", "task", store=MemoryStore(":memory:"), system_prompt="EXTRA"
    )

    prefix = kwargs["system_prompt_prefix"]
    assert prefix.endswith("\n\nEXTRA")
    assert len(prefix) > len("\n\nEXTRA")


def test_resolve_kwargs_uses_only_system_prompt_when_soul_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    persona_dir = tmp_path / "sakthai"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("   \n", encoding="utf-8")
    monkeypatch.setattr(coordinator, "PERSONAS_DIR", tmp_path)

    kwargs = coordinator.resolve_persona_agent_kwargs(
        "sakthai", "task", store=MemoryStore(":memory:"), system_prompt="ONLY"
    )

    assert kwargs["system_prompt_prefix"] == "ONLY"


def test_resolve_kwargs_forwards_max_tokens() -> None:
    kwargs = coordinator.resolve_persona_agent_kwargs(
        "sakthai", "task", store=MemoryStore(":memory:"), max_tokens=123
    )

    assert kwargs["max_tokens"] == 123


def test_run_persona_task_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        coordinator.run_persona_task("nobody", "task", store=MemoryStore(":memory:"))


# --- coordinator: MCP fallback -----------------------------------------------


def test_run_persona_task_continues_without_mcp_when_connection_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sakthai.mcp.manager as manager

    def boom(**_kwargs: object) -> None:
        raise ConnectionError("no server")

    monkeypatch.setattr(manager, "connect_servers", boom)
    monkeypatch.delenv("SAKTHAI_MCP_CONFIG", raising=False)
    result = AgentResult(text="plain", iterations=1, stop_reason="end_turn", usage={})

    with patch.object(coordinator, "run_agent", return_value=result) as mock_run:
        out = coordinator.run_persona_task(
            "saksee", "task", store=MemoryStore(":memory:"), allow_mcp=True
        )

    assert out.text == "plain"
    assert "tools" not in mock_run.call_args.kwargs


def test_run_persona_task_restores_mcp_config_env_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sakthai.mcp.manager as manager

    def boom(**_kwargs: object) -> None:
        raise ImportError("missing extra")

    monkeypatch.setattr(manager, "connect_servers", boom)
    monkeypatch.setenv("SAKTHAI_MCP_CONFIG", "/tmp/custom-mcp.json")
    result = AgentResult(text="ok", iterations=1, stop_reason="end_turn", usage={})

    with patch.object(coordinator, "run_agent", return_value=result):
        coordinator.run_persona_task(
            "saksee", "task", store=MemoryStore(":memory:"), allow_mcp=True
        )

    import os

    assert os.environ["SAKTHAI_MCP_CONFIG"] == "/tmp/custom-mcp.json"


# --- coordinator: intent envelope tie-breaking -------------------------------


def test_classify_prefers_earlier_persona_when_it_matches_more_keywords() -> None:
    envelope = coordinator.classify_intent_envelope("hugging face dataset scrape")

    assert envelope["recommended_persona"] == "sakthai"


# --- verify_hf_upload --------------------------------------------------------


def test_verify_url_rejects_url_without_hostname() -> None:
    assert verify_hf_upload.verify_url("https://", "Res") is False


def test_verify_url_honours_explicit_port(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_getaddrinfo(host: str, port: int, **_kw: object) -> list[tuple[object, ...]]:
        seen["port"] = port
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with patch("subprocess.run", return_value=MagicMock(stdout="200")) as run:
        assert verify_hf_upload.verify_url("https://example.com:8443/x", "Res") is True

    assert seen["port"] == 8443
    assert "example.com:8443:93.184.216.34" in run.call_args.args[0]


def test_verify_url_reports_unparseable_resolved_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 443))],
    )

    assert verify_hf_upload.verify_url("https://example.com/x", "Res") is False


def test_verify_url_uses_first_public_address_when_several_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 443)),
        ],
    )
    with patch("subprocess.run", return_value=MagicMock(stdout="200")) as run:
        assert verify_hf_upload.verify_url("https://example.com/x", "Res") is True

    assert "example.com:443:93.184.216.34" in run.call_args.args[0]


def test_script_entry_point_exits_with_usage_when_no_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = Path(verify_hf_upload.__file__)
    monkeypatch.setattr(sys, "argv", ["verify_hf_upload.py"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(script), run_name="__main__")

    assert exc.value.code == 1
