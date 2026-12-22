"""Comprehensive tests for Quota Sentinel, adaptive rate limiting, and model cascading."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from click.testing import CliRunner

from sakthai.agent.providers.gemini_provider import (
    call_gemini,
    call_gemini_decision,
    call_gemini_interaction,
)
from sakthai.agent.quota import (
    QuotaSentinel,
    QuotaSentinelStore,
    format_time_remaining,
    get_model_quota_spec,
    get_pacific_date_str,
    reset_quota_sentinel,
    seconds_until_pacific_midnight,
)
from sakthai.cli import main


@pytest.fixture(autouse=True)
def clean_quota_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate quota sentinel store and reset singletons."""
    test_db = tmp_path / "test_quota.db"
    monkeypatch.setenv("SAKTHAI_QUOTA_DB", str(test_db))
    monkeypatch.setenv("SAKTHAI_QUOTA_SENTINEL", "1")
    reset_quota_sentinel()
    yield
    reset_quota_sentinel()


# --- Pacific Time Helpers ---


def test_pacific_date_str() -> None:
    dt = datetime(2026, 11, 22, 5, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert get_pacific_date_str(dt) == "2026-11-22"

    dt_utc = datetime(2026, 11, 22, 7, 30, tzinfo=ZoneInfo("UTC"))  # 23:30 prev day PST
    assert get_pacific_date_str(dt_utc) == "2026-11-21"


def test_seconds_until_pacific_midnight() -> None:
    dt = datetime(2026, 11, 22, 23, 0, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    sec = seconds_until_pacific_midnight(dt)
    assert sec == 3600.0

    rem_human = format_time_remaining(sec)
    assert rem_human == "1h 00m"


# --- Baseline Specs & Overrides ---


def test_model_quota_spec_defaults() -> None:
    spec = get_model_quota_spec("gemini-4-hydrogen")
    assert spec.rpd_limit == 20
    assert spec.rpm_limit == 5
    assert spec.fallback_model == "gemini-3.5-flash-lite"

    spec_lite = get_model_quota_spec("models/gemini-3.5-flash-lite")
    assert spec_lite.rpd_limit == 500
    assert spec_lite.rpm_limit == 15

    spec_decision = get_model_quota_spec("gemini-decision-1")
    assert spec_decision.rpd_limit == 10_000
    assert spec_decision.rpm_limit == 200

    spec_unknown = get_model_quota_spec("custom-model-x")
    assert spec_unknown.rpd_limit == 20
    assert spec_unknown.category == "Custom / Unknown"


def test_model_quota_spec_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_QUOTA_RPD_GEMINI_4_HYDROGEN", "100")
    monkeypatch.setenv("GEMINI_QUOTA_RPM_GEMINI_4_HYDROGEN", "25")
    spec = get_model_quota_spec("gemini-4-hydrogen")
    assert spec.rpd_limit == 100
    assert spec.rpm_limit == 25


# --- QuotaSentinelStore SQLite & Sliding Window ---


def test_quota_sentinel_store_recording(tmp_path: Path) -> None:
    db_path = tmp_path / "quota.db"
    store = QuotaSentinelStore(db_path=db_path)

    now = 1000.0
    store.record_request(
        "gemini-4-hydrogen",
        input_tokens=100,
        output_tokens=50,
        timestamp=now,
        date_str="2026-11-22",
    )
    store.record_request(
        "gemini-4-hydrogen",
        input_tokens=200,
        output_tokens=100,
        timestamp=now + 10.0,
        date_str="2026-11-22",
    )

    daily = store.get_daily_usage(model="gemini-4-hydrogen", date_str="2026-11-22")
    assert daily["gemini-4-hydrogen"]["request_count"] == 2
    assert daily["gemini-4-hydrogen"]["input_tokens"] == 300
    assert daily["gemini-4-hydrogen"]["output_tokens"] == 150

    rpm, tpm = store.get_sliding_window_usage("gemini-4-hydrogen", now=now + 15.0)
    assert rpm == 2
    assert tpm == 450

    # Pruned after 60 seconds
    rpm_later, tpm_later = store.get_sliding_window_usage("gemini-4-hydrogen", now=now + 65.0)
    assert rpm_later == 1
    assert tpm_later == 300


# --- QuotaSentinel Cascading & Throttling ---


def test_sentinel_cascades_on_rpd_exhaustion(tmp_path: Path) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "cascading.db")
    sentinel = QuotaSentinel(store=store)

    # gemini-4-hydrogen default limit is 20
    for _ in range(20):
        sentinel.postflight("gemini-4-hydrogen", input_tokens=10, output_tokens=10)

    # Calling gemini-4-hydrogen now should cascade to gemini-3.5-flash-lite
    target_model, wait_sec = sentinel.preflight("gemini-4-hydrogen")
    assert target_model == "gemini-3.5-flash-lite"
    assert wait_sec == 0.0


def test_sentinel_sliding_window_rpm_backoff(tmp_path: Path) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "rpm.db")
    sentinel = QuotaSentinel(store=store)

    base_time = 1000.0
    # gemini-4-hydrogen rpm limit is 5
    for i in range(5):
        store.record_request("gemini-4-hydrogen", timestamp=base_time + (i * 2))

    # Preflight at base_time + 10s: rpm cap hit (5 requests). Oldest was at base_time.
    # Expected wait: 60 - (1010 - 1000) + 0.1 = 50.1 seconds
    target_model, wait_sec = sentinel.preflight("gemini-4-hydrogen", now=base_time + 10.0)
    assert target_model == "gemini-4-hydrogen"
    assert pytest.approx(wait_sec, 0.2) == 50.1


