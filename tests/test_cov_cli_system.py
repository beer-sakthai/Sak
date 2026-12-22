"""Coverage-closing tests for ``sakthai.cli.system``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

import sakthai.cli.system as cli_system


def test_emit_json_report_and_exit_if_not_ready() -> None:
    @click.command()
    def _cmd() -> None:
        cli_system._emit_json_report({"b": 2, "a": 1})
        cli_system._exit_if_not_ready({"ready": False})

    runner = CliRunner()
    res = runner.invoke(_cmd)
    assert res.exit_code == cli_system.EXIT_NOT_READY
    assert json.loads(res.output.strip()) == {"a": 1, "b": 2}


def test_doctor_status_and_tools_default_output_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-dummy-for-test-only")
    cli_system.doctor.callback.__wrapped__(out=None)  # type: ignore[union-attr]
    cli_system.status.callback.__wrapped__(out=None)  # type: ignore[union-attr]
    cli_system.tools.callback.__wrapped__(out=None)  # type: ignore[union-attr]


def test_regenerate_web_token_warns_when_cache_refresh_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    class _ExplodingMod:
        _BEARER_TOKEN = "old"

        def __setattr__(self, name: str, value: Any) -> None:
            raise RuntimeError("cache broken")

    monkeypatch.setitem(sys.modules, "sakthai.web.server", _ExplodingMod())  # type: ignore[arg-type]
    runner = CliRunner()
    res = runner.invoke(cli_system.web_regen_token, input="y\n")
    assert res.exit_code == 0, res.output
    assert "Could not refresh in-process token cache" in res.output


def test_exit_if_not_ready_noop_when_ready() -> None:
    assert cli_system._exit_if_not_ready({"ready": True}) is None


def test_doctor_and_status_quiet_when_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_system, "check_env", lambda: {"ready": True})
    runner = CliRunner()

    res_doc = runner.invoke(cli_system.doctor, ["--quiet"])
    assert res_doc.exit_code == 0, res_doc.output
    assert res_doc.output == ""

    res_status = runner.invoke(cli_system.status, ["--quiet"])
    assert res_status.exit_code == 0, res_status.output
    assert res_status.output == ""
