"""Targeted branch coverage and Hypothesis property tests for agent guardrails."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sakthai.agent.guardrails import (
    GuardrailAction,
    _block_dangerous_shell_commands,
    _block_output_with_secrets,
    _check_command_string,
    _is_sensitive_path,
)
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore


def _dummy_run_command_tool(name: str = "run_command") -> Tool:
    return Tool(
        name=name,
        description="dummy",
        input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
        handler=lambda _args, _store: "ok",
    )


# ---------------------------------------------------------------------------
# Section 6: Container mounts & copies targeting current directory ('.')
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cmd",
    [
        "docker run -v .:/mnt alpine",
        "docker run --volume .:/mnt alpine",
        "docker run -v=.:/mnt alpine",
        "docker run --volume=.:/mnt alpine",
        "podman run -v=.:/mnt alpine",
        "docker run --mount type=bind,source=.,target=/mnt alpine",
        "docker run --mount=type=bind,source=.,target=/mnt alpine",
        "docker run --mount src=.,target=/mnt alpine",
        "docker run --mount=src=.,target=/mnt alpine",
        "podman run --mount type=bind,src=.,dst=/mnt alpine",
        "docker cp . ctr:dest",
        "kubectl cp . ns/pod:dest",
    ],
)
def test_container_tools_block_local_root_mounts_and_copies(cmd: str) -> None:
    res = _check_command_string(cmd)
    assert res.action == GuardrailAction.DENY
    assert res.reason is not None


@pytest.mark.parametrize(
    "cmd",
    [
        "docker run --rm alpine echo hello",
        "docker run -v ./data:/app/data alpine",
        "docker run -v=./data:/app/data alpine",
        "docker run --mount type=bind,source=./data,target=/app/data alpine",
        "docker run --mount src=./data,target=/app/data alpine",
        "docker run --mount type=tmpfs,dst=./cache alpine",
        "docker cp ./file.txt ctr:dest",
        "docker run -v",
    ],
)
def test_container_tools_allow_safe_subpath_mounts_and_copies(cmd: str) -> None:
    res = _check_command_string(cmd)
    assert res.action == GuardrailAction.ALLOW


# ---------------------------------------------------------------------------
# Section 1 / 1a / 5 / 7: make inline flags, shell flags, find -delete, chroot
# ---------------------------------------------------------------------------


def test_make_inline_flags_and_makefile_recipe_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Inline -C<dir> and -f<file> targeting sensitive paths
    res_c = _check_command_string("make -C/etc all")
    assert res_c.action == GuardrailAction.DENY
    assert "make" in (res_c.reason or "")

    res_f = _check_command_string("make -f/etc/passwd all")
    assert res_f.action == GuardrailAction.DENY

    # Use a relative subdirectory inside chdir(tmp_path) so _is_local_make_dir allows inspection.
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "proj"
    sub.mkdir()

    # Relative -f makefile containing a sensitive path hits content scanner (L782)
    sens_mk = sub / "sens.mk"
    sens_mk.write_text("all:\n\tcat /etc/passwd\n", encoding="utf-8")
    res_sens = _check_command_string("make -C proj -f sens.mk all")
    assert res_sens.action == GuardrailAction.DENY
    assert "sensitive path" in (res_sens.reason or "")

    # Relative -f makefile containing a destructive recipe without sensitive regex hits L787-L803
    bad_mk = sub / "custom.mk"
    bad_mk.write_text("all:\n\t@+-rm -rf .\n", encoding="utf-8")
    res_recipe = _check_command_string("make -C proj -f custom.mk all")
    assert res_recipe.action == GuardrailAction.DENY
    assert "makefile recipe" in (res_recipe.reason or "")

    # Makefile containing only a benign recipe + empty-after-prefix line
    ok_mk = sub / "safe.mk"
    ok_mk.write_text("all:\n\t@\n\techo ok\n", encoding="utf-8")
    res_ok = _check_command_string("make -C proj -f safe.mk all")
    assert res_ok.action == GuardrailAction.ALLOW

    # Non-existent makefile path is tolerated cleanly
    res_missing = _check_command_string("make -C proj -f missing.mk all")
    assert res_missing.action == GuardrailAction.ALLOW

    # Directory containing no default Makefile
    empty_dir = tmp_path / "empty_mk"
    empty_dir.mkdir()
    assert _check_command_string("make -C empty_mk all").action == GuardrailAction.ALLOW


def test_make_recipe_read_error_is_handled_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "proj"
    sub.mkdir()
    mk = sub / "Makefile"
    mk.write_text("all:\n\techo hi\n", encoding="utf-8")

    real_open = open

    def _boom(path: Any, *args: Any, **kwargs: Any) -> Any:
        if str(path).endswith("Makefile"):
            raise OSError("unreadable")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", _boom)
    assert _check_command_string("make -C proj all").action == GuardrailAction.ALLOW


def test_shell_intermediate_flags_and_wrappers() -> None:
    # bash -v -c "..." exercises the backward flag-skipping loop (L817-L819)
    res_sh = _check_command_string('bash -v -c "rm -rf /etc"')
    assert res_sh.action == GuardrailAction.DENY

    # Non-shell with -c flag should not falsely trigger bash -c branch
    assert _check_command_string("wc -v -c README.md").action == GuardrailAction.ALLOW

    # find -delete on sensitive vs safe paths (L1191-L1202)
    assert _check_command_string("find . -delete").action == GuardrailAction.DENY
    assert _check_command_string("find ./build -name old.txt -delete").action == (
        GuardrailAction.ALLOW
    )

    # find ... -exec ... + terminator and sensitive target (L1509-L1548)
    assert _check_command_string("find /etc -type f -exec cat {} +").action == GuardrailAction.DENY
    assert _check_command_string("find ./src -exec rm -rf /etc {} +").action == GuardrailAction.DENY
    assert _check_command_string("find ./src -exec echo {} +").action == GuardrailAction.ALLOW

    # chroot on sensitive root vs safe wrapper pass-through (L1487-L1507)
    assert _check_command_string("chroot /etc ls").action == GuardrailAction.DENY
    assert _check_command_string("env FOO=1 rm -rf /etc").action == GuardrailAction.DENY


def test_block_dangerous_shell_commands_non_string_and_secret_leak_resilience(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _dummy_run_command_tool()
    assert _block_dangerous_shell_commands(tool, {"command": 12345}, store).action == (
        GuardrailAction.ALLOW
    )

    # _block_output_with_secrets tolerates broken _EXTRA_SECRETS and env lookup errors
    monkeypatch.setattr("sakthai.config._EXTRA_SECRETS", [123, "short", "super-secret-value-999"])
    res_hit = _block_output_with_secrets(
        tool, {}, "leaked super-secret-value-999 here", False, store
    )
    assert res_hit.action == GuardrailAction.DENY

    bad_env = MagicMock()
    bad_env.get.side_effect = RuntimeError("env unavailable")
    monkeypatch.setattr("os.environ", bad_env)
    monkeypatch.setattr("sakthai.config._EXTRA_SECRETS", None)
    assert (
        _block_output_with_secrets(tool, {}, "clean output", False, store).action
        == GuardrailAction.ALLOW
    )


# ---------------------------------------------------------------------------
# Hypothesis property-based tests (separators, sensitive paths, fuzzing)
# ---------------------------------------------------------------------------


_SENSITIVE_SEEDS = (
    "/etc/passwd",
    "/etc/shadow",
    "~/.ssh/id_rsa",
    "~/.aws/credentials",
    ".env",
    "/root/.bashrc",
)
_SEPARATORS = ("=", "@", ":", ",")


@settings(max_examples=60, deadline=None)
@given(
    prefix=st.text(
        alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="_-"),
        min_size=1,
        max_size=12,
    ),
    sep=st.sampled_from(_SEPARATORS),
    target=st.sampled_from(_SENSITIVE_SEEDS),
    suffix=st.sampled_from(["", ":ro", ",dst=/mnt", ":rw"]),
)
def test_property_is_sensitive_path_catches_all_separators(
    prefix: str, sep: str, target: str, suffix: str
) -> None:
    """Every separator in ('=', '@', ':', ',') must expose embedded sensitive paths."""
    token = f"{prefix}{sep}{target}{suffix}"
    assert _is_sensitive_path(token) is True, f"Missed sensitive token: {token!r}"


@settings(max_examples=40, deadline=None)
@given(
    target=st.sampled_from(_SENSITIVE_SEEDS),
    wrapper=st.sampled_from(["", "env ", "sudo ", "sh -c "]),
)
def test_property_destructive_commands_blocked_through_wrappers(target: str, wrapper: str) -> None:
    cmd = f'{wrapper}"rm -rf {target}"' if wrapper == "sh -c " else f"{wrapper}rm -rf {target}"
    assert _check_command_string(cmd).action == GuardrailAction.DENY


@settings(max_examples=50, deadline=None)
@given(raw=st.text(min_size=0, max_size=80))
def test_property_check_command_string_never_raises_on_arbitrary_input(raw: str) -> None:
    res = _check_command_string(raw, shell_syntax=True)
    assert res.action in (GuardrailAction.ALLOW, GuardrailAction.DENY)
