"""Tests for the built-in tool registry and handlers."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import sakthai.agent.tools as _tools_mod
from sakthai.agent.registry import ToolRegistry
from sakthai.agent.tools import (
    BUILTIN_TOOLS,
    Tool,
    _allowed_read_roots,
    _coerce_limit,
    _path_under_any_root,
    tool_by_name,
)
from sakthai.config import persona_memory_db_path, sessions_dir
from sakthai.memory.store import MemoryStore


def _failed_call(name: str, args: dict, store: MemoryStore) -> str:
    """Call a tool the way the MCP server does, and require it to report an error."""
    out, is_error = tool_by_name(name).safe_call(args, store)
    assert is_error, out
    return out


def test_registry_names_unique_and_schemas_valid() -> None:
    names = [t.name for t in BUILTIN_TOOLS]
    assert len(names) == len(set(names))
    for tool in BUILTIN_TOOLS:
        schema = tool.schema()
        assert schema["name"] == tool.name
        assert schema["input_schema"]["type"] == "object"


def test_tool_by_name() -> None:
    assert tool_by_name("learn").name == "learn"
    assert tool_by_name("nope") is None


def test_huggingface_inference_tool_posts_bounded_request(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    class _Response:
        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"choices":[{"message":{"content":"live result"}}]}'

    def fake_urlopen(request: object, timeout: int) -> _Response:
        captured["request"] = request
        captured["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(
        "sakthai.auth.resolve_huggingface_credentials",
        lambda: ("https://router.huggingface.co/v1", "hf_test_token"),
    )
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = tool_by_name("huggingface_inference").handler(
        {"prompt": "Say hello", "max_tokens": 5000}, store
    )

    request = captured["request"]
    assert result == "live result"
    assert captured["timeout"] == 60
    assert request.full_url == "https://router.huggingface.co/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer hf_test_token"
    body = json.loads(request.data.decode("utf-8"))
    assert body["model"] == "Nanthasit/sakthai-context-1.5b-merged"
    assert body["max_tokens"] == 1024


def test_learn_recall_search_forget(store: MemoryStore) -> None:
    learn = tool_by_name("learn").handler
    recall = tool_by_name("recall").handler
    search = tool_by_name("search").handler
    forget = tool_by_name("forget").handler

    out = learn({"value": "uses vim", "kind": "pref"}, store)
    assert "Stored fact id=1" in out
    assert "uses vim" in recall({}, store)
    assert "uses vim" in search({"query": "vim"}, store)
    assert "No matches" in search({"query": "zzz"}, store)
    assert "Forgot fact id=1" in forget({"fact_id": 1}, store)
    assert "Memory is empty" in recall({}, store)


def test_ingest_document_parses_common_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.chdir(tmp_path)
    ingest = tool_by_name("ingest_document")
    assert ingest is not None

    markdown = tmp_path / "price-book.md"
    markdown.write_text(
        "# Price book\n\n- Website audit: $250\n- Support plan: $99/month\n",
        encoding="utf-8",
    )
    csv_file = tmp_path / "faq.csv"
    csv_file.write_text(
        "question,answer\nHow long does setup take?,2 business days\nDo you offer support?,Yes\n",
        encoding="utf-8",
    )
    plain_text = tmp_path / "notes.txt"
    plain_text.write_text("Custom project quotes are scoped after discovery.", encoding="utf-8")

    out_md = ingest.handler({"path": str(markdown)}, store)
    out_csv = ingest.handler({"path": str(csv_file)}, store)
    out_txt = ingest.handler({"path": str(plain_text)}, store)

    assert "learned" in out_md
    assert "learned" in out_csv
    assert "learned" in out_txt

    facts = store.list_facts()
    assert len(facts) == 5
    assert {f.kind for f in facts} == {"fact"}
    assert {f.value for f in facts} == {
        "Website audit: $250",
        "Support plan: $99/month",
        "How long does setup take? -> 2 business days",
        "Do you offer support? -> Yes",
        "Custom project quotes are scoped after discovery.",
    }


def test_capture_lead_stores_structured_contact_details(store: MemoryStore) -> None:
    capture_lead = tool_by_name("capture_lead")
    assert capture_lead is not None

    out = capture_lead.handler(
        {
            "name": "Ada",
            "phone": "+1-555-0100",
            "email": "ada@example.com",
            "query": "Need a quote for a website refresh",
        },
        store,
    )

    assert "captured" in out
    facts = store.list_facts()
    assert len(facts) == 1
    lead = facts[0]
    assert lead.kind == "lead"
    assert lead.key == "Ada"
    assert json.loads(lead.value) == {
        "name": "Ada",
        "phone": "+1-555-0100",
        "email": "ada@example.com",
        "query": "Need a quote for a website refresh",
    }


def test_learn_requires_value(store: MemoryStore) -> None:
    with pytest.raises(ValueError):
        tool_by_name("learn").handler({"value": "  "}, store)


def test_forget_rejects_non_int(store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`fact_id` is required and must be an integer."):
        tool_by_name("forget").handler({"fact_id": True}, store)


def test_read_file_within_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "note.txt"
    target.write_text("hello", encoding="utf-8")
    out = tool_by_name("read_file").handler({"path": "note.txt"}, store)
    assert out == "hello"


def test_read_file_blocks_outside_roots(tmp_path: Path, store) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": str(secret)}, store)


def test_read_file_blocks_sibling_dir_sharing_cwd_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # cwd is ``proj``; ``proj-secrets`` starts with the same characters but is
    # outside it.
    cwd = tmp_path / "proj"
    cwd.mkdir()
    sibling = tmp_path / "proj-secrets"
    sibling.mkdir()
    (sibling / "notes.txt").write_text("private", encoding="utf-8")
    monkeypatch.chdir(cwd)
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": "../proj-secrets/notes.txt"}, store)


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.production",
        "id_rsa",
        "server.pem",
        "credentials.json",
        ".netrc",
        ".rediscli_history",
        ".mongo_history",
        ".pgpass",
        ".my.cnf",
        "id_xmss",
        "id_ecdsa_sk",
        "id_ed25519_sk",
        ".bash_history",
        ".zsh_history",
        ".gitconfig",
        "authorized_keys",
        "known_hosts",
        "memory.db",
        ".sqlite_history",
        ".psql_history",
        "graph_token.json",
    ],
)
def test_read_file_blocks_sensitive_names_even_in_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store, name: str
) -> None:
    # cwd is an auto-trusted root, but secret-bearing files must still be refused
    # regardless of location (defense-in-depth against exfiltration).
    monkeypatch.chdir(tmp_path)
    secret = tmp_path / name
    secret.write_text("TOKEN=abc", encoding="utf-8")
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": name}, store)


def test_read_file_blocks_graph_token_cache_in_sakthai_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    """Regression: ~/.sakthai is an allowed root, and the Graph refresh-token cache
    lives there, so read_file returned it whenever the guardrail was skipped."""
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    cache = tmp_path / "graph_token.json"
    cache.write_text('{"refresh_token": "M.R3_SECRET"}', encoding="utf-8")
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": str(cache)}, store)


def test_read_file_blocks_dot_ssh_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    key = ssh_dir / "authorized_keys"
    key.write_text("ssh-rsa ...", encoding="utf-8")
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": ".ssh/authorized_keys"}, store)


def test_ingest_document_blocks_outside_roots(tmp_path: Path, store) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("- top secret", encoding="utf-8")
    with pytest.raises(PermissionError):
        tool_by_name("ingest_document").handler({"path": str(secret)}, store)


def test_run_command_disabled_by_default(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.delenv("SAKTHAI_SHELL_ALLOW", raising=False)
    with pytest.raises(PermissionError):
        tool_by_name("run_command").handler({"command": "echo hi"}, store)


def test_run_command_when_enabled(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    out = tool_by_name("run_command").handler({"command": "echo hello"}, store)
    assert "[exit 0]" in out
    assert "hello" in out


def test_run_command_allowlist_permits_named_program(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # A program-name allow-list (not a truthy flag) permits exactly its members.
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "echo")
    out = tool_by_name("run_command").handler({"command": "echo hello"}, store)
    assert "[exit 0]" in out and "hello" in out


def test_run_command_allowlist_blocks_other_programs(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "echo")
    with pytest.raises(PermissionError, match="allow-list"):
        tool_by_name("run_command").handler({"command": "cat /etc/passwd"}, store)


@pytest.mark.parametrize("token", [None, "not-the-token"])
def test_run_command_refuses_recursive_delete_of_allow_listed_program(
    monkeypatch: pytest.MonkeyPatch, store, tmp_path: Path, token: str | None
) -> None:
    # The allow-list admits `rm`; DataLossGuardrail must still refuse a recursive
    # delete without the command's own approval token, before anything runs.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "build").mkdir()
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "rm")
    args = {"command": "rm -rf build"}
    if token is not None:
        args["approval_token"] = token
    with pytest.raises(PermissionError, match="DataLossGuardrail"):
        tool_by_name("run_command").handler(args, store)
    assert (tmp_path / "build").is_dir()


def test_run_command_allowlist_refuses_local_program_with_allowed_name(
    monkeypatch: pytest.MonkeyPatch, store, tmp_path: Path
) -> None:
    # An allow-listed bare name must not admit a same-named file the agent wrote:
    # `./echo` here is a local script, not the echo on PATH.
    marker = tmp_path / "ran"
    script = tmp_path / "echo"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "echo")
    with pytest.raises(PermissionError, match="by path"):
        tool_by_name("run_command").handler({"command": "./echo hi"}, store)
    assert not marker.exists()


@pytest.mark.parametrize("program", ["/bin/echo", "sub/echo", "../echo"])
def test_run_command_allowlist_refuses_unlisted_path_forms(
    program: str, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "echo")
    with pytest.raises(PermissionError, match="by path"):
        tool_by_name("run_command").handler({"command": f"{program} hi"}, store)


def test_run_command_allowlist_permits_exact_listed_path(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # A path given in full runs when that same path is on the allow-list.
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", os.pathsep.join(["echo", sys.executable]))
    out = tool_by_name("run_command").handler(
        {"command": f"{shlex.quote(sys.executable)} -c \"print('listed')\""}, store
    )
    assert "[exit 0]" in out and "listed" in out


def test_run_command_allowlist_listed_path_does_not_admit_bare_name(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # Listing /usr/bin/python3 permits that file, not whatever `python3` PATH finds.
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", sys.executable)
    with pytest.raises(PermissionError, match="allow-list"):
        tool_by_name("run_command").handler(
            {"command": f"{Path(sys.executable).name} -c pass"}, store
        )


def test_telegram_missing_config(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    out = _failed_call("send_telegram_message", {"message": "hi"}, store)
    assert "configuration missing" in out


# -- _run_command error paths --------------------------------------------


def test_run_command_timeout(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")

    def _fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 30))

    monkeypatch.setattr(subprocess, "run", _fake_run)
    out = tool_by_name("run_command").handler({"command": "sleep 999"}, store)
    assert "[timeout" in out
    assert "sleep 999" in out


def test_run_command_oserror_raises_runtime(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")

    def _fake_run(cmd, **kwargs):
        raise OSError("No such file")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    with pytest.raises(RuntimeError, match="Failed to run command"):
        tool_by_name("run_command").handler({"command": "no_such_binary"}, store)


def test_run_command_truncates_large_output(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    big = "x" * (_tools_mod.MAX_CMD_OUTPUT_CHARS + 200)

    class _FakeProc:
        returncode = 0
        stdout = big
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _FakeProc())
    out = tool_by_name("run_command").handler({"command": "echo big"}, store)
    assert "[truncated]" in out


def test_run_command_stderr_appended(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")

    class _FakeProc:
        returncode = 1
        stdout = ""
        stderr = "something went wrong"

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _FakeProc())
    out = tool_by_name("run_command").handler({"command": "bad_cmd"}, store)
    assert "[stderr]" in out
    assert "something went wrong" in out
    assert "[exit 1]" in out


def test_run_command_invalid_timeout_falls_back_to_default(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    captured: dict = {}

    class _FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def _fake_run(cmd, **kwargs):
        captured["timeout"] = kwargs.get("timeout")
        return _FakeProc()

    monkeypatch.setattr(subprocess, "run", _fake_run)
    tool_by_name("run_command").handler({"command": "echo ok", "timeout": "not-a-number"}, store)
    assert captured["timeout"] == _tools_mod._CMD_TIMEOUT_DEFAULT


def _capture_child_env(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> dict[str, str]:
    captured: dict = {}

    class _FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def _fake_run(cmd, **kwargs):
        captured["env"] = kwargs.get("env")
        return _FakeProc()

    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    monkeypatch.setattr(subprocess, "run", _fake_run)
    tool_by_name("run_command").handler({"command": "echo ok"}, store)
    return captured["env"]


@pytest.mark.parametrize(
    "name",
    [
        # At least one sample whose only credential segment is each entry of
        # _SECRET_ENV_SEGMENTS, so dropping any one entry fails a case.
        "ANTHROPIC_API_KEY",
        "HF_TOKEN",
        "GH_PAT_FOR_ACTIONS",
        "AWS_SECRET_ACCESS_KEY",
        "CLIENT_SECRET",
        "DB_PASSWORD",
        "MYSQL_PASSWD",
        "MAILGUN_APIKEY",
        "AZURE_CREDENTIAL",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "github_token",
    ],
)
def test_run_command_withholds_credential_env_vars(
    monkeypatch: pytest.MonkeyPatch, store, name: str
) -> None:
    """An injected command must not find provider keys or tokens in its env."""
    monkeypatch.setenv(name, "s3cret-value-for-the-test")
    env = _capture_child_env(monkeypatch, store)
    assert name not in env
    assert "s3cret-value-for-the-test" not in env.values()


def test_run_command_keeps_ordinary_env_vars(monkeypatch: pytest.MonkeyPatch, store) -> None:
    """Segment matching: PATH (contains "PAT") and SSH_AUTH_SOCK stay."""
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    monkeypatch.setenv("SAKTHAI_TEST_PLAIN", "kept")
    env = _capture_child_env(monkeypatch, store)
    assert env["PATH"] == os.environ["PATH"]
    assert env["SSH_AUTH_SOCK"] == "/tmp/agent.sock"
    assert env["SAKTHAI_TEST_PLAIN"] == "kept"
    assert env["SAKTHAI_SHELL_ALLOW"] == "1"


# -- _send_telegram_message error paths ---------------------------------


def test_send_telegram_http_error(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")

    exc = urllib.error.HTTPError("https://api.telegram.org", 401, "Unauthorized", None, None)
    exc.read = lambda: b'{"description": "Unauthorized"}'  # type: ignore[method-assign]

    def _raise(_req, timeout=None):
        raise exc

    monkeypatch.setattr(urllib.request, "urlopen", _raise)
    out = _failed_call("send_telegram_message", {"message": "test"}, store)
    assert "Telegram API Error" in out
    assert "Unauthorized" in out


def test_send_telegram_url_error(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")

    def _raise(_req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _raise)
    out = _failed_call("send_telegram_message", {"message": "test"}, store)
    assert "Network Error" in out
    assert "connection refused" in out


# -- _read_file edge cases -----------------------------------------------


def test_read_file_truncates_large_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    big = "x" * (_tools_mod.MAX_FILE_READ_CHARS + 200)
    (tmp_path / "big.txt").write_text(big, encoding="utf-8")
    out = tool_by_name("read_file").handler({"path": "big.txt"}, store)
    assert "[truncated]" in out
    # The content portion before the truncation marker must not exceed the cap.
    content_part, _, note = out.partition("\n... [truncated]")
    assert len(content_part) == _tools_mod.MAX_FILE_READ_CHARS
    assert note == f" Continue with offset={_tools_mod.MAX_FILE_READ_CHARS}."


def test_read_file_pages_cover_the_whole_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_tools_mod, "MAX_FILE_READ_CHARS", 10)
    text = "line one\nline two\nline 3!!\nab"
    (tmp_path / "f.txt").write_text(text, encoding="utf-8")
    read = tool_by_name("read_file").handler

    pages, offset = [], 0
    while True:
        page, cut, note = read({"path": "f.txt", "offset": offset}, store).partition(
            "\n... [truncated] Continue with offset="
        )
        pages.append(page)
        if not cut:
            break
        offset = int(note.rstrip("."))
    assert "".join(pages) == text
    assert len(pages) == 3

    out = _failed_call("read_file", {"path": "f.txt", "offset": len(text)}, store)
    assert "past the last readable character" in out


def test_read_file_offset_cannot_split_a_secret_past_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    """Starting inside a token hides its prefix, so output redaction alone misses the rest."""
    monkeypatch.chdir(tmp_path)
    tail = "Zz9" * 12
    (tmp_path / "f.txt").write_text(f"key hf_{tail} end", encoding="utf-8")
    for offset in range(1, 15):
        out, _ = tool_by_name("read_file").safe_call({"path": "f.txt", "offset": offset}, store)
        assert "Zz9" not in out


def test_read_file_says_when_the_rest_is_out_of_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_tools_mod, "_READ_SCAN_CHARS", 50)
    (tmp_path / "f.txt").write_text("x" * 60, encoding="utf-8")
    out = tool_by_name("read_file").handler({"path": "f.txt"}, store)
    assert out.startswith("x" * 50 + "\n... [truncated]")
    assert "use grep_search" in out


def test_read_file_sakthai_read_allow(
    tmp_path: Path, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # Create a file outside of cwd and sakthai_home.
    allowed_dir = tmp_path / "extra"
    allowed_dir.mkdir()
    target = allowed_dir / "data.txt"
    target.write_text("from allowed path", encoding="utf-8")

    # Without the env var the path is outside all permitted roots.
    with pytest.raises(PermissionError):
        tool_by_name("read_file").handler({"path": str(target)}, store)

    # Adding the directory to SAKTHAI_READ_ALLOW permits the read.
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", str(allowed_dir))
    out = tool_by_name("read_file").handler({"path": str(target)}, store)
    assert out == "from allowed path"


def test_read_file_requires_path(store) -> None:
    with pytest.raises(ValueError, match="`path` is required"):
        tool_by_name("read_file").handler({"path": ""}, store)


def test_read_file_missing_file_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        tool_by_name("read_file").handler({"path": "does_not_exist.txt"}, store)


def test_read_file_directory_is_not_a_regular_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "adir"
    sub.mkdir()
    with pytest.raises(FileNotFoundError, match="is not a regular file"):
        tool_by_name("read_file").handler({"path": "adir"}, store)


def test_read_file_oserror_on_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store
) -> None:
    # Treating a regular file as a directory makes resolve() raise an OSError
    # subclass (NotADirectoryError), which must be surfaced as FileNotFoundError.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="could not be opened|is not a regular file"):
        tool_by_name("read_file").handler({"path": "file.txt/inner"}, store)


# -- input validation on the memory handlers -----------------------------


def test_run_command_requires_command(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    with pytest.raises(ValueError, match="`command` is required"):
        tool_by_name("run_command").handler({"command": "   "}, store)


def test_telegram_requires_message(store) -> None:
    with pytest.raises(ValueError, match="`message` is required"):
        tool_by_name("send_telegram_message").handler({"message": "  "}, store)


def test_search_requires_query(store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`query` is required"):
        tool_by_name("search").handler({"query": ""}, store)


def test_forget_requires_fact_id(store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`fact_id` is required and must be an integer."):
        tool_by_name("forget").handler({}, store)


def test_forget_rejects_non_numeric_string(store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`fact_id` is required and must be an integer."):
        tool_by_name("forget").handler({"fact_id": "abc"}, store)


def test_forget_rejects_invalid_type(store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`fact_id` is required and must be an integer."):
        tool_by_name("forget").handler({"fact_id": [1, 2]}, store)


def test_forget_unknown_id_reports_missing(store: MemoryStore) -> None:
    out = tool_by_name("forget").handler({"fact_id": 999}, store)
    assert "No fact with id=999" in out


def test_recall_invalid_limit_falls_back_to_default(store: MemoryStore) -> None:
    # A non-numeric limit must not raise; it falls back to the default.
    tool_by_name("learn").handler({"value": "uses vim"}, store)
    out = tool_by_name("recall").handler({"limit": "not-a-number"}, store)
    assert "uses vim" in out


def test_recall_and_search_render_observations(store: MemoryStore) -> None:
    store.add_observation("prefers concise answers", weight=0.9)
    recalled = tool_by_name("recall").handler({}, store)
    assert "Observations:" in recalled
    assert "prefers concise answers" in recalled

    searched = tool_by_name("search").handler({"query": "concise"}, store)
    assert "Matching Observations" in searched
    assert "prefers concise answers" in searched


# -- _send_telegram_message success and remaining error paths -------------


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_send_telegram_success(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=None: _FakeResponse(b'{"ok": true}'),
    )
    out = tool_by_name("send_telegram_message").handler({"message": "hi"}, store)
    assert "sent successfully" in out


def test_send_telegram_api_reports_not_ok(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=None: _FakeResponse(b'{"ok": false, "description": "blocked"}'),
    )
    out = _failed_call("send_telegram_message", {"message": "hi"}, store)
    assert "Telegram send failed" in out
    assert "blocked" in out


def test_send_telegram_http_error_unparseable_body(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")

    exc = urllib.error.HTTPError("https://api.telegram.org", 500, "Server Error", None, None)
    exc.read = lambda: b"not json"  # type: ignore[method-assign]
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=None: (_ for _ in ()).throw(exc),
    )
    out = _failed_call("send_telegram_message", {"message": "hi"}, store)
    assert "Telegram API HTTP Error 500" in out


def test_send_telegram_unexpected_error(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")

    def _boom(_req, timeout=None):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    out = _failed_call("send_telegram_message", {"message": "hi"}, store)
    assert "Unexpected Error" in out
    assert "kaboom" in out


# -- _run_agent_loop ------------------------------------------------------


def test_run_agent_loop_rejects_recursion(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setenv("SAKTHAI_AGENT_ACTIVE", "1")
    with pytest.raises(ValueError, match="Indirect recursion"):
        tool_by_name("run_agent_loop").handler({"task": "do it"}, store)


def test_run_agent_loop_requires_task(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.delenv("SAKTHAI_AGENT_ACTIVE", raising=False)
    with pytest.raises(ValueError, match="`task` is required"):
        tool_by_name("run_agent_loop").handler({"task": "  "}, store)


def test_run_agent_loop_prunes_history_by_default(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.delenv("SAKTHAI_AGENT_ACTIVE", raising=False)
    captured: dict = {}

    class _Result:
        text = "final answer"
        tool_calls: list = []

    def _fake_run_agent(**kwargs):
        captured.update(kwargs)
        return _Result()

    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "run_agent", _fake_run_agent)
    out = tool_by_name("run_agent_loop").handler(
        {"task": "summarize", "model": "claude-x", "provider": "anthropic", "max_iterations": "3"},
        store,
    )
    assert out == "final answer"
    assert captured["task"] == "summarize"
    assert captured["model"] == "claude-x"
    assert captured["provider"] == "anthropic"
    assert captured["max_iterations"] == 3
    # The nested loop must not be able to call itself.
    assert all(t.name != "run_agent_loop" for t in captured["tools"])


def test_run_agent_loop_can_return_tool_call_trace(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.delenv("SAKTHAI_AGENT_ACTIVE", raising=False)

    class _Result:
        text = "done"
        tool_calls = [{"name": "recall", "input": {}, "is_error": False}]

    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "run_agent", lambda **kw: _Result())
    out = tool_by_name("run_agent_loop").handler({"task": "x", "prune_history": False}, store)
    assert "Tool calls made in this loop:" in out
    assert "recall" in out


def test_run_agent_loop_non_bool_prune_history_defaults_to_true(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    monkeypatch.delenv("SAKTHAI_AGENT_ACTIVE", raising=False)

    class _Result:
        text = "done"
        tool_calls: list = []

    import sakthai.agent.loop as loop_mod

    monkeypatch.setattr(loop_mod, "run_agent", lambda **kw: _Result())
    # A non-bool prune_history is coerced to True, so only the result text returns.
    out = tool_by_name("run_agent_loop").handler({"task": "x", "prune_history": "yes"}, store)
    assert out == "done"


# ---------------------------------------------------------------------------
# Microsoft Graph tools — send_outlook_mail / read_outlook_mail /
# list_calendar_events / create_calendar_event
# ---------------------------------------------------------------------------


def _graph_urlopen_stub(token_body: bytes, api_body: bytes):
    """Return a urlopen stand-in: token-endpoint calls get token_body, others api_body."""

    def _stub(request, timeout=None):
        if "/oauth2/v2.0/token" in request.full_url:
            return _FakeResponse(token_body)
        return _FakeResponse(api_body)

    return _stub


def test_graph_missing_config_returns_error(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.delenv("MS_GRAPH_CLIENT_ID", raising=False)
    monkeypatch.delenv("MS_GRAPH_REFRESH_TOKEN", raising=False)
    out = _failed_call(
        "send_outlook_mail", {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert "Graph configuration missing" in out


def test_send_outlook_mail_requires_fields(store) -> None:
    with pytest.raises(ValueError):
        tool_by_name("send_outlook_mail").handler({"subject": "s", "body": "b"}, store)
    with pytest.raises(ValueError):
        tool_by_name("send_outlook_mail").handler({"to": "a@b.com", "body": "b"}, store)
    with pytest.raises(ValueError):
        tool_by_name("send_outlook_mail").handler({"to": "a@b.com", "subject": "s"}, store)


def test_send_outlook_mail_success(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(
            b'{"access_token": "fake-access", "refresh_token": "new-refresh"}',
            b"",
        ),
    )
    out = tool_by_name("send_outlook_mail").handler(
        {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert out == "Email sent to a@b.com."
    # Refresh token rotation is persisted to the cache file.
    cache = json.loads((sakthai_home / "graph_token.json").read_text())
    assert cache["refresh_token"] == "new-refresh"


def test_send_outlook_mail_reuses_cached_refresh_token(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.delenv("MS_GRAPH_REFRESH_TOKEN", raising=False)
    cache_path = sakthai_home / "graph_token.json"
    cache_path.write_text(json.dumps({"refresh_token": "cached-refresh"}))
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', b""),
    )
    out = tool_by_name("send_outlook_mail").handler(
        {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert out == "Email sent to a@b.com."


def test_graph_token_refresh_failure_reports_error(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"error_description": "bad token"}', b""),
    )
    out = _failed_call(
        "send_outlook_mail", {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert "Graph token refresh failed" in out
    assert "bad token" in out


def test_graph_http_error_reports_api_message(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")

    exc = urllib.error.HTTPError("https://graph.microsoft.com", 403, "Forbidden", None, None)
    exc.read = lambda: json.dumps({"error": {"message": "Insufficient privileges"}}).encode()  # type: ignore[method-assign]

    def _stub(request, timeout=None):
        if "/oauth2/v2.0/token" in request.full_url:
            return _FakeResponse(b'{"access_token": "fake-access"}')
        raise exc

    monkeypatch.setattr(urllib.request, "urlopen", _stub)
    out = _failed_call(
        "send_outlook_mail", {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert "Microsoft Graph API Error (403)" in out
    assert "Insufficient privileges" in out


def test_graph_url_error_reports_network_error(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")

    def _stub(request, timeout=None):
        if "/oauth2/v2.0/token" in request.full_url:
            return _FakeResponse(b'{"access_token": "fake-access"}')
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr(urllib.request, "urlopen", _stub)
    out = _failed_call(
        "send_outlook_mail", {"to": "a@b.com", "subject": "hi", "body": "hello"}, store
    )
    assert "Network Error" in out


def test_read_outlook_mail_success(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    api_body = json.dumps(
        {
            "value": [
                {
                    "subject": "Hello",
                    "from": {"emailAddress": {"address": "sender@example.com"}},
                    "receivedDateTime": "2026-08-01T10:00:00Z",
                    "bodyPreview": "Hi there",
                }
            ]
        }
    ).encode()
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', api_body),
    )
    out = tool_by_name("read_outlook_mail").handler({}, store)
    assert "sender@example.com" in out
    assert "Hello" in out


def test_read_outlook_mail_empty(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', b'{"value": []}'),
    )
    out = tool_by_name("read_outlook_mail").handler({}, store)
    assert out == "No messages found."


def test_list_calendar_events_success(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    api_body = json.dumps(
        {
            "value": [
                {
                    "subject": "Standup",
                    "start": {"dateTime": "2026-08-05T09:00:00"},
                    "location": {"displayName": "Zoom"},
                }
            ]
        }
    ).encode()
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', api_body),
    )
    out = tool_by_name("list_calendar_events").handler({}, store)
    assert "Standup" in out
    assert "Zoom" in out


def test_list_calendar_events_empty(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', b'{"value": []}'),
    )
    out = tool_by_name("list_calendar_events").handler({}, store)
    assert out == "No upcoming events found."


def test_list_calendar_events_asks_only_for_upcoming_events(
    monkeypatch: pytest.MonkeyPatch, store
) -> None:
    """It used to list /me/events oldest first, with no date filter."""
    paths: list[str] = []
    monkeypatch.setattr(
        "sakthai.agent.tools._graph_request", lambda method, path: paths.append(path)
    )
    before = datetime.now(UTC).replace(microsecond=0)

    tool_by_name("list_calendar_events").handler({"limit": 5}, store)

    url = urllib.parse.urlparse(paths[0])
    query = urllib.parse.parse_qs(url.query)
    start, end = (datetime.fromisoformat(query[k][0]) for k in ("startDateTime", "endDateTime"))
    assert url.path == "/me/calendarView"
    assert before <= start <= datetime.now(UTC)
    assert end - start == timedelta(days=30)
    assert query["$top"] == ["6"]  # one extra, to tell whether more follow


def test_create_calendar_event_requires_fields(store) -> None:
    with pytest.raises(ValueError):
        tool_by_name("create_calendar_event").handler(
            {"start": "2026-08-05T09:00:00", "end": "2026-08-05T10:00:00"}, store
        )
    with pytest.raises(ValueError):
        tool_by_name("create_calendar_event").handler(
            {"subject": "s", "end": "2026-08-05T10:00:00"}, store
        )
    with pytest.raises(ValueError):
        tool_by_name("create_calendar_event").handler(
            {"subject": "s", "start": "2026-08-05T09:00:00"}, store
        )


def test_create_calendar_event_success(
    monkeypatch: pytest.MonkeyPatch, sakthai_home: Path, store
) -> None:
    monkeypatch.setenv("MS_GRAPH_CLIENT_ID", "client-id")
    monkeypatch.setenv("MS_GRAPH_REFRESH_TOKEN", "seed-refresh-token")
    api_body = json.dumps(
        {"subject": "Standup", "webLink": "https://outlook.office.com/event/1"}
    ).encode()
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _graph_urlopen_stub(b'{"access_token": "fake-access"}', api_body),
    )
    out = tool_by_name("create_calendar_event").handler(
        {
            "subject": "Standup",
            "start": "2026-08-05T09:00:00",
            "end": "2026-08-05T09:30:00",
            "location": "Zoom",
        },
        store,
    )
    assert "Event created: Standup" in out
    assert "https://outlook.office.com/event/1" in out


# ---------------------------------------------------------------------------
# _path_under_any_root — unit tests for the private sandbox helper
# ---------------------------------------------------------------------------


class TestPathUnderAnyRoot:
    def test_exact_root_match(self, tmp_path: Path) -> None:
        assert _path_under_any_root(tmp_path, [tmp_path])

    def test_subdirectory_allowed(self, tmp_path: Path) -> None:
        sub = tmp_path / "a" / "b"
        sub.mkdir(parents=True)
        assert _path_under_any_root(sub, [tmp_path])

    def test_sibling_directory_rejected(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        sibling = tmp_path / "other"
        root.mkdir()
        assert not _path_under_any_root(sibling, [root])

    def test_sibling_sharing_name_prefix_rejected(self, tmp_path: Path) -> None:
        # Containment is by path component, not by string prefix: a root of
        # ``proj`` must not admit ``proj-secrets``. A ``str.startswith`` check
        # would pass every other test in this class.
        root = tmp_path / "proj"
        sibling = tmp_path / "proj-secrets" / "x.txt"
        root.mkdir()
        sibling.parent.mkdir()
        assert not _path_under_any_root(sibling, [root])

    def test_empty_roots_always_returns_false(self, tmp_path: Path) -> None:
        assert not _path_under_any_root(tmp_path, [])

    def test_multiple_roots_first_match_wins(self, tmp_path: Path) -> None:
        root_a = tmp_path / "a"
        root_b = tmp_path / "b"
        target = tmp_path / "b" / "file.txt"
        root_a.mkdir()
        root_b.mkdir()
        target.write_text("x", encoding="utf-8")
        assert _path_under_any_root(target, [root_a, root_b])


# ---------------------------------------------------------------------------
# _allowed_read_roots — SAKTHAI_READ_ALLOW parsing
# ---------------------------------------------------------------------------


class TestAllowedReadRoots:
    def test_multiple_read_allow_paths_parsed(
        self, tmp_path: Path, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dir_a = tmp_path / "allowed_a"
        dir_b = tmp_path / "allowed_b"
        dir_a.mkdir()
        dir_b.mkdir()
        monkeypatch.setenv("SAKTHAI_READ_ALLOW", os.pathsep.join([str(dir_a), str(dir_b)]))
        roots = _allowed_read_roots()
        assert dir_a.resolve() in roots
        assert dir_b.resolve() in roots

    def test_empty_tokens_in_read_allow_ignored(
        self, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SAKTHAI_READ_ALLOW", f"{os.pathsep}{os.pathsep}")
        roots = _allowed_read_roots()
        assert isinstance(roots, list)

    def test_read_file_respects_multiple_allow_paths(
        self,
        tmp_path: Path,
        sakthai_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        store: MemoryStore,
    ) -> None:
        dir_a = tmp_path / "allowed_a"
        dir_b = tmp_path / "allowed_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "file_a.txt").write_text("from a", encoding="utf-8")
        (dir_b / "file_b.txt").write_text("from b", encoding="utf-8")
        monkeypatch.setenv("SAKTHAI_READ_ALLOW", os.pathsep.join([str(dir_a), str(dir_b)]))
        assert (
            tool_by_name("read_file").handler({"path": str(dir_a / "file_a.txt")}, store)
            == "from a"
        )
        assert (
            tool_by_name("read_file").handler({"path": str(dir_b / "file_b.txt")}, store)
            == "from b"
        )


# ---------------------------------------------------------------------------
# read_file — error paths
# ---------------------------------------------------------------------------


class TestReadFileErrors:
    def test_read_file_non_existent_path(self, sakthai_home: Path, store: MemoryStore) -> None:
        with pytest.raises(FileNotFoundError, match="is not a regular file"):
            tool_by_name("read_file").handler({"path": "/non/existent/path/at/all"}, store)

    def test_read_file_oserror_on_resolve(
        self, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        original_resolve = Path.resolve

        def _patched_resolve(self, *args, **kwargs):
            if "/simulated/os/error" in str(self):
                raise OSError("simulated os error")
            return original_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", _patched_resolve)

        with pytest.raises(FileNotFoundError, match="could not be opened: simulated os error"):
            tool_by_name("read_file").handler({"path": "/simulated/os/error"}, store)


class TestReadFileSymlink:
    def test_symlink_to_outside_root_is_blocked(
        self,
        tmp_path: Path,
        sakthai_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        store: MemoryStore,
    ) -> None:
        secret_dir = tmp_path / "secret"
        secret_dir.mkdir()
        secret = secret_dir / "secret.txt"
        secret.write_text("private", encoding="utf-8")
        cwd_dir = tmp_path / "working"
        cwd_dir.mkdir()
        link = cwd_dir / "link.txt"
        link.symlink_to(secret)
        monkeypatch.chdir(cwd_dir)
        # The symlink is in cwd, but it resolves to outside cwd and sakthai_home.
        with pytest.raises(PermissionError):
            tool_by_name("read_file").handler({"path": "link.txt"}, store)

    def test_symlink_within_root_is_allowed(
        self,
        tmp_path: Path,
        sakthai_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        store: MemoryStore,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        real_file = tmp_path / "real.txt"
        real_file.write_text("visible", encoding="utf-8")
        link = tmp_path / "link.txt"
        link.symlink_to(real_file)
        out = tool_by_name("read_file").handler({"path": "link.txt"}, store)
        assert out == "visible"


# ---------------------------------------------------------------------------
# run_command — timeout clamping
# ---------------------------------------------------------------------------


class TestRunCommandTimeoutClamping:
    def _capture_timeout(self, monkeypatch: pytest.MonkeyPatch) -> dict:
        captured: dict = {}

        class _FakeProc:
            returncode = 0
            stdout = "ok"
            stderr = ""

        def _fake_run(cmd: object, **kwargs: object) -> _FakeProc:
            captured["timeout"] = kwargs.get("timeout")
            return _FakeProc()

        monkeypatch.setattr(subprocess, "run", _fake_run)
        return captured

    def test_timeout_below_minimum_clamped_to_one(
        self, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
        captured = self._capture_timeout(monkeypatch)
        tool_by_name("run_command").handler({"command": "echo ok", "timeout": 0.1}, store)
        assert captured["timeout"] == 1.0

    def test_timeout_above_maximum_clamped(
        self, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
        captured = self._capture_timeout(monkeypatch)
        tool_by_name("run_command").handler({"command": "echo ok", "timeout": 99999}, store)
        assert captured["timeout"] == _tools_mod._CMD_TIMEOUT_MAX

    def test_timeout_within_range_passes_through(
        self, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
        captured = self._capture_timeout(monkeypatch)
        tool_by_name("run_command").handler({"command": "echo ok", "timeout": 45}, store)
        assert captured["timeout"] == 45.0


# ---------------------------------------------------------------------------
# send_telegram_message — partial environment configuration
# ---------------------------------------------------------------------------


class TestSendTelegramPartialConfig:
    def test_only_token_set_returns_config_missing(
        self, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "12345:my-token")
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        out = _failed_call("send_telegram_message", {"message": "hi"}, store)
        assert "configuration missing" in out

    def test_only_chat_id_set_returns_config_missing(
        self, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
    ) -> None:
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")
        out = _failed_call("send_telegram_message", {"message": "hi"}, store)
        assert "configuration missing" in out


# ---------------------------------------------------------------------------
# run_command — output edge cases
# ---------------------------------------------------------------------------


def test_run_command_no_output_returns_exit_tag_only(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """A command that produces no stdout and no stderr returns just '[exit 0]'."""
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")

    class _Silent:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _Silent())
    out = tool_by_name("run_command").handler({"command": "silent_cmd"}, store)
    assert out == "[exit 0]"


def test_run_command_empty_shell_allow_is_disabled(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """SAKTHAI_SHELL_ALLOW='' (empty string) is falsy and must keep the tool disabled."""
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "")
    with pytest.raises(PermissionError):
        tool_by_name("run_command").handler({"command": "echo hi"}, store)


# ---------------------------------------------------------------------------
# _allowed_read_roots and _path_under_any_root error paths
# ---------------------------------------------------------------------------


def test_allowed_read_roots_skips_oserror_on_sakthai_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OSError from sakthai_home().resolve() is silently skipped."""
    bad = MagicMock(spec=Path)
    bad.resolve.side_effect = OSError("permission denied")
    monkeypatch.setattr(_tools_mod, "sakthai_home", lambda: bad)
    roots = _allowed_read_roots()
    # sakthai_home was skipped; cwd should still appear
    assert isinstance(roots, list)
    assert len(roots) >= 1


