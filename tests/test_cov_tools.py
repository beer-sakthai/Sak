"""Coverage-closing tests for ``sakthai.agent.tools``."""

from __future__ import annotations

import io
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

import sakthai.agent.tools as tools


def _dummy_store() -> Any:
    return SimpleNamespace(add_fact=lambda *a, **k: 1)


def test_allowed_write_roots_skips_oserror(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    orig_resolve = Path.resolve

    def _boom_resolve(self: Path, strict: bool = False) -> Path:
        if str(self).endswith("broken_cwd") or str(self).endswith("broken_allow"):
            raise OSError("cannot resolve")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path / "broken_cwd"))
    monkeypatch.setenv("SAKTHAI_WRITE_ALLOW", str(tmp_path / "broken_allow"))
    monkeypatch.setattr(Path, "resolve", _boom_resolve)
    assert tools._allowed_write_roots() == []


def test_compute_unified_diff_fallback_when_unified_diff_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tools.difflib, "unified_diff", lambda *a, **k: iter([]))
    diff_text, added, removed = tools._compute_unified_diff("old", "new", "a.txt")
    assert "--- a/a.txt" in diff_text
    assert "-old" in diff_text and "+new" in diff_text
    assert added == 1 and removed == 1


def test_resolve_search_root_oserror(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    orig_resolve = Path.resolve

    def _oserror(self: Path, strict: bool = False) -> Path:
        if self.name == "inaccessible":
            raise OSError("permission denied")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _oserror)
    with pytest.raises(FileNotFoundError, match="could not be accessed"):
        tools._resolve_search_root(str(tmp_path / "inaccessible"))


def test_iter_workspace_files_skips_unresolvable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = tmp_path / "good.py"
    bad = tmp_path / "bad.py"
    good.write_text("x = 1\n", encoding="utf-8")
    bad.write_text("y = 2\n", encoding="utf-8")
    orig_resolve = Path.resolve

    def _resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "bad.py":
            raise OSError("loop")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _resolve)
    found = tools._iter_workspace_files(tmp_path)
    assert [p.name for p in found] == ["good.py"]


def test_grep_search_skips_unreadable_and_truncates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", str(tmp_path))
    unreadable = tmp_path / "a.txt"
    big = tmp_path / "b.txt"
    unreadable.write_text("needle\n", encoding="utf-8")
    big.write_text("needle " + ("z" * 4000) + "\n", encoding="utf-8")
    orig_read_bytes = Path.read_bytes

    def _read_bytes(self: Path) -> bytes:
        if self.name == "a.txt":
            raise OSError("read error")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _read_bytes)
    monkeypatch.setattr(tools, "MAX_FILE_READ_CHARS", 120)
    out = tools._grep_search({"pattern": "needle", "path": str(tmp_path)}, _dummy_store())
    assert out.startswith("Matches (1+):") and "b.txt" not in out
    assert out.endswith("continue with offset=1.")
    # One match is always shown, even when it alone is over the cap
    out = tools._grep_search(
        {"pattern": "needle", "path": str(tmp_path), "offset": 1}, _dummy_store()
    )
    assert out.startswith("Matches (1):") and "b.txt:1: needle" in out


def test_glob_files_skips_outside_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", str(tmp_path))
    outside = Path("/tmp/unrelated_file.py")
    inside = tmp_path / "keep.py"
    inside.write_text("ok", encoding="utf-8")
    monkeypatch.setattr(tools, "_iter_workspace_files", lambda root: [outside, inside])
    out = tools._glob_files({"pattern": "*.py", "path": str(tmp_path)}, _dummy_store())
    assert "keep.py" in out
    assert "unrelated_file.py" not in out


def test_program_name_strips_exe_and_run_command_rejects_empty_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert tools._program_name("C:/tools/git.EXE") == "git"
    assert tools._program_name("/usr/bin/python3") == "python3"
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "all")
    monkeypatch.setattr(tools.shlex, "split", lambda *a, **k: [])
    with pytest.raises(ValueError, match="non-empty string"):
        tools._run_command({"command": "echo hi"}, _dummy_store())