def test_sentinel_bypassed_when_disabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SAKTHAI_QUOTA_SENTINEL", "0")
    store = QuotaSentinelStore(db_path=tmp_path / "disabled.db")
    sentinel = QuotaSentinel(store=store)

    for _ in range(25):
        store.record_request("gemini-4-hydrogen")

    target_model, wait_sec = sentinel.preflight("gemini-4-hydrogen")
    assert target_model == "gemini-4-hydrogen"
    assert wait_sec == 0.0


# --- Provider Integration Tests ---


def test_call_gemini_quota_sentinel_hook(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "provider.db")
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setattr("sakthai.agent.quota.sentinel._sentinel_instance", sentinel)

    mock_client = MagicMock()
    mock_candidate = MagicMock()
    mock_candidate.finish_reason = "STOP"
    mock_candidate.content.parts = [MagicMock(text="Hello world", function_calls=None)]
    mock_response = MagicMock(candidates=[mock_candidate], usage_metadata=None)
    mock_client.models.generate_content.return_value = mock_response

    resp = call_gemini(
        client=mock_client,
        model="gemini-4-hydrogen",
        system="You are helpful.",
        tools=(),
        messages=[{"role": "user", "content": "hi"}],
        iteration=0,
    )

    assert resp.content[0].text == "Hello world"
    daily = store.get_daily_usage(model="gemini-4-hydrogen")
    assert daily["gemini-4-hydrogen"]["request_count"] == 1


def test_call_gemini_cascades_when_quota_exhausted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "cascaded_provider.db")
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setattr("sakthai.agent.quota.sentinel._sentinel_instance", sentinel)

    # Exhaust gemini-4-hydrogen limit
    for _ in range(20):
        store.record_request("gemini-4-hydrogen")

    mock_client = MagicMock()
    mock_candidate = MagicMock()
    mock_candidate.finish_reason = "STOP"
    mock_candidate.content.parts = [MagicMock(text="Cascaded response", function_calls=None)]
    mock_response = MagicMock(candidates=[mock_candidate], usage_metadata=None)
    mock_client.models.generate_content.return_value = mock_response

    call_gemini(
        client=mock_client,
        model="gemini-4-hydrogen",
        system="You are helpful.",
        tools=(),
        messages=[{"role": "user", "content": "hi"}],
        iteration=0,
    )

    # Verify generate_content was called with fallback model
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.5-flash-lite"
    daily = store.get_daily_usage(model="gemini-3.5-flash-lite")
    assert daily["gemini-3.5-flash-lite"]["request_count"] == 1