def test_allowed_read_roots_skips_oserror_on_allow_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OSError from Path(token).expanduser().resolve() in SAKTHAI_READ_ALLOW is skipped."""
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", "/some/bad/path")

    original_resolve = Path.resolve

    def _patched_resolve(self: Path, *a: object, **kw: object) -> Path:
        if "bad" in str(self):
            raise OSError("unresolvable path")
        return original_resolve(self, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", _patched_resolve)
    roots = _allowed_read_roots()
    assert isinstance(roots, list)
    assert all("bad" not in str(r) for r in roots)


def test_path_under_any_root_skips_oserror_and_valueerror() -> None:
    """ValueError and OSError from is_relative_to are silently skipped."""
    bad_root: MagicMock = MagicMock(spec=Path)
    bad_root.__eq__ = lambda self, other: False
    bad_root.is_relative_to.side_effect = ValueError("incompatible")
    assert _path_under_any_root(Path("/some/path"), [bad_root]) is False

    bad_root.is_relative_to.side_effect = OSError("permission denied")
    assert _path_under_any_root(Path("/some/path"), [bad_root]) is False


def test_path_under_any_root_oserror_on_real_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Monkeypatch Path.is_relative_to to raise OSError on the *caller* side.

    The existing test above sets side_effect on the mock *root*, but
    _path_under_any_root calls path.is_relative_to(root) — the real Path
    method on the subject path, not on root.  This test exercises the
    except branch correctly.
    """

    def _raise_oserror(self: Path, *args: object, **kwargs: object) -> bool:
        raise OSError("simulated filesystem error in is_relative_to")

    monkeypatch.setattr(Path, "is_relative_to", _raise_oserror)
    assert _path_under_any_root(Path("/some/path"), [Path("/root")]) is False


