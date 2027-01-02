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
from sakthai.cli._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE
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
    runner: CliRunner,
    args: list[str],
    *,
    expected_exit: int = EXIT_ERROR,
    expect_error_obj: bool = True,
) -> dict[str, Any]:
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == expected_exit, f"{args} returned {res.exit_code}: {res.output}"
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["ok"] is False
    if expect_error_obj:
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

    cons = _invoke_json(runner, ["memory", "consolidate", "--age", "86400"])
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
    err_imp = _invoke_json_error(
        runner, ["memory", "import", str(snap), "--replace"], expected_exit=EXIT_USAGE
    )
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


def test_cycle_sessions_skills_json_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    # Cycle commands
    c_status = _invoke_json(runner, ["cycle", "status"])
    assert "stage" in c_status["data"] and "number" in c_status["data"]
    c_list = _invoke_json(runner, ["cycle", "list"])
    assert len(c_list["data"]["stages"]) == 6
    c_next = _invoke_json(runner, ["cycle", "next"])
    assert c_next["data"]["number"] == 2
    c_set = _invoke_json(runner, ["cycle", "set", "dream"])
    assert c_set["data"]["stage"] == "dream"
    c_bad = _invoke_json_error(runner, ["cycle", "set", "not-a-stage"], expected_exit=EXIT_USAGE)
    assert c_bad["error"]["code"] == "USAGE_ERROR"

    # Sessions commands (empty -> populated -> show -> search -> clean)
    s_empty = _invoke_json(runner, ["sessions", "list"])
    assert s_empty["data"]["sessions"] == []

    s_dir = sessions_dir()
    s_dir.mkdir(parents=True, exist_ok=True)
    (s_dir / "100_demo.json").write_text(
        json.dumps(
            {
                "timestamp": 100.0,
                "model": "claude-haiku-4-5",
                "usage": {"total_tokens": 42},
                "task": "check contract",
                "result": {"text": "all good", "iterations": 1, "stop_reason": "end_turn"},
                "messages": [],
            }
        ),
        encoding="utf-8",
    )
    s_list = _invoke_json(runner, ["sessions", "list"])
    assert s_list["data"]["count"] == 1
    s_show = _invoke_json(runner, ["sessions", "show", "100_demo"])
    assert s_show["data"]["session_id"] == "100_demo"
    s_missing = _invoke_json_error(runner, ["sessions", "show", "missing-id"])
    assert s_missing["error"]["code"] == "NOT_FOUND"
    s_search = _invoke_json(runner, ["sessions", "search", "contract"])
    assert s_search["data"]["count"] == 1

    # sessions clean --json without --yes -> CONFIRMATION_REQUIRED
    s_need_yes = _invoke_json_error(
        runner, ["sessions", "clean", "--older-than", "1s"], expected_exit=EXIT_USAGE
    )
    assert s_need_yes["error"]["code"] == "CONFIRMATION_REQUIRED"

    res_clean = runner.invoke(
        main, ["sessions", "clean", "--older-than", "1s", "--yes", "-q", "--json"]
    )
    assert res_clean.exit_code == EXIT_OK
    assert len(res_clean.output.strip().splitlines()) == 1
    clean_payload = json.loads(res_clean.output)
    jsonschema.validate(instance=clean_payload, schema=SCHEMA)
    assert clean_payload["data"]["deleted"] == 1

    # Skills commands (with isolated SKILLS_DIR for create/sync-sakking)
    import sakthai.cli.skills as skills_mod

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", skills_dir)

    sk_created = _invoke_json(runner, ["skills", "create", "demo-skill", "--category", "ops"])
    assert sk_created["data"]["name"] == "demo-skill"

    sk_show = _invoke_json(runner, ["skills", "show", "demo-skill"])
    assert sk_show["data"]["name"] == "demo-skill"
    sk_missing = _invoke_json_error(runner, ["skills", "show", "no-such-skill"])
    assert sk_missing["error"]["code"] == "NOT_FOUND"

    sk_list = _invoke_json(runner, ["skills", "list", "--source", "skills"])
    assert sk_list["data"]["total"] == 1
    assert sk_list["data"]["skills"][0]["name"] == "demo-skill"

    sk_val = _invoke_json(runner, ["skills", "validate", "--source", "library"])
    assert sk_val["data"]["valid"] is True

    # Invalid skill should fail validation with exit 1 and ok=False
    bad_dir = skills_dir / "broken-skill"
    bad_dir.mkdir()
    (bad_dir / "SKILL.md").write_text("not frontmatter", encoding="utf-8")
    sk_fail = _invoke_json_error(
        runner, ["skills", "validate", "--source", "skills"], expect_error_obj=False
    )
    assert sk_fail["data"]["valid"] is False
    assert sk_fail["data"]["count"] >= 1

    sk_naming = _invoke_json(runner, ["skills", "validate", "--naming"])
    assert sk_naming["data"]["mode"] == "naming" and sk_naming["data"]["valid"] is True

    # sync-sakking missing dir -> NOT_FOUND error envelope
    sk_sync_err = _invoke_json_error(
        runner, ["skills", "sync-sakking", "--sakking-home", str(tmp_path / "nope")]
    )
    assert sk_sync_err["error"]["code"] == "NOT_FOUND"

    sakking_src = tmp_path / "sakking-skills"
    sakking_src.mkdir()
    sk_sync = _invoke_json(
        runner, ["skills", "sync-sakking", "--sakking-home", str(sakking_src), "--dry-run"]
    )
    assert sk_sync["data"]["dry_run"] is True


def test_memory_sync_supermemory_json_captures_child_output_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.config as config_mod
    import sakthai.memory.sync as sync_mod

    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setattr(config_mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync_mod, "sync_memory_to_git", lambda remote=None: "synced-ok")

    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script_path = scripts_dir / "regenerate-supermemory-canonicals.py"
    script_path.write_text(
        'print("regenerate-supermemory-canonicals\\nSummary: removed 0 fact(s) and 0 observation(s).")\n',
        encoding="utf-8",
    )

    runner = CliRunner()
    res = runner.invoke(main, ["memory", "sync", "--supermemory", "--json", "--no-color"])
    assert res.exit_code == EXIT_OK, res.output
    assert "regenerate-supermemory-canonicals" not in res.output
    envelope = json.loads(res.output)
    jsonschema.validate(instance=envelope, schema=SCHEMA)
    assert envelope["ok"] is True
    assert envelope["data"]["supermemory"] is True
    assert envelope["data"]["result"] == "synced-ok"

    # Failing child script emits SUPERMEMORY_FAILED envelope in --json and clean error in -q
    script_path.write_text(
        'import sys\nsys.stderr.write("dedup boom\\n")\nsys.exit(1)\n',
        encoding="utf-8",
    )
    res_err = runner.invoke(main, ["memory", "sync", "--supermemory", "--json"])
    assert res_err.exit_code == EXIT_ERROR, res_err.output
    err_env = json.loads(res_err.output)
    jsonschema.validate(instance=err_env, schema=SCHEMA)
    assert err_env["ok"] is False
    assert err_env["error"]["code"] == "SUPERMEMORY_FAILED"
    assert "dedup boom" in err_env["error"]["message"]
    assert "dedup boom" in err_env["error"]["details"]["stderr"]
    assert err_env["error"]["details"]["returncode"] == 1

    res_quiet_err = runner.invoke(main, ["memory", "sync", "--supermemory", "-q"])
    assert res_quiet_err.exit_code == EXIT_ERROR, res_quiet_err.output
    assert "dedup boom" in res_quiet_err.output
    assert "Sync failed:" not in res_quiet_err.output
