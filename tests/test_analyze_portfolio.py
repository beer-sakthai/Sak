"""Tests for scripts/portfolio/analyze_portfolio.py CLI plumbing and input validation.

The script needs pandas, numpy and matplotlib, which are deliberately not project
dependencies, so the third-party stack is stubbed here. These tests pin the argument
wiring and the validation branches; the pandas math itself is not exercised.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "portfolio" / "analyze_portfolio.py"


@pytest.fixture
def ap(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Import the script with stub pandas/numpy/matplotlib modules."""

    def isclose(a: float, b: float) -> bool:
        return abs(a - b) < 1e-9

    numpy = ModuleType("numpy")
    numpy.isclose = isclose  # type: ignore[attr-defined]
    pyplot = ModuleType("matplotlib.pyplot")
    matplotlib = ModuleType("matplotlib")
    matplotlib.pyplot = pyplot  # type: ignore[attr-defined]

    stubs = {
        "pandas": ModuleType("pandas"),
        "numpy": numpy,
        "matplotlib": matplotlib,
        "matplotlib.pyplot": pyplot,
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location("analyze_portfolio_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def _record_analyze_call(ap: ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    recorded: dict[str, Any] = {}

    def fake_analyze(
        files: list[str],
        tickers: list[str],
        weights: list[float],
        output_plot: str,
        output_csv: str | None = None,
    ) -> None:
        recorded.update(
            files=files,
            tickers=tickers,
            weights=weights,
            output_plot=output_plot,
            output_csv=output_csv,
        )

    monkeypatch.setattr(ap, "analyze_portfolio", fake_analyze)
    return recorded


def test_parser_requires_output_plot(ap: ModuleType) -> None:
    with pytest.raises(SystemExit):
        ap.build_parser().parse_args(["--files", "a.csv", "--tickers", "AAA", "--weights", "1.0"])


def test_main_wires_both_output_paths(
    ap: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    recorded = _record_analyze_call(ap, monkeypatch)
    plot = tmp_path / "plots" / "portfolio.png"
    value_csv = tmp_path / "data" / "portfolio_value.csv"

    ap.main(
        [
            "--files",
            "a.csv",
            "--tickers",
            "AAA",
            "--weights",
            "1.0",
            "--output-plot",
            str(plot),
            "--output-csv",
            str(value_csv),
        ]
    )

    assert recorded["files"] == ["a.csv"]
    assert recorded["tickers"] == ["AAA"]
    assert recorded["weights"] == [1.0]
    assert recorded["output_plot"] == str(plot)
    assert recorded["output_csv"] == str(value_csv)


def test_main_passes_none_when_output_csv_is_omitted(
    ap: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    recorded = _record_analyze_call(ap, monkeypatch)
    plot = tmp_path / "portfolio.png"

    ap.main(
        [
            "--files",
            "a.csv",
            "--tickers",
            "AAA",
            "--weights",
            "1.0",
            "--output-plot",
            str(plot),
        ]
    )

    assert recorded["output_csv"] is None


def test_analyze_accepts_output_csv_as_a_fifth_argument(
    ap: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The original bug: the CLI passed a fifth argument the function never took."""

    with pytest.raises(SystemExit) as excinfo:
        ap.analyze_portfolio(["a.csv", "b.csv"], ["AAA"], [1.0], "out.png", "vals.csv")

    # Reaching validation at all proves the five-argument call bound; pre-fix this
    # raised TypeError instead.
    assert excinfo.value.code == 1
    assert "must be the same" in capsys.readouterr().err


def test_output_csv_defaults_to_none(ap: ModuleType) -> None:
    parameter = inspect.signature(ap.analyze_portfolio).parameters["output_csv"]

    assert parameter.default is None


def test_analyze_rejects_mismatched_input_lengths(
    ap: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        ap.analyze_portfolio(["a.csv", "b.csv"], ["AAA"], [1.0], "out.png")

    assert excinfo.value.code == 1
    assert "must be the same" in capsys.readouterr().err


def test_analyze_rejects_non_positive_weight_total(
    ap: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        ap.analyze_portfolio(["a.csv"], ["AAA"], [0.0], "out.png")

    assert excinfo.value.code == 1
    assert "positive value" in capsys.readouterr().err


@pytest.mark.parametrize("bad_total", [float("nan"), float("inf"), -1.0])
def test_analyze_rejects_non_finite_or_negative_weight_totals(
    ap: ModuleType,
    capsys: pytest.CaptureFixture[str],
    bad_total: float,
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        ap.analyze_portfolio(["a.csv"], ["AAA"], [bad_total], "out.png")

    assert excinfo.value.code == 1
    assert "finite, positive value" in capsys.readouterr().err


def test_ensure_parent_dir_accepts_a_bare_filename(
    ap: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)

    ap.ensure_parent_dir("plot.png")

    assert list(tmp_path.iterdir()) == []


def test_ensure_parent_dir_creates_nested_directories(ap: ModuleType, tmp_path: Path) -> None:
    target = tmp_path / "reports" / "2026" / "portfolio.png"

    ap.ensure_parent_dir(str(target))

    assert target.parent.is_dir()
