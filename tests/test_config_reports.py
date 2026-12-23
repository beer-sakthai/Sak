"""Tests for the reporting helpers in sakthai.config.

Complements the basic path/structure checks in test_cycle_skills_config.py by
exercising the memory counts, env-var flags, and readiness logic that back
``sakthai doctor`` / ``sakthai status``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from sakthai import config
from sakthai.memory.store import MemoryStore


def test_sessions_dir_honours_home(sakthai_home: Path) -> None:
    assert config.sessions_dir() == sakthai_home / "sessions"


def test_telegram_session_db_path_honours_home(sakthai_home: Path) -> None:
    assert config.telegram_session_db_path(123) == sakthai_home / "telegram" / "123" / "memory.db"


def test_telegram_allowed_user_ids_parses_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123, 456 789")
    assert config.telegram_allowed_user_ids() == [123, 456, 789]


def test_mcp_timeout_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_MCP_TIMEOUT", raising=False)
    assert config.mcp_timeout() == config.DEFAULT_MCP_TIMEOUT


def test_mcp_timeout_honours_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_MCP_TIMEOUT", "45")
    assert config.mcp_timeout() == 45.0


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5"])
def test_mcp_timeout_falls_back_on_bad_value(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("SAKTHAI_MCP_TIMEOUT", bad)
    assert config.mcp_timeout() == config.DEFAULT_MCP_TIMEOUT


def test_ollama_host_default_is_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    # Must be the 127.0.0.1 literal, not ``localhost``: on hosts where localhost
    # resolves to IPv6 ``::1`` and Ollama binds IPv4 only, a localhost default
    # fails with ``[Errno 111] Connection refused`` though the server is up.
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    assert config.ollama_host() == "http://127.0.0.1:11434"


def test_ollama_host_honours_env_and_strips_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "http://my-ollama:1234/")
    assert config.ollama_host() == "http://my-ollama:1234"


def test_huggingface_api_base_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_HF_API_BASE", raising=False)
    assert config.huggingface_api_base() == "https://router.huggingface.co/v1"


def test_huggingface_api_base_honours_env_and_strips_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAKTHAI_HF_API_BASE", "https://my-router.example/v1/")
    assert config.huggingface_api_base() == "https://my-router.example/v1"


def test_memory_report_counts(sakthai_home: Path) -> None:
    with MemoryStore() as store:
        store.add_fact("one")
        store.add_fact("two")
        store.add_observation("an observation")

    report = config.check_env()
    mem = report["memory"]
    assert mem["db_exists"] is True
    assert mem["db_writable"] is True
    assert mem["fact_count"] == 2
    assert mem["observation_count"] == 1
    assert report["ready"] is True


def test_ready_true_when_db_absent(sakthai_home: Path) -> None:
    report = config.check_env()
    assert report["memory"]["db_exists"] is False
    assert report["ready"] is True


def test_env_report_flags(sakthai_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("SAKTHAI_READ_ALLOW", raising=False)

    env = config.check_env()["env"]
    assert env["ANTHROPIC_API_KEY"]["set"] is True
    assert env["ANTHROPIC_API_KEY"]["required"] is True
    assert env["SAKTHAI_READ_ALLOW"]["set"] is False
    assert env["SAKTHAI_READ_ALLOW"]["required"] is False


# ---------------------------------------------------------------------------
# gemini_extensions_dir() env-var overrides
# ---------------------------------------------------------------------------


def test_gemini_extensions_dir_honours_gemini_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_HOME", "/tmp/my-gemini")
    monkeypatch.delenv("SAKTHAI_HOME", raising=False)
    assert config.gemini_extensions_dir() == Path("/tmp/my-gemini") / "extensions"


def test_gemini_extensions_dir_default_when_no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_HOME", raising=False)
    monkeypatch.delenv("SAKTHAI_HOME", raising=False)
    assert config.gemini_extensions_dir() == Path("~/.gemini/extensions").expanduser()


def test_gemini_extensions_dir_honours_sakthai_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GEMINI_HOME", raising=False)
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "sakthai"))
    result = config.gemini_extensions_dir()
    assert result == tmp_path / "gemini" / "extensions"


# ---------------------------------------------------------------------------
# sakking_home() env-var override
# ---------------------------------------------------------------------------


def test_sakking_home_honours_sakking_home_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKKING_HOME", "/tmp/my-sakking")
    assert config.sakking_home() == Path("/tmp/my-sakking")


def test_sakking_skills_dir_uses_sakking_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKKING_HOME", "/tmp/custom-sakking")
    assert config.sakking_skills_dir() == Path("/tmp/custom-sakking") / "skills"


# ---------------------------------------------------------------------------
# _count_rows exception path — corrupt / missing tables
# ---------------------------------------------------------------------------


def test_memory_report_corrupt_db_returns_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    db = config.memory_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"this is not a valid sqlite3 database file")
    report = config.check_env()
    mem = report["memory"]
    assert mem["db_exists"] is True
    assert mem["fact_count"] is None
    assert mem["observation_count"] is None
    assert mem["error"] is not None  # exception message forwarded


# ---------------------------------------------------------------------------
# Comprehensive check_env / diagnostics
# ---------------------------------------------------------------------------


def test_check_env_structure(sakthai_home: Path) -> None:
    report = config.check_env()
    assert set(report.keys()) == {"paths", "env", "memory", "skills", "auth", "ready"}
    assert isinstance(report["paths"], dict)
    assert isinstance(report["env"], dict)
    assert isinstance(report["memory"], dict)
    assert isinstance(report["skills"], dict)
    assert isinstance(report["auth"], dict)
    assert isinstance(report["ready"], bool)


def test_auth_report_sources(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 1. Anthropic API Key
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))

    # 2. OpenAI API Key
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")

    # 3. Gateway
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "http://gw")

    # 3b. Hugging Face
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")

    # 4. Gemini CLI (mocking the file)
    gemini_home = tmp_path / "gemini"
    gemini_home.mkdir()
    monkeypatch.setenv("GEMINI_HOME", str(gemini_home))
    creds = gemini_home / "oauth_creds.json"
    import json
    import time

    creds.write_text(
        json.dumps({"access_token": "abc", "expiry_date": int((time.time() + 3600) * 1000)})
    )

    report = config.check_env()["auth"]
    assert report["anthropic_source"] == "api_key"
    assert report["anthropic_ok"] is True
    assert report["openai_source"] == "openai_api_key"
    assert report["openai_ok"] is True
    assert report["gateway_source"] == "gateway_url"
    assert report["gateway_ok"] is True
    assert report["huggingface_source"] == "hf_token"
    assert report["huggingface_ok"] is True
    assert report["gemini_cli_oauth"] is True


def test_ready_false_if_db_not_writable(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = config.memory_db_path()
    db.touch()

    # Mock os.access to simulate non-writable DB because chmod might not
    # work reliably across all filesystems/environments in CI.
    import os

    original_access = os.access

    def mocked_access(path: Any, mode: int) -> bool:
        if str(path) == str(db) and mode == os.W_OK:
            return False
        return original_access(path, mode)

    monkeypatch.setattr(os, "access", mocked_access)

    report = config.check_env()
    assert report["memory"]["db_exists"] is True
    assert report["memory"]["db_writable"] is False
    assert report["ready"] is False


def test_paths_report_values(sakthai_home: Path) -> None:
    report = config.check_env()["paths"]
    assert report["sakthai_home"] == str(sakthai_home)
    assert report["sakthai_home_exists"] is True
    assert report["memory_db"] == str(sakthai_home / "memory.db")
    assert "skills_dir" in report


def test_skills_report_counts(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Use a custom skills dir
    custom_skills = tmp_path / "custom_skills"
    custom_skills.mkdir()
    (custom_skills / "skill1").mkdir()
    (custom_skills / "skill2").mkdir()
    (custom_skills / "not-a-skill.txt").touch()

    # We need to patch SKILLS_DIR in sakthai.config
    monkeypatch.setattr(config, "SKILLS_DIR", custom_skills)

    report = config.check_env()["skills"]
    assert report["dir_exists"] is True
    assert report["skill_count"] == 2  # skill1 and skill2 are dirs


def test_persona_soul_path() -> None:
    assert config.persona_soul_path("sakking") == config.PERSONAS_DIR / "sakking" / "SOUL.md"


def test_persona_memory_db_path_respects_sakthai_home_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The per-persona shard path respects the SAKTHAI_HOME environment variable."""
    """The per-persona shard path respects SAKTHAI_HOME override."""
    monkeypatch.setenv("SAKTHAI_HOME", "/somewhere/unrelated")
    assert config.persona_memory_db_path("sakking") == (
        Path("/somewhere/unrelated") / "sakking" / "memory.db"
    )


