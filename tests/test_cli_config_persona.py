"""Tests for per-persona user_config overrides and the `sak config` CLI group."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest
from click.testing import CliRunner

from sakthai import user_config
from sakthai.cli.config_cli import config_cmd


def _clear_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_PROVIDER", raising=False)
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)


def _setup_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "sakhome"
    monkeypatch.setenv("SAKTHAI_HOME", str(home))
    _clear_model_env(monkeypatch)
    return home


# ---------------------------------------------------------------------------
# user_config.py unit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "persona",
    ["sakthai", "saksee", "sakjules", "sakking", "saksit", "saktan"],
)
def test_normalize_persona_accepts_all_six(persona: str) -> None:
    assert user_config.normalize_persona(f"  {persona.upper()}  ") == persona


def test_normalize_persona_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        user_config.normalize_persona("sakghost")


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("provider", False),
        ("model", False),
        ("max_tokens", False),
        ("api_key", True),
        ("hf_token", True),
        ("client-secret", True),
        ("password", True),
        ("passwd", True),
        ("credential", True),
        ("apikey", True),
    ],
)
def test_is_secret_key(key: str, expected: bool) -> None:
    assert user_config.is_secret_key(key) is expected


def test_load_full_config_filters_invalid_and_secret_entries(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    # Construct a realistic-looking secret token dynamically to test redaction filtering
    fake_secret = "sk-" + "a" * 24
    path.write_text(
        f"""
[defaults]
provider = "anthropic"
model = "claude-test"
api_key = "should-be-ignored"
leaked = "{fake_secret}"
count = 42
empty = ""

[persona.sakjules]
provider = "google"
model = "gemini-4-neon"
hf_token = "ignored"

[persona.saksee]
not_a_string = 123

[persona.unknown_bot]
provider = "openai"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    loaded = user_config.load_full_config(path)
    assert loaded == {
        "defaults": {"provider": "anthropic", "model": "claude-test"},
        "persona": {"sakjules": {"provider": "google", "model": "gemini-4-neon"}},
    }