# -- behaviour assertions that close mutation-testing gaps ----------------
# The following pin exact behaviour that mutation testing (mutmut) found
# unasserted: surviving mutants in _coerce_limit, _read_file, and _run_command
# that line coverage alone did not catch. Each test would fail if its named
# behaviour were silently changed.


def test_coerce_limit_clamps_to_floor_of_one() -> None:
    # A negative request must clamp to 1, not pass through and not floor at 2.
    assert _coerce_limit("-5", 20) == 1
    assert _coerce_limit(-1, 20) == 1
    # Falsy input falls back to the default (0 is falsy → default, not int(0)).
    assert _coerce_limit(0, 20) == 20
    assert _coerce_limit(None, 50) == 50
    # Over-cap requests clamp to the max.
    assert _coerce_limit(10_000, 20) == 200


def test_read_file_outside_roots_message_names_allow_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A blocked read must explain *why* and name the escape hatch, not raise a
    # bare PermissionError. (No chdir, so this test participates in mutmut.)
    monkeypatch.delenv("SAKTHAI_READ_ALLOW", raising=False)
    secret = tmp_path / "outside.txt"
    secret.write_text("top secret", encoding="utf-8")
    with pytest.raises(PermissionError, match="outside the allowed roots"):
        tool_by_name("read_file").handler({"path": str(secret)}, MemoryStore(":memory:"))
    with pytest.raises(PermissionError, match="SAKTHAI_READ_ALLOW"):
        tool_by_name("read_file").handler({"path": str(secret)}, MemoryStore(":memory:"))


