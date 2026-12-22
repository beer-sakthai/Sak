"""Tests for Phase 3/UX CLI namespace cleanup: sectioned help, aliases, and top-level wiring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

import sakthai.cli.onboard as onboard_mod
import sakthai.cli.skills as skills_mod
from sakthai.cli import _COMMAND_SECTIONS, _HIDDEN_COMMANDS, SakThaiGroup, _LazyCommands, main


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class TestSectionedHelp:
    def test_root_help_renders_all_logical_sections(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["--help"], prog_name="sak")
        assert result.exit_code == 0, result.output
        for title, _members in _COMMAND_SECTIONS:
            assert f"{title}:" in result.output

    def test_root_help_hides_deprecated_setup_alias(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["--help"], prog_name="sak")
        assert result.exit_code == 0
        assert "setup" in _HIDDEN_COMMANDS
        assert "\n  setup " not in result.output

    def test_root_help_shows_new_top_level_commands(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["--help"], prog_name="sak")
        assert result.exit_code == 0
        for name in ("config", "serve", "completion", "mcp", "doctor", "skills"):
            assert f"\n  {name} " in result.output

    def test_dynamically_added_hidden_and_visible_commands(self, runner: CliRunner) -> None:
        @click.command(hidden=True)
        def secret_alias() -> None:
            """Hidden alias."""

        @click.command()
        def extra_cmd() -> None:
            """Extra visible command."""

        main.add_command(secret_alias, name="secret-alias")
        main.add_command(extra_cmd, name="extra-cmd")
        try:
            result = runner.invoke(main, ["--help"], prog_name="sak")
            assert result.exit_code == 0
            assert "Other Commands:" in result.output
            assert "\n  extra-cmd " in result.output
            assert "\n  secret-alias " not in result.output
        finally:
            del main.commands["secret-alias"]
            del main.commands["extra-cmd"]

    def test_format_commands_handles_empty_visible_list(self, runner: CliRunner) -> None:
        empty_group = SakThaiGroup(name="empty", commands=_LazyCommands({}))
        result = runner.invoke(empty_group, ["--help"], prog_name="sak")
        assert result.exit_code == 0
        assert "Core & Agent:" not in result.output


class TestDoctorFixAndSetupAlias:
    def test_doctor_fix_invokes_onboard_setup(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called: list[str] = []

        @click.command("setup")
        def _fake_setup() -> None:
            called.append("setup")
            click.echo("wizard-ran")

        monkeypatch.setattr(onboard_mod, "setup", _fake_setup)
        result = runner.invoke(main, ["doctor", "--fix"], prog_name="sak")
        assert result.exit_code == 0, result.output
        assert called == ["setup"]
        assert "wizard-ran" in result.output

    def test_doctor_fix_rejects_json_mode(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["doctor", "--fix", "--json"], prog_name="sak")
        assert result.exit_code == 2
        payload = json.loads(result.output)
        assert payload["schema"] == "sak.cli/v1"
        assert payload["ok"] is False
        assert payload["error"]["code"] == "USAGE_ERROR"

    def test_setup_alias_still_callable_and_warns_to_stderr(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called: list[str] = []

        @click.command("setup")
        def _fake_setup() -> None:
            called.append("setup")
            click.echo("setup-ok")

        monkeypatch.setattr(onboard_mod, "setup", _fake_setup)
        result = runner.invoke(main, ["setup"], prog_name="sak")
        assert result.exit_code == 0, result.output
        assert called == ["setup"]
        assert "setup-ok" in result.output
        assert "doctor --fix" in result.output


class TestPlatformSkillsAlias:
    def test_platform_help_hides_skills_alias(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["platform", "--help"], prog_name="sak")
        assert result.exit_code == 0
        assert "\n  skills " not in result.output
        assert "detect-deps" in result.output

    def test_platform_skills_default_delegates_to_skills_list(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        @click.command("list")
        @click.option("--category", default=None)
        @click.option("--source", default="all")
        @click.option("--json", "json_output", is_flag=True)
        @click.option("-q", "--quiet", "quiet_output", is_flag=True)
        @click.option("--no-color", "no_color", is_flag=True)
        @click.option("--legacy-json", "legacy_json", is_flag=True)
        def _fake_skills_list(**kwargs: Any) -> None:
            captured.update(kwargs)
            if kwargs["json_output"]:
                click.echo(json.dumps({"schema": "sak.cli/v1", "ok": True, "data": {"skills": []}}))
            else:
                click.echo("delegated-skills-list")

        monkeypatch.setattr(skills_mod, "skills_list", _fake_skills_list)

        res_human = runner.invoke(main, ["platform", "skills"], prog_name="sak")
        assert res_human.exit_code == 0, res_human.output
        assert "delegated-skills-list" in res_human.output
        assert "deprecated" in res_human.output.lower()
        assert captured["source"] == "all"

        captured.clear()
        res_json = runner.invoke(main, ["platform", "skills", "--json"], prog_name="sak")
        assert res_json.exit_code == 0, res_json.output
        # JSON stdout must stay clean (no deprecation text polluting JSON output).
        parsed = json.loads(res_json.output)
        assert parsed["ok"] is True
        assert captured["json_output"] is True

    def test_platform_skills_with_path_keeps_json_clean(
        self, runner: CliRunner, tmp_path: Path
    ) -> None:
        res_quiet = runner.invoke(
            main, ["platform", "skills", "-p", str(tmp_path), "--quiet"], prog_name="sak"
        )
        assert res_quiet.exit_code == 0
        assert "deprecated" not in res_quiet.output.lower()


class TestPermanentMcpAndTopLevelWiring:
    def test_mcp_and_mcp_serve_stay_permanent_and_visible(self, runner: CliRunner) -> None:
        root_help = runner.invoke(main, ["--help"], prog_name="sak")
        assert root_help.exit_code == 0
        assert "\n  mcp " in root_help.output

        mcp_help = runner.invoke(main, ["mcp", "--help"], prog_name="sak")
        assert mcp_help.exit_code == 0
        assert "serve" in mcp_help.output

    def test_config_serve_completion_registered_at_top_level(
        self, runner: CliRunner, sakthai_home: Path
    ) -> None:
        cfg_res = runner.invoke(main, ["config", "path", "--json"], prog_name="sak")
        assert cfg_res.exit_code == 0, cfg_res.output
        cfg_payload = json.loads(cfg_res.output)
        assert cfg_payload["schema"] == "sak.cli/v1"
        assert cfg_payload["ok"] is True
        assert str(sakthai_home) in cfg_payload["data"]["path"]

        serve_res = runner.invoke(main, ["serve", "--help"], prog_name="sak")
        assert serve_res.exit_code == 0, serve_res.output
        for sub in ("web", "gateway", "telegram", "mcp", "dashboard"):
            assert sub in serve_res.output

        comp_res = runner.invoke(main, ["completion", "bash"], prog_name="sak")
        assert comp_res.exit_code == 0, comp_res.output
        assert "_sak_completion" in comp_res.output


def test_skills_show_with_empty_body(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sakthai.cli.skills as skills_mod

    skill_dir = tmp_path / "empty-body"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: empty-body\ndescription: no body skill\nversion: 1.0.0\n---\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(skills_mod, "_roots", lambda _source="all": (tmp_path,))
    res = runner.invoke(main, ["skills", "show", "empty-body"], prog_name="sak")
    assert res.exit_code == 0, res.output
    assert "name:      empty-body" in res.output