def test_load_full_config_handles_non_dict_persona_table(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('persona = "not-a-table"\n', encoding="utf-8")
    assert user_config.load_full_config(path) == {"defaults": {}, "persona": {}}


def test_serialize_config_skips_empty_persona_and_orders_keys() -> None:
    text = user_config._serialize_config(
        {"zebra": "z", "model": "m1", "provider": "p1", "alpha": "a"},
        {"saksee": {}, "sakjules": {"zeta": "1", "provider": "google"}},
    )
    assert "[persona.saksee]" not in text
    assert text.index("provider = ") < text.index("model = ") < text.index("alpha = ")
    assert "[persona.sakjules]\nprovider = " in text


def test_serialize_config_without_defaults_has_no_leading_blank_section() -> None:
    text = user_config._serialize_config({}, {"sakthai": {"model": "m1"}})
    assert "[defaults]" not in text
    assert "[persona.sakthai]\nmodel = " in text


def test_write_defaults_preserves_persona_overrides(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    user_config.write_config_value("persona.sakjules", "provider", "google", path=path)
    user_config.write_config_value("persona.sakjules", "model", "gemini-4-neon", path=path)
    user_config.write_defaults("anthropic", "claude-sonnet-4-6", path=path)

    assert user_config.read_defaults(path) == ("anthropic", "claude-sonnet-4-6")
    assert user_config.persona_config("sakjules", path=path) == {
        "provider": "google",
        "model": "gemini-4-neon",
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_write_and_unset_config_value_defaults_and_personas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _setup_home(tmp_path, monkeypatch)
    target = user_config.write_config_value("defaults", "provider", "anthropic")
    assert target == home / "config.toml"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    user_config.write_config_value("defaults", "model", "claude-default")
    user_config.write_config_value("persona.sakking", "provider", "google")
    user_config.write_config_value("persona.sakking", "model", "gemini-4-neon")

    assert user_config.persona_config("sakking") == {
        "provider": "google",
        "model": "gemini-4-neon",
    }
    assert user_config.persona_config("saktan") == {}

    # Unset one key from persona keeps the other
    assert user_config.unset_config_value("persona.sakking", "model") is True
    assert user_config.persona_config("sakking") == {"provider": "google"}

    # Unset missing key returns False
    assert user_config.unset_config_value("persona.sakking", "model") is False
    assert user_config.unset_config_value("persona.saktan", "model") is False

    # Unset last key removes empty persona table
    assert user_config.unset_config_value("persona.sakking", "provider") is True
    assert "sakking" not in user_config.load_full_config()["persona"]

    # Unset from defaults
    assert user_config.unset_config_value("defaults", "missing") is False
    assert user_config.unset_config_value("defaults", "provider") is True
    assert user_config.read_defaults() == (None, "claude-default")


def test_write_config_value_validation_errors(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    fake_secret = "sk-" + "x" * 24

    with pytest.raises(ValueError, match="Invalid config section"):
        user_config.write_config_value("other", "provider", "anthropic", path=path)

    with pytest.raises(ValueError, match="Unknown persona"):
        user_config.write_config_value("persona.nope", "provider", "anthropic", path=path)

    with pytest.raises(ValueError, match="Invalid config key"):
        user_config.write_config_value("defaults", "123bad", "anthropic", path=path)

    with pytest.raises(ValueError, match="Refusing to store secret key"):
        user_config.write_config_value("defaults", "api_key", "anything", path=path)

    with pytest.raises(ValueError, match="must be a single line"):
        user_config.write_config_value("defaults", "model", "line1\nline2", path=path)

    with pytest.raises(ValueError, match="must not be empty"):
        user_config.write_config_value("defaults", "model", "", path=path)

    with pytest.raises(ValueError, match="secret-like value"):
        user_config.write_config_value("defaults", "model", fake_secret, path=path)

    assert not path.exists()


def test_effective_model_pair_and_effective_config_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_home(tmp_path, monkeypatch)
    user_config.write_defaults("anthropic", "claude-default")
    user_config.write_config_value("persona.sakjules", "model", "gemini-4-neon")
    user_config.write_config_value("persona.sakjules", "temperature", "0.2")

    # Without persona -> defaults
    assert user_config.effective_model_pair() == ("anthropic", "claude-default")
    assert user_config.effective_config() == {
        "provider": "anthropic",
        "model": "claude-default",
    }

    # With persona -> persona overrides model, inherits provider
    assert user_config.effective_model_pair("sakjules") == ("anthropic", "gemini-4-neon")
    assert user_config.effective_config("sakjules") == {
        "provider": "anthropic",
        "model": "gemini-4-neon",
        "temperature": "0.2",
    }

    # Env vars beat both persona and defaults
    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.setenv("SAKTHAI_MODEL", "gpt-override")
    assert user_config.effective_model_pair("sakjules") == ("openai", "gpt-override")
    assert user_config.effective_config("sakjules") == {
        "provider": "openai",
        "model": "gpt-override",
        "temperature": "0.2",
    }


# ---------------------------------------------------------------------------
# sak config CLI tests
# ---------------------------------------------------------------------------


def test_cli_config_path_human_json_quiet_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _setup_home(tmp_path, monkeypatch)
    runner = CliRunner()

    res = runner.invoke(config_cmd, ["path", "--no-color"])
    assert res.exit_code == 0
    assert res.output.strip() == str(home / "config.toml")

    res_json = runner.invoke(config_cmd, ["path", "--json"])
    assert res_json.exit_code == 0
    envelope = json.loads(res_json.output)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    assert envelope["data"] == {"path": str(home / "config.toml"), "exists": False}

    res_legacy = runner.invoke(config_cmd, ["path", "--json", "--legacy-json"])
    assert res_legacy.exit_code == 0
    assert json.loads(res_legacy.output) == {"path": str(home / "config.toml"), "exists": False}

    res_quiet = runner.invoke(config_cmd, ["path", "--quiet"])
    assert res_quiet.exit_code == 0
    assert res_quiet.output == ""


def test_cli_config_set_get_show_unset_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _setup_home(tmp_path, monkeypatch)
    runner = CliRunner()

    # Put a secret in .env to prove `config show` never leaks it
    secret_val = "sk-" + "z" * 24
    user_config.update_env_file({"ANTHROPIC_API_KEY": secret_val})

    # Empty show (human + json)
    empty_res = runner.invoke(config_cmd, ["show", "--no-color"])
    assert empty_res.exit_code == 0
    assert "(empty)" in empty_res.output
    assert "not created yet" in empty_res.output
    assert secret_val not in empty_res.output

    # Set defaults
    set_def = runner.invoke(config_cmd, ["set", "provider", "anthropic", "--no-color"])
    assert set_def.exit_code == 0
    assert "Set [defaults] provider = anthropic" in set_def.output

    set_mod = runner.invoke(config_cmd, ["set", "model", "claude-default", "--json"])
    assert set_mod.exit_code == 0
    env_set = json.loads(set_mod.output)
    assert env_set["ok"] is True
    assert env_set["data"]["section"] == "defaults"
    assert env_set["data"]["key"] == "model"
    assert env_set["data"]["value"] == "claude-default"
    assert env_set["data"]["path"] == str(home / "config.toml")

    # Set persona override
    set_p = runner.invoke(
        config_cmd,
        ["set", "model", "gemini-4-neon", "--persona", "sakjules", "--json"],
    )
    assert set_p.exit_code == 0
    assert json.loads(set_p.output)["data"]["section"] == "persona.sakjules"

    # Get default vs persona override (human & json)
    get_def = runner.invoke(config_cmd, ["get", "model", "--no-color"])
    assert get_def.exit_code == 0
    assert get_def.output.strip() == "claude-default"

    get_p = runner.invoke(config_cmd, ["get", "model", "--persona", "sakjules", "--json"])
    assert get_p.exit_code == 0
    p_data = json.loads(get_p.output)["data"]
    assert p_data == {
        "key": "model",
        "value": "gemini-4-neon",
        "persona": "sakjules",
        "source": "persona.sakjules",
    }

    # Persona inherits provider from defaults
    get_p_prov = runner.invoke(config_cmd, ["get", "provider", "--persona", "sakjules", "--json"])
    assert get_p_prov.exit_code == 0
    assert json.loads(get_p_prov.output)["data"]["source"] == "defaults"

    # Env override shows source="env"
    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.setenv("SAKTHAI_MODEL", "gpt-env")
    get_env = runner.invoke(config_cmd, ["get", "provider", "--json"])
    assert get_env.exit_code == 0
    assert json.loads(get_env.output)["data"] == {
        "key": "provider",
        "value": "openai",
        "persona": None,
        "source": "env",
    }

    # Show all (human & json)
    show_all = runner.invoke(config_cmd, ["show", "--no-color"])
    assert show_all.exit_code == 0
    assert "[persona.sakjules]" in show_all.output
    assert "exists" in show_all.output
    assert secret_val not in show_all.output

    show_all_json = runner.invoke(config_cmd, ["show", "--json"])
    assert show_all_json.exit_code == 0
    show_data = json.loads(show_all_json.output)["data"]
    assert show_data["persona"] is None
    assert show_data["personas"] == {"sakjules": {"model": "gemini-4-neon"}}
    assert show_data["env_overrides"] == {"provider": "openai", "model": "gpt-env"}
    assert secret_val not in show_all_json.output

    # Show persona (human & json)
    show_p = runner.invoke(config_cmd, ["show", "--persona", "sakjules", "--no-color"])
    assert show_p.exit_code == 0
    assert "Sak Configuration (sakjules)" in show_p.output

    show_p_json = runner.invoke(config_cmd, ["show", "--persona", "sakjules", "--json"])
    assert show_p_json.exit_code == 0
    sp_data = json.loads(show_p_json.output)["data"]
    assert sp_data["persona"] == "sakjules"
    assert sp_data["persona_overrides"] == {"model": "gemini-4-neon"}

    # Unset present and absent (human & json)
    unset_ok = runner.invoke(config_cmd, ["unset", "model", "--persona", "sakjules", "--no-color"])
    assert unset_ok.exit_code == 0
    assert "Unset [persona.sakjules] model" in unset_ok.output

    unset_miss = runner.invoke(
        config_cmd, ["unset", "model", "--persona", "sakjules", "--no-color"]
    )
    assert unset_miss.exit_code == 0
    assert "[persona.sakjules] model was not set" in unset_miss.output

    unset_json = runner.invoke(config_cmd, ["unset", "provider", "--json"])
    assert unset_json.exit_code == 0
    assert json.loads(unset_json.output)["data"]["removed"] is True


def test_cli_config_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_home(tmp_path, monkeypatch)
    runner = CliRunner()

    # Get missing key -> exit 1
    res_missing = runner.invoke(config_cmd, ["get", "provider", "--json"])
    assert res_missing.exit_code == 1
    err = json.loads(res_missing.output)
    assert err["ok"] is False
    assert err["error"]["code"] == "KEY_NOT_FOUND"

    # Get secret key -> exit 2
    res_sec_get = runner.invoke(config_cmd, ["get", "api_key", "--json"])
    assert res_sec_get.exit_code == 2
    assert json.loads(res_sec_get.output)["error"]["code"] == "SECRET_KEY_FORBIDDEN"

    # Set secret key -> exit 2
    res_sec_set = runner.invoke(config_cmd, ["set", "hf_token", "abc", "--json"])
    assert res_sec_set.exit_code == 2
    assert json.loads(res_sec_set.output)["error"]["code"] == "INVALID_CONFIG"

    # Set secret-like value -> exit 2
    fake_secret = "sk-" + "b" * 24
    res_sec_val = runner.invoke(config_cmd, ["set", "model", fake_secret, "--json"])
    assert res_sec_val.exit_code == 2
    assert json.loads(res_sec_val.output)["error"]["code"] == "INVALID_CONFIG"

    # Unset invalid key syntax -> exit 2
    res_bad_unset = runner.invoke(config_cmd, ["unset", "123bad", "--json"])
    assert res_bad_unset.exit_code == 2
    assert json.loads(res_bad_unset.output)["error"]["code"] == "INVALID_CONFIG"

    # Invalid persona choice -> exit 2
    res_bad_persona = runner.invoke(config_cmd, ["show", "--persona", "notapersona"])
    assert res_bad_persona.exit_code == 2


@pytest.mark.parametrize(
    "persona",
    ["sakthai", "saksee", "sakjules", "sakking", "saksit", "saktan"],
)
def test_cli_config_all_six_personas_supported(
    persona: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_home(tmp_path, monkeypatch)
    runner = CliRunner()

    res_set = runner.invoke(
        config_cmd, ["set", "provider", "google", "--persona", persona, "--json"]
    )
    assert res_set.exit_code == 0
    assert json.loads(res_set.output)["data"]["section"] == f"persona.{persona}"

    res_get = runner.invoke(config_cmd, ["get", "provider", "--persona", persona, "--json"])
    assert res_get.exit_code == 0
    assert json.loads(res_get.output)["data"]["value"] == "google"
