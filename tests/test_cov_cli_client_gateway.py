"""Coverage-closing tests for ``sakthai.cli.client`` and ``sakthai.cli.gateway``."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.client as cli_client
import sakthai.cli.gateway as cli_gateway
from sakthai.cli import main as cli


def test_client_onboard_prompts_for_missing_id_and_company(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setattr(
        cli_client,
        "onboard_client",
        lambda cfg: SimpleNamespace(
            client_id=cfg.client_id,
            workspace_dir=str(tmp_path / cfg.client_id),
            env_file=str(tmp_path / ".env"),
            memory_db=str(tmp_path / "memory.db"),
            ingested_facts_count=0,
            service_file=None,
            compose_file=None,
            success=True,
        ),
    )
    runner = CliRunner()
    res = runner.invoke(cli, ["client", "onboard"], input="acme-co\nAcme Corp\n")
    assert res.exit_code == 0
    assert "acme-co" in res.output


def test_gateway_models_json_error_when_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*a: Any, **k: Any) -> Any:
        raise ConnectionError("refused")

    monkeypatch.setattr(cli_gateway, "_make_request", _boom)
    runner = CliRunner()
    res = runner.invoke(cli, ["gateway", "models", "--json"])
    assert res.exit_code != 0
    payload = json.loads(res.output)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "GATEWAY_UNREACHABLE"