def test_call_gemini_decision_and_interaction_quota_hooks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "other_providers.db")
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setattr("sakthai.agent.quota.sentinel._sentinel_instance", sentinel)

    mock_client = MagicMock()
    mock_client.decisions.create.return_value = {"score": 1.0}
    mock_client.interactions.create.return_value = MagicMock(id="interaction_123")

    call_gemini_decision(mock_client, "Input text", {"q1": {}})
    daily_decision = store.get_daily_usage(model="gemini-decision-1")
    assert daily_decision["gemini-decision-1"]["request_count"] == 1

    call_gemini_interaction(mock_client, "Interactive chat")
    daily_hydrogen = store.get_daily_usage(model="gemini-4-hydrogen")
    assert daily_hydrogen["gemini-4-hydrogen"]["request_count"] == 1


# --- CLI Tests ---


def test_cli_quota_status_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "cli.db")
    store.record_request("gemini-4-hydrogen", input_tokens=1000, output_tokens=500)
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setattr("sakthai.agent.quota.sentinel._sentinel_instance", sentinel)

    runner = CliRunner()
    result = runner.invoke(main, ["quota", "status"])
    assert result.exit_code == 0
    assert "Google AI Studio Quota Sentinel" in result.output
    assert "gemini-4-hydrogen" in result.output
    assert "gemini-3.5-flash-lite" in result.output
    assert "Active Mode: Free-Tier Auto-Cascading Enabled" in result.output


