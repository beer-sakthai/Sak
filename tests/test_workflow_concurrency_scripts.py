"""Tests for CI-executed workflow concurrency audit and patching scripts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str) -> Any:
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_audit_workflow_concurrency_risk_classification_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_script("audit_workflow_concurrency")
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)

    (wf_dir / "writer-no-group.yml").write_text(
        "name: Unsafe Writer\non: push\npermissions:\n  contents: write\n",
        encoding="utf-8",
    )
    (wf_dir / "readonly.yml").write_text(
        "name: Read Only\non: pull_request\npermissions:\n  contents: read\n",
        encoding="utf-8",
    )
    (wf_dir / "ref-writer.yml").write_text(
        "name: Ref Writer\n"
        "concurrency:\n"
        "  group: ${{ github.workflow }}-${{ github.ref }}\n"
        "  cancel-in-progress: false\n"
        "permissions:\n"
        "  issues: write\n",
        encoding="utf-8",
    )
    (wf_dir / "sample.md").write_text(
        "---\nname: Sample Agentic\non: workflow_dispatch\n---\nBody\n",
        encoding="utf-8",
    )
    (wf_dir / "sample.lock.yml").write_text(
        "name: Sample Agentic\nconcurrency:\n  group: sample\n  cancel-in-progress: true\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    workflows = mod.read_workflows(wf_dir)
    by_name = {w.path: w for w in workflows}

    assert mod.risk(by_name["writer-no-group.yml"]).startswith("HIGH:")
    assert mod.risk(by_name["readonly.yml"]).startswith("INFO:")
    assert mod.risk(by_name["ref-writer.yml"]).startswith("MEDIUM:")
    assert "source template" in mod.risk(by_name["sample.md"])
    assert mod.risk(by_name["sample.lock.yml"]).startswith("LOW:")

    out_md = tmp_path / "out" / "audit.md"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "audit_workflow_concurrency.py",
            "--workflow-dir",
            str(wf_dir),
            "--output",
            str(out_md),
            "--fail-on-high",
        ],
    )
    assert mod.main() == 1
    report = out_md.read_text(encoding="utf-8")
    assert "Unsafe Writer" in report
    assert "High-risk findings: **1**" in report

    # Remove the unsafe writer and re-verify --fail-on-high exits 0
    (wf_dir / "writer-no-group.yml").unlink()
    assert mod.main() == 0


def test_patch_agentic_commands_concurrency_patch_and_check(tmp_path: Path) -> None:
    mod = _load_script("patch_agentic_commands_concurrency")

    missing_boundary = tmp_path / "broken.yml"
    missing_boundary.write_text("name: broken\npermissions: read-all\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot locate generated permissions boundary"):
        mod.patch(missing_boundary, check=False)

    routing = {"skill-pr-reviewer": {"workflow": "skill-pr-reviewer.lock.yml"}}
    helps = [{"command": "plan", "description": "Plan"}]
    router = tmp_path / "agentic_commands.yml"
    router.write_text(
        "name: Agentic Commands\n"
        "\npermissions: {}\n"
        "env:\n"
        f"  GH_AW_SLASH_ROUTING: '{json.dumps(routing, separators=(',', ':'))}'\n"
        f"  GH_AW_HELP_COMMANDS: '{json.dumps(helps, separators=(',', ':'))}'\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="missing the repository gh-aw concurrency patch"):
        mod.patch(router, check=True)

    assert mod.patch(router, check=False) == 0
    assert mod.patch(router, check=True) == 0

    patched_text = router.read_text(encoding="utf-8")
    assert mod.CONCURRENCY in patched_text
    assert '"review":' in patched_text

    # Running patch a second time is a no-op and remains check-clean
    assert mod.patch(router, check=False) == 0
    assert router.read_text(encoding="utf-8") == patched_text

    # Verify the live checked-in router passes --check
    live_router = REPO_ROOT / ".github" / "workflows" / "agentic_commands.yml"
    assert mod.patch(live_router, check=True) == 0
