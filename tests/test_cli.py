"""Integration tests for the click CLI (``sakthai ...``).

Every command is driven through ``CliRunner`` against the real command group.
An autouse fixture pins ``SAKTHAI_HOME`` to a tmp dir so memory/cycle/dashboard
commands never touch the developer's real ~/.sakthai. External effects (git,
the agent loop, the MCP serve loop) are monkeypatched — nothing here reaches the
network or spawns a subprocess.
"""

from __future__ import annotations

import itertools
import json
import sys
import time
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.agent as agent_mod
import sakthai.cli.skills as skills_mod
import sakthai.cli.system as system_mod
from sakthai.cli import main
from sakthai.config import memory_db_path
from sakthai.memory.store import MemoryStore


@pytest.fixture(autouse=True)
def _isolated_home(sakthai_home: Path) -> Path:
    """Redirect SAKTHAI_HOME for every CLI test (memory.db lands in tmp)."""
    return sakthai_home


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _write_skill(root: Path, name: str, body: str = "Body.") -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True)
    md = skill_dir / "SKILL.md"
    md.write_text(
        f"---\nname: {name}\ndescription: a {name} skill\nversion: 1.0.0\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return md


# -- top level -----------------------------------------------------------


def test_version(runner: CliRunner) -> None:
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "sak" in result.output


def test_help_lists_commands(runner: CliRunner) -> None:
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    for cmd in ("learn", "recall", "memory", "run", "mcp", "cycle", "skills"):
        assert cmd in result.output


# -- learn / recall ------------------------------------------------------


def test_learn_persists_fact(runner: CliRunner) -> None:
    result = runner.invoke(main, ["learn", "the sky is blue"])
    assert result.exit_code == 0
    # Behavior, not phrasing: the fact is actually in the store.
    with MemoryStore() as store:
        assert any("sky is blue" in f.value for f in store.list_facts())


def test_learn_requires_value_or_file(runner: CliRunner) -> None:
    result = runner.invoke(main, ["learn"])
    assert result.exit_code != 0
    assert "exactly one" in result.output


def test_learn_from_file(runner: CliRunner, tmp_path: Path) -> None:
    facts_file = tmp_path / "facts.md"
    facts_file.write_text(
        "# heading (ignored)\n- apple\n* banana\n1. cherry\nplain line\n\n",
        encoding="utf-8",
    )
    result = runner.invoke(main, ["learn", "--file", str(facts_file)])
    assert result.exit_code == 0
    # The 4 bullet/numbered/plain lines are learned; the heading is skipped.
    with MemoryStore() as store:
        values = {f.value for f in store.list_facts()}
    assert {"apple", "banana", "cherry", "plain line"} <= values
    assert "heading (ignored)" not in " ".join(values)


def test_learn_from_file_empty_no_facts(runner: CliRunner, tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.md"
    empty_file.write_text("# only a heading\n\n  \n", encoding="utf-8")
    result = runner.invoke(main, ["learn", "--file", str(empty_file)])
    assert result.exit_code == 0
    assert "No valid facts found in file." in result.output


def test_recall_finds_match(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "espresso is strong"])
    result = runner.invoke(main, ["recall", "espresso"])
    assert result.exit_code == 0
    assert "espresso is strong" in result.output


def test_recall_no_match(runner: CliRunner) -> None:
    result = runner.invoke(main, ["recall", "nonexistent-token"])
    assert result.exit_code == 0
    assert "no matches found" in result.output


def test_recall_shows_observations(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        store.add_observation("important pattern observed")
    result = runner.invoke(main, ["recall", "important"])
    assert result.exit_code == 0
    assert "important pattern observed" in result.output
    assert "Observations" in result.output


def test_recall_requires_query_or_tag(runner: CliRunner) -> None:
    result = runner.invoke(main, ["recall"])
    assert result.exit_code != 0
    assert "exactly one" in result.output


def test_recall_by_tag(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "ship it", "--tag", "work"])
    result = runner.invoke(main, ["recall", "--tag", "work"])
    assert result.exit_code == 0
    assert "ship it" in result.output


# -- memory subgroup -----------------------------------------------------


def test_memory_show_empty(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "show"])
    assert result.exit_code == 0
    assert "memory is empty" in result.output


def test_memory_show_lists_facts(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "fact one"])
    result = runner.invoke(main, ["memory", "show"])
    assert result.exit_code == 0
    assert "fact one" in result.output


def test_memory_show_with_observations(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        store.add_observation("a recurring pattern", weight=1.5)
    result = runner.invoke(main, ["memory", "show"])
    assert result.exit_code == 0
    assert "a recurring pattern" in result.output
    assert "Observations" in result.output


def test_memory_stats_json(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "a fact"])
    result = runner.invoke(main, ["memory", "stats", "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    assert envelope["data"]["facts"]["total"] == 1


def test_memory_stats_human_readable(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "stat fact", "--kind", "note", "--tag", "work"])
    result = runner.invoke(main, ["memory", "stats"])
    assert result.exit_code == 0
    assert "Memory stats" in result.output
    assert "note" in result.output
    assert "work" in result.output


def test_memory_stats_shows_observation_averages(runner: CliRunner, sakthai_home: Path) -> None:
    """memory stats shows avg weight/confidence line when observations exist (cli/memory.py:163)."""
    from sakthai.config import memory_db_path

    db = memory_db_path()
    with MemoryStore(db) as store:
        store.add_observation("user is a developer", weight=0.8, confidence=0.9)
    result = runner.invoke(main, ["memory", "stats"])
    assert result.exit_code == 0
    assert "avg weight" in result.output
    assert "avg confidence" in result.output


def test_memory_forget(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "deletable"])
    with MemoryStore() as store:
        fact_id = store.list_facts()[0].id
    ok = runner.invoke(main, ["memory", "forget", str(fact_id)])
    assert ok.exit_code == 0
    # The fact is actually gone, not just reported gone.
    with MemoryStore() as store:
        assert all(f.id != fact_id for f in store.list_facts())
    missing = runner.invoke(main, ["memory", "forget", "99999"])
    assert missing.exit_code == 1
    assert "no fact with id 99999" in missing.output


def test_memory_backup(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "back me up"])
    result = runner.invoke(main, ["memory", "backup"])
    assert result.exit_code == 0
    assert "backup created:" in result.output


def test_memory_backup_no_db(runner: CliRunner, sakthai_home: Path) -> None:
    db = memory_db_path()
    if db.exists():
        db.unlink()
    result = runner.invoke(main, ["memory", "backup"])
    assert result.exit_code != 0
    assert "No memory database exists yet" in result.output


def test_memory_healthcheck(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "x"])
    result = runner.invoke(main, ["memory", "healthcheck"])
    assert result.exit_code == 0
    assert "integrity check:" in result.output


def test_memory_export_then_import(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "exported fact"])
    snap = tmp_path / "snap.json"
    exp = runner.invoke(main, ["memory", "export", str(snap)])
    assert exp.exit_code == 0
    assert snap.is_file()
    imp = runner.invoke(main, ["memory", "import", str(snap)])
    assert imp.exit_code == 0
    assert "imported" in imp.output


def test_memory_export_refuses_overwrite(runner: CliRunner, tmp_path: Path) -> None:
    snap = tmp_path / "exists.json"
    snap.write_text("{}", encoding="utf-8")
    result = runner.invoke(main, ["memory", "export", str(snap)])
    assert result.exit_code != 0
    assert "already exists" in result.output


def test_memory_deduplicate_none(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "deduplicate"])
    assert result.exit_code == 0
    assert "No duplicate facts found." in result.output


