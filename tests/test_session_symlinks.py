"""Session logs are plain files: no reader follows a symlink out of the folder."""

from __future__ import annotations

import json
import os
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from sakthai.cli import main
from sakthai.cli._complete import complete_session
from sakthai.config import sessions_dir
from sakthai.memory.session_search import read_session_text, search_sessions, session_files
from sakthai.web import api

MARKER = "outside-the-folder"


@pytest.fixture
def linked(tmp_path: Path) -> Path:
    """A real log ``100_real`` beside a link ``200_link`` to a log elsewhere."""
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"timestamp": 200, "task": MARKER}), encoding="utf-8")
    folder = sessions_dir()
    folder.mkdir(parents=True)
    (folder / "100_real.json").write_text(
        json.dumps({"timestamp": 100, "task": "real task"}), encoding="utf-8"
    )
    try:
        (folder / "200_link.json").symlink_to(outside)
    except OSError:
        pytest.skip("this system cannot create symlinks")
    return outside


def test_session_files_and_search_skip_links(linked: Path) -> None:
    assert [path.stem for path in session_files(sessions_dir())] == ["100_real"]
    assert search_sessions(MARKER) == []
    assert [match.session_id for match in search_sessions("real")] == ["100_real"]


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="no O_NOFOLLOW on this system")
def test_a_file_swapped_for_a_link_after_listing_is_not_read(linked: Path) -> None:
    assert json.loads(read_session_text(sessions_dir() / "100_real.json"))["task"] == "real task"
    with pytest.raises(OSError):
        read_session_text(sessions_dir() / "200_link.json")


def test_sessions_list_skips_links(linked: Path) -> None:
    result = CliRunner().invoke(main, ["sessions", "list", "--json"])
    assert result.exit_code == 0
    assert "100_real" in result.stdout
    assert MARKER not in result.stdout


def test_sessions_show_refuses_a_link(linked: Path) -> None:
    result = CliRunner().invoke(main, ["sessions", "show", "200_link", "--json"])
    assert result.exit_code == 2
    assert "symlink" in json.loads(result.stdout)["error"]["message"]
    assert MARKER not in result.stdout


def test_consolidate_sessions_never_sends_a_link_to_the_model(
    linked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (sessions_dir() / "100_real.json").unlink()

    def no_model_call(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the link was read")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", no_model_call)
    result = CliRunner().invoke(main, ["memory", "consolidate-sessions", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["status"] == "no_logs"


def test_web_api_serves_neither_a_link_nor_its_transcript(linked: Path) -> None:
    payload = api.sessions_payload(session_id="200_link")
    assert [session["id"] for session in payload["sessions"]] == ["100_real"]
    assert payload["detail"] is None
    assert MARKER not in json.dumps(payload)


def test_completion_does_not_offer_links(linked: Path) -> None:
    ctx = click.Context(click.Command("show"))
    assert complete_session(ctx, click.Argument(["session_id"]), "") == ["100_real"]


def test_sessions_clean_removes_the_link_and_keeps_its_target(linked: Path) -> None:
    result = CliRunner().invoke(main, ["sessions", "clean", "--older-than", "1d", "--yes"])
    assert result.exit_code == 0, result.output
    assert not (sessions_dir() / "200_link.json").is_symlink()
    assert linked.exists()
