"""Hygiene and CI guard tests for ADR-0001 persona mirror noise reduction."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
COPIES = ("sakking", "saksee", "saksit", "sakjules", "saktan")


def _load_script(name: str) -> Any:
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _linguist_generated(rel_path: str) -> str:
    out = subprocess.check_output(
        ["git", "check-attr", "linguist-generated", "--", rel_path],
        cwd=REPO_ROOT,
        text=True,
    ).strip()
    return out.rsplit(": ", 1)[-1]


def _linguist_generated_batch(rel_paths: list[str]) -> dict[str, str]:
    joined = "\0".join(rel_paths) + "\0"
    out = subprocess.check_output(
        ["git", "check-attr", "-z", "--stdin", "linguist-generated"],
        cwd=REPO_ROOT,
        input=joined,
        text=True,
    )
    tokens = out.split("\0")
    result: dict[str, str] = {}
    for idx in range(0, len(tokens) - 2, 3):
        path, _attr, value = tokens[idx], tokens[idx + 1], tokens[idx + 2]
        result[path] = value
    return result


@pytest.mark.parametrize("persona", COPIES)
def test_mirrored_package_py_marked_linguist_generated(persona: str) -> None:
    assert _linguist_generated(f"personas/{persona}/config.py") == "true"
    assert _linguist_generated(f"personas/{persona}/cli/__init__.py") == "true"
    assert _linguist_generated(f"personas/{persona}/agent/loop.py") == "true"


@pytest.mark.parametrize("persona", COPIES)
def test_per_persona_overlays_not_marked_linguist_generated(persona: str) -> None:
    for overlay in (
        f"personas/{persona}/SOUL.md",
        f"personas/{persona}/config/config.yaml",
        f"personas/{persona}/config/helper.py",
        f"personas/{persona}/skills/README.md",
        f"personas/{persona}/skills/demo/helper.py",
        f"personas/{persona}/evolution/core/constraints.py",
        f"personas/{persona}/tests/test_local.py",
    ):
        assert _linguist_generated(overlay) != "true", f"{overlay} must stay expanded"


def test_canonical_sakthai_package_never_marked_linguist_generated() -> None:
    assert _linguist_generated("personas/sakthai/config.py") != "true"
    assert _linguist_generated("personas/sakthai/cli/__init__.py") != "true"


def test_gitattributes_matches_sync_personas_parity_surface_for_every_tracked_py() -> None:
    sync_mod = _load_script("sync_personas")
    all_paths: list[str] = []
    expected_generated: dict[str, bool] = {}

    for persona in COPIES:
        persona_root = REPO_ROOT / "personas" / persona
        parity_set = sync_mod.parity_files(persona_root)
        for py_file in sorted(persona_root.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = py_file.relative_to(persona_root)
            repo_rel = f"personas/{persona}/{rel.as_posix()}"
            all_paths.append(repo_rel)
            expected_generated[repo_rel] = rel in parity_set

    attrs = _linguist_generated_batch(all_paths)
    assert set(attrs) == set(all_paths)
    for repo_rel, should_collapse in expected_generated.items():
        if should_collapse:
            assert attrs[repo_rel] == "true", f"{repo_rel} should be linguist-generated=true"
        else:
            assert attrs[repo_rel] != "true", f"{repo_rel} must not be collapsed"


def test_guard_rejects_mirror_edit_without_canonical_edit() -> None:
    guard_mod = _load_script("check_persona_mirror_edits")
    offenders = guard_mod.find_hand_edited_mirrors(
        [
            "personas/sakking/cli/system.py",
            "./personas/saksee/config.py",
            r"personas\saksit\agent\loop.py",
        ]
    )
    assert offenders == [
        "personas/sakking/cli/system.py",
        "personas/saksee/config.py",
        "personas/saksit/agent/loop.py",
    ]


def test_guard_accepts_synced_canonical_and_mirror_edits_or_deletions() -> None:
    guard_mod = _load_script("check_persona_mirror_edits")
    changed = [
        "personas/sakthai/cli/system.py",
        *[f"personas/{p}/cli/system.py" for p in COPIES],
    ]
    assert guard_mod.find_hand_edited_mirrors(changed) == []


def test_guard_ignores_per_persona_overlay_edits() -> None:
    guard_mod = _load_script("check_persona_mirror_edits")
    assert (
        guard_mod.find_hand_edited_mirrors(
            [
                "personas/sakjules/SOUL.md",
                "personas/sakjules/evolution/core/constraints.py",
                "personas/saksee/config/mcp.json",
                "personas/saksit/skills/SakSit-demo/helper.py",
                "personas/sakking/tests/test_demo.py",
                "personas/saktan/__pycache__/x.py",
            ]
        )
        == []
    )


def test_guard_cli_rejects_hand_edited_mirror_with_actionable_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    guard_mod = _load_script("check_persona_mirror_edits")
    rc = guard_mod.main(
        ["--changed-files", "personas/sakking/cli/system.py", "--skip-parity-check"]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "personas/sakking/cli/system.py" in captured.err
    assert "personas/sakthai/cli/system.py" in captured.err
    assert "make sync-personas" in captured.err


def test_guard_cli_accepts_clean_changes_and_detects_parity_drift(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sync_mod = _load_script("sync_personas")
    guard_mod = _load_script("check_persona_mirror_edits")

    assert guard_mod.main(["--changed-files", "README.md"]) == 0
    assert "Persona mirror guard passed" in capsys.readouterr().out

    monkeypatch.setattr(sync_mod, "main", lambda argv=None: 1)
    assert guard_mod.main(["--changed-files", "README.md"]) == 1


def test_guard_cli_git_range_and_fail_closed_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    guard_mod = _load_script("check_persona_mirror_edits")

    assert guard_mod.main(["--base", "   ", "--skip-parity-check"]) == 1
    assert "Invalid base ref" in capsys.readouterr().err
    assert guard_mod.main(["--base=--bad-flag", "--skip-parity-check"]) == 1
    assert "Invalid base ref" in capsys.readouterr().err
    with pytest.raises(ValueError, match="Invalid base ref"):
        guard_mod.changed_files_for_range("-bad")

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

    (repo / "personas" / "sakthai" / "cli").mkdir(parents=True)
    (repo / "personas" / "sakking" / "cli").mkdir(parents=True)
    (repo / "personas" / "sakthai" / "cli" / "system.py").write_text("v = 1\n", encoding="utf-8")
    (repo / "personas" / "sakking" / "cli" / "system.py").write_text("v = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    (repo / "personas" / "sakking" / "cli" / "system.py").write_text("v = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "hand-edit mirror"], cwd=repo, check=True)

    changed = guard_mod.changed_files_for_range(base_sha, "HEAD", cwd=repo)
    assert changed == ["personas/sakking/cli/system.py"]
    assert guard_mod.find_hand_edited_mirrors(changed) == ["personas/sakking/cli/system.py"]


def test_ci_workflow_runs_persona_mirror_guard_on_pull_requests() -> None:
    ci_data = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    contract_job = ci_data["jobs"]["contract"]
    steps = contract_job["steps"]

    checkout_steps = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert checkout_steps and checkout_steps[0]["with"].get("fetch-depth") == 0

    guard_steps = [
        s for s in steps if "scripts/check_persona_mirror_edits.py" in str(s.get("run", ""))
    ]
    assert len(guard_steps) == 1
    guard_step = guard_steps[0]
    assert guard_step.get("if") == "github.event_name == 'pull_request'"
    assert "BASE_SHA" in (guard_step.get("env") or {})
    assert "${{" not in str(guard_step.get("run", ""))
