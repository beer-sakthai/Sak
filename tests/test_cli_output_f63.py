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


@pytest.mark.parametrize(
    "args",
    [
        ["client", "list"],
        ["extensions", "list"],
        ["extensions", "validate"],
        ["lead", "list"],
        ["lead", "stats"],
        ["platform", "detect-deps", "-p", "."],
        ["quota", "status"],
        ["repo", "list"],
        ["repo", "map"],
        ["train", "list"],
        ["train", "openenv", "status"],
        ["train", "openenv", "benchmark", "--dry-run"],
        ["wiki", "status"],
        ["write", "--inspect"],
    ],
)
def test_f63b_commands_emit_envelope_and_honor_legacy_modes(
    args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    monkeypatch.setenv("SAKTHAI_EXTENSIONS_DIR", str(tmp_path / "extensions"))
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
    if isinstance(raw_flag, dict):
        assert raw_flag.get("schema") != "sak.cli/v1"

    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    res_env_legacy = runner.invoke(main, [*args, "--json"])
    assert res_env_legacy.exit_code == EXIT_OK, res_env_legacy.output
    raw_env = json.loads(res_env_legacy.output)
    if isinstance(raw_env, dict):
        assert raw_env.get("schema") != "sak.cli/v1"


def test_f63b_gateway_error_and_openenv_benchmark_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    res_gw = runner.invoke(main, ["gateway", "status", "--url", "http://127.0.0.1:59999", "--json"])
    assert res_gw.exit_code == EXIT_ERROR, res_gw.output
    gw_env = json.loads(res_gw.output)
    jsonschema.validate(instance=gw_env, schema=SCHEMA)
    assert gw_env["ok"] is False
    assert gw_env["error"] is not None
    assert gw_env["error"]["code"] == "GATEWAY_UNREACHABLE"

    fake_root = tmp_path / "openenv-rl-training"
    fake_root.mkdir()
    monkeypatch.setenv("SAKTHAI_OPENENV_ROOT", str(fake_root))

    import types

    def _fake_subproc_run(argv: list[str], **kwargs: object) -> object:
        assert "--json" in argv
        assert kwargs.get("env", {}).get("NO_COLOR") == "1"  # type: ignore[union-attr]
        return types.SimpleNamespace(returncode=0, stdout='{"score": 0.99}', stderr="")

    import sakthai.cli.train as train_mod

    monkeypatch.setattr(train_mod.subprocess, "run", _fake_subproc_run)
    res_bench = runner.invoke(main, ["train", "openenv", "benchmark", "--json", "--no-color"])
    assert res_bench.exit_code == EXIT_OK, res_bench.output
    bench_env = json.loads(res_bench.output)
    jsonschema.validate(instance=bench_env, schema=SCHEMA)
    assert bench_env["ok"] is True
    assert bench_env["data"] == {"score": 0.99}


@pytest.mark.parametrize("subcmd", ["models", "status"])
def test_f63b_gateway_http_401_envelope_and_legacy_compat(
    subcmd: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.cli.gateway as gw_mod

    body = {"error": "Unauthorized: Invalid or missing bearer token", "status": "error"}
    monkeypatch.setattr(gw_mod, "_make_request", lambda *a, **kw: (401, dict(body)))
    runner = CliRunner()

    # Envelope mode: structured GATEWAY_ERROR
    monkeypatch.delenv("SAK_JSON_LEGACY", raising=False)
    res_env = runner.invoke(main, ["gateway", subcmd, "--json"])
    assert res_env.exit_code == EXIT_ERROR, res_env.output
    env_payload = json.loads(res_env.output)
    jsonschema.validate(instance=env_payload, schema=SCHEMA)
    assert env_payload["ok"] is False
    assert env_payload["error"]["code"] == "GATEWAY_ERROR"
    assert env_payload["error"]["details"]["status_code"] == 401
    assert env_payload["error"]["details"]["response"]["status"] == "error"

    # --legacy-json flag: raw HTTP response body with exit 1
    res_flag = runner.invoke(main, ["gateway", subcmd, "--json", "--legacy-json"])
    assert res_flag.exit_code == EXIT_ERROR, res_flag.output
    flag_payload = json.loads(res_flag.output)
    assert flag_payload == body
    assert "schema" not in flag_payload

    # SAK_JSON_LEGACY=1 env var: raw HTTP response body with exit 1
    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    res_legacy_env = runner.invoke(main, ["gateway", subcmd, "--json"])
    assert res_legacy_env.exit_code == EXIT_ERROR, res_legacy_env.output
    env_raw_payload = json.loads(res_legacy_env.output)
    assert env_raw_payload == body
    assert "schema" not in env_raw_payload


def test_f63b_gateway_bench_failure_propagates_to_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "sakthai.gateway.bench.run_gateway_benchmark",
        lambda **kwargs: {
            "ok": False,
            "persona": "sakjules",
            "stream": False,
            "concurrency": 2,
            "requests": 4,
            "errors": 3,
            "wall_time_ms": 5.0,
            "requests_per_sec": 10.0,
            "total_tokens": 0,
            "tokens_per_sec": 0.0,
            "latency_ms": {"avg": 1.0, "p50": 1.0, "p95": 1.0, "p99": 1.0},
            "ttft_ms": {"avg": 1.0, "p50": 1.0, "p95": 1.0, "p99": 1.0},
        },
    )
    res = CliRunner().invoke(main, ["gateway", "bench", "--no-stream", "--json"])
    assert res.exit_code == EXIT_ERROR, res.output
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["ok"] is False
    assert payload["data"]["ok"] is False
    assert payload["data"]["errors"] == 3


def test_quota_status_formats_million_scale_tpm(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import sakthai.cli.quota as quota_cli

    summary = SimpleNamespace(
        model_id="gemini-4-neon",
        category="flagship",
        rpd_used=10,
        rpd_limit=1_000,
        rpd_percentage=1.0,
        rpm_used=2,
        rpm_limit=15,
        tpm_used=1_000_000,
        tpm_limit=1_500_000,
        status="OK",
    )

    class _FakeSentinel:
        def is_enabled(self) -> bool:
            return True

        def get_status_summaries(self, date_str: str | None = None) -> list[SimpleNamespace]:  # noqa: ARG002
            return [summary]

    monkeypatch.setattr(quota_cli, "get_quota_sentinel", lambda: _FakeSentinel())
    res = CliRunner().invoke(main, ["quota", "status"])
    assert res.exit_code == 0, res.output
    assert "1M / 1.5M" in res.output
