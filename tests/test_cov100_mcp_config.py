"""Branch-closing tests for ``mcp/servers.py`` and ``config.py``.

Extension and persona directories are redirected with ``SAKTHAI_HOME`` and
``GEMINI_HOME`` so the tests never read the developer's real configuration.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sakthai import config
from sakthai.mcp.servers import (
    PERSONA_DEFAULT_MCP_SERVERS,
    load_server_specs,
    parse_mcp_servers,
)


def _write_manifest(path: Path, servers: dict[str, dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


@pytest.fixture
def homes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    sak = tmp_path / "sakthai_home"
    gem = tmp_path / "gemini_home"
    monkeypatch.setenv("SAKTHAI_HOME", str(sak))
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    monkeypatch.delenv("SAKTHAI_MCP_CONFIG", raising=False)
    monkeypatch.delenv("SAKTHAI_PERSONA", raising=False)
    monkeypatch.delenv("SAKTHAI_ENABLE_BUILTIN_MCP", raising=False)
    return {"sak": sak, "gem": gem}


# --- PERSONA_DEFAULT_MCP_SERVERS mapping facade -----------------------------


def test_default_persona_mapping_facade_delegates_to_current_defaults() -> None:
    assert "sakthai" in PERSONA_DEFAULT_MCP_SERVERS
    assert PERSONA_DEFAULT_MCP_SERVERS.get("nope", "fallback") == "fallback"
    assert "sakthai" in list(PERSONA_DEFAULT_MCP_SERVERS.keys())
    assert all(isinstance(v, tuple) for v in PERSONA_DEFAULT_MCP_SERVERS.values())
    assert (
        dict(PERSONA_DEFAULT_MCP_SERVERS.items())["sakthai"]
        == PERSONA_DEFAULT_MCP_SERVERS["sakthai"]
    )


# --- parse_mcp_servers ------------------------------------------------------


def test_parse_mcp_servers_skips_mapping_entries_without_command_or_url() -> None:
    data = {"mcpServers": {"empty": {}, "good": {"command": "node", "args": ["s.js"]}}}

    specs = parse_mcp_servers(data)

    assert [s.name for s in specs] == ["good"]


def test_parse_mcp_servers_skips_list_entries_without_command_or_url() -> None:
    data = {
        "servers": [
            {"name": "bare"},
            "not-a-dict",
            {"name": "good", "url": "http://127.0.0.1:9/sse", "transport": "sse"},
        ]
    }

    specs = parse_mcp_servers(data)

    assert [s.name for s in specs] == ["good"]


def test_parse_mcp_servers_accepts_dict_format_servers_block() -> None:
    data = {"servers": {"alpha": {"command": "uvx", "args": ["a"]}, "junk": "x", "bare": {}}}

    specs = parse_mcp_servers(data)

    assert [s.name for s in specs] == ["alpha"]


# --- load_server_specs: extension manifests --------------------------------


def test_load_server_specs_reads_gemini_extension_manifests(homes: dict[str, Path]) -> None:
    _write_manifest(
        homes["gem"] / "extensions" / "gx" / "gemini-extension.json",
        {"gem-srv": {"command": "gem"}},
    )

    names = [s.name for s in load_server_specs()]

    assert "gem-srv" in names


def test_load_server_specs_reads_sakthai_extension_manifests(homes: dict[str, Path]) -> None:
    _write_manifest(
        homes["sak"] / "extensions" / "sx" / "gemini-extension.json",
        {"ext-srv": {"command": "ext"}},
    )

    names = [s.name for s in load_server_specs()]

    assert "ext-srv" in names


def test_load_server_specs_reads_persona_extensions_for_known_persona(
    homes: dict[str, Path],
) -> None:
    _write_manifest(
        homes["sak"] / "sakthai" / "extensions" / "px" / "gemini-extension.json",
        {"persona-srv": {"command": "p"}},
    )

    names = [s.name for s in load_server_specs("sakthai")]

    assert "persona-srv" in names


def test_load_server_specs_ignores_persona_extensions_for_unknown_persona(
    homes: dict[str, Path],
) -> None:
    _write_manifest(
        homes["sak"] / "nope" / "extensions" / "px" / "gemini-extension.json",
        {"persona-srv": {"command": "p"}},
    )

    names = [s.name for s in load_server_specs("nope")]

    assert "persona-srv" not in names


def test_persona_config_override_wins_over_shared_config(
    homes: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = homes["sak"] / "mcp.json"
    _write_manifest(shared, {"dup": {"command": "shared"}})
    override = tmp_path / "override.json"
    _write_manifest(override, {"dup": {"command": "override"}})
    monkeypatch.setenv("SAKTHAI_MCP_CONFIG", str(override))

    specs = {s.name: s for s in load_server_specs()}

    assert specs["dup"].command == "override"


# --- config._find_repo_root -------------------------------------------------


def test_find_repo_root_prefers_directory_with_pyproject_and_personas(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    (root / "personas").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    start = root / "sub" / "deep"
    start.mkdir(parents=True)

    assert config._find_repo_root(start) == root


def test_find_repo_root_falls_back_to_pyproject_without_personas(tmp_path: Path) -> None:
    root = tmp_path / "pp"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    start = root / "x" / "y"
    start.mkdir(parents=True)

    assert config._find_repo_root(start) == root


def test_find_repo_root_returns_start_when_no_marker_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = tmp_path / "bare" / "dir"
    start.mkdir(parents=True)
    monkeypatch.setattr(Path, "is_file", lambda self: False)

    assert config._find_repo_root(start) == start


# --- config persona path guards --------------------------------------------


def test_persona_extensions_dir_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_extensions_dir("not-a-persona")


def test_persona_extensions_registry_path_rejects_unknown_persona() -> None:
    with pytest.raises(ValueError, match="Unknown persona"):
        config.persona_extensions_registry_path("not-a-persona")


# --- config._skills_report --------------------------------------------------


def test_skills_report_handles_missing_skills_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "SKILLS_DIR", tmp_path / "absent")

    report = config._skills_report()

    assert report == {"dir_exists": False, "skill_count": 0}
