"""Tests for sakthai.cli.hf — info, download, validate-card, scaffold-card."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from sakthai.cli import main


@pytest.fixture(autouse=True)
def _isolated_home(sakthai_home: Path) -> Path:
    return sakthai_home


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_hf_info_cmd(runner: CliRunner) -> None:
    mock_info = MagicMock()
    mock_info.id = "Nanthasit/sakthai-test"
    mock_info.downloads = 100
    mock_info.likes = 10
    mock_info.tags = ["safetensors", "sakthai"]

    with patch("sakthai.hf._hub") as mock_hub:
        mock_hub.return_value.model_info.return_value = mock_info
        result = runner.invoke(main, ["hf", "info", "Nanthasit/sakthai-test"])
        assert result.exit_code == 0
        assert "Nanthasit/sakthai-test" in result.output
        assert "downloads: 100" in result.output


VALID_SHA = "0123456789abcdef0123456789abcdef01234567"


def test_hf_download_cmd(runner: CliRunner, tmp_path: Path) -> None:
    with patch("sakthai.hf._hub") as mock_hub:
        mock_hub.return_value.snapshot_download.return_value = str(tmp_path / "mocked_dir")
        result = runner.invoke(
            main, ["hf", "download", "Nanthasit/sakthai-test", "--revision", VALID_SHA]
        )
        assert result.exit_code == 0
        assert "mocked_dir" in result.output
        mock_hub.return_value.snapshot_download.assert_called_once()
        assert mock_hub.return_value.snapshot_download.call_args.kwargs["revision"] == VALID_SHA


def test_hf_download_cmd_rejects_missing_or_unpinned_revision(runner: CliRunner) -> None:
    res_missing = runner.invoke(main, ["hf", "download", "Nanthasit/sakthai-test"])
    assert res_missing.exit_code != 0

    with patch("sakthai.hf._hub") as mock_hub:
        res_branch = runner.invoke(
            main, ["hf", "download", "Nanthasit/sakthai-test", "--revision", "main"]
        )
        assert res_branch.exit_code != 0
        mock_hub.return_value.snapshot_download.assert_not_called()


def test_hf_validate_card_cli_valid(runner: CliRunner, tmp_path: Path) -> None:
    card_path = tmp_path / "README.md"
    card_path.write_text(
        "---\npretty_name: Thai Data\nlicense: apache-2.0\ntask_categories:\n- text-generation\nlanguage:\n- th\ntags:\n- nlp\n---\n# Title\n",
        encoding="utf-8",
    )

    # Human-readable stdout
    res = runner.invoke(main, ["hf", "validate-card", str(card_path)])
    assert res.exit_code == 0
    assert "VALID" in res.output
    assert "dataset" in res.output

    # JSON stdout
    res_json = runner.invoke(main, ["hf", "validate-card", str(card_path), "--json"])
    assert res_json.exit_code == 0
    val_env = json.loads(res_json.output)
    assert val_env["schema"] == "sak.cli/v1"
    data = val_env["data"]
    assert data["valid"] is True
    assert data["card_type"] == "dataset"


def test_hf_validate_card_cli_invalid(runner: CliRunner, tmp_path: Path) -> None:
    bad_card = tmp_path / "bad.md"
    bad_card.write_text("# No YAML frontmatter\n", encoding="utf-8")

    # Human-readable stderr / exit code 1
    res = runner.invoke(main, ["hf", "validate-card", str(bad_card)])
    assert res.exit_code == 1
    assert "INVALID" in res.output

    # JSON output / exit code 1
    res_json = runner.invoke(main, ["hf", "validate-card", str(bad_card), "--json"])
    assert res_json.exit_code == 1
    bad_env = json.loads(res_json.output)
    assert bad_env["schema"] == "sak.cli/v1"
    assert bad_env["ok"] is False
    data = bad_env["data"]
    assert data["valid"] is False
    assert len(data["errors"]) > 0


def test_hf_scaffold_card_cli(runner: CliRunner, tmp_path: Path) -> None:
    # Stdout generation
    res = runner.invoke(
        main,
        [
            "hf",
            "scaffold-card",
            "--type",
            "dataset",
            "--preset",
            "instruction-tuning",
            "--title",
            "Thai SFT Corpus",
            "--license",
            "mit",
        ],
    )
    assert res.exit_code == 0
    assert "pretty_name: Thai SFT Corpus" in res.output
    assert "license: mit" in res.output

    # Output to file
    out_file = tmp_path / "gen" / "README.md"
    res_file = runner.invoke(
        main,
        [
            "hf",
            "scaffold-card",
            "--type",
            "space",
            "--preset",
            "gradio-demo",
            "--title",
            "Thai Space",
            "-o",
            str(out_file),
        ],
    )
    assert res_file.exit_code == 0
    assert "Scaffolded space card (gradio-demo) successfully" in res_file.output
    assert out_file.exists()
    assert "sdk: gradio" in out_file.read_text(encoding="utf-8")

    # JSON flag
    res_json = runner.invoke(
        main,
        [
            "hf",
            "scaffold-card",
            "--type",
            "model",
            "--preset",
            "text-generation",
            "--title",
            "Thai LLM",
            "--json",
        ],
    )
    assert res_json.exit_code == 0
    scaf_env = json.loads(res_json.output)
    assert scaf_env["schema"] == "sak.cli/v1"
    data = scaf_env["data"]
    assert data["valid"] is True
    assert data["repo_type"] == "model"
    assert data["title"] == "Thai LLM"


def test_hf_validate_card_cli_prints_warnings_for_valid_and_invalid(
    runner: CliRunner, tmp_path: Path
) -> None:
    card_path = tmp_path / "README.md"
    card_path.write_text("---\nlicense: mit\n---\n", encoding="utf-8")

    with patch(
        "sakthai.cli.hf.hf_validate_any_card",
        return_value={
            "valid": True,
            "card_type": "model",
            "errors": [],
            "warnings": ["Missing tags field", "Consider adding language"],
        },
    ):
        res_ok = runner.invoke(main, ["hf", "validate-card", str(card_path), "--type", "model"])
        assert res_ok.exit_code == 0
        assert "VALID (model)" in res_ok.output
        assert "Warnings:" in res_ok.output
        assert "Missing tags field" in res_ok.output

    with patch(
        "sakthai.cli.hf.hf_validate_any_card",
        return_value={
            "valid": False,
            "card_type": "dataset",
            "errors": ["Missing license"],
            "warnings": ["Missing pretty_name"],
        },
    ):
        res_bad = runner.invoke(main, ["hf", "validate-card", str(card_path)])
        assert res_bad.exit_code == 1
        assert "INVALID (dataset)" in res_bad.output
        assert "Missing license" in res_bad.output
        assert "Warnings:" in res_bad.output
        assert "Missing pretty_name" in res_bad.output

    res_tags = runner.invoke(
        main,
        [
            "hf",
            "scaffold-card",
            "--type",
            "model",
            "--preset",
            "text-generation",
            "--title",
            "Tagged Model",
            "--tags",
            "thai,agent",
        ],
    )
    assert res_tags.exit_code == 0
    assert "thai" in res_tags.output
