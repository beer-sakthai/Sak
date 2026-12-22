"""Unit tests for active operational scripts in ``scripts/``."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_script(monkeypatch: pytest.MonkeyPatch, rel_path: str, mod_name: str) -> ModuleType:
    script_path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, mod_name, mod)
    spec.loader.exec_module(mod)
    return mod


def test_run_eval_loop_and_generate_html_viewer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load_script(monkeypatch, "scripts/run_eval_loop.py", "_test_run_eval_loop")
    results = mod.run_evaluation()
    assert "metrics" in results and "cases" in results
    out_html = tmp_path / "eval_viewer.html"
    mod.generate_html_viewer(results, out_html)
    assert out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "<html" in html_text.lower()


def test_a2a_bus_storage_roundtrip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load_script(monkeypatch, "scripts/a2a-bus.py", "_test_a2a_bus")
    msg_file = tmp_path / "msgs.json"
    task_file = tmp_path / "tasks.json"
    monkeypatch.setattr(mod, "MSG_FILE", str(msg_file))
    monkeypatch.setattr(mod, "TASKS_FILE", str(task_file))

    assert mod.load_msgs() == []
    mod.save_msgs([{"id": 1, "from": "sakthai", "to": "sakjules", "text": "ping"}])
    assert mod.load_msgs() == [{"id": 1, "from": "sakthai", "to": "sakjules", "text": "ping"}]

    assert isinstance(mod.load_tasks(), (list, dict))
    mod.save_tasks([{"id": "t1", "status": "done"}])
    assert mod.load_tasks() == [{"id": "t1", "status": "done"}]


def test_graph_device_login_env_cache_and_missing_client_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load_script(monkeypatch, "scripts/graph_device_login.py", "_test_graph_device_login")
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    env_file = tmp_path / ".env"
    env_file.write_text("TEST_GRAPH_KEY=val123\n# comment\n", encoding="utf-8")
    monkeypatch.delenv("TEST_GRAPH_KEY", raising=False)
    mod.load_env_file(env_file)
    assert mod.os.environ.get("TEST_GRAPH_KEY") == "val123"
    monkeypatch.delenv("TEST_GRAPH_KEY", raising=False)

    cache_path = mod.write_token_cache("dummy_refresh_tok")
    assert cache_path.is_file()
    assert (
        json.loads(cache_path.read_text(encoding="utf-8"))["refresh_token"] == "dummy_refresh_tok"
    )

    monkeypatch.delenv("MS_GRAPH_CLIENT_ID", raising=False)
    monkeypatch.setattr(mod, "load_env_file", lambda p: None)
    assert mod.main([]) != 0


def test_vision_card_update_uploads_readme_hermetically(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    token_file = tmp_path / ".cache" / "huggingface" / "token"
    token_file.parent.mkdir(parents=True)
    token_file.write_text("hf_dummy_vision_tok\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))

    downloaded_readme = tmp_path / "downloaded_README.md"
    downloaded_readme.write_text("---\ntags:\n- vision\n---\n# SakThai Vision\n", encoding="utf-8")
    uploaded: list[dict[str, Any]] = []

    class _FakeHfApi:
        def __init__(self, token: str = "") -> None:
            self.token = token

        def upload_file(self, **kwargs: Any) -> str:
            uploaded.append({"token": self.token, **kwargs})
            return "https://huggingface.co/Nanthasit/sakthai-vision-7b/commit/mock"

        def model_info(self, repo_id: str) -> Any:
            return SimpleNamespace(cardData={"tags": ["vision", "sakthai"], "model-index": []})

        def hf_hub_download(self, **kwargs: Any) -> str:
            return str(downloaded_readme)

    fake_hf = ModuleType("huggingface_hub")
    fake_hf.HfApi = _FakeHfApi  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    mod = _load_script(monkeypatch, "scripts/vision_card_update.py", "_test_vision_card_update")
    assert mod.REPO == "Nanthasit/sakthai-vision-7b"
    # Import must not touch the network or token file; main() does the upload.
    assert not uploaded
    monkeypatch.setattr(sys, "argv", ["vision_card_update.py"])
    mod.main()
    assert len(uploaded) == 1
    assert uploaded[0]["repo_id"] == "Nanthasit/sakthai-vision-7b"
    assert uploaded[0]["path_in_repo"] == "README.md"
    assert isinstance(uploaded[0]["path_or_fileobj"], (bytes, io.BytesIO, str, Path))


def test_eval_soul_100x_benchmark_and_html_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load_script(monkeypatch, "scripts/eval_soul_100x.py", "_test_eval_soul_100x")
    data = mod.run_benchmark(trials=2, persona="sakthai")
    assert isinstance(data, dict)
    out_file = tmp_path / "soul_report.html"
    mod.generate_html_report(data, out_file)
    assert out_file.is_file()
    assert "sakthai" in out_file.read_text(encoding="utf-8").lower()


def test_hf_scripts_import_and_help_work_without_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """--help must not die on a missing ~/.cache/huggingface/token (PLAN.md 2026-12-14 item)."""
    monkeypatch.setenv("HOME", str(tmp_path))  # no token file here
    monkeypatch.delenv("HF_TOKEN", raising=False)
    # vision_card_update imports huggingface_hub at module level; stub it.
    fake_hf = ModuleType("huggingface_hub")
    fake_hf.HfApi = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    for script in ("scripts/check_hf_assets.py", "scripts/vision_card_update.py"):
        mod = _load_script(monkeypatch, script, f"_test_notoken_{Path(script).stem}")
        monkeypatch.setattr(sys, "argv", [script])
        with pytest.raises(SystemExit, match="No Hugging Face token"):
            mod.main()
        # Without a token the scripts must fail with a clear message, not FileNotFoundError.
        # (--help exits 0 before token resolution; assert that path too.)
        with pytest.raises(SystemExit) as help_info:
            monkeypatch.setattr(sys, "argv", ["prog", "--help"])
            mod.main()
        assert help_info.value.code == 0


def test_check_hf_assets_token_resolution_prefers_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HF_TOKEN", "hf_env_tok")
    mod = _load_script(monkeypatch, "scripts/check_hf_assets.py", "_test_token_env")
    assert mod._hf_token() == "hf_env_tok"
    monkeypatch.delenv("HF_TOKEN")
    with pytest.raises(SystemExit, match="No Hugging Face token"):
        mod._hf_token()


def test_serve_api_starts_without_dashboard_build(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load_script(monkeypatch, "scripts/serve_api.py", "_test_serve_api_missing")
    monkeypatch.setattr(mod, "WEB_DIR", tmp_path / "dashboard" / "dist")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mod, "_get_or_create_bearer_token", lambda: "token")
    server = object()
    monkeypatch.setattr(mod, "HTTPServer", lambda address, handler: server)

    assert mod.serve() is server
    assert Path.cwd() == tmp_path


def test_consolidate_skills_script_uses_portable_links() -> None:
    """BACKPACK.md rewriter must not bake machine-local absolute paths into docs."""
    src = (REPO_ROOT / "scripts" / "consolidate_skills_to_480.py").read_text(encoding="utf-8")
    assert "file:///home" not in src
    assert "(./skills)" in src


def test_shell_scripts_do_not_require_jq() -> None:
    """cleanup_pr_caches.sh / ci release scripts must use python3, not jq (not on every box)."""
    for rel in (
        "scripts/cleanup_pr_caches.sh",
        "scripts/ci/release_smoke.sh",
        "scripts/ci/release_signal.sh",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        body = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
        assert "jq " not in body and "jq\n" not in body and " jq" not in body, rel


def test_shell_scripts_have_no_hardcoded_home_paths() -> None:
    """scripts/*.sh must derive paths from their own location, not /home/<user>."""
    for sh in list((REPO_ROOT / "scripts").glob("*.sh")) + list(
        (REPO_ROOT / "scripts" / "ci").glob("*.sh")
    ):
        body = "\n".join(
            line
            for line in sh.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        )
        assert "/home/sak" not in body and "file:///home" not in body, sh.name
        assert "/opt/data/Sak" not in body, sh.name


def test_serve_api_refuses_a_non_ascii_token_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_script(monkeypatch, "scripts/serve_api.py", "_test_serve_api_token")
    monkeypatch.setattr(mod, "_get_or_create_bearer_token", lambda: "secret")
    handler = mod._Handler.__new__(mod._Handler)
    for path, headers in (
        ("/", {"Authorization": "Bearer t\u00f6ken"}),
        ("/?token=t%C3%B6ken", {}),
        ("/", {"Cookie": "token=t%C3%B6ken"}),
    ):
        handler.path, handler.headers = path, headers
        assert handler._is_authenticated() is False
    handler.path, handler.headers = "/", {"Authorization": "Bearer secret"}
    assert handler._is_authenticated() is True


@pytest.mark.parametrize("script", ["serve_api", "serve_gateway"])
def test_serve_scripts_do_not_shadow_the_telegram_library(script: str) -> None:
    """With the package dir itself on sys.path, `import telegram` finds sakthai/telegram."""
    code = (
        "import runpy, sys\n"
        f"mod = runpy.run_path('scripts/{script}.py')\n"
        "mod.get('_get_or_create_bearer_token', lambda: None)()\n"
        "mod.get('_dashboard_data', lambda: None)()\n"
        "import sakthai\n"
        "print('\\n'.join(sys.path))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    paths = done.stdout.splitlines()
    assert str(REPO_ROOT / "personas") in paths
    assert str(REPO_ROOT / "personas" / "sakthai") not in paths
