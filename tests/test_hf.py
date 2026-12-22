"""Tests for the Hugging Face CLI command group and helper functions."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from sakthai.cli import main
from sakthai.hf import _hub, hf_download, hf_info

if TYPE_CHECKING:
    from pathlib import Path


def test_hub_missing_dependency_raises_click_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    # A None entry in sys.modules makes `import huggingface_hub` raise ImportError.
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    with pytest.raises(click.ClickException, match="huggingface_hub is not installed"):
        _hub()


def test_hub_returns_module_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """_hub() must return the huggingface_hub module when the import succeeds."""
    import types as _t

    fake_module = _t.ModuleType("huggingface_hub")
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_module)
    result = _hub()
    assert result is fake_module


def test_hf_info_formats_model_fields() -> None:
    fake = SimpleNamespace(
        model_info=lambda repo_id: SimpleNamespace(
            id=repo_id, downloads=42, likes=7, tags=["pytorch", "llm"]
        )
    )
    with patch("sakthai.hf._hub", return_value=fake):
        out = hf_info("org/model")
    assert "id:        org/model" in out
    assert "downloads: 42" in out
    assert "likes:     7" in out
    assert "tags:      pytorch, llm" in out


VALID_SHA = "0123456789abcdef0123456789abcdef01234567"


def test_hf_download_targets_sakthai_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    captured: dict[str, Any] = {}

    def snapshot_download(repo_id: str, *, revision: str, local_dir: str) -> str:
        captured["repo_id"] = repo_id
        captured["revision"] = revision
        captured["local_dir"] = local_dir
        return local_dir

    fake = SimpleNamespace(snapshot_download=snapshot_download)
    with patch("sakthai.hf._hub", return_value=fake):
        result = hf_download("org/model", revision=VALID_SHA)

    assert captured["repo_id"] == "org/model"
    assert captured["revision"] == VALID_SHA
    assert captured["local_dir"] == str(tmp_path / "hf" / "org/model")
    assert result == captured["local_dir"]


def test_hf_download_accepts_uppercase_hex_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    upper_sha = VALID_SHA.upper()
    captured: dict[str, Any] = {}

    def snapshot_download(repo_id: str, *, revision: str, local_dir: str) -> str:
        captured["revision"] = revision
        return local_dir

    fake = SimpleNamespace(snapshot_download=snapshot_download)
    with patch("sakthai.hf._hub", return_value=fake):
        hf_download("org/model", revision=upper_sha)

    assert captured["revision"] == upper_sha


@pytest.mark.parametrize(
    "bad_revision",
    [
        None,
        "",
        "main",
        "v1.0.0",
        "a" * 39,
        "a" * 41,
        "g" * 40,
    ],
)
def test_hf_download_rejects_unpinned_or_invalid_revision(
    bad_revision: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-09: hf_download must fail closed without calling snapshot_download on unpinned refs."""
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    called = False

    def snapshot_download(*args: Any, **kwargs: Any) -> str:
        nonlocal called
        called = True
        return ""

    fake = SimpleNamespace(snapshot_download=snapshot_download)
    with (
        patch("sakthai.hf._hub", return_value=fake),
        pytest.raises(ValueError, match="40-character hexadecimal commit SHA"),
    ):
        hf_download("org/model", revision=bad_revision)

    assert called is False


def test_cli_hf_info_command() -> None:
    with patch("sakthai.cli.hf.hf_info", return_value="id: org/model") as mock_info:
        r = CliRunner().invoke(main, ["hf", "info", "org/model"])
    assert r.exit_code == 0
    assert "id: org/model" in r.output
    mock_info.assert_called_once_with("org/model")


def test_cli_hf_download_command() -> None:
    with patch("sakthai.cli.hf.hf_download", return_value="/tmp/cache/org/model") as mock_dl:
        r = CliRunner().invoke(main, ["hf", "download", "org/model", "--revision", VALID_SHA])
    assert r.exit_code == 0
    assert "/tmp/cache/org/model" in r.output
    mock_dl.assert_called_once_with("org/model", revision=VALID_SHA)


def test_cli_hf_missing_dependency_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    r = CliRunner().invoke(main, ["hf", "info", "org/model"])
    assert r.exit_code != 0
    assert "huggingface_hub is not installed" in r.output


def test_hf_info_raises_exception_on_error() -> None:
    """Verify that hf_info propagates exceptions from the hub."""

    def mock_model_info(repo_id: str) -> Any:
        raise RuntimeError("API Error")

    fake = SimpleNamespace(model_info=mock_model_info)

    with (
        patch("sakthai.hf._hub", return_value=fake),
        pytest.raises(RuntimeError, match="API Error"),
    ):
        hf_info("org/model")


