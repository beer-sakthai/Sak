"""Unit tests for ``services/inference-endpoint/poll_endpoint.py``."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "services" / "inference-endpoint" / "poll_endpoint.py"


def _load_poll_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    fake_hf = ModuleType("huggingface_hub")
    fake_hf.HfApi = lambda token="": SimpleNamespace(token=token)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)
    spec = importlib.util.spec_from_file_location("_test_poll_endpoint", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    return mod


def test_get_token_env_cache_and_empty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load_poll_module(monkeypatch)

    monkeypatch.setenv("HF_TOKEN", "  hf_from_env  ")
    assert mod.get_token() == "hf_from_env"

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    assert mod.get_token() == ""

    cache_file = tmp_path / ".cache" / "huggingface" / "token"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text("hf_from_cache\n", encoding="utf-8")
    assert mod.get_token() == "hf_from_cache"


def test_poll_reaches_running_after_initializing_and_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_poll_module(monkeypatch)
    monkeypatch.setattr(mod.time, "sleep", lambda _: None)

    responses: list[Any] = [
        [],
        RuntimeError("transient error"),
        [SimpleNamespace(name="sakthai-7b", status="initializing", url="https://ep.invalid")],
        [SimpleNamespace(name="sakthai-7b", status="running", url="https://ep.invalid")],
    ]

    class _FakeApi:
        def list_inference_endpoints(self) -> list[Any]:
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    assert mod.poll(_FakeApi(), max_polls=5, sleep_time=0) == 0
    out = capsys.readouterr().out
    assert "No endpoint found" in out
    assert "Error: transient error" in out
    assert "LIVE!" in out


def test_poll_timeout_and_main_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_poll_module(monkeypatch)
    monkeypatch.setattr(mod.time, "sleep", lambda _: None)

    class _NeverReadyApi:
        def list_inference_endpoints(self) -> list[Any]:
            return [SimpleNamespace(name="sakthai-7b", status="pending", url=None)]

    assert mod.poll(_NeverReadyApi(), max_polls=2, sleep_time=0) == 1

    monkeypatch.setattr(mod, "get_token", lambda: "hf_tok")
    monkeypatch.setattr(mod, "HfApi", lambda token="": _NeverReadyApi())
    monkeypatch.setattr(mod, "poll", lambda api: 0)
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 0