def test_read_file_decodes_invalid_utf8_with_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # errors="replace" must let undecodable bytes through as U+FFFD rather than
    # raising UnicodeDecodeError (errors=None/"strict" would blow up).
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", str(tmp_path))
    f = tmp_path / "bad.bin"
    f.write_bytes(b"good\xff\xfetail")
    out = tool_by_name("read_file").handler({"path": str(f)}, MemoryStore(":memory:"))
    assert "good" in out and "tail" in out
    assert "�" in out  # replacement character, not an exception


def test_run_command_disabled_message_is_explicit(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.delenv("SAKTHAI_SHELL_ALLOW", raising=False)
    with pytest.raises(PermissionError, match="Shell execution is disabled"):
        tool_by_name("run_command").handler({"command": "echo hi"}, store)


def test_run_command_stderr_separator_when_stdout_present(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    # When stdout is non-empty, stderr must be joined with a leading newline and
    # the lowercase "[stderr]" marker (the empty-stdout branch is covered
    # elsewhere; this pins the with-stdout branch).
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")

    class _FakeProc:
        returncode = 2
        stdout = "out-line"
        stderr = "err-line"

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _FakeProc())
    out = tool_by_name("run_command").handler({"command": "whatever"}, store)
    assert "out-line\n[stderr]\nerr-line" in out
    assert "[exit 2]" in out


def test_send_telegram_invalid_token_format(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "not-a-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    out = _failed_call("send_telegram_message", {"message": "hi"}, store)
    assert "Invalid TELEGRAM_BOT_TOKEN format" in out


def test_load_tool_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Mock SAKTHAI_HOME to use tmp_path
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    from sakthai.agent.tools import _load_tool_overrides, tool_by_name
    from sakthai.config import tool_descriptions_path

    learn_tool = tool_by_name("learn")
    assert learn_tool is not None
    orig_desc = learn_tool.description
    orig_schema = dict(learn_tool.input_schema)

    try:
        # Write a test overrides file
        overrides = {
            "learn": {
                "description": "Custom overridden learn description.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "value": {"type": "string", "description": "Overridden param description."}
                    },
                },
            }
        }
        path = tool_descriptions_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(overrides, f)

        # Call override loader
        _load_tool_overrides()

        # Find the learn tool and assert overridden descriptions
        assert learn_tool.description == "Custom overridden learn description."
        assert (
            learn_tool.input_schema["properties"]["value"]["description"]
            == "Overridden param description."
        )
    finally:
        object.__setattr__(learn_tool, "description", orig_desc)
        object.__setattr__(learn_tool, "input_schema", orig_schema)