def test_persona_memory_db_path_matches_vm_deployment_convention() -> None:
    """Mirrors infra/vm-agents/sakthai-agent-run.sh's SAKTHAI_HOME=$HOME/.sakthai/$AGENT."""
    for persona in config.PERSONA_NAMES:
        assert config.persona_memory_db_path(persona) == (
            Path.home() / ".sakthai" / persona / "memory.db"
        )


def test_persona_memory_db_path_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_memory_db_path("not-a-real-persona")


def test_persona_names_lists_all_six() -> None:
    assert config.PERSONA_NAMES == (
        "sakking",
        "sakthai",
        "saksee",
        "saksit",
        "sakjules",
        "saktan",
    ), f"Expected 6 personas, got {len(config.PERSONA_NAMES)}: {config.PERSONA_NAMES}"


def test_telegram_allowed_user_ids_skips_invalid_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123, junk, 456")
    assert config.telegram_allowed_user_ids() == [123, 456]


def test_telegram_allowed_user_ids_empty_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "   ")
    assert config.telegram_allowed_user_ids() == []


def test_system_prompt_prefix_prefers_inline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_SYSTEM_PROMPT", "inline prompt")
    monkeypatch.setenv("SAKTHAI_SYSTEM_PROMPT_FILE", "/does/not/matter")
    assert config.sakthai_system_prompt_prefix() == "inline prompt"


