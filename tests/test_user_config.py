"""~/.sakthai/config.toml and ~/.sakthai/.env — the files `sak setup` writes."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path

import pytest

from sakthai import user_config


def test_paths_follow_sakthai_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))
    assert user_config.config_path() == tmp_path / "home" / "config.toml"
    assert user_config.env_path() == tmp_path / "home" / ".env"


def test_parse_env_handles_comments_export_quotes_crlf() -> None:
    text = "# c\r\nexport A=1\r\nB=\"x=y\"\r\nC='q'\r\n\r\nnot a pair\r\n"
    assert user_config.parse_env(text) == {"A": "1", "B": "x=y", "C": "q"}


def test_load_env_file_sets_missing_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / ".env"
    path.write_text("SAK_TEST_ONE=one\n", encoding="utf-8")
    monkeypatch.delenv("SAK_TEST_ONE", raising=False)
    assert user_config.load_env_file(path) == ["SAK_TEST_ONE"]
    assert os.environ["SAK_TEST_ONE"] == "one"
    monkeypatch.delenv("SAK_TEST_ONE")


def test_load_env_file_does_not_override_real_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".env"
    path.write_text("SAK_TEST_TWO=from-file\n", encoding="utf-8")
    monkeypatch.setenv("SAK_TEST_TWO", "from-shell")
    assert user_config.load_env_file(path) == []
    assert os.environ["SAK_TEST_TWO"] == "from-shell"


def test_load_env_file_missing_is_noop(tmp_path: Path) -> None:
    assert user_config.load_env_file(tmp_path / "nope.env") == []


def test_load_env_file_defaults_to_env_path(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SAK_TEST_THREE", raising=False)
    (sakthai_home / ".env").write_text("SAK_TEST_THREE=3\n", encoding="utf-8")
    assert user_config.load_env_file() == ["SAK_TEST_THREE"]
    monkeypatch.delenv("SAK_TEST_THREE")


def test_update_env_file_preserves_lines_and_is_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "sub" / ".env"
    path.parent.mkdir()
    path.write_text("# keep me\nOTHER=1\nHF_TOKEN=old\n", encoding="utf-8")
    user_config.update_env_file({"HF_TOKEN": "hf_new", "OPENAI_API_KEY": "sk-o"}, path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines == ["# keep me", "OTHER=1", "HF_TOKEN=hf_new", "OPENAI_API_KEY=sk-o"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_update_env_file_creates_file_and_parent(tmp_path: Path) -> None:
    path = tmp_path / "new" / ".env"
    assert user_config.update_env_file({"HF_TOKEN": "hf_x"}, path) == path
    assert path.read_text(encoding="utf-8") == "HF_TOKEN=hf_x\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_failed_write_leaves_no_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(src: str, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(user_config.os, "replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        user_config.update_env_file({"HF_TOKEN": "hf_x"}, tmp_path / ".env")
    assert list(tmp_path.iterdir()) == []


def test_update_env_file_rejects_newlines(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="HF_TOKEN"):
        user_config.update_env_file({"HF_TOKEN": "a\nB=b"}, tmp_path / ".env")
    assert not (tmp_path / ".env").exists()


def test_write_then_read_defaults_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    user_config.write_defaults("huggingface", 'org/Model-"v2"', path)
    assert user_config.read_defaults(path) == ("huggingface", 'org/Model-"v2"')
    assert "[defaults]" in path.read_text(encoding="utf-8")


def test_read_defaults_missing_file_is_unset(tmp_path: Path) -> None:
    assert user_config.read_defaults(tmp_path / "none.toml") == (None, None)


def test_read_defaults_malformed_toml_is_unset(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[defaults\nprovider = ", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="sakthai.user_config"):
        assert user_config.read_defaults(path) == (None, None)
    assert str(path) in caplog.text


def test_read_defaults_ignores_non_string_values(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[defaults]\nprovider = 3\nmodel = "m"\n', encoding="utf-8")
    assert user_config.read_defaults(path) == (None, "m")


def test_read_defaults_ignores_non_table_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('defaults = "x"\n', encoding="utf-8")
    assert user_config.read_defaults(path) == (None, None)


def test_default_model_pair_reads_file(sakthai_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_PROVIDER", raising=False)
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)
    user_config.write_defaults("anthropic", "claude-test")
    assert user_config.default_model_pair() == ("anthropic", "claude-test")


def test_default_model_pair_env_beats_file(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_config.write_defaults("anthropic", "claude-test")
    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.setenv("SAKTHAI_MODEL", "gpt-test")
    assert user_config.default_model_pair() == ("openai", "gpt-test")


def test_is_configured_follows_config_toml(sakthai_home: Path) -> None:
    assert user_config.is_configured() is False
    user_config.write_defaults("ollama", "sakthai")
    assert user_config.is_configured() is True