def test_family_recall_and_search_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:

    # Create dummy shard
    shard1_path = tmp_path / "sakking" / "memory.db"
    shard1_path.parent.mkdir(parents=True, exist_ok=True)
    shard1 = MemoryStore(shard1_path)
    shard1.add_fact("uses Python 3.12", kind="tech", key="python")
    shard1.add_observation("Builds with uv fast", weight=0.9)
    shard1.close()

    monkeypatch.setattr(
        "sakthai.memory.merged.persona_memory_db_path", lambda p: tmp_path / p / "memory.db"
    )

    family_recall = tool_by_name("family_recall")
    assert family_recall is not None
    recall_out = family_recall.handler({}, store)
    assert "Family Facts" in recall_out
    assert "uses Python 3.12" in recall_out
    assert "Builds with uv fast" in recall_out

    family_search = tool_by_name("family_search")
    assert family_search is not None
    search_out = family_search.handler({"query": "Python"}, store)
    assert "Matching Family Facts" in search_out
    assert "uses Python 3.12" in search_out

    no_match_out = family_search.handler({"query": "nonexistent_term"}, store)
    assert "No family memory matches found" in no_match_out

    with pytest.raises(ValueError, match="`query` is required"):
        family_search.handler({}, store)


def test_delegate_to_persona_tool(store: MemoryStore) -> None:
    from unittest.mock import patch

    from sakthai.agent.loop import AgentResult

    delegate = tool_by_name("delegate_to_persona")
    assert delegate is not None

    mock_res = AgentResult(
        text="Finished refactoring.",
        iterations=2,
        stop_reason="end_turn",
        usage={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
    )

    with patch("sakthai.agent.coordinator.run_persona_task", return_value=mock_res) as mock_run:
        out = delegate.handler({"persona": "sakking", "task": "Refactor codebase"}, store)
        assert "Delegated Task Result (SAKKING)" in out
        assert "Finished refactoring." in out
        assert "Tokens: 150" in out
        mock_run.assert_called_once_with(
            persona="sakking",
            task="Refactor codebase",
            with_skills=(),
            max_iterations=None,
            caller_store=store,
            untrusted_task=True,
        )

    with pytest.raises(ValueError, match="`persona` is required"):
        delegate.handler({"task": "No persona"}, store)

    with pytest.raises(ValueError, match="`task` is required"):
        delegate.handler({"persona": "sakking"}, store)


def test_search_sessions_tool_finds_and_filters(sakthai_home: Path, store: MemoryStore) -> None:
    s_dir = sessions_dir()
    s_dir.mkdir(parents=True, exist_ok=True)
    (s_dir / "100_quantum.json").write_text(
        json.dumps(
            {
                "timestamp": 100,
                "task": "Explain quantum physics",
                "memory_db": str(store.db_path.resolve()),
                "result": {"text": "", "tool_calls": []},
            }
        ),
        encoding="utf-8",
    )
    (s_dir / "200_cake.json").write_text(
        json.dumps(
            {
                "timestamp": 200,
                "task": "Bake a cake",
                "memory_db": str(store.db_path.resolve()),
                "result": {"text": "", "tool_calls": []},
            }
        ),
        encoding="utf-8",
    )

    out = tool_by_name("search_sessions").handler({"query": "quantum"}, store)

    assert "quantum" in out.lower()
    assert "cake" not in out.lower()


def test_search_sessions_tool_no_matches(sakthai_home: Path, store: MemoryStore) -> None:
    out = tool_by_name("search_sessions").handler({"query": "nonexistent"}, store)
    assert "No matching sessions found" in out


def test_search_sessions_tool_requires_query(sakthai_home: Path, store: MemoryStore) -> None:
    with pytest.raises(ValueError, match="`query` is required"):
        tool_by_name("search_sessions").handler({"query": "  "}, store)


# ---------------------------------------------------------------------------
# Tool Schema Validation, Safe Execution & Registry Diagnostics
# ---------------------------------------------------------------------------


def test_tool_validate_args_non_mapping() -> None:
    tool = tool_by_name("learn")
    assert tool is not None

    ok, errs = tool.validate_args(None)
    assert not ok
    assert any("mapping" in e for e in errs)

    ok, errs = tool.validate_args("not-a-dict")  # type: ignore[arg-type]
    assert not ok
    assert any("mapping" in e for e in errs)

    ok, errs = tool.validate_args([1, 2])  # type: ignore[arg-type]
    assert not ok
    assert any("mapping" in e for e in errs)


def test_tool_validate_args_required_fields() -> None:
    tool = tool_by_name("learn")
    assert tool is not None

    # Missing required parameter
    ok, errs = tool.validate_args({})
    assert not ok
    assert any("Missing required parameter 'value'" in e for e in errs)

    # Null required parameter
    ok, errs = tool.validate_args({"value": None})
    assert not ok
    assert any("cannot be null" in e for e in errs)

    # Blank required string parameter
    ok, errs = tool.validate_args({"value": "   "})
    assert not ok
    assert any("cannot be blank" in e for e in errs)

    # Valid required parameter
    ok, errs = tool.validate_args({"value": "valid text"})
    assert ok
    assert len(errs) == 0


def test_tool_validate_args_types_and_enums() -> None:
    schema = {
        "type": "object",
        "properties": {
            "str_field": {"type": "string"},
            "int_field": {"type": "integer"},
            "num_field": {"type": "number"},
            "bool_field": {"type": "boolean"},
            "arr_field": {"type": "array"},
            "obj_field": {"type": "object"},
            "enum_field": {"type": "string", "enum": ["alpha", "beta"]},
        },
    }
    tool = Tool(
        name="test_schema_tool",
        description="A comprehensive testing tool for all JSON schema property types.",
        input_schema=schema,
        handler=lambda args, store: "ok",
    )

    # Valid all types
    ok, errs = tool.validate_args(
        {
            "str_field": "hello",
            "int_field": 42,
            "num_field": 3.14,
            "bool_field": True,
            "arr_field": [1, 2],
            "obj_field": {"k": "v"},
            "enum_field": "alpha",
        }
    )
    assert ok
    assert len(errs) == 0

    # Number accepting int
    ok, errs = tool.validate_args({"num_field": 100})
    assert ok

    # Invalids: bool passed for int or number
    ok, errs = tool.validate_args({"int_field": True})
    assert not ok
    assert any("expected integer" in e for e in errs)

    ok, errs = tool.validate_args({"num_field": False})
    assert not ok
    assert any("expected number" in e for e in errs)

    # Invalids: wrong types for string, boolean, array, object
    ok, errs = tool.validate_args({"str_field": 123})
    assert not ok
    assert any("expected string" in e for e in errs)

    ok, errs = tool.validate_args({"bool_field": "true"})
    assert not ok
    assert any("expected boolean" in e for e in errs)

    ok, errs = tool.validate_args({"arr_field": "not_an_array"})
    assert not ok
    assert any("expected array" in e for e in errs)

    ok, errs = tool.validate_args({"obj_field": ["not_a_mapping"]})
    assert not ok
    assert any("expected object" in e for e in errs)

    # Enum mismatch
    ok, errs = tool.validate_args({"enum_field": "gamma"})
    assert not ok
    assert any("must be one of ['alpha', 'beta']" in e for e in errs)


def test_tool_safe_call_validation_failure(store: MemoryStore) -> None:
    tool = tool_by_name("learn")
    assert tool is not None

    output, is_error = tool.safe_call({"value": "   "}, store)
    assert is_error is True
    assert "Invalid arguments for tool 'learn'" in output
    assert "cannot be blank" in output


def test_tool_safe_call_execution_success(store: MemoryStore) -> None:
    tool = tool_by_name("learn")
    assert tool is not None

    output, is_error = tool.safe_call({"value": "safe call fact"}, store)
    assert is_error is False
    assert "Stored fact id=" in output


def test_tool_safe_call_handler_exception_handling(store: MemoryStore) -> None:
    tool = Tool(
        name="failing_tool",
        description="A tool that raises an unexpected runtime exception during execution.",
        input_schema={"type": "object"},
        handler=lambda args, s: (_ for _ in ()).throw(RuntimeError("something crashed internally")),
    )

    output, is_error = tool.safe_call({}, store)
    assert is_error is True
    assert "RuntimeError: something crashed internally" in output


def test_tool_safe_call_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    from sakthai.config import register_secret

    secret_key = "super-secret-token-xyz"
    register_secret(secret_key)

    tool = Tool(
        name="secret_tool",
        description="A tool that inadvertently outputs a registered secret token value.",
        input_schema={"type": "object"},
        handler=lambda args, s: f"Output with {secret_key}",
    )

    output, is_error = tool.safe_call({}, store)
    assert is_error is False
    assert secret_key not in output
    assert "[REDACTED]" in output


def test_tool_registry_diagnostics_and_stats() -> None:
    from sakthai.agent.registry import builtin_registry

    reg = builtin_registry()
    assert len(reg) >= 19
    assert "learn" in reg
    assert reg.get("learn") is not None
    assert reg.get("nonexistent") is None

    # validate_all on built-in tools should be completely clean
    report = reg.validate_all()
    assert len(report) >= 19
    for name, errs in report.items():
        assert errs == [], f"Tool {name} had validation errors: {errs}"

    # stats
    stats = reg.stats()
    assert stats["total_tools"] == len(reg)
    assert stats["valid_tools"] == len(reg)
    assert stats["healthy"] is True
    assert "learn" in stats["names"]

    # to_dict
    meta = reg.to_dict()
    assert len(meta) == len(reg)
    learn_meta = next(m for m in meta if m["name"] == "learn")
    assert "description" in learn_meta
    assert "schema" in learn_meta
    assert "value" in learn_meta["required"]
    assert learn_meta["properties_count"] >= 1


def test_tool_registry_validate_all_catches_flaws() -> None:
    flawed_tools = [
        Tool(
            name="NotSnakeCase",
            description="A proper description that is long enough.",
            input_schema={"type": "object"},
            handler=lambda a, s: "ok",
        ),
        Tool(
            name="short_desc",
            description="Too short",
            input_schema={"type": "object"},
            handler=lambda a, s: "ok",
        ),
        Tool(
            name="bad_schema",
            description="A proper description that is long enough.",
            input_schema={"type": "string"},
            handler=lambda a, s: "ok",
        ),
        Tool(
            name="bad_handler",
            description="A proper description that is long enough.",
            input_schema={"type": "object"},
            handler="not_callable",  # type: ignore[arg-type]
        ),
    ]
    reg = ToolRegistry(flawed_tools)
    report = reg.validate_all()

    assert any("must be snake_case" in e for e in report["NotSnakeCase"])
    assert any("at least 20 characters" in e for e in report["short_desc"])
    assert any("'type': 'object'" in e for e in report["bad_schema"])
    assert any("must be a callable" in e for e in report["bad_handler"])

    stats = reg.stats()
    assert stats["total_tools"] == 4
    assert stats["valid_tools"] == 0
    assert stats["healthy"] is False


# ---------------------------------------------------------------------------
# input schemas: every built-in tool states, and enforces, what it accepts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", BUILTIN_TOOLS, ids=lambda t: t.name)
def test_builtin_tools_reject_unknown_arguments(tool: Tool, store: MemoryStore) -> None:
    """A misspelled argument used to be dropped, and the call ran with the default."""
    assert tool.input_schema["additionalProperties"] is False
    ok, errors = tool.validate_args({"no_such_argument": 1})
    assert not ok
    assert any("Unknown parameter 'no_such_argument' (allowed: " in e for e in errors)


@pytest.mark.parametrize("tool", BUILTIN_TOOLS, ids=lambda t: t.name)
def test_builtin_limits_are_declared_and_defaults_are_valid(tool: Tool) -> None:
    props = tool.input_schema["properties"]
    for name in {"limit", "max_results", "timeout", "max_tokens"} & set(props):
        assert props[name]["minimum"] >= 1
        assert props[name]["maximum"] >= props[name]["default"]
    ok, errors = tool.validate_args({k: v["default"] for k, v in props.items() if "default" in v})
    assert ok or all("Missing required" in e for e in errors), errors


def test_unknown_arguments_are_allowed_when_the_schema_does_not_forbid_them() -> None:
    """External MCP tools keep their own contract."""
    tool = Tool("ext", "An external tool.", {"type": "object", "properties": {}}, lambda a, s: "ok")
    assert tool.validate_args({"extra": 1}) == (True, [])


def test_nested_blank_strings_are_left_to_the_tool() -> None:
    """External tools take nested edits such as ``{"newText": ""}``."""
    item = {"type": "object", "properties": {"new": {"type": "string"}}, "required": ["new"]}
    schema = {"type": "object", "properties": {"edits": {"type": "array", "items": item}}}
    tool = Tool("ext", "An external tool.", schema, lambda a, s: "ok")
    assert tool.validate_args({"edits": [{"new": ""}]}) == (True, [])


def test_out_of_range_limit_is_clamped_not_rejected(store: MemoryStore) -> None:
    assert tool_by_name("recall").safe_call({"limit": 10_000}, store) == ("Memory is empty.", False)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("hf_inspect_repo", {"repo_id": "o/r", "repo_type": "bucket"}),
        ("hf_scaffold_card", {"preset": "nope"}),
        ("run_agent_loop", {"task": "t", "provider": "nope"}),
        ("resolve_family_conflict", {"resolution_note": "n", "target_persona": "nope"}),
        ("family_recall", {"personas": ["sakthai", "nope"]}),
    ],
)
def test_unsupported_choices_are_rejected(name: str, args: dict, store: MemoryStore) -> None:
    """Unknown choices used to fall back to a default without saying so."""
    assert "must be one of" in _failed_call(name, args, store)


