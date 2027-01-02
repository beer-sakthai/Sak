"""Exhaustiveness guard and F6.4 contract checks across the entire Sak CLI tree."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

from sakthai.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def _walk_leaf_commands(cmd: click.Command, prefix: str = "") -> list[tuple[str, click.Command]]:
    name = f"{prefix} {cmd.name}".strip() if prefix else "sak"
    if isinstance(cmd, click.Group):
        ctx = click.Context(cmd)
        out: list[tuple[str, click.Command]] = []
        for sub_name in cmd.list_commands(ctx):
            sub = cmd.get_command(ctx, sub_name)
            if sub is not None:
                out.extend(_walk_leaf_commands(sub, name))
        return out
    return [(name, cmd)]


def test_every_json_command_uses_output_options_contract() -> None:
    offenders: list[str] = []
    json_cmds: list[str] = []
    for full_name, cmd in _walk_leaf_commands(main):
        opts = {o for p in cmd.params if isinstance(p, click.Option) for o in p.opts}
        if "--json" in opts:
            json_cmds.append(full_name)
            if not {"-q", "--no-color", "--legacy-json"}.issubset(opts):
                offenders.append(full_name)
    assert offenders == [], f"Commands with raw --json bypassing @output_options: {offenders}"
    assert len(json_cmds) >= 84
    assert {"sak run", "sak mcp ping", "sak mcp tools", "sak mcp registry sync"} <= set(json_cmds)
    assert "sak mcp serve" not in json_cmds  # its stdout is the JSON-RPC stream


def test_passthrough_and_server_commands_support_quiet_and_no_color() -> None:
    required = {
        "sak repo run",
        "sak dashboard dev",
        "sak dashboard build",
        "sak dashboard test",
        "sak dashboard install",
        "sak dashboard gen-types",
        "sak train sft",
        "sak train dataset",
        "sak train eval",
        "sak train export",
        "sak train deploy",
        "sak train openenv verify",
        "sak train openenv test",
        "sak train openenv baselines",
        "sak train openenv grpo",
        "sak train openenv a2a",
        "sak telegram serve",
        "sak telegram send",
        "sak telegram verify",
        "sak telegram setup-vm",
        "sak chat",
        "sak web serve",
        "sak gateway serve",
        "sak mcp serve",
    }
    by_name = dict(_walk_leaf_commands(main))
    missing = [
        name
        for name in sorted(required)
        if not {"-q", "--quiet", "--no-color"}.issubset(
            {o for p in by_name[name].params if isinstance(p, click.Option) for o in p.opts}
        )
    ]
    assert missing == [], f"Passthrough/server commands missing -q/--no-color: {missing}"


def test_output_contract_doc_exists_and_matches_schema() -> None:
    doc = REPO_ROOT / "docs" / "cli-output-contract.md"
    assert doc.is_file(), "docs/cli-output-contract.md is missing"
    content = doc.read_text(encoding="utf-8")
    for required_token in (
        "sak.cli/v1",
        "SAK_JSON_LEGACY",
        "--legacy-json",
        "NO_COLOR",
        "schemas/cli-envelope.schema.json",
    ):
        assert required_token in content, f"Missing contract token {required_token!r} in doc"


def test_passthrough_and_server_quiet_mode_behavior(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()

    res_repo = runner.invoke(
        main, ["repo", "run", "diagnose-personas", "--dry-run", "-q", "--no-color"]
    )
    assert res_repo.exit_code == 0
    assert res_repo.output == ""

    res_dash = runner.invoke(main, ["dashboard", "test", "--dry-run", "-q", "--no-color"])
    assert res_dash.exit_code == 0
    assert res_dash.output == ""

    res_tg = runner.invoke(main, ["telegram", "verify", "--dry-run", "-q"])
    assert res_tg.exit_code == 0
    assert res_tg.output == ""

    res_sft = runner.invoke(main, ["train", "sft", "--dry-run", "-q"])
    assert res_sft.exit_code == 0
    assert res_sft.output == ""

    from sakthai.gateway.server import RuntimeGatewayServer

    monkeypatch.setattr(
        RuntimeGatewayServer,
        "start",
        lambda self, background=False: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    res_gw = runner.invoke(main, ["gateway", "serve", "--port", "8092", "-q", "--no-color"])
    assert res_gw.exit_code == 0
    assert res_gw.output == ""

    class _FakeWebServer:
        def serve_forever(self) -> None:
            raise KeyboardInterrupt()

        def server_close(self) -> None:
            pass

    monkeypatch.setattr("sakthai.web.server.serve", lambda host, port: _FakeWebServer())
    res_web = runner.invoke(main, ["web", "serve", "--port", "8093", "-q", "--no-color"])
    assert res_web.exit_code == 0
    assert res_web.output == ""


def test_mcp_serve_accepts_passthrough_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[bool] = []
    monkeypatch.setattr("sakthai.mcp.serve", lambda: called.append(True))
    res = CliRunner().invoke(main, ["mcp", "serve", "-q", "--no-color"])
    assert res.exit_code == 0
    assert called == [True]
    _ = Any