def test_system_prompt_prefix_reads_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("  from file  \n", encoding="utf-8")
    monkeypatch.delenv("SAKTHAI_SYSTEM_PROMPT", raising=False)
    monkeypatch.setenv("SAKTHAI_SYSTEM_PROMPT_FILE", str(prompt))
    assert config.sakthai_system_prompt_prefix() == "from file"


def test_system_prompt_prefix_unreadable_file_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SAKTHAI_SYSTEM_PROMPT", raising=False)
    monkeypatch.setenv("SAKTHAI_SYSTEM_PROMPT_FILE", str(tmp_path / "missing.txt"))
    assert config.sakthai_system_prompt_prefix() is None


def test_system_prompt_prefix_unset_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_SYSTEM_PROMPT", raising=False)
    monkeypatch.delenv("SAKTHAI_SYSTEM_PROMPT_FILE", raising=False)
    assert config.sakthai_system_prompt_prefix() is None


def test_persona_skills_dir_matches_convention() -> None:
    for persona in config.PERSONA_NAMES:
        assert config.persona_skills_dir(persona) == config.PERSONAS_DIR / persona / "skills"


def test_persona_skills_dir_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_skills_dir("not-a-real-persona")


def test_persona_mcp_config_path_matches_convention() -> None:
    for persona in config.PERSONA_NAMES:
        assert config.persona_mcp_config_path(persona) == (
            config.PERSONAS_DIR / persona / "config" / "mcp.json"
        )


def test_persona_mcp_config_path_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_mcp_config_path("not-a-real-persona")


def test_persona_model_defaults_reads_provider_and_model(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "personas" / "saksee" / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text(
        "model:\n  provider: huggingface\n  default: some-model\n", encoding="utf-8"
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "PERSONAS_DIR", tmp_path / "personas")
        assert config.persona_model_defaults("saksee") == ("huggingface", "some-model")


def test_persona_model_defaults_missing_file_returns_none_none(tmp_path: Path) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "PERSONAS_DIR", tmp_path / "personas")
        assert config.persona_model_defaults("saksee") == (None, None)


def test_persona_model_defaults_missing_keys_returns_none_none(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "personas" / "saktan" / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text("# just a comment, no model key\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "PERSONAS_DIR", tmp_path / "personas")
        assert config.persona_model_defaults("saktan") == (None, None)


def test_persona_model_defaults_invalid_yaml_returns_none_none(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "personas" / "saktan" / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text("model: [unterminated\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "PERSONAS_DIR", tmp_path / "personas")
        assert config.persona_model_defaults("saktan") == (None, None)


def test_persona_model_defaults_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_model_defaults("not-a-real-persona")


def test_sakthai_persona_unset_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_PERSONA", raising=False)
    assert config.sakthai_persona() is None


def test_sakthai_persona_set_returns_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_PERSONA", "saksee")
    assert config.sakthai_persona() == "saksee"


def test_sakthai_persona_unknown_value_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """An invalid/typo'd SAKTHAI_PERSONA is ignored rather than trusted blindly."""
    monkeypatch.setenv("SAKTHAI_PERSONA", "not-a-real-persona")
    assert config.sakthai_persona() is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("tok-123", "tok-123"), ("  tok-123\n", "tok-123"), ("   ", None), ("", None), (None, None)],
)
def test_telegram_bot_token(monkeypatch, value, expected) -> None:
    if value is None:
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    else:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", value)
    assert config.telegram_bot_token() == expected