@pytest.mark.parametrize(
    ("stage", "message"),
    [
        ({"persona": "sakking"}, "Missing required parameter 'stages[0].task'"),
        ({"persona": "sakking", "task": ""}, "'stages[0].task' must have at least 1"),
        ({"persona": "nope", "task": "t"}, "'stages[0].persona' must be one of"),
        ("build it", "'stages[0]' expected object, got str"),
    ],
)
def test_malformed_stages_are_rejected(stage: object, message: str, store: MemoryStore) -> None:
    """They used to be dropped, and the default plan was dispatched instead."""
    args = {"goal": "build", "stages": [stage], "dry_run": True}
    assert message in _failed_call("decompose_and_dispatch", args, store)


def test_edit_and_write_accept_blank_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """Deleting text, matching whitespace and emptying a file were all refused."""
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "f.txt"
    target.write_text("a\n\n\nb", encoding="utf-8")
    edit, write = tool_by_name("edit_file"), tool_by_name("write_file")

    _, is_error = edit.safe_call({"path": "f.txt", "old_text": "\n\n\n", "new_text": "\n"}, store)
    assert not is_error and target.read_text(encoding="utf-8") == "a\nb"
    _, is_error = edit.safe_call({"path": "f.txt", "old_text": "\nb", "new_text": ""}, store)
    assert not is_error and target.read_text(encoding="utf-8") == "a"
    _, is_error = write.safe_call({"path": "f.txt", "content": ""}, store)
    assert not is_error and target.read_text(encoding="utf-8") == ""

    assert "at least 1 character" in _failed_call(
        "edit_file", {"path": "f.txt", "old_text": "", "new_text": "x"}, store
    )


