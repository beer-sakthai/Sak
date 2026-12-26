"""Branch-closing tests for ``agent/tools.py``.

Covers corrupt graph-token caches, optional calendar fields, family recall and
search with only one of facts or observations, conflict resolution for other
personas' facts, the portfolio cache scan, the URL SSRF guard and the tool
description override loader.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sakthai.agent import tools
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore(":memory:")


# --- graph token cache -------------------------------------------------------


def test_graph_cached_refresh_token_ignores_corrupt_cache_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    (tmp_path / tools._GRAPH_TOKEN_CACHE_NAME).write_text("{not json", encoding="utf-8")

    assert tools._graph_cached_refresh_token() is None


# --- calendar event ----------------------------------------------------------


@pytest.mark.parametrize("location", [None, "   "])
def test_calendar_event_omits_blank_location(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore, location: object
) -> None:
    sent: dict[str, Any] = {}

    def fake_request(method: str, path: str, *, json_body: dict[str, Any] | None = None) -> Any:
        sent["body"] = json_body
        return {}

    monkeypatch.setattr(tools, "_graph_request", fake_request)
    args = {"subject": "Sync", "start": "2026-01-01T10:00", "end": "2026-01-01T11:00"}
    if location is not None:
        args["location"] = location

    tools._create_calendar_event(args, store)

    assert "location" not in sent["body"]


def test_calendar_event_includes_location_and_reports_link(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    sent: dict[str, Any] = {}

    def fake_request(method: str, path: str, *, json_body: dict[str, Any] | None = None) -> Any:
        sent["body"] = json_body
        return {"webLink": "https://outlook.example/evt"}

    monkeypatch.setattr(tools, "_graph_request", fake_request)
    args = {
        "subject": "Sync",
        "start": "2026-01-01T10:00",
        "end": "2026-01-01T11:00",
        "location": "Room 1",
    }

    result = tools._create_calendar_event(args, store)

    assert sent["body"]["location"] == {"displayName": "Room 1"}
    assert "https://outlook.example/evt" in result


# --- family recall / search with one side empty -----------------------------


class _FakeFamilyView:
    facts: list[Any] = []
    observations: list[Any] = []
    search_result: tuple[list[Any], list[Any]] = ([], [])

    def __init__(self, personas: Any = None) -> None:
        self.personas = personas

    def __enter__(self) -> _FakeFamilyView:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def list_facts(self, limit: int = 100, max_age_seconds: int | None = None) -> list[Any]:
        return list(self.facts)

    def top_observations(self, limit: int = 100, **_: Any) -> list[Any]:
        return list(self.observations)

    def search(self, query: str, limit: int = 50) -> tuple[list[Any], list[Any]]:
        return self.search_result


def _shared_fact(fact_id: int, key: str | None) -> Any:
    return SimpleNamespace(
        persona="sakthai",
        fact=SimpleNamespace(id=fact_id, kind="note", key=key, value=f"value {fact_id}"),
    )


def _shared_obs(obs_id: int) -> Any:
    return SimpleNamespace(
        persona="saksee",
        observation=SimpleNamespace(id=obs_id, weight=0.5, summary=f"obs {obs_id}"),
    )


@pytest.fixture
def fake_family(monkeypatch: pytest.MonkeyPatch) -> type[_FakeFamilyView]:
    import sakthai.memory.merged as merged

    class View(_FakeFamilyView):
        facts: list[Any] = []
        observations: list[Any] = []
        search_result: tuple[list[Any], list[Any]] = ([], [])

    monkeypatch.setattr(merged, "FamilyMemoryView", View)
    return View


def test_family_recall_renders_facts_without_observations(
    fake_family: type[_FakeFamilyView], store: MemoryStore
) -> None:
    fake_family.facts = [_shared_fact(1, "lang"), _shared_fact(2, None)]
    fake_family.observations = []

    out = tools._family_recall({}, store)

    assert "Family Facts (2):" in out
    assert "[sakthai] [note] lang: value 1" in out
    assert "Family Observations" not in out


def test_family_recall_renders_observations_without_facts(
    fake_family: type[_FakeFamilyView], store: MemoryStore
) -> None:
    fake_family.facts = []
    fake_family.observations = [_shared_obs(7)]

    out = tools._family_recall({}, store)

    assert "Family Observations (1):" in out
    assert "(0.50) obs 7" in out
    assert "Family Facts" not in out


def test_family_search_renders_observations_without_facts(
    fake_family: type[_FakeFamilyView], store: MemoryStore
) -> None:
    fake_family.search_result = ([], [_shared_obs(9)])

    out = tools._family_search({"query": "obs"}, store)

    assert "Matching Family Observations (1):" in out
    assert "Matching Family Facts" not in out


# --- conflict resolution -----------------------------------------------------


def test_resolve_conflict_only_clears_facts_tagged_for_target(store: MemoryStore) -> None:
    store.add_fact("other persona clash", kind="note", tags=["conflict", "saktan"])
    store.add_fact("target clash", kind="note", tags=["conflict", "saksee"])

    tools._resolve_family_conflict(
        {"resolution_note": "settled", "target_persona": "saksee"}, store
    )

    resolved = [f for f in store.search_by_tag("conflict-resolved") if "target clash" in f.value]
    assert [f.value for f in resolved] == ["target clash [RESOLVED by SakThai: settled]"]
    untouched = [f for f in store.search_by_tag("conflict") if "conflict-resolved" not in f.tags]
    assert [f.value for f in untouched] == ["other persona clash"]


# --- portfolio cache scan ----------------------------------------------------


def test_portfolio_cache_scan_skips_other_owners_entries(store: MemoryStore) -> None:
    entries = [
        {"source": "huggingface_hub", "owner": owner, "cached_at": time.time()}
        for owner in ("Nanthasit", "ZedOwner")
    ]
    for entry in entries:
        store.add_fact(json.dumps(entry), kind="hf_portfolio_cache")

    out = tools._hf_portfolio_summary({}, store)

    assert json.loads(out) == entries[0]


# --- URL SSRF guard ----------------------------------------------------------


def test_read_url_blocks_loopback_when_no_persona_config(store: MemoryStore) -> None:
    fake_store = SimpleNamespace(persona="persona-without-config")

    with pytest.raises(PermissionError, match="Private/loopback"):
        tools._read_url_content({"url": "http://localhost/admin"}, fake_store)  # type: ignore[arg-type]


def test_read_url_reports_unresolvable_public_host(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    def fail_resolve(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", fail_resolve)

    with pytest.raises(PermissionError, match="Unable to safely resolve"):
        tools._read_url_content({"url": "http://8.8.8.8/page"}, store)


# --- tool description overrides ---------------------------------------------


def test_tool_overrides_apply_only_present_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.config as config

    overrides = tmp_path / "tool_descriptions.json"
    overrides.write_text(
        json.dumps(
            {
                "alpha": {},
                "beta": {"description": "new beta"},
                "gamma": {"input_schema": {"type": "object", "properties": {}}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "tool_descriptions_path", lambda: overrides)
    fake_tools = [
        Tool("alpha", "old alpha", {"type": "object"}, lambda _a, _s: ""),
        Tool("beta", "old beta", {"type": "object"}, lambda _a, _s: ""),
        Tool("gamma", "old gamma", {"type": "object"}, lambda _a, _s: ""),
    ]
    monkeypatch.setattr(tools, "BUILTIN_TOOLS", fake_tools)

    tools._load_tool_overrides()

    alpha, beta, gamma = fake_tools
    assert (alpha.description, alpha.input_schema) == ("old alpha", {"type": "object"})
    assert beta.description == "new beta"
    assert gamma.input_schema == {"type": "object", "properties": {}}


def test_web_fetch_resilient_degraded_without_primary_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent import scraping

    store = MemoryStore(tmp_path / "memory.db")
    monkeypatch.setattr(
        scraping._DEFAULT_FETCHER,
        "fetch",
        lambda **_kw: {
            "degraded": True,
            "status": 503,
            "domain_state": "OPEN",
            "note": "Circuit breaker is OPEN.",
        },
    )
    tool = tools.tool_by_name("web_fetch_resilient")
    assert tool is not None
    out, is_error = tool.safe_call({"url": "https://example.com/down"}, store)
    assert is_error
    assert "status 503, circuit OPEN" in out
    assert "Circuit breaker is OPEN." in out


# --- SEC-02: delegation hardening -------------------------------------------


def test_delegate_to_persona_clamps_iterations_and_gates_allow_mcp(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """SEC-02: delegation clamps max_iterations to 1..12 and gates allow_mcp via env."""
    captured: list[dict[str, Any]] = []

    def _fake_run(**kwargs: Any) -> Any:
        captured.append(kwargs)
        return SimpleNamespace(text="ok", iterations=1, usage={"total_tokens": 10})

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", _fake_run)
    monkeypatch.delenv("SAKTHAI_DELEGATE_ALLOW_MCP", raising=False)

    tools._delegate_to_persona(
        {"persona": "sakjules", "task": "audit", "allow_mcp": True, "max_iterations": 999},
        store,
    )
    assert captured[-1]["max_iterations"] == 12
    assert captured[-1]["allow_mcp"] is False

    tools._delegate_to_persona(
        {"persona": "sakjules", "task": "audit", "max_iterations": 0},
        store,
    )
    assert captured[-1]["max_iterations"] == 1

    tools._delegate_to_persona(
        {"persona": "sakjules", "task": "audit", "max_iterations": True},
        store,
    )
    assert captured[-1]["max_iterations"] is None

    tools._delegate_to_persona(
        {"persona": "sakjules", "task": "audit", "max_iterations": "not-an-int"},
        store,
    )
    assert captured[-1]["max_iterations"] is None

    monkeypatch.setenv("SAKTHAI_DELEGATE_ALLOW_MCP", "yes")
    tools._delegate_to_persona(
        {"persona": "sakjules", "task": "audit", "allow_mcp": True, "max_iterations": 5},
        store,
    )
    assert captured[-1]["max_iterations"] == 5
    assert captured[-1]["allow_mcp"] is True


def test_decompose_and_dispatch_clamps_iterations_and_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """SEC-02: decompose_and_dispatch clamps stage max_iterations and redacts child secrets."""
    captured: list[dict[str, Any]] = []
    leaked_secret = "sk-ant-api03-SuperSecretTokenValue1234567890"

    def _fake_run(**kwargs: Any) -> Any:
        captured.append(kwargs)
        return SimpleNamespace(
            text=f"Completed with token {leaked_secret}",
            iterations=1,
            usage={"total_tokens": 20},
        )

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", _fake_run)

    raw = tools._decompose_and_dispatch(
        {
            "goal": "Ship feature",
            "stages": [
                {"stage": 1, "persona": "sakjules", "task": "run checks", "max_iterations": 500}
            ],
        },
        store,
    )
    payload = json.loads(raw)
    assert captured[0]["max_iterations"] == 12
    assert leaked_secret not in payload["dispatched_stages"][0]["result_summary"]

    fact = store.get_fact_by_key("delegation", "stage:1:sakjules")
    assert fact is not None
    assert leaked_secret not in fact.value

    obs = store.top_observations(limit=5)
    assert any("Delegation Result Stage 1 (sakjules):" in o.summary for o in obs)
    assert all(leaked_secret not in o.summary for o in obs)


# --- SEC-14: _generate_model_card_assets traversal & SVG escaping -----------


@pytest.mark.parametrize("bad_model_id", ["..", "../escape", "org/../escape", r"..\escape"])
def test_generate_model_card_assets_rejects_dotdot_model_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore, bad_model_id: str
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    with pytest.raises(ValueError, match="Invalid model_id"):
        tools._generate_model_card_assets({"model_id": bad_model_id}, store)


def test_generate_model_card_assets_rejects_symlink_escape_and_root_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    assets_root = tmp_path / "assets"
    assets_root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    (assets_root / "escape_link").symlink_to(outside)
    with pytest.raises(ValueError, match="Invalid model_id"):
        tools._generate_model_card_assets({"model_id": "escape_link"}, store)

    (assets_root / "self_link").symlink_to(assets_root)
    with pytest.raises(ValueError, match="Invalid model_id"):
        tools._generate_model_card_assets({"model_id": "self_link"}, store)


def test_generate_model_card_assets_escapes_svg_and_sanitizes_slug(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    raw = tools._generate_model_card_assets(
        {
            "model_id": "<script>x</script>",
            "task_type": 'text & "gen" <img/>',
        },
        store,
    )
    payload = json.loads(raw)
    banner_path = Path(payload["banner_svg_path"])
    assert banner_path.resolve().is_relative_to((tmp_path / "assets").resolve())
    svg = banner_path.read_text(encoding="utf-8")
    assert "<script>" not in svg
    assert "<img/>" not in svg
    assert "&lt;script&gt;x&lt;/script&gt;" in svg
    assert "text &amp; &quot;gen&quot; &lt;img/&gt;" in svg

    # Dots-only slug falls back cleanly to "model" inside assets root.
    fallback = json.loads(tools._generate_model_card_assets({"model_id": "..."}, store))
    assert Path(fallback["banner_svg_path"]).parent == (tmp_path / "assets" / "model").resolve()


# --- SEC-26: tool delegation passes untrusted_task & caller_store -----------


def test_delegation_tools_pass_untrusted_task_and_caller_store(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    captured: list[dict[str, Any]] = []

    def _fake_run(**kwargs: Any) -> Any:
        captured.append(kwargs)
        return SimpleNamespace(text="ok", iterations=1, usage={"total_tokens": 5})

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", _fake_run)

    tools._delegate_to_persona({"persona": "sakjules", "task": "audit"}, store)
    assert captured[-1]["untrusted_task"] is True
    assert captured[-1]["caller_store"] is store

    tools._decompose_and_dispatch(
        {
            "goal": "Ship",
            "stages": [{"stage": 1, "persona": "sakjules", "task": "check"}],
        },
        store,
    )
    assert captured[-1]["untrusted_task"] is True
    assert captured[-1]["caller_store"] is store


# --- SEC-44: build_file_diff_preview jail, byte cap, and secret redaction ---


def test_build_file_diff_preview_jails_paths_caps_bytes_and_redacts_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    monkeypatch.chdir(allowed_dir)
    monkeypatch.delenv("SAKTHAI_WRITE_ALLOW", raising=False)

    # Outside write root must be rejected without reading.
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")
    assert tools.build_file_diff_preview(
        "write_file", {"path": str(outside_file), "content": "x"}
    ) == ("", 0, 0)
    assert tools.build_file_diff_preview(
        "edit_file", {"path": str(outside_file), "old_text": "TOP", "new_text": "BOT"}
    ) == ("", 0, 0)

    # Sensitive target inside write root must be rejected without reading.
    env_file = allowed_dir / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-ant-api03-SuperSecretTokenValue1234567890\n")
    assert tools.build_file_diff_preview("write_file", {"path": str(env_file), "content": "x"}) == (
        "",
        0,
        0,
    )

    # Non-existent file rejected for edit_file (must_exist=True), allowed for write_file.
    missing = allowed_dir / "new.txt"
    assert tools.build_file_diff_preview(
        "edit_file", {"path": str(missing), "old_text": "a", "new_text": "b"}
    ) == ("", 0, 0)
    diff_new, added_new, removed_new = tools.build_file_diff_preview(
        "write_file", {"path": str(missing), "content": "hello\n"}
    )
    assert "+hello" in diff_new
    assert added_new == 1
    assert removed_new == 0

    # Secret redaction in write_file and edit_file diffs.
    secret = "sk-ant-api03-SuperSecretTokenValue1234567890"
    normal = allowed_dir / "config.txt"
    normal.write_text(f"token={secret}\n", encoding="utf-8")
    diff_w, _, _ = tools.build_file_diff_preview(
        "write_file", {"path": str(normal), "content": f"new={secret}\n"}
    )
    assert secret not in diff_w
    assert "[REDACTED]" in diff_w

    diff_e, _, _ = tools.build_file_diff_preview(
        "edit_file", {"path": str(normal), "old_text": "token=", "new_text": "api="}
    )
    assert secret not in diff_e
    assert "[REDACTED]" in diff_e

    # Invalid edit_file text arguments on an existing file return empty preview.
    assert tools.build_file_diff_preview(
        "edit_file", {"path": str(normal), "old_text": "", "new_text": "api="}
    ) == ("", 0, 0)
    assert tools.build_file_diff_preview(
        "edit_file", {"path": str(normal), "old_text": "token=", "new_text": 123}
    ) == ("", 0, 0)

    # Oversized file (> 256 KB) skips diff preview instead of reading unbounded bytes.
    big = allowed_dir / "big.txt"
    big.write_bytes(b"a" * (tools._DIFF_PREVIEW_MAX_BYTES + 10))
    skipped_msg, a_big, r_big = tools.build_file_diff_preview(
        "write_file", {"path": str(big), "content": "small"}
    )
    assert "diff preview skipped" in skipped_msg
    assert "256 KB" in skipped_msg
    assert (a_big, r_big) == (0, 0)

    # OSError while opening the validated file fails closed with ("", 0, 0).
    def _boom_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise OSError("unreadable")

    monkeypatch.setattr(Path, "open", _boom_open)
    assert tools.build_file_diff_preview(
        "write_file", {"path": str(normal), "content": "fresh"}
    ) == ("", 0, 0)