def test_hf_download_raises_exception_on_error() -> None:
    """Verify that hf_download propagates exceptions from the hub."""

    def mock_snapshot_download(repo_id: str, *, revision: str, local_dir: str) -> Any:
        raise RuntimeError("Download failed")

    fake = SimpleNamespace(snapshot_download=mock_snapshot_download)

    with (
        patch("sakthai.hf._hub", return_value=fake),
        pytest.raises(RuntimeError, match="Download failed"),
    ):
        hf_download("org/model", revision=VALID_SHA)


def test_hf_info_handles_missing_tags() -> None:
    """Verify that hf_info handles None tags gracefully."""
    fake = SimpleNamespace(
        model_info=lambda repo_id: SimpleNamespace(id=repo_id, downloads=0, likes=0, tags=None)
    )
    with patch("sakthai.hf._hub", return_value=fake):
        out = hf_info("org/model")
    assert "tags:      " in out
    assert "tags:      ," not in out


def test_hf_download_blocks_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that hf_download raises ValueError when repo_id contains path traversal."""
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    # A repo_id that tries to escape ~/.sakthai/hf
    with pytest.raises(ValueError, match="path traversal detected"):
        hf_download("../../etc/passwd", revision=VALID_SHA)

    # Another one trying to target the root
    with pytest.raises(ValueError, match="path traversal detected"):
        hf_download("/etc/passwd", revision=VALID_SHA)


def test_triple_gate_hub_write_scans_non_store_positional_args() -> None:
    """Decorator skips non-store positional args and fails closed when no store is found."""
    from sakthai.hf import TripleGateError, triple_gate_hub_write

    @triple_gate_hub_write
    def _upload(label: str, *args: Any, **kwargs: Any) -> str:
        return f"uploaded:{label}"

    # No store in args or kwargs -> scans args, finds none, raises TripleGateError
    with pytest.raises(TripleGateError):
        _upload("draft", 123, target_repo="beer-sakthai/demo")

    # Non-store arg followed by a store-like positional arg -> skips first, finds second
    fake_store = SimpleNamespace(
        search_by_tag=lambda tag, limit=20: [SimpleNamespace(id=1)] if tag == "hub-approved" else []
    )
    assert _upload("draft", fake_store, target_repo="beer-sakthai/demo") == "uploaded:draft"


def test_sec09_training_supply_chain_hardening() -> None:
    """SEC-09: Verify training/serving scripts enforce digest/revision pinning and private defaults."""
    import importlib.util
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]

    # 1. deploy_hf_endpoint.py requires @sha256:<64-hex> digest
    deploy_path = repo_root / "training/serving/deploy_hf_endpoint.py"
    spec = importlib.util.spec_from_file_location("deploy_hf_endpoint_test", deploy_path)
    assert spec and spec.loader
    deploy_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deploy_mod)

    with pytest.raises(ValueError, match="@sha256:"):
        deploy_mod.validate_image_url("ghcr.io/huggingface/text-generation-inference:3.3.7")
    with pytest.raises(ValueError, match="@sha256:"):
        deploy_mod.validate_image_url("")
    pinned = f"ghcr.io/huggingface/text-generation-inference:3.3.7@sha256:{'a' * 64}"
    assert deploy_mod.validate_image_url(pinned) == pinned

    # 2. train_grpo_t4.py requires 40-char hex revision
    grpo_path = repo_root / "training/train_grpo_t4.py"
    grpo_spec = importlib.util.spec_from_file_location("train_grpo_t4_test", grpo_path)
    assert grpo_spec and grpo_spec.loader
    grpo_mod = importlib.util.module_from_spec(grpo_spec)
    grpo_spec.loader.exec_module(grpo_mod)

    with pytest.raises(ValueError, match="40-character hexadecimal commit SHA"):
        grpo_mod.validate_revision("main")
    with pytest.raises(ValueError, match="40-character hexadecimal commit SHA"):
        grpo_mod.validate_revision(None)
    assert grpo_mod.validate_revision(VALID_SHA) == VALID_SHA

    # 3. train.py has no unpinned pip install and defaults create_repo to private=PRIVATE (True)
    train_src = (repo_root / "training/sakthai-7b-lora/train.py").read_text(encoding="utf-8")
    assert '"pip"' not in train_src
    assert 'PRIVATE = os.environ.get("PRIVATE", "1") == "1"' in train_src
    assert "api.create_repo(ADAPTER_REPO, exist_ok=True, private=PRIVATE)" in train_src

    # 4. merge_lora.py defaults PRIVATE=1 and passes revision to PeftModel.from_pretrained
    merge_src = (repo_root / "training/hf-jobs/merge_lora.py").read_text(encoding="utf-8")
    assert 'PRIVATE = os.environ.get("PRIVATE", "1") == "1"' in merge_src
    assert "PeftModel.from_pretrained(model, ADAPTER_REPO, revision=adapter_revision)" in merge_src
