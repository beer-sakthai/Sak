"""Tests for Phase 3/F6.2 uniform output contract across memory, sessions, skills, and cycle."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from click.testing import CliRunner

import sakthai.agent.loop as loop_mod
from sakthai.cli import main
from sakthai.cli._output import EXIT_ERROR, EXIT_OK
from sakthai.config import memory_db_path, sessions_dir
from sakthai.memory.store import MemoryStore

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "schemas" / "cli-envelope.schema.json").read_text(
        encoding="utf-8"
    )
)


def _invoke_json(runner: CliRunner, args: list[str]) -> dict[str, Any]:
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == EXIT_OK, f"{args} failed ({res.exit_code}): {res.output}"
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["schema"] == "sak.cli/v1"
    assert payload["ok"] is True
    assert payload["error"] is None
    return payload


def _invoke_json_error(
    runner: CliRunner, args: list[str], *, expected_exit: int = EXIT_ERROR
) -> dict[str, Any]:
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == expected_exit, f"{args} returned {res.exit_code}: {res.output}"
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["ok"] is False
    assert payload["error"] is not None
    return payload


def test_memory_learn_recall_show_search_stats_healthcheck_forget_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    learned = _invoke_json(runner, ["learn", "Python 3.12", "--kind", "fact", "--key", "py"])
    fact_id = learned["data"]["id"]
    assert isinstance(fact_id, int)

    notes = tmp_path / "notes.md"
    notes.write_text("- Fact A\n* Fact B\n1. Fact C\n# comment\n", encoding="utf-8")
    batch = _invoke_json(runner, ["learn", "--file", str(notes)])
    assert batch["data"]["count"] == 3

    empty_notes = tmp_path / "empty.md"
    empty_notes.write_text("# only comments\n\n", encoding="utf-8")
    empty_batch = _invoke_json(runner, ["learn", "--file", str(empty_notes)])
    assert empty_batch["data"]["count"] == 0

    recalled = _invoke_json(runner, ["recall", "Python"])
    assert any(f["id"] == fact_id for f in recalled["data"]["facts"])

    shown = _invoke_json(runner, ["memory", "show"])
    assert shown["data"]["facts"]

    searched = _invoke_json(runner, ["memory", "search", "Python"])
    assert searched["data"]["facts"]

    stats = _invoke_json(runner, ["memory", "stats"])
    assert stats["data"]["facts"]["total"] >= 4

    hc = _invoke_json(runner, ["memory", "healthcheck"])
    assert hc["data"]["ok"] is True

    dedup = _invoke_json(runner, ["memory", "deduplicate", "--dry-run"])
    assert dedup["data"]["dry_run"] is True

    cons = _invoke_json(runner, ["memory", "consolidate", "--age", "0"])
    assert isinstance(cons["data"]["consolidated_facts"], int)

    # Observation forget + missing errors
    with MemoryStore(memory_db_path()) as store:
        obs_id = store.add_observation("obs to delete", weight=1.0)
    obs_res = _invoke_json(runner, ["memory", "forget-obs", str(obs_id)])
    assert obs_res["data"]["deleted"] is True

    err_fact = _invoke_json_error(runner, ["memory", "forget", "999999"])
    assert err_fact["error"]["code"] == "NOT_FOUND"
    err_obs = _invoke_json_error(runner, ["memory", "forget-obs", "999999"])
    assert err_obs["error"]["code"] == "NOT_FOUND"

    # Compact quiet JSON on mutation
    res = runner.invoke(main, ["memory", "forget", str(fact_id), "-q", "--json"])
    assert res.exit_code == EXIT_OK
    assert len(res.output.strip().splitlines()) == 1
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["data"]["deleted"] is True


def test_memory_export_import_backup_family_sync_pull_and_consolidate_sessions_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = CliRunner()

    # Backup before DB exists -> NOT_FOUND envelope
    err_bk = _invoke_json_error(runner, ["memory", "backup"])
    assert err_bk["error"]["code"] == "NOT_FOUND"

    _invoke_json(runner, ["learn", "seed fact"])
    bk = _invoke_json(runner, ["memory", "backup"])
    assert Path(bk["data"]["backup_path"]).is_file()

    snap = tmp_path / "snap.json"
    exp = _invoke_json(runner, ["memory", "export", str(snap)])
    assert exp["data"]["facts_count"] >= 1

    # Import --replace without --yes under --json must fail cleanly with CONFIRMATION_REQUIRED
    err_imp = _invoke_json_error(runner, ["memory", "import", str(snap), "--replace"])
    assert err_imp["error"]["code"] == "CONFIRMATION_REQUIRED"

    imp = _invoke_json(runner, ["memory", "import", str(snap), "--replace", "--yes"])
    assert imp["data"]["mode"] == "replace"

    fam = _invoke_json(runner, ["memory", "family"])
    assert isinstance(fam["data"]["facts"], list)

    # consolidate-sessions: empty, corrupt + extraction + error warnings
    cs_empty = _invoke_json(runner, ["memory", "consolidate-sessions"])
    assert cs_empty["data"]["status"] == "no_logs"

    s_dir = sessions_dir()
    s_dir.mkdir(parents=True, exist_ok=True)
    (s_dir / "0001_bad.json").write_text("{not-json", encoding="utf-8")
    (s_dir / "0002_ok.json").write_text(
        json.dumps({"task": "t", "result": {"text": "r"}}), encoding="utf-8"
    )
    monkeypatch.setattr(
        loop_mod, "run_agent", lambda *a, **k: types.SimpleNamespace(text="User likes tea")
    )
    cs = _invoke_json(runner, ["memory", "consolidate-sessions"])
    assert cs["data"]["facts_learned"] == 1
    assert any("0001_bad.json" in w for w in cs["warnings"])

    (s_dir / "0001_bad.json").unlink()
    cs_again = _invoke_json(runner, ["memory", "consolidate-sessions"])
    assert cs_again["data"]["status"] == "already_consolidated"

    monkeypatch.setattr("sakthai.memory.sync.sync_memory_to_git", lambda remote=None: "synced-ok")
    monkeypatch.setattr("sakthai.memory.sync.pull_memory_from_git", lambda remote=None: "pulled-ok")
    sync_res = _invoke_json(runner, ["memory", "sync"])
    assert sync_res["data"]["result"] == "synced-ok"
    pull_res = _invoke_json(runner, ["memory", "pull"])
    assert pull_res["data"]["result"] == "pulled-ok"


def test_memory_stats_and_family_legacy_json_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = CliRunner()
    runner.invoke(main, ["learn", "legacy check"])

    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    res_stats = runner.invoke(main, ["memory", "stats", "--json"])
    assert res_stats.exit_code == EXIT_OK
    raw_stats = json.loads(res_stats.output)
    assert "schema" not in raw_stats and "facts" in raw_stats

    res_fam = runner.invoke(main, ["memory", "family", "--json"])
    assert res_fam.exit_code == EXIT_OK
    raw_fam = json.loads(res_fam.output)
    assert "schema" not in raw_fam and "facts" in raw_fam and "observations" in raw_fam
