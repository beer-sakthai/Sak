"""Regression and edge-case tests closing PatchFlow scanner, generator, and gate branches."""

from __future__ import annotations

import json
from pathlib import Path

from sakthai.memory.session_store import FileSessionStore
from services.patchflow.src.gate import AntiGamingGate
from services.patchflow.src.generator import PatchCandidate, PatchGenerator
from services.patchflow.src.scanners.dependabot import DependabotScanner
from services.patchflow.src.scanners.finding import Finding
from services.patchflow.src.scanners.linter import LinterScanner


def test_linter_scanner_invalid_json_and_non_dict_entries() -> None:
    assert LinterScanner.parse_ruff("{bad-json") == []
    assert LinterScanner.parse_bandit("{bad-json") == []

    ruff_findings = LinterScanner.parse_ruff(
        [
            "not-a-dict",  # type: ignore[list-item]
            {"code": "F401", "message": "unused", "filename": "a.py", "location": {"row": 3}},
        ]
    )
    assert len(ruff_findings) == 1
    assert ruff_findings[0].rule_id == "F401"
    assert ruff_findings[0].line_number == 3

    bandit_findings = LinterScanner.parse_bandit(
        json.dumps(
            {
                "results": [
                    {
                        "test_id": "B301",
                        "issue_text": "pickle",
                        "filename": "x.py",
                        "line_number": 9,
                        "issue_severity": "WEIRD",
                    }
                ]
            }
        )
    )
    assert len(bandit_findings) == 1
    assert bandit_findings[0].severity == "medium"


def test_dependabot_scanner_invalid_json_and_non_dict_alert() -> None:
    assert DependabotScanner.parse_alerts("{bad-json") == []

    findings = DependabotScanner.parse_alerts(
        [
            "skip-me",  # type: ignore[list-item]
            {
                "security_advisory": {
                    "ghsa_id": "GHSA-0001",
                    "summary": "vuln",
                    "severity": "unknown-level",
                },
                "dependency": {"package": {"name": "demo"}, "manifest_path": "uv.lock"},
            },
        ]
    )
    assert len(findings) == 1
    assert findings[0].severity == "medium"
    assert findings[0].file_path == "uv.lock"


def test_patch_generator_apply_patch_success_and_error(tmp_path: Path) -> None:
    finding = Finding(
        id="f-apply",
        source="linter",
        file_path="sub/file.py",
        rule_id="F401",
        description="fix",
        severity="low",
    )
    candidate = PatchGenerator.create_candidate(finding, "a\n", "b\n", "replace a")
    assert PatchGenerator.apply_patch_to_disk(candidate, tmp_path) is True
    assert (tmp_path / "sub" / "file.py").read_text(encoding="utf-8") == "b\n"

    # Point target_file at an existing directory so write_text fails cleanly
    (tmp_path / "dir_target").mkdir()
    bad_candidate = PatchCandidate(
        finding_id="f-err",
        target_file="dir_target",
        original_content="",
        patched_content="x",
        explanation="fail",
        unified_diff="",
    )
    assert PatchGenerator.apply_patch_to_disk(bad_candidate, tmp_path) is False


def test_anti_gaming_gate_missing_runner_and_exception_rollback(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    store = FileSessionStore(checkpoints_dir=tmp_path / "cp")
    gate = AntiGamingGate(session_store=store)
    cand = PatchCandidate(
        finding_id="f-gate",
        target_file="mod.py",
        original_content="x = 1\n",
        patched_content="x = 2\n",
        explanation="bump",
        unified_diff="",
    )

    no_runner = gate.verify_patch(candidate=cand, repo_root=tmp_path, test_runner=None)
    assert no_runner.passed is False
    assert "no test runner supplied" in no_runner.reason

    def _boom() -> bool:
        raise RuntimeError("runner crashed")

    crashed = gate.verify_patch(candidate=cand, repo_root=tmp_path, test_runner=_boom)
    assert crashed.passed is False
    assert crashed.rolled_back is True
    assert "Execution error: runner crashed" in crashed.reason
    assert target.read_text(encoding="utf-8") == "x = 1\n"