def test_memory_deduplicate_verbose_facts(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        store.add_fact("dup value", kind="pref", key="color")
        store.add_fact("dup value2", kind="pref", key="color")
    result = runner.invoke(main, ["memory", "deduplicate", "--verbose"])
    assert result.exit_code == 0
    assert "duplicate fact" in result.output
    assert "- id" in result.output


def test_memory_deduplicate_verbose_observations(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        store.add_observation("dup obs")
        store.add_observation("dup obs")
    result = runner.invoke(main, ["memory", "deduplicate", "--verbose"])
    assert result.exit_code == 0
    assert "duplicate observation" in result.output
    assert "- id" in result.output


def test_memory_search_finds_match(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "espresso is delicious"])
    result = runner.invoke(main, ["memory", "search", "espresso"])
    assert result.exit_code == 0
    assert "espresso is delicious" in result.output


def test_memory_search_shows_observations(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        store.add_observation("searchable observation about espresso")
    result = runner.invoke(main, ["memory", "search", "espresso"])
    assert result.exit_code == 0
    assert "searchable observation about espresso" in result.output
    assert "Observations" in result.output


def test_memory_search_no_match(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "search", "xyzzy-no-match"])
    assert result.exit_code == 0
    assert "no matches found" in result.output


def test_memory_forget_obs(runner: CliRunner) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        obs_id = store.add_observation("temporary observation")
    result = runner.invoke(main, ["memory", "forget-obs", str(obs_id)])
    assert result.exit_code == 0
    assert "forgotten" in result.output


def test_memory_forget_obs_missing(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "forget-obs", "99999"])
    assert result.exit_code == 1
    assert "no observation with id 99999" in result.output


def test_memory_consolidate_no_old_facts(runner: CliRunner) -> None:
    runner.invoke(main, ["learn", "fresh fact"])
    result = runner.invoke(main, ["memory", "consolidate"])
    assert result.exit_code == 0
    assert "no older facts found" in result.output


def test_memory_consolidate_moves_old_facts(runner: CliRunner, sakthai_home: Path) -> None:
    from sakthai.memory.store import MemoryStore

    with MemoryStore() as store:
        fid = store.add_fact("very old fact")
        two_days_ago = int(time.time()) - 2 * 86400
        store._conn.execute("UPDATE facts SET updated_at = ? WHERE id = ?", (two_days_ago, fid))
        store._conn.commit()
    result = runner.invoke(main, ["memory", "consolidate"])
    assert result.exit_code == 0
    assert "consolidated" in result.output
    assert "1" in result.output


def test_memory_export_csv_format(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "csv fact"])
    snap = tmp_path / "export.csv"
    result = runner.invoke(main, ["memory", "export", str(snap), "--format", "csv"])
    assert result.exit_code == 0
    assert snap.is_file()
    content = snap.read_text(encoding="utf-8")
    assert "csv fact" in content
    assert content.startswith("type,")


def test_memory_export_jsonl_format(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "jsonl fact"])
    snap = tmp_path / "export.jsonl"
    result = runner.invoke(main, ["memory", "export", str(snap), "--format", "jsonl"])
    assert result.exit_code == 0
    assert snap.is_file()
    content = snap.read_text(encoding="utf-8")
    assert "jsonl fact" in content
    import json as _json

    for line in content.splitlines():
        if line.strip():
            _json.loads(line)  # every line must be valid JSON


def test_memory_export_force_overwrites(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "some fact"])
    snap = tmp_path / "existing.json"
    snap.write_text("{}", encoding="utf-8")
    result = runner.invoke(main, ["memory", "export", str(snap), "--force"])
    assert result.exit_code == 0
    assert snap.is_file()
    import json as _json

    data = _json.loads(snap.read_text(encoding="utf-8"))
    assert "facts" in data


def test_memory_import_replace_mode(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "original fact"])
    snap = tmp_path / "snap.json"
    runner.invoke(main, ["memory", "export", str(snap)])
    runner.invoke(main, ["learn", "extra fact that will be wiped"])
    result = runner.invoke(main, ["memory", "import", str(snap), "--replace", "--yes"])
    assert result.exit_code == 0
    assert "replace" in result.output


