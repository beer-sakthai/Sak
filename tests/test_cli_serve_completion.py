"""Unit tests for ``sakthai.cli.serve_cli`` and ``sakthai.cli.completion_cli``."""

from __future__ import annotations

import json
import sys
import types
from unittest.mock import MagicMock

import click
import pytest
from click.testing import CliRunner

from sakthai.cli.completion_cli import (
    SUPPORTED_SHELLS,
    completion_cmd,
    generate_completion_script,
)
from sakthai.cli.serve_cli import serve_cmd

# ── sak serve ────────────────────────────────────────────────────────────────


def test_serve_help_lists_all_subcommands() -> None:
    result = CliRunner().invoke(serve_cmd, ["--help"])
    assert result.exit_code == 0
    for name in ("web", "gateway", "telegram", "mcp", "dashboard"):
        assert name in result.output


def test_serve_web_delegates_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_server = MagicMock()
    serve_mock = MagicMock(return_value=fake_server)
    monkeypatch.setattr("sakthai.web.server.serve", serve_mock)

    result = CliRunner().invoke(serve_cmd, ["web"])

    assert result.exit_code == 0, result.output
    serve_mock.assert_called_once_with(host="127.0.0.1", port=3001)
    fake_server.serve_forever.assert_called_once_with()
    fake_server.server_close.assert_called_once_with()
    assert "127.0.0.1:3001" in result.output


def test_serve_web_forwards_flags_and_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_server = MagicMock()
    fake_server.serve_forever.side_effect = KeyboardInterrupt
    serve_mock = MagicMock(return_value=fake_server)
    monkeypatch.setattr("sakthai.web.server.serve", serve_mock)

    result = CliRunner().invoke(
        serve_cmd,
        ["web", "--host", "0.0.0.0", "--port", "4000", "--quiet", "--no-color"],
    )

    assert result.exit_code == 0, result.output
    serve_mock.assert_called_once_with(host="0.0.0.0", port=4000)
    fake_server.server_close.assert_called_once_with()
    assert result.output == ""


def test_serve_web_rejects_invalid_port() -> None:
    result = CliRunner().invoke(serve_cmd, ["web", "--port", "70000"])
    assert result.exit_code == 2


def test_serve_gateway_delegates_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = MagicMock(host="127.0.0.1", port=8080, default_persona="sakthai", bearer_token=None)
    resolve_mock = MagicMock(return_value=cfg)
    server_instance = MagicMock()
    server_cls = MagicMock(return_value=server_instance)

    monkeypatch.setattr("sakthai.cli.gateway.resolve_gateway_config", resolve_mock)
    monkeypatch.setattr("sakthai.cli.gateway.RuntimeGatewayServer", server_cls)

    result = CliRunner().invoke(serve_cmd, ["gateway"])

    assert result.exit_code == 0, result.output
    resolve_mock.assert_called_once_with(
        host="127.0.0.1",
        port=8080,
        bearer_token=None,
        cors_origin=None,
        default_persona="sakthai",
    )
    server_cls.assert_called_once_with(config=cfg)
    server_instance.start.assert_called_once_with(background=False)


