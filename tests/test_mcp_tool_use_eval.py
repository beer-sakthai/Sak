"""Grader tests for the MCP tool-use eval task (evaluation_tasks/mcp_tool_use.yaml)."""

from __future__ import annotations

import json
from pathlib import Path

from evaluation_tasks.utils import process_results_mcp_tool_use

DOC = {"expected_tool": "sak_family_catalog", "expected_args": {"persona": "sakthai"}}


def _score(output: str, doc: dict | None = None) -> float:
    return process_results_mcp_tool_use(doc or DOC, [output])["score"]


def test_right_tool_and_args_scores_one() -> None:
    out = json.dumps({"tool": "sak_family_catalog", "arguments": {"persona": "sakthai"}})
    assert _score(out) == 1.0


def test_right_tool_wrong_args_scores_half() -> None:
    out = json.dumps({"tool": "sak_family_catalog", "arguments": {"persona": "saksee"}})
    assert _score(out) == 0.5


def test_right_tool_missing_args_scores_half() -> None:
    out = json.dumps({"tool": "sak_family_catalog", "arguments": {}})
    assert _score(out) == 0.5


def test_wrong_tool_scores_zero() -> None:
    out = json.dumps({"tool": "sak_health_status", "arguments": {"persona": "sakthai"}})
    assert _score(out) == 0.0


def test_unparseable_output_scores_zero() -> None:
    assert _score("I would call the catalog tool, I think.") == 0.0


def test_empty_expected_args_only_checks_tool() -> None:
    doc = {"expected_tool": "sak_health_status", "expected_args": {}}
    out = json.dumps({"tool": "sak_health_status", "arguments": {"verbose": True}})
    assert _score(out, doc) == 1.0


def test_dataset_rows_are_well_formed() -> None:
    path = Path(__file__).resolve().parents[1] / "evaluation_tasks" / "mcp_tool_use_dataset.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) >= 10
    allowed = {"sak_health_status", "sak_family_catalog"}
    for row in rows:
        assert row["expected_tool"] in allowed
        assert isinstance(row["expected_args"], dict)
