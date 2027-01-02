"""The helpers behind ``sak memory``: parsing, session mining, rendering and completion."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import click
import pytest

from sakthai.agent import loop
from sakthai.cli import _complete, _memory_render, _memory_sessions, _memory_sync
from sakthai.cli.memory import memory_family
from sakthai.memory.store import Fact, MemoryStore, Observation


def test_parse_fact_file_drops_markers_headings_and_blanks() -> None:
    text = "# Title\n\n- dash\n* star\n+ plus\n12. numbered\n  plain  \n3.14 is pi\nv1. no\n-5 C\n"
    assert _memory_sessions.parse_fact_file(text) == [
        "dash",
        "star",
        "plus",
        "numbered",
        "plain",
        "3.14 is pi",
        "v1. no",
        "-5 C",
    ]


@pytest.mark.parametrize(
    ("reply", "facts"),
    [
        ("None", []),
        ("", []),
        ("# Facts\n- likes tea\n\n* runs Linux\nNONE", ["likes tea", "runs Linux"]),
    ],
)
def test_parse_extracted_facts(reply: str, facts: list[str]) -> None:
    assert _memory_sessions.parse_extracted_facts(reply) == facts


@pytest.mark.parametrize("content", [None, "{not json", "5", "[[1]]"])
def test_load_processed_survives_a_missing_or_damaged_file(
    tmp_path: Path, content: str | None
) -> None:
    state = tmp_path / "state.json"
    if content is not None:
        state.write_text(content, encoding="utf-8")
    assert _memory_sessions.load_processed(state) == set()


def test_mine_sessions_reports_bad_logs_and_keeps_going(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = [tmp_path / name for name in ("a.json", "b.json", "c.json")]
    logs[0].write_text("{broken", encoding="utf-8")
    logs[1].write_text(json.dumps({"task": "boom"}), encoding="utf-8")
    logs[2].write_text(json.dumps({"task": "hi", "result": {"text": "yo"}}), encoding="utf-8")
    seen: list[dict[str, Any]] = []

    def fake_agent(prompt: str, **kwargs: Any) -> types.SimpleNamespace:
        seen.append(kwargs)
        if "User: boom" in prompt:
            raise RuntimeError("model down")
        assert prompt.endswith("User: hi\nAgent: yo")
        return types.SimpleNamespace(text="- likes tea")

    monkeypatch.setattr(loop, "run_agent", fake_agent)
    reports: list[str] = []
    with MemoryStore(":memory:") as store:
        mined, learned = _memory_sessions.mine_sessions(
            logs, store, model=None, report=reports.append
        )
        facts = store.list_facts()
    assert (mined, learned) == (["c.json"], 1)
    assert [(f.value, f.kind, f.tags) for f in facts] == [
        ("likes tea", "consolidated", ["consolidated"])
    ]
    assert [r.split(":")[0] for r in reports] == [
        "Skipping unreadable session log a.json",
        "Error extracting from b.json",
    ]
    assert {k["model"] for k in seen} == {loop.DEFAULT_MODEL}


def test_render_rows_headings(capsys: pytest.CaptureFixture[str]) -> None:
    with MemoryStore(":memory:") as store:
        store.add_fact("tea", key="drink", tags=["a", "b"])
        store.add_observation("likes tea", weight=0.5)
        facts: list[Fact] = store.list_facts()
        obs: list[Observation] = store.top_observations()

    _memory_render.render_rows(facts, obs, empty="nothing", label="Matching ")
    out = capsys.readouterr().out
    assert "# Matching Facts (1)\n" in out
    assert "[note] drink: tea  #a #b" in out
    assert "# Matching Observations (1)\n" in out
    assert "(0.50) likes tea" in out

    _memory_render.render_rows(facts, [], empty="nothing", counts=False)
    assert capsys.readouterr().out.startswith("# Facts\n")
    _memory_render.render_rows([], [], empty="nothing")
    assert capsys.readouterr().out == "nothing\n"


def test_read_snapshot_rejects_other_files(tmp_path: Path) -> None:
    path = tmp_path / "facts.jsonl"
    path.write_text('{"id": 1}', encoding="utf-8")
    with pytest.raises(click.ClickException, match="not a JSON snapshot"):
        _memory_sync.read_snapshot(path)


def test_snapshot_text_round_trips(tmp_path: Path) -> None:
    with MemoryStore(":memory:") as store:
        store.add_fact("ชา")
        snapshot = store.export_to_dict()
    path = tmp_path / "s.json"
    path.write_text(_memory_sync.snapshot_text(snapshot, "json"), encoding="utf-8")
    assert _memory_sync.read_snapshot(path) == snapshot


def test_redact_url_masks_credentials() -> None:
    assert _memory_sync.redact_url(None) is None
    masked = _memory_sync.redact_url("https://beer:" + "hunter2pass@host/repo.git")
    assert masked is not None
    assert "hunter2pass" not in masked


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("sakk", ["sakking"]),
        ("sakking,sakj", ["sakking,sakjules"]),
        ("sakking,sakk", []),
        ("sakking, sakthai,sakj", ["sakking, sakthai,sakjules"]),
        ("sakking,bob", []),
    ],
)
def test_personas_completion_finishes_the_last_name(typed: str, expected: list[str]) -> None:
    param = next(p for p in memory_family.params if p.name == "personas")
    ctx = click.Context(memory_family)
    assert [item.value for item in param.shell_complete(ctx, typed)] == expected


def test_personas_completion_offers_every_unused_name() -> None:
    param = next(p for p in memory_family.params if p.name == "personas")
    ctx = click.Context(memory_family)
    assert len(_complete.complete_persona_list(ctx, param, "")) == 6
    assert len(_complete.complete_persona_list(ctx, param, "saktan,")) == 5