def test_serve_gateway_forwards_all_options(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = MagicMock(
        host="0.0.0.0",
        port=9090,
        default_persona="sakjules",
        bearer_token="tok-123",
    )
    resolve_mock = MagicMock(return_value=cfg)
    server_instance = MagicMock()
    server_cls = MagicMock(return_value=server_instance)

    monkeypatch.setattr("sakthai.cli.gateway.resolve_gateway_config", resolve_mock)
    monkeypatch.setattr("sakthai.cli.gateway.RuntimeGatewayServer", server_cls)

    result = CliRunner().invoke(
        serve_cmd,
        [
            "gateway",
            "-h",
            "0.0.0.0",
            "-p",
            "9090",
            "-t",
            "tok-123",
            "--cors",
            "*",
            "--default-persona",
            "sakjules",
            "-q",
            "--no-color",
        ],
    )

    assert result.exit_code == 0, result.output
    resolve_mock.assert_called_once_with(
        host="0.0.0.0",
        port=9090,
        bearer_token="tok-123",
        cors_origin="*",
        default_persona="sakjules",
    )
    server_instance.start.assert_called_once_with(background=False)
    assert result.output == ""


def test_serve_telegram_delegates_to_bot_main(monkeypatch: pytest.MonkeyPatch) -> None:
    bot_main = MagicMock()
    fake_bot_mod = types.ModuleType("sakthai.telegram.bot")
    fake_bot_mod.main = bot_main  # type: ignore[attr-defined]

    monkeypatch.setattr("sakthai.cli.telegram.telegram_bot_token", lambda: "fake-token")
    monkeypatch.setitem(sys.modules, "sakthai.telegram.bot", fake_bot_mod)

    result = CliRunner().invoke(serve_cmd, ["telegram", "-q", "--no-color"])

    assert result.exit_code == 0, result.output
    bot_main.assert_called_once_with()


def test_serve_telegram_fails_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sakthai.cli.telegram.telegram_bot_token", lambda: None)

    result = CliRunner().invoke(serve_cmd, ["telegram"])

    assert result.exit_code == 1
    assert "TELEGRAM_BOT_TOKEN" in result.output


def test_serve_mcp_delegates_to_mcp_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    mcp_serve_mock = MagicMock()
    monkeypatch.setattr("sakthai.mcp.serve", mcp_serve_mock)

    result = CliRunner().invoke(serve_cmd, ["mcp", "-q", "--no-color"])

    assert result.exit_code == 0, result.output
    mcp_serve_mock.assert_called_once_with()


def test_serve_dashboard_dry_run_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    run_mock = MagicMock(return_value=0)
    monkeypatch.setattr("sakthai.cli.dashboard.run_repo_argv", run_mock)

    result = CliRunner().invoke(serve_cmd, ["dashboard", "--dry-run", "-q", "--no-color"])

    assert result.exit_code == 0, result.output
    run_mock.assert_called_once_with(
        ["npm", "run", "dev"],
        cwd="apps/sak_agent_dashboard",
        dry_run=True,
        quiet=True,
        no_color=True,
    )


def test_serve_dashboard_runs_with_npm(monkeypatch: pytest.MonkeyPatch) -> None:
    run_mock = MagicMock(return_value=0)
    monkeypatch.setattr("sakthai.cli.dashboard.shutil.which", lambda _: "/usr/bin/npm")
    monkeypatch.setattr("sakthai.cli.dashboard.run_repo_argv", run_mock)

    result = CliRunner().invoke(serve_cmd, ["dashboard"])

    assert result.exit_code == 0, result.output
    run_mock.assert_called_once_with(
        ["npm", "run", "dev"],
        cwd="apps/sak_agent_dashboard",
        dry_run=False,
        quiet=False,
        no_color=True,
    )


def test_serve_dashboard_propagates_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sakthai.cli.dashboard.shutil.which", lambda _: "/usr/bin/npm")
    monkeypatch.setattr("sakthai.cli.dashboard.run_repo_argv", lambda *a, **kw: 2)

    result = CliRunner().invoke(serve_cmd, ["dashboard"])

    assert result.exit_code == 2


# ── sak completion ───────────────────────────────────────────────────────────


def test_completion_help() -> None:
    result = CliRunner().invoke(completion_cmd, ["--help"])
    assert result.exit_code == 0
    for token in ("bash", "zsh", "fish", "--prog-name", "--json", "--quiet", "--no-color"):
        assert token in result.output


@pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
def test_completion_emits_valid_script(shell: str) -> None:
    result = CliRunner().invoke(completion_cmd, [shell])
    assert result.exit_code == 0, result.output
    assert "_SAK_COMPLETE" in result.output
    assert "sak" in result.output


def test_completion_custom_prog_name_and_case_insensitive_shell() -> None:
    result = CliRunner().invoke(completion_cmd, ["BASH", "--prog-name", "my-sak"])
    assert result.exit_code == 0, result.output
    assert "_MY_SAK_COMPLETE" in result.output
    assert "my-sak" in result.output


@pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
def test_completion_json_envelope(shell: str) -> None:
    result = CliRunner().invoke(completion_cmd, [shell, "--prog-name", "sakthai", "--json"])
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    assert envelope["error"] is None
    data = envelope["data"]
    assert data["shell"] == shell
    assert data["prog_name"] == "sakthai"
    assert "_SAKTHAI_COMPLETE" in data["script"]


def test_completion_legacy_json() -> None:
    result = CliRunner().invoke(completion_cmd, ["zsh", "--json", "--legacy-json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert set(payload.keys()) == {"shell", "prog_name", "script"}
    assert payload["shell"] == "zsh"
    assert payload["prog_name"] == "sak"
    assert "_SAK_COMPLETE" in payload["script"]


def test_completion_quiet_and_compact_json() -> None:
    quiet_res = CliRunner().invoke(completion_cmd, ["fish", "--quiet"])
    assert quiet_res.exit_code == 0
    assert quiet_res.output == ""

    compact_res = CliRunner().invoke(completion_cmd, ["fish", "--json", "--quiet"])
    assert compact_res.exit_code == 0
    lines = compact_res.output.strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["data"]["shell"] == "fish"


def test_completion_rejects_invalid_shell() -> None:
    result = CliRunner().invoke(completion_cmd, ["powershell"])
    assert result.exit_code == 2


def test_generate_completion_script_unsupported_shell_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("click.shell_completion.get_completion_class", lambda _s: None)
    with pytest.raises(click.ClickException, match="Unsupported shell: bash"):
        generate_completion_script("bash")

    result = CliRunner().invoke(completion_cmd, ["bash", "--json"])
    assert result.exit_code == 1
    envelope = json.loads(result.output)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "CLI_ERROR"
    assert "Unsupported shell: bash" in envelope["error"]["message"]
