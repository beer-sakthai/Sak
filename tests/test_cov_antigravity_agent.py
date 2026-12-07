"""Coverage-closing tests for ``sakthai.agent_platform.antigravity_agent``."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

import sakthai.agent_platform.antigravity_agent as agy


def _load_without_sdk(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Execute a private copy of the module with ``google.antigravity`` unimportable."""
    monkeypatch.setitem(sys.modules, "google.antigravity", None)
    spec = importlib.util.spec_from_file_location("_agy_no_sdk_copy", agy.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_import_fallback_when_sdk_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_without_sdk(monkeypatch)
    assert module._HAS_ANTIGRAVITY is False
    assert module.Agent is None
    assert module.CapabilitiesConfig is None
    assert module.LiteRTAgentConfig is None
    assert module.LocalAgentConfig is None
    assert module.LocalOpenAIAgentConfig is None
    with pytest.raises(RuntimeError, match="google.antigravity is not installed"):
        module._require_antigravity()


def test_build_sdk_config_requires_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agy, "_HAS_ANTIGRAVITY", False)
    runner = agy.AntigravityAgentRunner()
    with pytest.raises(RuntimeError, match="not installed"):
        runner.build_sdk_config()


@pytest.mark.asyncio
async def test_stream_chat_requires_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agy, "_HAS_ANTIGRAVITY", False)
    runner = agy.AntigravityAgentRunner()
    with pytest.raises(RuntimeError, match="not installed"):
        async for _ in runner.stream_chat("hi"):
            pass


def test_default_runner_uses_cwd_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = agy.AntigravityAgentRunner()
    assert runner.workspace == tmp_path.resolve()
    assert runner.config.backend == "hosted"