def test_graph_cached_refresh_token_corrupt_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    cache = tmp_path / "ms_graph_token.json"
    cache.write_text("{not valid json", encoding="utf-8")
    assert tools._graph_cached_refresh_token() is None


def test_graph_safe_error_branches() -> None:
    def _http_bad_json() -> str:
        raise HTTPError(
            url="https://graph.microsoft.com/v1.0/me",
            code=502,
            msg="Bad Gateway",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"not-json"),
        )

    with pytest.raises(RuntimeError, match=r"^Microsoft Graph API Error \(502\): Bad Gateway$"):
        tools._graph_safe("reading mail", _http_bad_json)

    def _unexpected() -> str:
        raise ValueError("boom")

    with pytest.raises(RuntimeError, match="^Unexpected Error reading mail: boom$"):
        tools._graph_safe("reading mail", _unexpected)


def test_generate_model_card_assets_validation_and_default_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    with pytest.raises(ValueError, match="model_id"):
        tools._generate_model_card_assets({"model_id": "   "}, _dummy_store())

    out = tools._generate_model_card_assets({"model_id": "acme/demo-model"}, _dummy_store())
    assert "acme_demo-model" in out
    assert (tmp_path / "assets" / "acme_demo-model").is_dir()


def test_synthesize_ci_feedback_non_list_review_comments() -> None:
    out = tools._synthesize_ci_feedback(
        {"ci_log": "FAILED tests/test_x.py", "review_comments": "Please add a docstring"},
        _dummy_store(),
    )
    assert isinstance(out, str) and out


def test_huggingface_inference_validation_and_error_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_dummy_token_for_test")
    with pytest.raises(ValueError, match="prompt"):
        tools._huggingface_inference({"prompt": ""}, _dummy_store())

    with pytest.raises(ValueError, match="model"):
        tools._huggingface_inference({"prompt": "hi", "model": 123}, _dummy_store())

    def _raise_http(*a: Any, **k: Any) -> Any:
        raise HTTPError(
            url="https://router.huggingface.co",
            code=503,
            msg="Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"loading model"),
        )

    monkeypatch.setattr(tools.urllib.request, "urlopen", _raise_http)
    with pytest.raises(RuntimeError, match="HTTP 503: loading model"):
        tools._huggingface_inference({"prompt": "hi"}, _dummy_store())

    monkeypatch.setattr(
        tools.urllib.request,
        "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(URLError("offline")),
    )
    with pytest.raises(RuntimeError, match="offline"):
        tools._huggingface_inference({"prompt": "hi"}, _dummy_store())

    class _Resp:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._raw = json.dumps(payload).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

    monkeypatch.setattr(tools.urllib.request, "urlopen", lambda *a, **k: _Resp({"choices": []}))
    with pytest.raises(RuntimeError, match="no completion choices"):
        tools._huggingface_inference({"prompt": "hi"}, _dummy_store())

    monkeypatch.setattr(
        tools.urllib.request,
        "urlopen",
        lambda *a, **k: _Resp({"choices": [{"message": {"content": "   "}}]}),
    )
    with pytest.raises(RuntimeError, match="empty completion"):
        tools._huggingface_inference({"prompt": "hi"}, _dummy_store())


def test_hf_scaffold_card_languages_tags_and_output_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_WRITE_ALLOW", str(tmp_path))
    out_file = tmp_path / "README.md"
    res = tools._hf_scaffold_card(
        {
            "repo_type": "model",
            "title": "Demo Model",
            "summary": "A test model.",
            "languages": ["en", "th"],
            "tags": ["agent", "test"],
            "output_path": str(out_file),
        },
        _dummy_store(),
    )
    assert out_file.is_file()
    assert "Demo Model" in out_file.read_text(encoding="utf-8")
    assert "README.md" in res or "Demo Model" in res


def test_read_url_content_dns_failure_raises_permission_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _dns_fail(*a: Any, **k: Any) -> Any:
        raise socket.gaierror("name resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", _dns_fail)
    with pytest.raises(PermissionError, match="Unable to safely resolve URL host"):
        tools._read_url_content({"url": "https://nonexistent.invalid/page"}, _dummy_store())
