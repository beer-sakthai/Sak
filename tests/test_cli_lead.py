"""CLI tests for ``sakthai lead``: amount validation, no-op updates, bounded listing.

``capture_lead`` and ``update_lead_status`` used to store whatever float Click
parsed, so ``--deal-value -5``, ``nan`` and ``inf`` reached the pipeline totals.
Click's ``FloatRange(min=0)`` would not have helped: ``nan < 0`` is false, so
``nan`` passes it. The check lives in the library and the CLI reports it.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

import pytest
from click.testing import CliRunner

from sakthai.cli import main

_BAD_AMOUNT_FLAGS = [
    ("--deal-value", "-5"),
    ("--deal-value", "nan"),
    ("--deal-value", "inf"),
    ("--mrr", "-1"),
    ("--mrr", "nan"),
    ("--mrr", "inf"),
]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _capture(runner: CliRunner, *args: str) -> int:
    result = runner.invoke(main, ["lead", "capture", *args])
    assert result.exit_code == 0, result.output
    match = re.search(r"Captured lead #(\d+)", result.output)
    assert match is not None, result.output
    return int(match.group(1))


def _leads(runner: CliRunner, *args: str) -> list[dict[str, Any]]:
    result = runner.invoke(main, ["lead", "list", "--json", *args])
    assert result.exit_code == 0, result.output
    data: list[dict[str, Any]] = json.loads(result.output)["data"]
    return data


@pytest.mark.parametrize(("flag", "value"), _BAD_AMOUNT_FLAGS)
def test_capture_rejects_negative_and_non_finite_amounts(
    runner: CliRunner, flag: str, value: str
) -> None:
    result = runner.invoke(main, ["lead", "capture", "-q", "Quote", "-n", "Ada", flag, value])

    assert result.exit_code == 1
    assert "must be a finite, non-negative number" in result.output
    assert _leads(runner) == []


@pytest.mark.parametrize(("flag", "value"), _BAD_AMOUNT_FLAGS)
def test_update_rejects_negative_and_non_finite_amounts(
    runner: CliRunner, flag: str, value: str
) -> None:
    lead_id = _capture(runner, "-q", "Quote", "-n", "Ada", "--deal-value", "100")

    result = runner.invoke(main, ["lead", "update", str(lead_id), "--status", "won", flag, value])

    assert result.exit_code == 1
    assert "must be a finite, non-negative number" in result.output
    (lead,) = _leads(runner)
    assert lead["status"] == "NEW"
    assert lead["deal_value"] == 100.0


def test_update_with_nothing_to_change_is_a_usage_error(runner: CliRunner) -> None:
    lead_id = _capture(runner, "-q", "Quote", "-n", "Ada")

    result = runner.invoke(main, ["lead", "update", str(lead_id)])

    assert result.exit_code == 2
    assert "Nothing to update" in result.output
    assert "--status" in result.output


@pytest.mark.parametrize(
    ("flag", "value"),
    [("--status", "quoted"), ("--deal-value", "0"), ("--mrr", "0"), ("--notes", "")],
)
def test_any_single_flag_counts_as_an_update_even_when_falsy(
    runner: CliRunner, flag: str, value: str
) -> None:
    lead_id = _capture(runner, "-q", "Quote", "-n", "Ada")

    result = runner.invoke(main, ["lead", "update", str(lead_id), flag, value])

    assert result.exit_code == 0, result.output


def test_update_unknown_lead_is_an_error(runner: CliRunner) -> None:
    result = runner.invoke(main, ["lead", "update", "9999", "--status", "won"])

    assert result.exit_code == 1
    assert "Lead #9999 not found." in result.output


def test_valid_capture_then_update_keeps_stats_finite(runner: CliRunner) -> None:
    lead_id = _capture(runner, "-q", "Quote", "-n", "Ada", "--deal-value", "1200", "--mrr", "0")

    result = runner.invoke(
        main, ["lead", "update", str(lead_id), "--status", "won", "--mrr", "150.5"]
    )
    assert result.exit_code == 0, result.output

    stats_result = runner.invoke(main, ["lead", "stats", "--json"])
    assert stats_result.exit_code == 0, stats_result.output
    stats = json.loads(stats_result.output)["data"]
    assert stats["won_leads"] == 1
    assert stats["total_won_revenue"] == 1200.0
    assert stats["total_mrr"] == 150.5
    assert all(math.isfinite(value) for value in stats.values())


@pytest.mark.parametrize("limit", ["0", "-1"])
def test_list_rejects_a_non_positive_limit(runner: CliRunner, limit: str) -> None:
    _capture(runner, "-q", "Quote", "-n", "Ada")

    result = runner.invoke(main, ["lead", "list", "--limit", limit])

    assert result.exit_code == 2
    assert "--limit" in result.output


def test_list_limit_bounds_the_result(runner: CliRunner) -> None:
    _capture(runner, "-q", "First", "-n", "Ada")
    _capture(runner, "-q", "Second", "-n", "Bob")

    assert len(_leads(runner, "--limit", "1")) == 1
    assert len(_leads(runner, "--limit", "2")) == 2
