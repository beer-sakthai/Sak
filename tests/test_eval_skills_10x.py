"""Tests for scripts/eval_skills_10x.py benchmark runner."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "eval_skills_10x.py"


def test_eval_skills_10x_script_executes(tmp_path: Path) -> None:
    output_html = tmp_path / "report.html"
    cmd = [
        sys.executable,
        str(SCRIPT_PATH),
        "--trials",
        "2",
        "--persona",
        "sakking",
        "--output",
        str(output_html),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Script failed: {proc.stderr}"
    assert "Skills Evaluation Benchmark (2 Trials)" in proc.stdout
    assert "Target:       sakking" in proc.stdout
    assert output_html.is_file()

    html_text = output_html.read_text(encoding="utf-8")
    assert "House of Sak — 10x Skills Evaluation Benchmark" in html_text
    assert "sakking" in html_text
    assert "The 10-Factor Skills Evaluation Rubric Standard" in html_text


@pytest.fixture(autouse=True)
def _restore_sys_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """The script adds ``personas/sakthai`` to ``sys.path``.

    Left there, ``import telegram`` finds the package's own ``telegram/`` folder
    and every later test that loads the bot fails.
    """
    monkeypatch.setattr(sys, "path", list(sys.path))


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_skills_10x_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_resolve_output_path_defaults_into_the_repository(tmp_path: Path) -> None:
    script = _load_script()

    resolved = script.resolve_output_path(None, 5)

    assert resolved == REPO_ROOT / "skills_eval_5x_report.html"
    assert not str(resolved).startswith(("/home/antigravity", "/home/kasiaht"))


def test_resolve_output_path_honors_an_explicit_path(tmp_path: Path) -> None:
    script = _load_script()
    requested = tmp_path / "custom_report.html"

    assert script.resolve_output_path(str(requested), 10) == requested