@pytest.mark.parametrize(("name", "args"), [("recall", {}), ("search", {"query": "item"})])
def test_memory_tools_page_through_every_entry(name: str, args: dict, store: MemoryStore) -> None:
    """Entries written in the same second must neither repeat nor go missing."""
    for i in range(7):
        store.add_fact(f"item-fact-{i}")
    for i in range(4):
        store.add_observation(f"item-obs-{i}")
    call = tool_by_name(name).handler

    seen: list[str] = []
    for offset in (0, 3, 6):
        out = call({**args, "limit": 3, "offset": offset}, store)
        seen += re.findall(r"item-\w+-\d", out)
        assert (f"continue with offset={offset + 3}." in out) == (offset < 6)
    assert sorted(seen) == sorted(
        [f"item-fact-{i}" for i in range(7)] + [f"item-obs-{i}" for i in range(4)]
    )
    assert call({**args, "limit": 3, "offset": 9}, store).startswith("No more ")
    # Exactly one full page is not "more"
    assert "continue with" not in call({**args, "limit": 7}, store)


def _read_all_pages(name: str, args: dict, store: MemoryStore, found: str) -> list[str]:
    """Follow the offsets a tool gives until it stops, collecting ``found`` on each page."""
    seen: list[str] = []
    offset = 0
    for _ in range(50):
        out, is_error = tool_by_name(name).safe_call({**args, "offset": offset}, store)
        assert not is_error, out
        seen += re.findall(found, out)
        more = re.search(r"continue with offset=(\d+)\.$", out)
        if more is None:
            past_end = tool_by_name(name).handler({**args, "offset": 10_000}, store)
            assert past_end.startswith("No more ")
            return seen
        assert int(more[1]) > offset
        offset = int(more[1])
    raise AssertionError("paging never ended")


