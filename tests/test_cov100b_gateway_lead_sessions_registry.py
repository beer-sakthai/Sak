"""Branch-closing tests for ``mcp/registry.py``, ``cli/lead.py`` and ``cli/sessions.py``.

Covers registry pagination that exhausts its page budget, unparseable entries,
an unreadable or non-object cache, lead listings with and without filters or
queries and failed status updates, and session rendering and cleanup branches
for missing timestamps, unknown content blocks, confirmation and unlink failures.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.mcp.registry as registry
from sakthai.cli import lead as cli_lead
from sakthai.cli import main
from sakthai.config import sessions_dir

# --- registry ----------------------------------------------------------------


def test_iter_servers_warns_when_page_budget_is_exhausted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(registry, "MAX_PAGES", 2)
    counter = {"n": 0}

    def endless(url: str, params: dict[str, Any]) -> dict[str, Any]:
        counter["n"] += 1
        return {"servers": [], "metadata": {"nextCursor": f"c{counter['n']}"}}

    with caplog.at_level("WARNING"):
        list(registry.iter_servers(base_url="https://reg.example", fetcher=endless))

    assert counter["n"] == 2
    assert any("paginated past 2 pages" in r.getMessage() for r in caplog.records)


def test_iter_servers_skips_entries_that_do_not_parse() -> None:
    def one_page(url: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"servers": [{"not": "a server"}]}

    assert list(registry.iter_servers(base_url="https://reg.example", fetcher=one_page)) == []


def test_read_cache_returns_empty_when_file_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache.jsonl"
    cache.write_text("{}", encoding="utf-8")

    def boom(self: Path, *_a: object, **_kw: object) -> str:
        raise OSError("io failure")

    monkeypatch.setattr(Path, "read_text", boom)

    assert registry.read_cache(cache) == []


def test_read_cache_ignores_non_object_lines(tmp_path: Path) -> None:
    cache = tmp_path / "cache.jsonl"
    cache.write_text("[1, 2]\n\n", encoding="utf-8")

    assert registry.read_cache(cache) == []


# --- lead CLI ----------------------------------------------------------------


def test_lead_list_reports_empty_status_filter() -> None:
    result = CliRunner().invoke(main, ["lead", "list", "--status", "won"])

    assert result.exit_code == 0
    assert "No leads found with status WON." in result.output


def test_lead_list_renders_lead_without_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli_lead,
        "list_leads",
        lambda **_kw: [{"id": 7, "status": "NEW", "name": "Acme", "query": ""}],
    )

    result = CliRunner().invoke(main, ["lead", "list"])

    assert "[#7] [NEW] Acme" in result.output
    assert "query:" not in result.output


def test_lead_update_reports_failure_when_store_rejects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_lead, "get_lead_by_id", lambda *_a, **_kw: {"status": "NEW"})
    monkeypatch.setattr(cli_lead, "update_lead_status", lambda *_a, **_kw: False)

    result = CliRunner().invoke(main, ["lead", "update", "3", "--status", "won"])

    assert result.exit_code != 0
    assert "Failed to update lead #3." in result.output


# --- sessions CLI -------------------------------------------------------------


def _write_session(name: str, payload: dict[str, Any]) -> None:
    d = sessions_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")


def _write_old_session(name: str, days_old: int) -> str:
    """Write a session whose filename carries an epoch prefix older than ``days_old``."""
    stem = f"{int(time.time() - days_old * 86400)}_{name}"
    _write_session(stem, {"task": "old"})
    return stem


def test_sessions_list_shows_blank_date_without_timestamp() -> None:
    _write_session("no-ts", {"task": "untimed"})

    result = CliRunner().invoke(main, ["sessions", "list"])

    assert result.exit_code == 0
    assert "untimed" in result.output


def test_sessions_show_skips_unknown_content_blocks() -> None:
    _write_session(
        "blocks",
        {
            "timestamp": time.time(),
            "task": "t",
            "result": {"text": "done"},
            "messages": [{"role": "user", "content": [{"type": "image", "source": "x"}]}],
        },
    )

    result = CliRunner().invoke(main, ["sessions", "show", "blocks"])

    assert result.exit_code == 0
    assert "=== USER ===" in result.output


def test_sessions_clean_proceeds_when_user_confirms() -> None:
    stem = _write_old_session("old-confirm", 3)

    result = CliRunner().invoke(main, ["sessions", "clean", "--older-than", "1d"], input="y\n")

    assert result.exit_code == 0
    assert not (sessions_dir() / f"{stem}.json").exists()


def test_sessions_clean_reports_failed_deletions(monkeypatch: pytest.MonkeyPatch) -> None:
    _write_old_session("stuck", 3)

    def refuse(self: Path, *_a: object, **_kw: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", refuse)

    result = CliRunner().invoke(main, ["sessions", "clean", "--older-than", "1d", "--yes"])

    assert "Failed to delete" in result.output and "stuck.json" in result.output


def test_sessions_clean_warns_on_failed_deletion_in_json_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_old_session("stuck-json", 3)

    def refuse(self: Path, *_a: object, **_kw: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", refuse)

    result = CliRunner().invoke(
        main, ["sessions", "clean", "--older-than", "1d", "--yes", "--json"]
    )

    assert result.exit_code == 0
    assert '"failed": 1' in result.output


def test_sessions_clean_stays_silent_on_failed_deletion_when_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_old_session("stuck-quiet", 3)

    def refuse(self: Path, *_a: object, **_kw: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", refuse)

    result = CliRunner().invoke(
        main, ["sessions", "clean", "--older-than", "1d", "--yes", "--quiet"]
    )

    assert result.exit_code == 0
    assert "Failed to delete" not in result.output