def test_cli_quota_status_json(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "cli_json.db")
    store.record_request("gemini-4-hydrogen", input_tokens=1000, output_tokens=500)
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setattr("sakthai.agent.quota.sentinel._sentinel_instance", sentinel)

    runner = CliRunner()
    result = runner.invoke(main, ["quota", "status", "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["schema"] == "sak.cli/v1"
    data = envelope["data"]
    assert data["sentinel_enabled"] is True
    assert "reset_in_seconds" in data
    assert any(m["model_id"] == "gemini-4-hydrogen" and m["rpd_used"] == 1 for m in data["models"])


def test_preflight_tpm_backoff_and_rpd_exhausted_without_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.quota.models import ModelQuotaSpec

    store = QuotaSentinelStore(db_path=tmp_path / "tpm_rpd.db")
    sentinel = QuotaSentinel(store=store)

    # 1. Model with RPD limit and NO fallback logs warning and stays on target model (L76)
    no_fb_spec = ModelQuotaSpec(
        model_id="custom-nofb",
        category="test",
        rpm_limit=10,
        tpm_limit=1000,
        rpd_limit=2,
        fallback_model=None,
    )
    monkeypatch.setattr(
        "sakthai.agent.quota.sentinel.get_model_quota_spec",
        lambda m: no_fb_spec if m == "custom-nofb" else get_model_quota_spec(m),
    )
    t0 = 1_700_000_000.0
    store.record_request("custom-nofb", input_tokens=400, output_tokens=200, timestamp=t0)
    store.record_request("custom-nofb", input_tokens=300, output_tokens=0, timestamp=t0 + 1.0)
    model_out, wait = sentinel.preflight("custom-nofb", estimated_tokens=200, now=t0 + 10.0)
    assert model_out == "custom-nofb"
    # TPM used=900 + estimated=200 > 1000 -> backoff until t0 + 60.1 (L95-L99)
    assert wait == pytest.approx(50.1, abs=0.2)


def test_status_summaries_cover_all_status_thresholds_and_custom_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.quota.models import ModelQuotaSpec

    store = QuotaSentinelStore(db_path=tmp_path / "statuses.db")
    sentinel = QuotaSentinel(store=store)
    now = 1_700_000_100.0

    # Custom model not in ordered_keys hits L150 and EXHAUSTED (L163)
    custom_spec = ModelQuotaSpec(
        model_id="custom-tracked",
        category="custom",
        rpm_limit=10,
        tpm_limit=10000,
        rpd_limit=2,
        fallback_model=None,
    )
    # Near-limit model hits L165 (>= 85% RPD)
    near_spec = ModelQuotaSpec(
        model_id="near-limit-model",
        category="custom",
        rpm_limit=100,
        tpm_limit=100000,
        rpd_limit=10,
        fallback_model=None,
    )
    # Burst-throttle model hits L167 (rpm_used >= rpm_limit, below 85% RPD)
    burst_spec = ModelQuotaSpec(
        model_id="burst-model",
        category="custom",
        rpm_limit=2,
        tpm_limit=100000,
        rpd_limit=100,
        fallback_model=None,
    )
    specs = {
        "custom-tracked": custom_spec,
        "near-limit-model": near_spec,
        "burst-model": burst_spec,
    }
    monkeypatch.setattr(
        "sakthai.agent.quota.sentinel.get_model_quota_spec",
        lambda m: specs.get(m, get_model_quota_spec(m)),
    )

    for _ in range(2):
        store.record_request("custom-tracked", timestamp=now - 5.0)
    for _ in range(9):
        store.record_request("near-limit-model", timestamp=now - 120.0)
    for _ in range(2):
        store.record_request("burst-model", timestamp=now - 5.0)

    summaries = {s.model_id: s.status for s in sentinel.get_status_summaries(now=now)}
    assert summaries["custom-tracked"] == "EXHAUSTED"
    assert summaries["near-limit-model"] == "NEAR LIMIT"
    assert summaries["burst-model"] == "BURST THROTTLE"
    assert summaries["gemma-4-31b-it"] == "HEALTHY"
    assert summaries["gemini-4-hydrogen"] == "OK"


def test_postflight_disabled_noop_and_singleton_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai.agent.quota.sentinel import get_quota_sentinel, reset_quota_sentinel

    store = QuotaSentinelStore(db_path=tmp_path / "disabled.db")
    sentinel = QuotaSentinel(store=store)
    monkeypatch.setenv("SAKTHAI_QUOTA_SENTINEL", "0")
    sentinel.postflight("gemini-4-hydrogen", input_tokens=50, output_tokens=20)
    assert store.get_daily_usage(model="gemini-4-hydrogen") == {}

    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    reset_quota_sentinel()
    try:
        s1 = get_quota_sentinel()
        s2 = get_quota_sentinel()
        assert s1 is s2
    finally:
        reset_quota_sentinel()


def test_get_pacific_now_naive_datetime() -> None:
    from datetime import datetime

    from sakthai.agent.quota.models import PACIFIC_TZ, get_pacific_now

    naive = datetime(2026, 6, 15, 10, 30, 0)
    aware = get_pacific_now(naive)
    assert aware.tzinfo == PACIFIC_TZ
    assert aware.hour == 10
    assert aware.minute == 30


def test_quota_store_in_memory_and_empty_oldest_timestamp() -> None:
    store = QuotaSentinelStore(db_path=":memory:")
    assert store.get_oldest_timestamp_in_window("gemini-4-hydrogen") is None
    assert store.get_sliding_window_usage("gemini-4-hydrogen") == (0, 0)


def test_preflight_rpm_and_tpm_when_window_has_no_oldest_timestamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = QuotaSentinelStore(db_path=tmp_path / "empty_window.db")
    sentinel = QuotaSentinel(store=store)

    # TPM exceeded on an empty sliding window -> oldest is None -> no wait
    model_out, wait = sentinel.preflight("gemini-4-hydrogen", estimated_tokens=10_000_000)
    assert model_out == "gemini-4-hydrogen"
    assert wait == 0.0

    # Simulate window expiring between get_sliding_window_usage and get_oldest_timestamp_in_window
    monkeypatch.setattr(store, "get_sliding_window_usage", lambda _m, now=None: (9999, 0))
    monkeypatch.setattr(store, "get_oldest_timestamp_in_window", lambda _m, now=None: None)
    model_out, wait = sentinel.preflight("gemini-4-hydrogen")
    assert model_out == "gemini-4-hydrogen"
    assert wait == 0.0


def test_get_quota_sentinel_double_checked_lock_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.agent.quota.sentinel as sentinel_mod

    existing = QuotaSentinel(store=QuotaSentinelStore(db_path=tmp_path / "race.db"))
    sentinel_mod.reset_quota_sentinel()

    class _RaceLock:
        def __enter__(self) -> None:
            sentinel_mod._sentinel_instance = existing

        def __exit__(self, *_args: object) -> None:
            pass

    monkeypatch.setattr(sentinel_mod, "_sentinel_lock", _RaceLock())
    try:
        assert sentinel_mod.get_quota_sentinel() is existing
    finally:
        sentinel_mod.reset_quota_sentinel()
