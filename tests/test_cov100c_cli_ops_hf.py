"""Phase 4 coverage tests for cli/write, cli/onboard, cli/train, hf, and cycle/ops_daemon."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import click
import pytest
from click.testing import CliRunner

import sakthai.cli.onboard as cli_onboard
import sakthai.cli.train as cli_train
import sakthai.cli.write as cli_write
import sakthai.cycle.ops_daemon as ops_daemon
import sakthai.hf as sak_hf
from sakthai.auth import AuthError
from sakthai.cli import main


def test_cli_write_tty_prompt_and_json_empty_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    runner = CliRunner()

    res_json = runner.invoke(main, ["write", "--json"])
    assert res_json.exit_code != 0
    assert "USAGE_ERROR" in res_json.output

    async def _fake_generate(prompt: str, **kwargs: Any) -> Any:
        return SimpleNamespace(
            content=f"rewritten: {prompt}",
            source="fallback",
            summary="",
            usage={},
            error=None,
            output=f"rewritten: {prompt}",
            text=f"rewritten: {prompt}",
            mode="fallback",
            model="test-model",
            provider="anthropic",
            evaluations=[],
            passed=True,
            warnings=[],
            to_dict=lambda: {"content": f"rewritten: {prompt}", "mode": "fallback"},
        )

    monkeypatch.setattr(cli_write, "generate_writing_with_agentcontrol", _fake_generate)
    res_prompt = runner.invoke(main, ["write"], input="draft hello\n")
    assert res_prompt.exit_code == 0, res_prompt.output
    assert "rewritten: draft hello" in res_prompt.output


def test_cli_onboard_oauth_error_env_restore_and_snapshot_oserror(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(click, "prompt", lambda *a, **k: "oauth")
    monkeypatch.setattr(
        "sakthai.oauth.login_provider",
        lambda *a, **k: (_ for _ in ()).throw(AuthError("login failed")),
    )
    spec = cli_onboard.ProviderSpec("codex", "Codex", "OPENAI_API_KEY")
    with pytest.raises(click.ClickException, match="login failed"):
        cli_onboard._ask_credentials(spec)

    monkeypatch.delenv("SAK_TEMP_TEST_VAR", raising=False)
    cli_onboard._restore({"SAK_TEMP_TEST_VAR": "restored-val"})
    assert cli_onboard.os.environ.get("SAK_TEMP_TEST_VAR") == "restored-val"
    monkeypatch.delenv("SAK_TEMP_TEST_VAR", raising=False)

    oauth_file = tmp_path / "oauth.json"
    oauth_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("sakthai.oauth.oauth_store_path", lambda: oauth_file)
    orig_read_text = Path.read_text

    def _boom_read(self: Path, *a: Any, **k: Any) -> str:
        if self == oauth_file:
            raise OSError("unreadable")
        return orig_read_text(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", _boom_read)
    assert cli_onboard._snapshot_oauth_store() == (True, None)


def test_cli_train_openenv_benchmark_json_non_json_stdout_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli_train, "_require_openenv_root", lambda dry_run=False: tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="plain non-json output", stderr=""),
    )
    runner = CliRunner()
    res = runner.invoke(cli_train.openenv_benchmark, ["--json"])
    assert res.exit_code == 0, res.output
    assert "plain non-json output" in res.output


def test_hf_charge_value_error_and_missing_card_metadata() -> None:
    assert sak_hf._is_charge_sufficient("not-a-number%") is False
    ds = sak_hf.hf_validate_dataset_card_metadata("# No YAML frontmatter\n")
    assert ds["valid"] is False and ds["card_type"] == "dataset"
    sp = sak_hf.hf_validate_space_metadata("# No YAML frontmatter\n")
    assert sp["valid"] is False and sp["card_type"] == "space"


def test_ops_daemon_default_db_corrupt_details_and_evening_briefing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    daemon = ops_daemon.FamilyHeartbeatDaemon()
    assert daemon.db_path == tmp_path / "memory" / "family_heartbeat.db"

    with sqlite3.connect(daemon.db_path) as conn:
        conn.execute(
            "INSERT INTO heartbeats (persona, status, details, timestamp) VALUES (?, ?, ?, ?)",
            ("sakthai", "ok", "{bad-json", 1700000000),
        )
        conn.commit()
    rows = daemon.get_recent_heartbeats(limit=5)
    assert rows and rows[0]["details"] == {}

    scheduler = ops_daemon.TelegramDigestScheduler()
    payload = scheduler.build_digest_payload(digest_type="evening")
    assert "Evening Wrap-Up" in payload["text"]
