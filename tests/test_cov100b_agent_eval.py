"""Branch-closing tests for ``agent/eval.py``.

Covers persona readiness with a non-object MCP manifest, skill-health edge
cases (no skills directory, missing name, persona-named skill folders), memory
databases missing one of their two tables, benchmark metrics and report
formatting for results without summary, feedback or error text, and the
benchmark sample-file reuse path.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sakthai.agent import eval as agent_eval
from sakthai.agent.eval import ToolBenchmarkMetrics, ToolBenchmarkResult


def _persona_root(base: Path, persona: str = "sakthai") -> Path:
    root = base / persona
    root.mkdir(parents=True)
    return root


def test_readiness_treats_non_object_mcp_manifest_as_not_ready(tmp_path: Path) -> None:
    root = _persona_root(tmp_path)
    (root / "config").mkdir()
    (root / "config" / "mcp.json").write_text("[]", encoding="utf-8")

    result = agent_eval.evaluate_persona_readiness("sakthai", personas_dir=tmp_path)

    assert result["mcp_ready"] is False
    assert result["mcp_servers"] == []


def test_skills_health_handles_persona_without_skills_directory(tmp_path: Path) -> None:
    _persona_root(tmp_path)

    result = agent_eval.evaluate_persona_skills_health("sakthai", personas_dir=tmp_path)

    assert result["total_skills"] == 0


def test_skills_health_flags_skill_without_name(tmp_path: Path) -> None:
    root = _persona_root(tmp_path)
    skill = root / "skills" / "sakthai-nameless"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\ndescription: a long enough description here\n---\n" + "body " * 10,
        encoding="utf-8",
    )

    result = agent_eval.evaluate_persona_skills_health("sakthai", personas_dir=tmp_path)

    assert result["total_skills"] == 1
    assert result["valid_skills"] == 0
    assert any("sakthai-nameless" in d for d in result["diagnostics"])


def test_skills_health_skips_persona_named_folder_for_cleanliness(tmp_path: Path) -> None:
    root = _persona_root(tmp_path)
    skill = root / "skills" / "my-sakthai-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: a long enough description here\n---\n" + "body " * 10,
        encoding="utf-8",
    )

    result = agent_eval.evaluate_persona_skills_health("sakthai", personas_dir=tmp_path)

    assert result["total_skills"] == 1
    assert result["valid_skills"] == 1
    assert result["dimensions_breakdown"]["cleanliness_no_legacy"] == 0


def _memory_db(home: Path, persona: str, tables: list[str]) -> None:
    db_dir = home / persona
    db_dir.mkdir(parents=True)
    conn = sqlite3.connect(db_dir / "memory.db")
    for table in tables:
        # Test-only literals; the guard keeps the f-string from ever taking other input.
        assert table.isidentifier(), table
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()


def test_memory_health_reports_missing_facts_table(tmp_path: Path) -> None:
    _memory_db(tmp_path, "sakthai", ["observations"])

    result = agent_eval.evaluate_persona_memory_health("sakthai", home_dir=tmp_path)

    assert result["healthy"] is False
    assert result["observations_count"] == 0


def test_memory_health_reports_missing_observations_table(tmp_path: Path) -> None:
    _memory_db(tmp_path, "sakthai", ["facts"])

    result = agent_eval.evaluate_persona_memory_health("sakthai", home_dir=tmp_path)

    assert result["healthy"] is False
    assert result["facts_count"] == 0


def test_tool_metrics_failure_without_error_text_is_counted() -> None:
    metrics = ToolBenchmarkMetrics(tool_name="learn")

    metrics.record(0.5, False, None)

    assert metrics.failure_count == 1
    assert metrics.errors == []


def test_benchmark_report_omits_missing_summary_and_feedback() -> None:
    result = ToolBenchmarkResult(task_id="t1", success=True, summary="", feedback="")

    stats = {
        "total_tasks": 1,
        "successful_tasks": 1,
        "failed_tasks": 0,
        "accuracy": 1.0,
        "average_duration_s": 0.1,
        "average_tool_calls": 0.0,
        "total_tool_calls": 0,
    }

    text = agent_eval._format_benchmark_report("sakthai", stats, {}, [result])

    assert "### [PASS] `t1`" in text
    assert "**Summary**" not in text
    assert "**Feedback**" not in text


def test_tools_benchmark_reuses_existing_sample_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    first = agent_eval.evaluate_tools_benchmark("sakthai")
    second = agent_eval.evaluate_tools_benchmark("sakthai")

    assert first["summary"]["total_tasks"] == second["summary"]["total_tasks"]


def test_tools_benchmark_counts_repeated_tool_once_per_metric() -> None:
    tasks = [
        {
            "task_id": "dup",
            "tool_calls": [
                {"tool": "learn", "args": {"text": "a"}},
                {"tool": "learn", "args": {"text": "b"}},
            ],
        }
    ]

    result = agent_eval.evaluate_tools_benchmark("sakthai", sample_tasks=tasks)

    assert result["summary"]["total_tool_calls"] == 2
