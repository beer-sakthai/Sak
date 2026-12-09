"""Unit tests for semantic version tagger helper."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.semantic_tagger import (
    format_semver,
    main,
    parse_semver,
    read_pyproject_version,
    tag_exists,
    write_github_output,
)


def _init_repo_with_tag(repo: Path, tag: str = "v1.0.0") -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Runner"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, check=True)
    subprocess.run(["git", "config", "tag.gpgsign", "false"], cwd=repo, check=True)
    (repo / "test.txt").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "chore: initial"], cwd=repo, check=True)
    subprocess.run(["git", "tag", tag], cwd=repo, check=True)


def _write_pyproject(repo: Path, version: str) -> None:
    (repo / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\nversion = "{version}"\n', encoding="utf-8"
    )


def _read_outputs(path: Path) -> dict[str, str]:
    outputs: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, val = line.partition("=")
        outputs[key] = val
    return outputs


def test_parse_semver() -> None:
    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert parse_semver("2.4.15") == (2, 4, 15)
    with pytest.raises(ValueError, match="Invalid semver tag"):
        parse_semver("invalid-tag")


def test_format_semver() -> None:
    assert format_semver(1, 2, 3) == "v1.2.3"
    assert format_semver(2, 0, 0, prefix="") == "2.0.0"


def test_read_pyproject_version(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, "2.3.4")
    assert read_pyproject_version(tmp_path / "pyproject.toml") == "2.3.4"


def test_read_pyproject_version_missing_key(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="No \\[project\\] version"):
        read_pyproject_version(tmp_path / "pyproject.toml")


def test_read_pyproject_version_non_string(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nversion = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a string"):
        read_pyproject_version(tmp_path / "pyproject.toml")


def test_write_github_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output_file = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))

    write_github_output({"key1": "val1", "key2": "val2"})
    assert output_file.read_text(encoding="utf-8") == "key1=val1\nkey2=val2\n"


def test_write_github_output_noop_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    write_github_output({"key": "val"})


def test_tag_exists(tmp_path: Path) -> None:
    _init_repo_with_tag(tmp_path, "v1.0.0")
    assert tag_exists("v1.0.0", tmp_path) is True
    assert tag_exists("v1.0", tmp_path) is False
    assert tag_exists("v2.0.0", tmp_path) is False


def test_tag_exists_outside_repo(tmp_path: Path) -> None:
    assert tag_exists("v1.0.0", tmp_path / "does-not-exist") is False


def test_main_no_bump_when_tag_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_repo_with_tag(tmp_path, "v1.0.0")
    _write_pyproject(tmp_path, "1.0.0")
    out_file = tmp_path / "gh_out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert main(["--repo-dir", str(tmp_path)]) == 0
    outputs = _read_outputs(out_file)
    assert outputs["has_bump"] == "false"
    assert outputs["next_tag"] == ""


def test_main_bump_when_tag_free(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _init_repo_with_tag(tmp_path, "v1.0.0")
    _write_pyproject(tmp_path, "1.1.0")
    out_file = tmp_path / "gh_out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert main(["--repo-dir", str(tmp_path)]) == 0
    outputs = _read_outputs(out_file)
    assert outputs["has_bump"] == "true"
    assert outputs["next_tag"] == "v1.1.0"
    assert "Next Tag: v1.1.0" in capsys.readouterr().out


def test_main_dry_run_writes_no_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_repo_with_tag(tmp_path, "v1.0.0")
    _write_pyproject(tmp_path, "1.1.0")
    out_file = tmp_path / "gh_out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert main(["--repo-dir", str(tmp_path), "--dry-run"]) == 0
    assert not out_file.exists()


def test_main_uses_fallback_without_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo_with_tag(tmp_path, "v1.0.0")
    out_file = tmp_path / "gh_out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert main(["--repo-dir", str(tmp_path), "--fallback", "v9.9.9"]) == 0
    outputs = _read_outputs(out_file)
    assert outputs["has_bump"] == "true"
    assert outputs["next_tag"] == "v9.9.9"
