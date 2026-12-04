"""Tests for Phase 3/F6.3 uniform output contract across legacy --json commands."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from click.testing import CliRunner

from sakthai.cli import main
from sakthai.cli._output import EXIT_ERROR, EXIT_OK

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "schemas" / "cli-envelope.schema.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize(
    "args",
    [
        ["eval", "personas"],
        ["eval", "tasks"],
        ["team", "list"],
        ["mcp", "list"],
        ["ci", "audit"],
    ],
)
def test_f63a_commands_emit_envelope_and_honor_legacy_modes(
    args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == EXIT_OK, f"{args} failed ({res.exit_code}): {res.output}"
    envelope = json.loads(res.output)
    jsonschema.validate(instance=envelope, schema=SCHEMA)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    assert envelope["error"] is None

    res_quiet = runner.invoke(main, [*args, "-q", "--json"])
    assert res_quiet.exit_code == EXIT_OK, res_quiet.output
    quiet_env = json.loads(res_quiet.output)
    jsonschema.validate(instance=quiet_env, schema=SCHEMA)
    assert quiet_env["ok"] is True

    res_flag_legacy = runner.invoke(main, [*args, "--json", "--legacy-json"])
    assert res_flag_legacy.exit_code == EXIT_OK, res_flag_legacy.output
    raw_flag = json.loads(res_flag_legacy.output)
    assert raw_flag == envelope["data"]

    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    res_env_legacy = runner.invoke(main, [*args, "--json"])
    assert res_env_legacy.exit_code == EXIT_OK, res_env_legacy.output
    raw_env = json.loads(res_env_legacy.output)
    assert raw_env == envelope["data"]


def test_f63a_team_show_missing_error_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    res = runner.invoke(main, ["team", "show", "nonexistent-pipeline", "--json"])
    assert res.exit_code == EXIT_ERROR, res.output
    envelope = json.loads(res.output)
    jsonschema.validate(instance=envelope, schema=SCHEMA)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is False
    assert envelope["error"] is not None
    assert envelope["error"]["code"] == "NOT_FOUND"