def test_memory_import_invalid_json(runner: CliRunner, tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    result = runner.invoke(main, ["memory", "import", str(bad)])
    assert result.exit_code != 0
    assert "could not read snapshot" in result.output


def test_memory_import_invalid_snapshot_contents(runner: CliRunner, tmp_path: Path) -> None:
    bad = tmp_path / "invalid.json"
    bad.write_text(json.dumps({"version": 999, "facts": [], "observations": []}), encoding="utf-8")
    result = runner.invoke(main, ["memory", "import", str(bad)])
    assert result.exit_code != 0
    assert "invalid snapshot" in result.output


def test_memory_import_replace_prompts_without_yes(runner: CliRunner, tmp_path: Path) -> None:
    runner.invoke(main, ["learn", "original"])
    snap = tmp_path / "snap.json"
    runner.invoke(main, ["memory", "export", str(snap)])
    # Invoke --replace without --yes; answer 'y' at the prompt.
    result = runner.invoke(main, ["memory", "import", str(snap), "--replace"], input="y\n")
    assert result.exit_code == 0
    assert "imported" in result.output


def test_memory_sync_git(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(
        sync_mod, "sync_memory_to_git", lambda remote=None: "Synced locally to Git repository."
    )
    result = runner.invoke(main, ["memory", "sync"])
    assert result.exit_code == 0
    assert "Synced" in result.output


def test_memory_sync_http(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(
        sync_mod,
        "sync_memory_via_http",
        lambda url, api_key=None: f"Synced to HTTP endpoint: {url}",
    )
    result = runner.invoke(main, ["memory", "sync", "--http-url", "http://example.com/sync"])
    assert result.exit_code == 0
    assert result.output.splitlines()[-1] == "Synced to HTTP endpoint: http://example.com/sync"


def test_memory_sync_failure_exits_nonzero(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(
        sync_mod,
        "sync_memory_to_git",
        lambda remote=None: (_ for _ in ()).throw(RuntimeError("push failed")),
    )
    result = runner.invoke(main, ["memory", "sync"])
    assert result.exit_code != 0
    assert "push failed" in result.output


def test_memory_pull_git(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import sakthai.memory.sync as sync_mod

    received: list[str | None] = []

    def _fake_pull(remote: str | None = None) -> str:
        received.append(remote)
        return "Merged 3 facts from remote."

    monkeypatch.setattr(sync_mod, "pull_memory_from_git", _fake_pull)
    result = runner.invoke(main, ["memory", "pull", "--remote", "git@example.com:mem.git"])
    assert result.exit_code == 0
    assert "Merged 3 facts" in result.output
    assert received == ["git@example.com:mem.git"]


def test_memory_pull_failure_exits_nonzero(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.memory.sync as sync_mod

    def _fail(remote: str | None = None) -> str:
        raise RuntimeError("fetch failed")

    monkeypatch.setattr(sync_mod, "pull_memory_from_git", _fail)
    result = runner.invoke(main, ["memory", "pull"])
    assert result.exit_code != 0
    assert "fetch failed" in result.output


def test_memory_sync_json_redacts_remote_credentials(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(sync_mod, "sync_memory_to_git", lambda remote=None: "Synced.")
    result = runner.invoke(
        main,
        ["memory", "sync", "--json", "--remote", "https://alice:s3cr3tpw@example.invalid/r.git"],
    )
    assert result.exit_code == 0
    assert "s3cr3tpw" not in result.output
    assert json.loads(result.output)["data"]["remote"] == "https://[REDACTED]@example.invalid/r.git"


def test_memory_pull_json_redacts_remote_credentials(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(sync_mod, "pull_memory_from_git", lambda remote=None: "Pulled.")
    result = runner.invoke(
        main,
        ["memory", "pull", "--json", "--remote", "https://alice:s3cr3tpw@example.invalid/r.git"],
    )
    assert result.exit_code == 0
    assert "s3cr3tpw" not in result.output
    assert json.loads(result.output)["data"]["remote"] == "https://[REDACTED]@example.invalid/r.git"


def test_memory_sync_supermemory_flag(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess

    import sakthai.memory.sync as sync_mod

    # Create a fake script so the subprocess.run call has a real target
    fake_script = tmp_path / "regenerate-supermemory-canonicals.py"
    fake_script.write_text("", encoding="utf-8")

    import sakthai.config as config_mod

    monkeypatch.setattr(config_mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync_mod, "sync_memory_to_git", lambda remote=None: "Synced locally.")

    run_calls: list[list[str]] = []

    def fake_subprocess_run(cmd: list[str], **kwargs: object) -> object:
        run_calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)
    result = runner.invoke(main, ["memory", "sync", "--supermemory"])
    assert result.exit_code == 0
    assert "supermemory" in result.output.lower()
    assert any("regenerate-supermemory-canonicals.py" in str(c) for c in run_calls)


# -- system commands -----------------------------------------------------


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        (["doctor"], "SakThai Doctor"),
        (["status"], "SakThai Status"),
        (["tools"], "learn"),
    ],
)
def test_system_commands_run(runner: CliRunner, args: list[str], needle: str) -> None:
    result = runner.invoke(main, args)
    assert result.exit_code == 0
    assert needle in result.output


@pytest.mark.parametrize("command", ["doctor", "status"])
def test_system_commands_json_is_deterministic_and_secret_free(
    runner: CliRunner, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-print-this-secret")
    result = runner.invoke(main, [command, "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    report = envelope["data"]
    assert report["ready"] is True
    assert report["auth"]["anthropic_ok"] is True
    assert "do-not-print-this-secret" not in result.output

    # SAK_JSON_LEGACY / --legacy-json backward compatibility
    legacy_res = runner.invoke(main, [command, "--json", "--legacy-json"])
    assert legacy_res.exit_code == 0
    legacy_report = json.loads(legacy_res.output)
    assert legacy_report["ready"] is True
    assert legacy_report["auth"]["anthropic_ok"] is True


@pytest.mark.parametrize("command", ["doctor", "status"])
def test_system_commands_json_exit_nonzero_when_not_ready(
    runner: CliRunner, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = system_mod.check_env()
    report["memory"] = {
        "db_exists": True,
        "db_writable": False,
        "fact_count": None,
        "observation_count": None,
        "error": "database is locked",
    }
    report["ready"] = False
    monkeypatch.setattr(system_mod, "check_env", lambda: report)
    result = runner.invoke(main, [command, "--json"])
    assert result.exit_code == 3
    envelope = json.loads(result.output)
    assert envelope["ok"] is False
    assert envelope["data"]["ready"] is False


# -- cycle ---------------------------------------------------------------


def test_cycle_status_defaults_to_dream(runner: CliRunner) -> None:
    result = runner.invoke(main, ["cycle", "status"])
    assert result.exit_code == 0
    assert "DREAM" in result.output
    assert "1/6" in result.output


def test_cycle_next_advances(runner: CliRunner) -> None:
    result = runner.invoke(main, ["cycle", "next"])
    assert result.exit_code == 0
    assert "HOPE" in result.output


def test_cycle_set_forward_skip_requires_force(runner: CliRunner) -> None:
    # From the default DREAM, jumping to TRUST skips stages and is refused.
    result = runner.invoke(main, ["cycle", "set", "trust"])
    assert result.exit_code != 0
    assert "Refusing to skip" in result.output
    status = runner.invoke(main, ["cycle", "status"])
    assert "DREAM" in status.output


def test_cycle_set_forward_skip_with_force(runner: CliRunner) -> None:
    result = runner.invoke(main, ["cycle", "set", "trust", "--force"])
    assert result.exit_code == 0
    # State persists across invocations: a fresh status reports the new stage.
    status = runner.invoke(main, ["cycle", "status"])
    assert "TRUST" in status.output


def test_cycle_set_one_step_forward_allowed(runner: CliRunner) -> None:
    # DREAM -> HOPE is a single step; no --force needed.
    result = runner.invoke(main, ["cycle", "set", "hope"])
    assert result.exit_code == 0
    status = runner.invoke(main, ["cycle", "status"])
    assert "HOPE" in status.output


def test_cycle_set_backward_allowed(runner: CliRunner) -> None:
    runner.invoke(main, ["cycle", "set", "growth", "--force"])
    # Going back to an earlier stage is always allowed.
    result = runner.invoke(main, ["cycle", "set", "dream"])
    assert result.exit_code == 0
    status = runner.invoke(main, ["cycle", "status"])
    assert "DREAM" in status.output


def test_cycle_set_invalid(runner: CliRunner) -> None:
    result = runner.invoke(main, ["cycle", "set", "bogus"])
    assert result.exit_code != 0
    assert "Unknown stage" in result.output


def test_cycle_list_marks_current(runner: CliRunner) -> None:
    runner.invoke(main, ["cycle", "set", "care", "--force"])
    result = runner.invoke(main, ["cycle", "list"])
    assert result.exit_code == 0
    assert "▶" in result.output
    assert "CARE" in result.output


# -- skills (roots redirected to tmp) ------------------------------------


@pytest.fixture
def skill_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    skills_root = tmp_path / "skills"
    library_root = tmp_path / "library"
    skills_root.mkdir()
    library_root.mkdir()
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", skills_root)
    monkeypatch.setattr(skills_mod, "LIBRARY_DIR", library_root)
    yield skills_root, library_root


def test_skills_list(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    _write_skill(skill_roots[0], "alpha")
    result = runner.invoke(main, ["skills", "list"])
    assert result.exit_code == 0
    assert "alpha" in result.output


def test_skills_show(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    _write_skill(skill_roots[0], "alpha")
    result = runner.invoke(main, ["skills", "show", "alpha"])
    assert result.exit_code == 0
    # Don't couple to column spacing — just that the field and value are present.
    assert "name:" in result.output
    assert "alpha" in result.output


def test_skills_show_missing(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    result = runner.invoke(main, ["skills", "show", "ghost"])
    assert result.exit_code != 0
    assert "not found" in result.output


def test_skills_validate_ok(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    _write_skill(skill_roots[0], "alpha")
    result = runner.invoke(main, ["skills", "validate"])
    assert result.exit_code == 0
    assert "validated" in result.output


def test_skills_validate_flags_errors(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    (skill_roots[0] / "broken").mkdir()  # dir with no SKILL.md
    result = runner.invoke(main, ["skills", "validate"])
    assert result.exit_code == 1
    assert "error:" in result.output


def test_skills_list_source_skills(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    _write_skill(skill_roots[0], "s-only")
    _write_skill(skill_roots[1], "lib-only")
    result = runner.invoke(main, ["skills", "list", "--source", "skills"])
    assert result.exit_code == 0
    assert "s-only" in result.output
    assert "lib-only" not in result.output


def test_skills_list_source_library(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    _write_skill(skill_roots[0], "s-only")
    _write_skill(skill_roots[1], "lib-only")
    result = runner.invoke(main, ["skills", "list", "--source", "library"])
    assert result.exit_code == 0
    assert "lib-only" in result.output
    assert "s-only" not in result.output


def test_skills_list_empty_with_category_filter(
    runner: CliRunner, skill_roots: tuple[Path, Path]
) -> None:
    _write_skill(skill_roots[0], "alpha")
    result = runner.invoke(main, ["skills", "list", "--category", "nonexistent"])
    assert result.exit_code == 0
    assert "no skills in category" in result.output


def test_skills_list_empty_roots(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    # No skills written — both dirs are empty
    result = runner.invoke(main, ["skills", "list"])
    assert result.exit_code == 0
    assert "no skills found" in result.output.lower()


def test_skills_list_truncates_long_description(
    runner: CliRunner, skill_roots: tuple[Path, Path]
) -> None:
    skill_dir = skill_roots[0] / "verbose-skill"
    skill_dir.mkdir(parents=True)
    long_desc = "A" * 80
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: verbose-skill\ndescription: {long_desc}\nversion: 1.0.0\n---\nBody.\n",
        encoding="utf-8",
    )
    result = runner.invoke(main, ["skills", "list"])
    assert result.exit_code == 0
    # Output should be truncated — not the full 80-char description
    assert long_desc not in result.output
    assert "…" in result.output


def test_skills_create(runner: CliRunner, skill_roots: tuple[Path, Path]) -> None:
    result = runner.invoke(main, ["skills", "create", "My Skill"])
    assert result.exit_code == 0
    created = skill_roots[0] / "my-skill" / "SKILL.md"
    assert created.is_file()
    again = runner.invoke(main, ["skills", "create", "My Skill"])
    assert again.exit_code != 0
    assert "already exists" in again.output


def test_skills_create_persona_prefixes_slug(
    runner: CliRunner, skill_roots: tuple[Path, Path]
) -> None:
    """``--persona`` applies the layer prefix so the slug passes ``validate --naming``."""
    result = runner.invoke(main, ["skills", "create", "auth helper", "--persona", "sakking"])
    assert result.exit_code == 0
    created = skill_roots[0] / "SakKing-auth-helper" / "SKILL.md"
    assert created.is_file()
    assert "name: SakKing-auth-helper" in created.read_text(encoding="utf-8")


def test_skills_create_persona_does_not_double_prefix(
    runner: CliRunner, skill_roots: tuple[Path, Path]
) -> None:
    """An already-prefixed name is stripped before re-applying, not doubled up."""
    result = runner.invoke(main, ["skills", "create", "Sak-cleanup", "--persona", "shared"])
    assert result.exit_code == 0
    assert (skill_roots[0] / "Sak-cleanup" / "SKILL.md").is_file()
    assert not (skill_roots[0] / "Sak-sak-cleanup").exists()


@pytest.fixture
def personas_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the persona tree the ``validate --naming`` audit walks to a tmp dir."""
    root = tmp_path / "personas"
    root.mkdir()
    monkeypatch.setattr(skills_mod, "PERSONAS_DIR", root)
    return root


def test_skills_validate_naming_ok(
    runner: CliRunner, skill_roots: tuple[Path, Path], personas_root: Path
) -> None:
    """An empty persona tree has no violations and exits 0."""
    result = runner.invoke(main, ["skills", "validate", "--naming"])
    assert result.exit_code == 0
    assert "follow the convention" in result.output


def test_skills_validate_naming_flags_violations(
    runner: CliRunner, skill_roots: tuple[Path, Path], personas_root: Path
) -> None:
    """A shared skill missing the ``Sak-`` prefix is reported and exits 1."""
    bad = personas_root / "shared" / "skills" / "badskill"
    bad.mkdir(parents=True)
    (bad / "SKILL.md").write_text(
        "---\nname: badskill\ndescription: no prefix\nversion: 1.0.0\n---\n\nBody.\n",
        encoding="utf-8",
    )
    result = runner.invoke(main, ["skills", "validate", "--naming"])
    assert result.exit_code == 1
    assert "naming:" in result.output
    assert "issue(s) found" in result.output


def test_skills_validate_naming_flags_unparseable_persona_skill(
    runner: CliRunner, skill_roots: tuple[Path, Path], personas_root: Path
) -> None:
    """A persona skill whose frontmatter cannot be parsed fails the audit.

    ``naming_violations`` skips it, and no other CI step validates persona
    frontmatter, so without this it passed silently while being unresolvable.
    """
    broken = personas_root / "sakjules" / "skills" / "SakJules-broken"
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text(
        '---\nname: SakJules-broken\ndescription: "unclosed\n---\n\nBody.\n', encoding="utf-8"
    )
    result = runner.invoke(main, ["skills", "validate", "--naming"])
    assert result.exit_code == 1
    assert "SakJules-broken" in result.output
    assert "invalid YAML" in result.output


def test_skills_sync_sakking_updated_and_unchanged_output(
    runner: CliRunner,
    skill_roots: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The sync-sakking command must print '~ slug' for updated and '(N unchanged)'."""
    import sakthai.cli.skills as skills_cli_mod
    from sakthai.sakking_skills import SyncOutcome

    fake_outcome = SyncOutcome(created=[], updated=["sakthai-updated"], unchanged=["sakthai-same"])

    monkeypatch.setattr(
        skills_cli_mod,
        "sync_sakking_skills",
        lambda source, dest, dry_run=False: fake_outcome,
    )
    # Use a real directory so the source-exists check passes
    sakking_dir = tmp_path / "sakking-skills"
    sakking_dir.mkdir()

    result = runner.invoke(main, ["skills", "sync-sakking", "--sakking-home", str(sakking_dir)])
    assert result.exit_code == 0
    assert "~ sakthai-updated" in result.output
    assert "1 unchanged" in result.output


# -- extensions (git monkeypatched) --------------------------------------


def _fake_clone(cmd: list[str], *args: object, **kwargs: object) -> object:
    dest = Path(cmd[-1])
    skill = dest / "ext-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: ext-skill\n---\n", encoding="utf-8")
    return types.SimpleNamespace(returncode=0, stdout="", stderr="")


def test_extensions_list_empty(runner: CliRunner) -> None:
    result = runner.invoke(main, ["extensions", "list"])
    assert result.exit_code == 0
    assert "no extensions installed" in result.output


def test_extensions_install_and_remove(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import sakthai.extensions.install as ext_mod

    monkeypatch.setattr(ext_mod.subprocess, "run", _fake_clone)
    inst = runner.invoke(main, ["extensions", "install", "https://github.com/foo/bar"])
    assert inst.exit_code == 0
    assert "installed: bar" in inst.output

    rm = runner.invoke(main, ["extensions", "remove", "bar"])
    assert rm.exit_code == 0
    assert "removed: bar" in rm.output


def test_extensions_full_flow(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    import sakthai.extensions.install as ext_mod

    def _fake_clone_with_mcp(cmd: list[str], *args: object, **kwargs: object) -> object:
        dest = Path(cmd[-1])
        skill = dest / "ext-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: ext-skill\n---\n", encoding="utf-8")
        (dest / "gemini-extension.json").write_text(
            json.dumps({"mcpServers": {"srv1": {}}}), encoding="utf-8"
        )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ext_mod.subprocess, "run", _fake_clone_with_mcp)

    # 1. Install fresh extension
    inst = runner.invoke(main, ["extensions", "install", "https://github.com/foo/bar"])
    assert inst.exit_code == 0
    assert "installed: bar" in inst.output
    assert "skills: ext-skill" in inst.output
    assert "mcp   : srv1" in inst.output

    # 2. Install already installed extension (lines 26-27)
    inst_again = runner.invoke(main, ["extensions", "install", "https://github.com/foo/bar"])
    assert inst_again.exit_code == 0
    assert "already installed: bar" in inst_again.output

    # 3. List installed extensions (lines 43-47)
    lst = runner.invoke(main, ["extensions", "list"])
    assert lst.exit_code == 0
    assert "bar" in lst.output
    assert "skills: ext-skill" in lst.output
    assert "mcp   : srv1" in lst.output

    # 4. Remove it
    rm = runner.invoke(main, ["extensions", "remove", "bar"])
    assert rm.exit_code == 0
    assert "removed: bar" in rm.output


def test_extensions_install_error(runner: CliRunner) -> None:
    # Trigger ExtensionError click exception mapping (lines 22-23)
    result = runner.invoke(main, ["extensions", "install", "https://github.com/foo/@bad"])
    assert result.exit_code != 0
    assert "invalid extension name" in result.output


def test_extensions_remove_unknown(runner: CliRunner) -> None:
    result = runner.invoke(main, ["extensions", "remove", "nope"])
    assert result.exit_code != 0
    assert "no extension named 'nope'" in result.output


def test_extensions_cli_persona_scoping_and_inspection(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.extensions.install as ext_mod

    def _fake_clone(cmd: list[str], *args: object, **kwargs: object) -> object:
        dest = Path(cmd[-1])
        dest.mkdir(parents=True, exist_ok=True)
        skill = dest / "test-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: test-skill\ndescription: demo skill\n---\nbody\n", encoding="utf-8"
        )
        (dest / "gemini-extension.json").write_text(
            json.dumps({"mcpServers": {"srv1": {"command": "echo", "args": ["hello"]}}}),
            encoding="utf-8",
        )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ext_mod.subprocess, "run", _fake_clone)

    # 1. Install with persona scoping
    res = runner.invoke(
        main, ["extensions", "install", "https://github.com/foo/persona-ext", "--persona", "saksee"]
    )
    assert res.exit_code == 0
    assert "persona: saksee" in res.output

    # 2. List with persona and json
    res_list = runner.invoke(main, ["extensions", "list", "--persona", "saksee", "--json"])
    assert res_list.exit_code == 0
    list_env = json.loads(res_list.output)
    assert list_env["schema"] == "sak.cli/v1"
    data = list_env["data"]
    assert len(data) == 1
    assert data[0]["name"] == "persona-ext"
    assert data[0]["persona"] == "saksee"

    # 3. Info
    res_info = runner.invoke(main, ["extensions", "info", "persona-ext", "--persona", "saksee"])
    assert res_info.exit_code == 0
    assert "persona-ext" in res_info.output
    assert "scope: saksee" in res_info.output

    # 4. Validate
    res_val = runner.invoke(
        main, ["extensions", "validate", "persona-ext", "--persona", "saksee", "--json"]
    )
    assert res_val.exit_code == 0
    val_env = json.loads(res_val.output)
    assert val_env["schema"] == "sak.cli/v1"
    val_data = val_env["data"]
    assert val_data["valid"] is True

    # 5. Remove
    res_rm = runner.invoke(main, ["extensions", "remove", "persona-ext", "--persona", "saksee"])
    assert res_rm.exit_code == 0
    assert "removed: persona-ext from persona 'saksee'" in res_rm.output


def test_eval_extensions_cli(runner: CliRunner) -> None:
    # 1. Single persona detailed
    res = runner.invoke(main, ["eval", "extensions", "--persona", "sakjules", "--detailed"])
    assert res.exit_code == 0
    assert "HEALTHY" in res.output
    assert "registry_valid" in res.output

    # 2. Benchmark multi-trial
    res_bench = runner.invoke(main, ["eval", "extensions", "-t", "2"])
    assert res_bench.exit_code == 0
    assert "Benchmark (2 trials)" in res_bench.output

    # 3. JSON output
    res_json = runner.invoke(main, ["eval", "extensions", "--json"])
    assert res_json.exit_code == 0
    ext_env = json.loads(res_json.output)
    assert ext_env["schema"] == "sak.cli/v1"
    data = ext_env["data"]
    assert "sakthai" in data
    assert data["sakthai"]["healthy"] is True


# -- agent run / mcp (loop monkeypatched) --------------------------------


def test_run_echoes_agent_text(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run_agent(task: str, **kwargs: object) -> object:
        return types.SimpleNamespace(text=f"answered: {task}")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hello there"])
    assert result.exit_code == 0
    assert "answered: hello there" in result.output


def test_run_reports_agent_error(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(task: str, **kwargs: object) -> object:
        raise agent_mod.AgentError("no credentials")

    monkeypatch.setattr(agent_mod, "run_agent", boom)
    result = runner.invoke(main, ["run", "hi"])
    assert result.exit_code != 0
    assert "no credentials" in result.output


def test_mcp_invokes_serve(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    import sakthai.mcp as mcp_pkg

    called = {"n": 0}

    def fake_serve() -> None:
        called["n"] += 1

    monkeypatch.setattr(mcp_pkg, "serve", fake_serve)
    result = runner.invoke(main, ["mcp"])
    assert result.exit_code == 0
    assert called["n"] == 1


def _capture_tools(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["tools"] = kwargs.get("tools")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    return captured


def test_run_autoloads_configured_mcp_tools(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, tmp_path: Path
) -> None:
    server_home = tmp_path / "srv"
    (sakthai_home / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "sk": {
                        "command": sys.executable,
                        "args": ["-m", "sakthai.mcp"],
                        "env": {"SAKTHAI_HOME": str(server_home)},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    captured = _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "hi"])
    assert result.exit_code == 0
    names = {t.name for t in captured["tools"]}  # type: ignore[union-attr]
    assert any(n.startswith("sk__") for n in names)  # external tools merged in
    assert "learn" in names  # built-ins still present


def test_run_verbose_logs_loaded_mcp_tools(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, tmp_path: Path
) -> None:
    """When MCP tools are loaded and --verbose is set, the tool count is logged."""
    server_home = tmp_path / "srv"
    (sakthai_home / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "sk": {
                        "command": sys.executable,
                        "args": ["-m", "sakthai.mcp"],
                        "env": {"SAKTHAI_HOME": str(server_home)},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "--verbose", "hi"])
    assert result.exit_code == 0
    # The verbose MCP-load message goes to stderr, which CliRunner mixes into output
    assert "loaded" in result.output or "mcp" in result.output.lower()


def test_run_no_mcp_skips_external_servers(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path
) -> None:
    # A configured (here, deliberately broken) server must be ignored with --no-mcp.
    (sakthai_home / "mcp.json").write_text(
        json.dumps({"mcpServers": {"sk": {"command": "sakthai-no-such-binary"}}}), encoding="utf-8"
    )
    captured = _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "hi", "--no-mcp"])
    assert result.exit_code == 0
    names = {t.name for t in captured["tools"]}  # type: ignore[union-attr]
    assert not any(n.startswith("sk__") for n in names)
    assert "learn" in names


def test_run_dry_run_reports_and_exits_zero(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: "api_key")
    result = runner.invoke(main, ["run", "hi", "--dry-run", "--no-mcp", "-p", "anthropic"])
    assert result.exit_code == 0, result.output
    assert "[dry-run]" in result.output
    assert "anthropic" in result.output
    assert "runnable:    yes" in result.output


def test_run_dry_run_accepts_huggingface_provider(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: "hf_token")
    result = runner.invoke(
        main,
        [
            "run",
            "hi",
            "--dry-run",
            "--no-mcp",
            "-p",
            "huggingface",
            "--model",
            "meta-llama/Llama-3.1-8B-Instruct",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "huggingface" in result.output
    assert "runnable:    yes" in result.output


def test_run_dry_run_fails_on_unresolved_skill(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path
) -> None:
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: "api_key")
    result = runner.invoke(
        main,
        ["run", "hi", "--dry-run", "--no-mcp", "-p", "anthropic", "--with-skills", "no-such-skill"],
    )
    assert result.exit_code != 0
    assert "no-such-skill" in result.output


def test_run_dry_run_reports_resolved_skills(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path
) -> None:
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: "api_key")
    ext = sakthai_home / "extensions" / "alpha"
    ext.mkdir(parents=True)
    (ext / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: d\nversion: 1.0.0\n---\n\nBODY\n", encoding="utf-8"
    )
    result = runner.invoke(
        main, ["run", "hi", "--dry-run", "--no-mcp", "-p", "anthropic", "--with-skills", "alpha"]
    )
    assert result.exit_code == 0, result.output
    assert "alpha" in result.output
    assert "runnable:    yes" in result.output


def test_run_warns_on_unresolved_skill(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, sakthai_home: Path
) -> None:
    _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "hi", "--no-mcp", "--with-skills", "no-such-skill"])
    assert result.exit_code == 0
    # Warning goes to stderr, which CliRunner mixes into output
    assert "no-such-skill" in result.output


def test_run_dry_run_not_runnable_exits_nonzero(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: None)
    result = runner.invoke(main, ["run", "hi", "--dry-run", "--no-mcp", "-p", "anthropic"])
    assert result.exit_code != 0
    assert "runnable:    no" in result.output


def test_run_stream_prints_streamed_tokens(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.loop import AgentResult

    def fake_run_agent(task: str, *, on_token=None, **_kw: object) -> AgentResult:
        if on_token is not None:
            on_token("Hel")
            on_token("lo")
        return AgentResult(text="Hello", iterations=1, stop_reason="end_turn")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--stream", "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert "Hello" in result.output


def test_run_without_stream_prints_final_text(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.loop import AgentResult

    def fake_run_agent(task: str, *, on_token=None, **_kw: object) -> AgentResult:
        assert on_token is None
        return AgentResult(text="final-answer", iterations=1, stop_reason="end_turn")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert "final-answer" in result.output


def test_run_passes_caveman_option(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.agent.loop import AgentResult

    captured: dict[str, Any] = {}

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        captured["caveman"] = kwargs.get("caveman")
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--caveman", "ultra", "--no-mcp"])
    assert result.exit_code == 0
    assert captured["caveman"] == "ultra"


def test_run_keyboard_interrupt_exits_130(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(task: str, **kwargs: Any) -> None:
        raise KeyboardInterrupt()

    monkeypatch.setattr(agent_mod, "run_agent", boom)
    result = runner.invoke(main, ["run", "--no-mcp", "some task"])
    assert result.exit_code == 130


# -- _event_emitter unit tests -------------------------------------------


def test_event_emitter_tool_call_verbose(capsys: pytest.CaptureFixture[str]) -> None:
    from sakthai.cli.agent import _event_emitter

    emit = _event_emitter(verbose=True)
    emit("tool_call", {"name": "learn", "input": {"value": "x"}, "is_error": False})
    captured = capsys.readouterr()
    assert "learn" in captured.err


def test_event_emitter_tool_call_is_error_verbose(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from sakthai.cli.agent import _event_emitter

    emit = _event_emitter(verbose=True)
    emit("tool_call", {"name": "recall", "input": {}, "is_error": True})
    captured = capsys.readouterr()
    assert "tool!" in captured.err


def test_event_emitter_tool_error_verbose(capsys: pytest.CaptureFixture[str]) -> None:
    from sakthai.cli.agent import _event_emitter

    emit = _event_emitter(verbose=True)
    emit("tool_error", {"name": "mystery_tool"})
    captured = capsys.readouterr()
    assert "mystery_tool" in captured.err


def test_event_emitter_iteration_verbose(capsys: pytest.CaptureFixture[str]) -> None:
    from sakthai.cli.agent import _event_emitter

    emit = _event_emitter(verbose=True)
    emit("iteration", {"n": 3, "stop_reason": "tool_use"})
    captured = capsys.readouterr()
    assert "iter 3" in captured.err


def test_event_emitter_non_verbose_is_noop(capsys: pytest.CaptureFixture[str]) -> None:
    from sakthai.cli.agent import _event_emitter

    emit = _event_emitter(verbose=False)
    emit("tool_call", {"name": "learn", "input": {}, "is_error": False})
    emit("tool_error", {"name": "x"})
    emit("iteration", {"n": 1, "stop_reason": "end_turn"})
    captured = capsys.readouterr()
    assert captured.err == ""


def test_windows_streams_reconfigured_to_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """On win32 the CLI module reconfigures stdout/stderr to UTF-8 at import."""
    import importlib
    from unittest.mock import MagicMock

    import sakthai.cli as cli_mod

    fake_out = MagicMock()
    fake_err = MagicMock()
    try:
        with monkeypatch.context() as m:
            m.setattr(sys, "platform", "win32")
            m.setattr(sys, "stdout", fake_out)
            m.setattr(sys, "stderr", fake_err)
            importlib.reload(cli_mod)
        fake_out.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
        fake_err.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
    finally:
        # Rebuild the module under the real platform so later imports see
        # the normal state.
        importlib.reload(cli_mod)


# -- persona-aware memory sharding ----------------------------------------


def test_learn_persona_writes_to_persona_shard(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    result = runner.invoke(main, ["learn", "sakking likes yaml", "--persona", "sakking"])
    assert result.exit_code == 0

    with MemoryStore(persona_memory_db_path("sakking")) as store:
        assert any(f.value == "sakking likes yaml" for f in store.list_facts())
    # It must NOT have landed in the default unscoped store.
    with MemoryStore() as store:
        assert not any(f.value == "sakking likes yaml" for f in store.list_facts())


def test_learn_without_persona_uses_default_store(runner: CliRunner) -> None:
    result = runner.invoke(main, ["learn", "unscoped fact"])
    assert result.exit_code == 0
    with MemoryStore() as store:
        assert any(f.value == "unscoped fact" for f in store.list_facts())


def test_learn_from_file_persona_writes_to_persona_shard(runner: CliRunner, tmp_path: Path) -> None:
    from sakthai.config import persona_memory_db_path

    src = tmp_path / "facts.md"
    src.write_text("- shard fact one\n- shard fact two\n", encoding="utf-8")
    result = runner.invoke(main, ["learn", "--file", str(src), "--persona", "saksee"])
    assert result.exit_code == 0
    with MemoryStore(persona_memory_db_path("saksee")) as store:
        values = {f.value for f in store.list_facts()}
    assert {"shard fact one", "shard fact two"} <= values


def test_recall_persona_reads_from_persona_shard(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("saksit")) as store:
        store.add_fact("saksit-only fact", kind="note")
    result = runner.invoke(main, ["recall", "saksit-only", "--persona", "saksit"])
    assert result.exit_code == 0
    assert "saksit-only fact" in result.output

    # The same query against the default store finds nothing — shards are
    # genuinely isolated, not silently sharing state.
    miss = runner.invoke(main, ["recall", "saksit-only"])
    assert miss.exit_code == 0
    assert "no matches found" in miss.output


def test_memory_group_persona_scopes_show(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakjules")) as store:
        store.add_fact("sakjules shard fact", kind="note")
    scoped = runner.invoke(main, ["memory", "--persona", "sakjules", "show"])
    assert scoped.exit_code == 0
    assert "sakjules shard fact" in scoped.output

    unscoped = runner.invoke(main, ["memory", "show"])
    assert unscoped.exit_code == 0
    assert "sakjules shard fact" not in unscoped.output


def test_memory_group_persona_scopes_stats_db_path(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    result = runner.invoke(main, ["memory", "--persona", "saktan", "stats", "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["data"]["db_path"] == str(persona_memory_db_path("saktan"))


def test_memory_group_persona_scopes_forget(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakking")) as store:
        fact_id = store.add_fact("to be forgotten", kind="note")
    result = runner.invoke(main, ["memory", "--persona", "sakking", "forget", str(fact_id)])
    assert result.exit_code == 0
    assert "forgotten" in result.output
    with MemoryStore(persona_memory_db_path("sakking")) as store:
        assert all(f.id != fact_id for f in store.list_facts())


def test_memory_group_persona_scopes_backup(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("saksee")) as store:
        store.add_fact("back this shard up", kind="note")
    result = runner.invoke(main, ["memory", "--persona", "saksee", "backup"])
    assert result.exit_code == 0
    assert "backup created:" in result.output
    backups = list(persona_memory_db_path("saksee").parent.glob("memory_*.db.bak"))
    assert backups


def test_memory_sync_rejects_persona(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "--persona", "sakking", "sync"])
    assert result.exit_code != 0
    assert "not supported with `memory sync`" in result.output


def test_memory_pull_rejects_persona(runner: CliRunner) -> None:
    result = runner.invoke(main, ["memory", "--persona", "sakking", "pull"])
    assert result.exit_code != 0
    assert "not supported with `memory pull`" in result.output


def test_memory_family_merges_across_persona_shards(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakthai")) as store:
        store.add_fact("sakthai family fact", kind="note")
    with MemoryStore(persona_memory_db_path("sakking")) as store:
        store.add_fact("sakking family fact", kind="note")

    result = runner.invoke(main, ["memory", "family"])
    assert result.exit_code == 0
    assert "[sakthai]" in result.output
    assert "sakthai family fact" in result.output
    assert "[sakking]" in result.output
    assert "sakking family fact" in result.output


def test_memory_family_empty_when_no_shards_exist(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / ".sakthai"))
    result = runner.invoke(main, ["memory", "family"])
    assert result.exit_code == 0
    assert "no persona has any memory yet" in result.output


def test_memory_family_personas_filter(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakthai")) as store:
        store.add_fact("only sakthai", kind="note")
    with MemoryStore(persona_memory_db_path("sakking")) as store:
        store.add_fact("only sakking", kind="note")

    result = runner.invoke(main, ["memory", "family", "--personas", "sakthai"])
    assert result.exit_code == 0
    assert "only sakthai" in result.output
    assert "only sakking" not in result.output


def test_memory_family_json(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakthai")) as store:
        store.add_fact("json family fact", kind="note")

    result = runner.invoke(main, ["memory", "family", "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    data = envelope["data"]
    assert any(
        f["value"] == "json family fact" and f["persona"] == "sakthai" for f in data["facts"]
    )


def test_memory_family_query_and_tags_find_a_siblings_note(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.config import persona_memory_db_path

    ticks = itertools.count(1_700_000_000)  # one second per write: no same-second ties
    monkeypatch.setattr("sakthai.memory.store._now", lambda: next(ticks))

    with MemoryStore(persona_memory_db_path("sakthai")) as store:
        store.add_fact("DEPUTY CHAIN | old", tags=["deputy-chain"])
        store.add_fact("DEPUTY CHAIN | sakking then saktan", tags=["deputy-chain"])
        store.add_fact("DEPUTY CHAIN | draft")
    with MemoryStore(persona_memory_db_path("sakking")) as store:
        store.add_observation("deputy chain looked healthy", weight=0.9)

    result = runner.invoke(
        main, ["memory", "family", "DEPUTY CHAIN", "--tag", "deputy-chain", "--limit", "1"]
    )
    assert result.exit_code == 0, result.output
    assert "# Facts (1)" in result.output
    assert "[sakthai]" in result.output and "sakking then saktan" in result.output
    assert "Observations" not in result.output  # a tag filter leaves observations out

    by_query = runner.invoke(main, ["memory", "family", "deputy chain"])
    assert "deputy chain looked healthy" in by_query.output


def test_memory_family_filter_with_no_match_says_so(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("sakthai")) as store:
        store.add_fact("unrelated", kind="note")

    result = runner.invoke(main, ["memory", "family", "--tag", "conservation-mode"])
    assert result.exit_code == 0
    assert "no matches found" in result.output


def test_memory_family_json_with_a_tag(runner: CliRunner) -> None:
    from sakthai.config import persona_memory_db_path

    with MemoryStore(persona_memory_db_path("saktan")) as store:
        store.add_fact("SCHEDULE REQUEST | nightly", tags=["schedule-request"])

    result = runner.invoke(main, ["memory", "family", "--tag", "schedule-request", "--json"])
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    data = envelope["data"]
    assert [(f["persona"], f["value"]) for f in data["facts"]] == [
        ("saktan", "SCHEDULE REQUEST | nightly")
    ]
    assert data["observations"] == []


def test_run_persona_uses_persona_store_and_soul(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.config import persona_memory_db_path

    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["store"] = kwargs.get("store")
        captured["system_prompt_prefix"] = kwargs.get("system_prompt_prefix")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--persona", "sakking", "--no-mcp"])
    assert result.exit_code == 0

    store = captured["store"]
    assert isinstance(store, MemoryStore)
    assert store.db_path == persona_memory_db_path("sakking")
    assert captured["system_prompt_prefix"]  # SakKing's SOUL.md text, non-empty


def test_run_without_persona_passes_no_store_override(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behavior unchanged from before --persona existed: no store, empty prefix."""
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["store"] = kwargs.get("store")
        captured["system_prompt_prefix"] = kwargs.get("system_prompt_prefix")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi"])
    assert result.exit_code == 0
    assert captured["store"] is None
    assert captured["system_prompt_prefix"] == ""


def test_run_rejects_persona_with_sandbox(runner: CliRunner) -> None:
    result = runner.invoke(main, ["run", "hi", "--persona", "sakking", "--sandbox"])
    assert result.exit_code != 0
    assert "not supported with --sandbox" in result.output


def test_chat_uses_persona_specific_memory_shard(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """chat --persona X must open X's own memory shard, not the unscoped default."""
    import sakthai.cli.chat as chat_cli
    from sakthai.config import persona_memory_db_path

    captured: dict[str, object] = {}

    def fake_run_chat(**kwargs: object) -> None:
        captured["store"] = kwargs.get("store")

    monkeypatch.setattr(chat_cli, "run_chat", fake_run_chat)
    result = runner.invoke(main, ["chat", "--persona", "sakking", "--no-mcp"])
    assert result.exit_code == 0
    store = captured["store"]
    assert isinstance(store, MemoryStore)
    assert store.db_path == persona_memory_db_path("sakking")


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        # No --provider/--model: the persona's own config.yaml decides, as for `run`.
        (["--persona", "sakking"], ("huggingface", "Qwen/Qwen3-Coder-30B-A3B-Instruct")),
        ([], ("huggingface", "deepseek-ai/DeepSeek-V4.1-Flash")),  # the default persona
        (["--persona", "saktan"], ("ollama", "sakthai")),
        # Both flags given: they win, including a request for local Ollama.
        (
            ["--persona", "sakking", "--provider", "ollama", "--model", "sakthai"],
            ("ollama", "sakthai"),
        ),
        # One flag given: the persona pair is not split, so an Ollama provider is
        # never handed a Hub model name (or the reverse).
        (["--persona", "sakking", "--provider", "ollama"], ("ollama", "sakthai")),
        (["--persona", "sakking", "--model", "llama3"], ("ollama", "llama3")),
    ],
)
def test_chat_model_follows_the_persona_unless_flags_say_otherwise(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    expected: tuple[str, str],
) -> None:
    import sakthai.cli.chat as chat_cli

    captured: dict[str, object] = {}

    def fake_run_chat(**kwargs: object) -> None:
        captured["provider"] = kwargs.get("provider")
        captured["model"] = kwargs.get("model")

    monkeypatch.setattr(chat_cli, "run_chat", fake_run_chat)
    result = runner.invoke(main, ["chat", *args, "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert (captured["provider"], captured["model"]) == expected


def test_chat_keeps_its_cli_defaults_for_a_persona_without_a_model(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persona whose config.yaml names no model falls back to local Ollama."""
    import sakthai.cli.chat as chat_cli

    captured: dict[str, object] = {}

    def fake_run_chat(**kwargs: object) -> None:
        captured["provider"] = kwargs.get("provider")
        captured["model"] = kwargs.get("model")

    monkeypatch.setattr(chat_cli, "run_chat", fake_run_chat)
    monkeypatch.setattr(chat_cli.config, "persona_model_defaults", lambda persona: (None, None))
    result = runner.invoke(main, ["chat", "--persona", "sakking", "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert (captured["provider"], captured["model"]) == ("ollama", "sakthai")


def test_run_persona_threads_persona_into_run_agent(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["persona"] = kwargs.get("persona")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--persona", "sakking", "--no-mcp"])
    assert result.exit_code == 0
    assert captured["persona"] == "sakking"


def test_run_persona_resolves_persona_only_skill(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """--persona resolves --with-skills against that persona's own overlay."""
    monkeypatch.setattr(agent_mod.config, "PERSONAS_DIR", tmp_path)
    skill_dir = tmp_path / "saksee" / "skills" / "SakSee-only-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: SakSee-only-skill\ndescription: d\nversion: 1.0.0\n---\n\nBODY\n",
        encoding="utf-8",
    )
    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "get_credential_source", lambda _p: "api_key")
    result = runner.invoke(
        main,
        [
            "run",
            "hi",
            "--dry-run",
            "--no-mcp",
            "-p",
            "anthropic",
            "--persona",
            "saksee",
            "--with-skills",
            "SakSee-only-skill",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "SakSee-only-skill" in result.output


def test_run_persona_defaults_model_and_provider_from_config(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit --model/--provider are left at their CLI defaults, so the
    persona's own config.yaml (model.provider/model.default) fills them in."""
    monkeypatch.setattr(
        agent_mod.config, "persona_model_defaults", lambda persona: ("huggingface", "some-model")
    )
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["model"] = kwargs.get("model")
        captured["provider"] = kwargs.get("provider")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(main, ["run", "hi", "--persona", "sakking", "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert captured["model"] == "some-model"
    assert captured["provider"] == "huggingface"


def test_run_persona_explicit_model_and_provider_win(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicitly-passed --model/--provider is never overridden by persona config."""
    monkeypatch.setattr(
        agent_mod.config,
        "persona_model_defaults",
        lambda persona: ("huggingface", "should-not-be-used"),
    )
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured["model"] = kwargs.get("model")
        captured["provider"] = kwargs.get("provider")
        return types.SimpleNamespace(text="ok")

    monkeypatch.setattr(agent_mod, "run_agent", fake_run_agent)
    result = runner.invoke(
        main,
        [
            "run",
            "hi",
            "--persona",
            "sakking",
            "--no-mcp",
            "--model",
            "explicit-model",
            "-p",
            "anthropic",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["model"] == "explicit-model"
    assert captured["provider"] == "anthropic"


def test_run_persona_autoloads_own_mcp_config(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """--persona auto-loads that persona's own config/mcp.json when
    SAKTHAI_MCP_CONFIG isn't already set — reusing the existing
    SAKTHAI_MCP_CONFIG/mcp_config_override() precedence chain."""
    # This test exercises the persona-manifest path that conftest's autouse
    # `_isolate_mcp_config` guard closes, so opt out of the guard. Safe here
    # because PERSONAS_DIR is redirected at tmp_path below, so the manifest
    # resolved is this test's own, not the repository's.
    monkeypatch.delenv("SAKTHAI_MCP_CONFIG", raising=False)
    server_home = tmp_path / "srv"
    persona_cfg_dir = tmp_path / "personas" / "saksee" / "config"
    persona_cfg_dir.mkdir(parents=True)
    (persona_cfg_dir / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "sk": {
                        "command": sys.executable,
                        "args": ["-m", "sakthai.mcp"],
                        "env": {"SAKTHAI_HOME": str(server_home)},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod.config, "PERSONAS_DIR", tmp_path / "personas")
    captured = _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "hi", "--persona", "saksee"])
    assert result.exit_code == 0, result.output
    names = {t.name for t in captured["tools"]}  # type: ignore[union-attr]
    assert any(n.startswith("sk__") for n in names)


def test_run_explicit_mcp_config_env_wins_over_persona(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An already-set SAKTHAI_MCP_CONFIG is never overridden by --persona."""
    persona_cfg_dir = tmp_path / "personas" / "saksee" / "config"
    persona_cfg_dir.mkdir(parents=True)
    (persona_cfg_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {"sk": {"command": "sakthai-no-such-binary"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod.config, "PERSONAS_DIR", tmp_path / "personas")
    monkeypatch.setenv("SAKTHAI_MCP_CONFIG", str(tmp_path / "does-not-exist.json"))
    captured = _capture_tools(monkeypatch)
    result = runner.invoke(main, ["run", "hi", "--persona", "saksee"])
    assert result.exit_code == 0, result.output
    names = {t.name for t in captured["tools"]}  # type: ignore[union-attr]
    assert not any(n.startswith("sk__") for n in names)


def test_windows_streams_skip_missing_reconfigure(monkeypatch: pytest.MonkeyPatch) -> None:
    """On win32, streams without reconfigure() are skipped without error."""
    import importlib
    from unittest.mock import MagicMock

    import sakthai.cli as cli_mod

    fake_out = types.SimpleNamespace()
    fake_err = MagicMock()
    try:
        with monkeypatch.context() as m:
            m.setattr(sys, "platform", "win32")
            m.setattr(sys, "stdout", fake_out)
            m.setattr(sys, "stderr", fake_err)
            importlib.reload(cli_mod)
        fake_err.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
    finally:
        importlib.reload(cli_mod)


def test_format_commands_skips_empty_sections(runner: CliRunner) -> None:
    """SakThaiGroup omits help sections that have no visible commands."""
    import sakthai.cli as cli_mod

    subset = cli_mod._LazyCommands({"status": cli_mod._COMMANDS["status"]})
    grp = cli_mod.SakThaiGroup(name="sak", commands=subset)
    result = runner.invoke(grp, ["--help"])
    assert result.exit_code == 0, result.output
    assert "status" in result.output
    assert "Memory:" not in result.output
