"""Tests for prompt building logic (sakthai.agent.prompt_builder)."""

from __future__ import annotations

import pytest

from sakthai.agent import loop as loop_mod
from sakthai.agent import prompt_builder
from sakthai.agent.loop import SYSTEM_BASE
from sakthai.agent.prompt_builder import (
    DEFAULT_AGENT_IDENTITY,
    MEMORY_GUIDANCE,
    PLATFORM_HINTS,
    SESSION_SEARCH_GUIDANCE,
    SKILLS_GUIDANCE,
    build_system_prompt,
)
from sakthai.memory.store import MemoryStore


def test_build_system_prompt_basic() -> None:
    prompt = build_system_prompt()
    # Should include base system instructions
    assert SYSTEM_BASE in prompt


def test_build_system_prompt_all_options() -> None:
    prefix = "Custom Prefix Here"
    memory_block = "User prefers Python."
    skills_block = "Active skills: git, grep"

    prompt = build_system_prompt(
        memory_block=memory_block, skills_block=skills_block, prefix=prefix, fast=True
    )

    # All components should be joined by double newlines
    assert prompt.startswith(prefix)
    assert "FAST-TRACK MODE" in prompt
    assert memory_block in prompt
    assert skills_block in prompt


def test_build_system_prompt_optional_guidance_sections() -> None:
    prompt = build_system_prompt(
        memory_block="FACT: prefers uv",
        skills_block="## Active skills\n\n### demo",
        prefix="Prefix Banner",
        fast=True,
        identity=DEFAULT_AGENT_IDENTITY,
        memory_guidance=MEMORY_GUIDANCE,
        session_guidance=SESSION_SEARCH_GUIDANCE,
        skills_guidance=SKILLS_GUIDANCE,
        platform_hints=PLATFORM_HINTS,
    )

    expected = "\n\n".join(
        [
            "Prefix Banner",
            DEFAULT_AGENT_IDENTITY,
            "FAST-TRACK MODE: Execute the user's task directly and quickly without enforcing the 6-stage cycle (Dream/Hope/Care/Joy/Trust/Growth).",
            MEMORY_GUIDANCE,
            SESSION_SEARCH_GUIDANCE,
            SKILLS_GUIDANCE,
            PLATFORM_HINTS,
            "FACT: prefers uv",
            "## Active skills\n\n### demo",
        ]
    )
    assert prompt == expected
    assert SYSTEM_BASE not in prompt


def test_build_system_prompt_omits_whitespace_only_inputs() -> None:
    prompt = build_system_prompt(
        memory_block="   \n\t  ",
        skills_block="   ",
        prefix="\t\n ",
        fast=False,
        identity="   \n ",
        memory_guidance=" ",
        session_guidance="\t",
        skills_guidance="\n",
        platform_hints="   ",
    )

    assert prompt == SYSTEM_BASE


def test_loop_build_system_delegates_to_build_system_prompt(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    assert loop_mod.build_system_prompt is prompt_builder.build_system_prompt

    store.add_fact("prefers pytest", kind="pref")
    captured: list[dict[str, object]] = []

    def _spy(**kwargs: object) -> str:
        captured.append(dict(kwargs))
        return "DELEGATED_PROMPT"

    monkeypatch.setattr(loop_mod, "build_system_prompt", _spy)
    monkeypatch.setattr(loop_mod, "_build_skills_block", lambda *_a: "SKILLS_BLOCK")

    result = loop_mod._build_system(
        store=store,
        skills=["demo-skill"],
        command_system="CMD_SYS",
        fast=True,
        stateless=False,
        caveman="ultra",
        system_prompt_prefix="PREFIX",
        persona="sakthai",
        task="pytest setup",
    )

    assert result == "DELEGATED_PROMPT"
    assert len(captured) == 1
    assert captured[0]["prefix"] == "PREFIX"
    assert captured[0]["fast"] is True
    assert captured[0]["identity"] == SYSTEM_BASE
    assert captured[0]["skills_block"] == "SKILLS_BLOCK"
    assert "prefers pytest" in str(captured[0]["memory_block"])

    stateless_result = loop_mod._build_system(
        store=store,
        skills=[],
        command_system="",
        fast=False,
        stateless=True,
        caveman=None,
        system_prompt_prefix="",
        persona=None,
        task="ignored",
    )

    assert stateless_result == "DELEGATED_PROMPT"
    assert captured[1] == {
        "memory_block": None,
        "skills_block": "SKILLS_BLOCK",
        "prefix": "",
        "fast": False,
        "identity": SYSTEM_BASE,
    }
