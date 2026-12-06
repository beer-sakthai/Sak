"""Unit tests for scripts/run_mutation.py staged mutmut runner."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import run_mutation


def _write_sample_repo(tmp_path: Path) -> Path:
    (tmp_path / "personas" / "sakthai").mkdir(parents=True)
    (tmp_path / "personas" / "sakthai" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "personas" / "sakthai" / "giturl.py").write_text(
        "def f() -> int:\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "personas" / "sakthai" / "config").mkdir(parents=True)
    (tmp_path / "personas" / "sakthai" / "config" / "config.yaml").write_text(
        "provider: anthropic\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir(parents=True)
    (tmp_path / "tests" / "test_giturl.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        """[tool.pytest.ini_options]
addopts = "-q"
testpaths = ["tests"]
pythonpath = ["."]

[tool.mutmut]
source_paths = [
    "personas/sakthai/giturl.py",
    "personas/sakthai/config.py",
]
also_copy = [
    "personas/sakthai",
]
pytest_add_cli_args_test_selection = [
    "tests/test_giturl.py",
    "--deselect=tests/test_giturl.py::test_skip",
]
on_dependency_change = "rerun"
use_git_change_detection = false
cache_invalidation_files = [
    "personas/*/config/*.yaml",
    "personas/*/config/*.json",
]
""",
        encoding="utf-8",
    )
    return tmp_path


def test_stage_workspace_rewrites_paths_and_avoids_personas_dir(tmp_path: Path) -> None:
    repo = _write_sample_repo(tmp_path)
    stage_dir = run_mutation.stage_workspace(repo, source_overrides=["personas/sakthai/giturl.py"])

    assert stage_dir == repo / "mutants" / "_stage"
    assert (stage_dir / "src" / "sakthai" / "giturl.py").is_file()
    assert (stage_dir / "tests" / "test_giturl.py").is_file()
    assert (stage_dir / "uv.lock").is_file()
    # Critical invariant: stage_dir must NOT contain a top-level personas/ dir
    # so config._find_repo_root() continues to resolve to the real repo root.
    assert not (stage_dir / "personas").exists()
    assert (
        stage_dir / "_watched_configs" / "personas" / "sakthai" / "config" / "config.yaml"
    ).is_file()

    parsed = tomllib.loads((stage_dir / "pyproject.toml").read_text(encoding="utf-8"))
    mutmut = parsed["tool"]["mutmut"]
    assert mutmut["source_paths"] == ["src/sakthai/giturl.py"]
    assert mutmut["also_copy"] == ["src/sakthai"]
    assert mutmut["cache_invalidation_files"] == [
        "_watched_configs/personas/*/config/*.yaml",
        "_watched_configs/personas/*/config/*.json",
    ]
    assert mutmut["on_dependency_change"] == "rerun"
    assert mutmut["use_git_change_detection"] is False
    assert parsed["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]


def test_evaluate_stats_enforces_survivor_and_presence_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stats = tmp_path / "mutmut-cicd-stats.json"
    assert run_mutation.evaluate_stats(stats) == 1
    assert "did not produce" in capsys.readouterr().err

    stats.write_text(json.dumps({"killed": 10, "survived": 2}), encoding="utf-8")
    assert run_mutation.evaluate_stats(stats) == 1
    assert "2 surviving mutant(s)" in capsys.readouterr().err

    stats.write_text(json.dumps({"killed": 12, "survived": 0}), encoding="utf-8")
    assert run_mutation.evaluate_stats(stats) == 0


def test_main_results_only_and_failure_paths(tmp_path: Path) -> None:
    repo = _write_sample_repo(tmp_path)
    stage_dir = repo / "mutants" / "_stage"
    stage_mutants = stage_dir / "mutants"
    stage_mutants.mkdir(parents=True)

    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[-1] == "results":
            return subprocess.CompletedProcess(
                cmd, 0, stdout="sakthai.giturl.x_f__mutmut_1: survived\n"
            )
        if cmd[-1] == "export-cicd-stats":
            (stage_mutants / "mutmut-cicd-stats.json").write_text(
                json.dumps({"killed": 1, "survived": 1, "total": 2}), encoding="utf-8"
            )
            return subprocess.CompletedProcess(cmd, 0)
        return subprocess.CompletedProcess(cmd, 0)

    with patch("scripts.run_mutation.subprocess.run", side_effect=_fake_run):
        rc = run_mutation.main(["--repo-root", str(repo), "--results-only"])

    assert rc == 0
    assert (
        (repo / "mutants" / "mutmut-results.txt")
        .read_text(encoding="utf-8")
        .strip()
        .endswith("survived")
    )
    exported = json.loads((repo / "mutants" / "mutmut-cicd-stats.json").read_text(encoding="utf-8"))
    assert exported == {"killed": 1, "survived": 1, "total": 2}
    assert [c[-1] for c in calls] == ["results", "export-cicd-stats"]


def test_stage_workspace_accepts_canonical_absolute_and_dotslash_paths(tmp_path: Path) -> None:
    repo = _write_sample_repo(tmp_path)
    abs_giturl = str(repo / "personas" / "sakthai" / "giturl.py")
    stage_dir = run_mutation.stage_workspace(
        repo,
        source_overrides=[abs_giturl, "./personas/sakthai/config"],
    )
    parsed = tomllib.loads((stage_dir / "pyproject.toml").read_text(encoding="utf-8"))
    assert parsed["tool"]["mutmut"]["source_paths"] == [
        "src/sakthai/giturl.py",
        "src/sakthai/config",
    ]


@pytest.mark.parametrize(
    "bad_source",
    [
        "/tmp/outside_repo.py",
        "personas/sakthai/../../outside.py",
        "src/sakthai/../../outside.py",
        "src/sakthai/../../personas/sakthai/giturl.py",
        "personas/sakking/giturl.py",
        "   ",
    ],
)
def test_stage_workspace_and_main_reject_paths_outside_canonical_package(
    tmp_path: Path,
    bad_source: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _write_sample_repo(tmp_path)

    with pytest.raises(ValueError):
        run_mutation.stage_workspace(repo, source_overrides=[bad_source])

    with patch("scripts.run_mutation.subprocess.run") as mock_run:
        rc = run_mutation.main(["--repo-root", str(repo), "--source", bad_source])

    assert rc == 2
    assert "error:" in capsys.readouterr().err
    mock_run.assert_not_called()


def test_stage_workspace_rejects_symlink_escaping_canonical_package(tmp_path: Path) -> None:
    repo = _write_sample_repo(tmp_path)
    outside = tmp_path / "secret.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    escape_link = repo / "personas" / "sakthai" / "escape.py"
    escape_link.symlink_to(outside)

    with pytest.raises(ValueError):
        run_mutation.stage_workspace(repo, source_overrides=["personas/sakthai/escape.py"])

    with pytest.raises(ValueError):
        run_mutation.stage_workspace(repo, source_overrides=["src/sakthai/escape.py"])


def test_clean_with_invalid_source_preserves_existing_stage(tmp_path: Path) -> None:
    repo = _write_sample_repo(tmp_path)
    stage_mutants = repo / "mutants" / "_stage" / "mutants"
    stage_mutants.mkdir(parents=True)
    prior_stats = stage_mutants / "mutmut-cicd-stats.json"
    prior_payload = json.dumps({"killed": 20, "survived": 0})
    prior_stats.write_text(prior_payload, encoding="utf-8")

    with pytest.raises(ValueError):
        run_mutation.stage_workspace(
            repo,
            source_overrides=["personas/sakking/giturl.py"],
            clean=True,
        )
    assert prior_stats.read_text(encoding="utf-8") == prior_payload

    with patch("scripts.run_mutation.subprocess.run") as mock_run:
        rc = run_mutation.main(["--repo-root", str(repo), "--clean", "--source", "/tmp/outside.py"])

    assert rc == 2
    assert prior_stats.read_text(encoding="utf-8") == prior_payload
    mock_run.assert_not_called()