def test_file_searches_page_through_every_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    monkeypatch.chdir(tmp_path)
    for i in range(4):
        (tmp_path / f"f{i}.txt").write_text(f"hit-{i}a\nno\nhit-{i}b\n", encoding="utf-8")
    hits = [f"hit-{i}{c}" for i in range(4) for c in "ab"]
    names = [f"f{i}.txt" for i in range(4)]

    grep = {"pattern": "hit"}
    assert _read_all_pages("grep_search", {**grep, "max_results": 3}, store, r"hit-\w+") == hits
    glob = {"pattern": "*.txt", "max_results": 3}
    assert _read_all_pages("glob_files", glob, store, r"f\d\.txt") == names

    # Exactly one full page is complete, and is not marked "+"
    assert "Matches (8):" in tool_by_name("grep_search").handler({**grep, "max_results": 8}, store)
    # Output cut by size rather than count must not skip the matches left out
    monkeypatch.setattr(_tools_mod, "MAX_FILE_READ_CHARS", 40)
    assert _read_all_pages("grep_search", grep, store, r"hit-\w+") == hits


def test_search_sessions_pages_through_every_match(sakthai_home: Path, store: MemoryStore) -> None:
    sessions_dir().mkdir(parents=True, exist_ok=True)
    for i in range(5):  # same timestamp: the order must still be fixed
        record = {"task": f"needle {i}", "timestamp": 1.0, "memory_db": str(store.db_path)}
        (sessions_dir() / f"s{i}.json").write_text(json.dumps(record), encoding="utf-8")
    args = {"query": "needle", "limit": 2}
    seen = _read_all_pages("search_sessions", args, store, r"(?m)^  (s\d)  ")
    assert seen == ["s4", "s3", "s2", "s1", "s0"]


@pytest.mark.parametrize(
    ("name", "args"), [("family_recall", {}), ("family_search", {"query": "item"})]
)
def test_family_tools_page_through_every_entry(name: str, args: dict, store: MemoryStore) -> None:
    for persona in ("sakking", "saksee"):
        path = persona_memory_db_path(persona)
        path.parent.mkdir(parents=True)
        with MemoryStore(path) as shard:
            for i in range(4):
                shard.add_fact(f"item-{persona}-{i}")
            shard.add_observation(f"item-{persona}-obs")
    seen = _read_all_pages(name, {**args, "limit": 3}, store, r"item-\w+-\w+")
    expected = [f"item-{p}-{i}" for p in ("sakking", "saksee") for i in (0, 1, 2, 3, "obs")]
    assert sorted(seen) == sorted(expected)


@pytest.mark.parametrize("name", ["read_outlook_mail", "list_calendar_events"])
def test_outlook_tools_page_through_every_result(
    name: str, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """Graph may return short or empty pages, so the count alone cannot say "that is all"."""
    pages = [["item-0", "item-1"], [], ["item-2", "item-3"], ["item-4"]]

    def _request(method: str, path: str) -> dict[str, object]:
        n = int(path.removeprefix("/next/")) if path.startswith("/next/") else 0
        body: dict[str, object] = {"value": [{"subject": s} for s in pages[n]]}
        if n + 1 < len(pages):
            body["@odata.nextLink"] = f"{_tools_mod._GRAPH_API_BASE}/next/{n + 1}"
        return body

    monkeypatch.setattr(_tools_mod, "_graph_request", _request)
    seen = _read_all_pages(name, {"limit": 2}, store, r"item-\d")
    assert seen == [f"item-{i}" for i in range(5)]


@pytest.mark.parametrize(
    "link",
    ["https://evil.example/v1.0/me", "https://graph.microsoft.com.evil.example/v1.0/me"],
)
def test_outlook_paging_never_sends_the_token_elsewhere(
    link: str, monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    calls: list[str] = []

    def _request(method: str, path: str) -> dict[str, object]:
        calls.append(path)
        return {"value": [], "@odata.nextLink": link}

    monkeypatch.setattr(_tools_mod, "_graph_request", _request)
    assert "outside its own API" in _failed_call("read_outlook_mail", {}, store)
    assert len(calls) == 1


def test_outlook_paging_depth_is_bounded(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    calls: list[str] = []

    def _request(method: str, path: str) -> dict[str, object]:
        calls.append(path)
        return {"value": [{}], "@odata.nextLink": f"{_tools_mod._GRAPH_API_BASE}/next"}

    monkeypatch.setattr(_tools_mod, "_graph_request", _request)
    out = _failed_call("list_calendar_events", {"offset": 10**9}, store)
    assert "too deep" in out
    assert len(calls) == _tools_mod._GRAPH_MAX_PAGES
