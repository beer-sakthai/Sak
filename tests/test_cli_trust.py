"""Boundary behavior of the CLI: flag placement, exit codes, hints, redaction, validation."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import click
import jsonschema
import pytest
import yaml
from click.testing import CliRunner

import sakthai.cli.skills as skills_mod
from sakthai import user_config
from sakthai.cli import _move_output_flags, main
from sakthai.cli._output import EXIT_INTERRUPTED, EXIT_NOT_READY, EXIT_USAGE, OutputContext

SCHEMA = json.loads(
    (Path(__file__).resolve().parent.parent / "schemas" / "cli-envelope.schema.json").read_text(
        encoding="utf-8"
    )
)
# Built at run time so that no secret scanner mistakes this file for a leak.
FAKE_KEY = "sk-ant-" + "api03-" + "A1b2C3d4" * 6


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def failing_command(request: pytest.FixtureRequest) -> Any:
    """Register a root command that raises whatever the test asks for."""

    def register(exc: BaseException) -> str:
        @click.command("boom-trust")
        @click.option("--json", is_flag=True)
        def boom(json: bool) -> None:  # noqa: ARG001, A002
            raise exc

        main.add_command(boom)
        request.addfinalizer(lambda: main.commands.pop("boom-trust", None))
        return "boom-trust"

    return register


def _envelope(output: str) -> dict[str, Any]:
    payload = json.loads(output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    return payload


# --- flag placement ---------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["--json", "cycle", "status"],
        ["cycle", "--json", "status"],
        ["cycle", "status", "--json"],
        ["--json", "--no-color", "tools"],
        ["memory", "--persona", "sakthai", "--json", "stats"],
        ["--json", "memory", "--persona", "sakthai", "stats"],
    ],
)
def test_json_flag_works_before_and_after_the_command(runner: CliRunner, args: list[str]) -> None:
    result = runner.invoke(main, args)
    assert result.exit_code == 0, result.output
    assert _envelope(result.stdout)["ok"] is True


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--json", "cycle", "status"], ["cycle", "status", "--json"]),
        (["-q", "memory", "--persona", "tools", "stats"], "moved"),
        # Not a flag of the group: belongs to the command, so it stays put.
        (["lead", "capture", "-q", "text"], ["lead", "capture", "-q", "text"]),
        (["cycle", "status", "--json"], ["cycle", "status", "--json"]),
        # Nothing to attach the flag to.
        (["--json"], ["--json"]),
        (["--json", "no-such-command"], ["no-such-command", "--json"]),
        (["--json", "cycle"], ["--json", "cycle"]),
        (["--json", "--help", "tools"], ["--help", "tools", "--json"]),
        (["--json", "--", "tools"], ["--json", "--", "tools"]),
        (["--json", "memory", "--persona"], ["--json", "memory", "--persona"]),
    ],
)
def test_move_output_flags(args: list[str], expected: list[str] | str) -> None:
    if expected == "moved":
        # The value of --persona is not mistaken for the `tools` command.
        expected = ["memory", "--persona", "tools", "stats", "-q"]
    assert _move_output_flags(main, args) == expected


def test_json_before_a_command_without_json_is_a_usage_envelope(runner: CliRunner) -> None:
    result = runner.invoke(main, ["--json", "run", "x"])
    assert result.exit_code == EXIT_USAGE
    assert _envelope(result.stdout)["error"]["code"] == "USAGE_ERROR"


def test_json_before_an_unknown_command_names_the_command(runner: CliRunner) -> None:
    result = runner.invoke(main, ["--json", "no-such-command"])
    assert result.exit_code == EXIT_USAGE
    assert "no-such-command" in _envelope(result.stdout)["error"]["message"]


# --- exit codes and tracebacks ----------------------------------------------


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), EOFError(), click.Abort()])
@pytest.mark.parametrize("as_json", [True, False])
def test_interruption_exits_130(
    runner: CliRunner, failing_command: Any, exc: BaseException, as_json: bool
) -> None:
    name = failing_command(exc)
    result = runner.invoke(main, [name, "--json"] if as_json else [name])
    assert result.exit_code == EXIT_INTERRUPTED
    if as_json:
        assert _envelope(result.stdout)["error"]["code"] == "INTERRUPTED"
    else:
        assert result.stdout == ""
        assert "Aborted!" in result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_ctrl_c_while_waiting_for_piped_input_exits_130(tmp_path: Path) -> None:
    script = (
        # A test run started with `&` passes on an ignored SIGINT; put the default back.
        "import signal; signal.signal(signal.SIGINT, signal.default_int_handler); "
        "import sakthai.cli._stdin as s, sys; s.STDIN_WAIT_SECONDS = 60; "
        "real = s._first_chunk; "
        "s._first_chunk = lambda *a: (print('waiting', flush=True), real(*a))[1]; "
        "from sakthai.cli import main; main(['run', '--dry-run'])"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "HOME": str(tmp_path), "SAKTHAI_HOME": str(tmp_path)},
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        assert proc.stdout.readline().strip() == "waiting"
        time.sleep(0.2)
        proc.send_signal(signal.SIGINT)
        assert proc.wait(timeout=20) == EXIT_INTERRUPTED
        err = proc.stderr.read()
        assert "Traceback" not in err
        assert "Aborted!" in err
    finally:
        proc.kill()
        proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            stream.close()


def _damage_memory_db() -> None:
    home = Path(os.environ["SAKTHAI_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "memory.db").write_text("this is not a database" * 100, encoding="utf-8")


def test_damaged_database_is_a_one_line_error(runner: CliRunner) -> None:
    _damage_memory_db()
    result = runner.invoke(main, ["memory", "stats"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Memory database error" in result.stderr
    assert "sak doctor" in result.stderr
    assert "Traceback" not in result.output

    as_json = runner.invoke(main, ["memory", "stats", "--json"])
    assert as_json.exit_code == 1
    assert _envelope(as_json.stdout)["ok"] is False


def test_sak_debug_keeps_the_traceback(
    runner: CliRunner, failing_command: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAK_DEBUG", "1")
    result = runner.invoke(main, [failing_command(PermissionError("nope"))])
    assert isinstance(result.exception, PermissionError)


def test_programming_errors_are_not_disguised(runner: CliRunner, failing_command: Any) -> None:
    result = runner.invoke(main, [failing_command(RuntimeError("bug"))])
    assert isinstance(result.exception, RuntimeError)


def test_file_error_text_is_redacted(runner: CliRunner, failing_command: Any) -> None:
    result = runner.invoke(main, [failing_command(OSError(f"bad url {FAKE_KEY}"))])
    assert result.exit_code == 1
    assert FAKE_KEY not in result.output


def test_closed_pipe_does_not_write_an_envelope(runner: CliRunner, failing_command: Any) -> None:
    result = runner.invoke(main, [failing_command(BrokenPipeError()), "--json"])
    assert result.exit_code == 1
    assert result.stdout == ""


def test_closed_pipe_passes_through_output_options(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def closed(*_args: Any, **_kwargs: Any) -> None:
        raise BrokenPipeError

    monkeypatch.setattr(OutputContext, "emit", closed)
    result = runner.invoke(main, ["tools", "--json"])
    assert result.exit_code == 1
    assert result.stdout == ""


# --- error envelope ---------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("AUTH_ERROR", "sak auth login"),
        ("NOT_READY", "sak doctor --fix"),
        ("GATEWAY_UNREACHABLE", "sak gateway serve"),
    ],
)
def test_errors_carry_a_remediation_hint(
    capsys: pytest.CaptureFixture[str], code: str, expected: str
) -> None:
    with pytest.raises(SystemExit) as caught:
        OutputContext(json_output=True).error("no", code=code, exit_code=EXIT_NOT_READY)
    assert caught.value.code == EXIT_NOT_READY
    assert expected in _envelope(capsys.readouterr().out)["error"]["hint"]

    with pytest.raises(SystemExit):
        OutputContext().error("no", code=code)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert expected in captured.err


def test_error_without_a_known_remedy_has_no_hint(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        OutputContext(json_output=True).error("no", code="OTHER")
    assert "hint" not in _envelope(capsys.readouterr().out)["error"]


def test_error_message_and_details_are_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    details = {"request": [f"key={FAKE_KEY}", 7], "pair": (FAKE_KEY, None)}
    with pytest.raises(SystemExit):
        OutputContext(json_output=True).error(f"rejected {FAKE_KEY}", details=details)
    out = capsys.readouterr().out
    assert FAKE_KEY not in out
    error = _envelope(out)["error"]
    assert error["details"]["request"][1] == 7
    assert error["details"]["pair"][1] is None


def test_error_text_is_not_read_as_markup(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        OutputContext().error("expected [a] or [/b]")
    assert "expected [a] or [/b]" in capsys.readouterr().err


# --- input validation -------------------------------------------------------


@pytest.mark.parametrize("name", ["../evil", "a/b", ".hidden", "", "a\nb", "a\\b"])
def test_skills_create_rejects_names_that_are_not_directory_names(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    root = tmp_path / "skills"
    root.mkdir()
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", root)
    result = runner.invoke(main, ["skills", "create", name])
    assert result.exit_code == EXIT_USAGE
    assert [p.name for p in tmp_path.iterdir()] == ["skills"]
    assert list(root.iterdir()) == []


def test_skills_create_front_matter_survives_any_description(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", tmp_path)
    description = 'Reviews: "code"\nname: other # ช้าง'
    result = runner.invoke(main, ["skills", "create", "My Skill", "--description", description])
    assert result.exit_code == 0, result.output
    text = (tmp_path / "my-skill" / "SKILL.md").read_text(encoding="utf-8")
    meta = yaml.safe_load(text.split("---\n")[1])
    assert meta["name"] == "my-skill"
    assert meta["description"] == description


@pytest.mark.parametrize("session_id", ["../outside", "/etc/outside", "a/b"])
def test_sessions_show_rejects_paths(runner: CliRunner, session_id: str) -> None:
    home = Path(os.environ["SAKTHAI_HOME"])
    (home / "sessions").mkdir(parents=True)
    (home / "outside.json").write_text('{"messages": []}', encoding="utf-8")
    result = runner.invoke(main, ["sessions", "show", session_id, "--json"])
    assert result.exit_code == EXIT_USAGE
    assert _envelope(result.stdout)["error"]["code"] == "USAGE_ERROR"


@pytest.mark.parametrize("content", [b"[defaults\nmodel = 'x'\n", b"\xff\xfe\x00bad"])
def test_config_set_keeps_a_copy_of_an_unreadable_file(
    runner: CliRunner, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    target = user_config.config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    result = runner.invoke(main, ["config", "set", "model", "some/model"])
    assert result.exit_code == 0, result.output
    backup = target.with_name("config.toml.invalid")
    assert backup.read_bytes() == content
    assert "config.toml.invalid" in caplog.text
    assert user_config.load_full_config()["defaults"] == {"model": "some/model"}


def test_config_set_makes_no_copy_of_a_valid_file(runner: CliRunner) -> None:
    for model in ("one", "two"):
        assert runner.invoke(main, ["config", "set", "model", model]).exit_code == 0
    target = user_config.config_path()
    assert [p.name for p in target.parent.glob("config.toml*")] == ["config.toml"]


def test_config_set_keeps_earlier_copies_too(runner: CliRunner) -> None:
    target = user_config.config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    for content in ("[one", "[two", "[three"):
        target.write_text(content, encoding="utf-8")
        assert runner.invoke(main, ["config", "set", "model", "some/model"]).exit_code == 0
    kept = {p.name: p.read_text(encoding="utf-8") for p in target.parent.glob("*.invalid*")}
    assert kept == {
        "config.toml.invalid": "[one",
        "config.toml.invalid-2": "[two",
        "config.toml.invalid-3": "[three",
    }


@pytest.mark.parametrize("args", [["--suite", "v13", "--dry-run"], ["--suite", "sakthai"]])
def test_eval_bench_without_the_suites_says_so(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    # An installed wheel contains only the `sakthai` package.
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    result = runner.invoke(main, ["eval", "bench", *args, "--json"])
    assert result.exit_code == 1
    error = _envelope(result.stdout)["error"]
    assert error["code"] == "SUITE_UNAVAILABLE"
    assert "checkout" in error["message"]


def test_skills_show_completion_survives_an_unreadable_skill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_args: Any) -> None:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(skills_mod, "collect_skills", broken)
    ctx = click.Context(click.Command("show"))
    assert skills_mod._complete_listed_skill(ctx, click.Argument(["name"]), "") == []


def test_config_set_leaves_a_file_it_may_not_read_alone(runner: CliRunner) -> None:
    """Only invalid content is moved aside; a read error stops the command instead."""
    target = user_config.config_path()
    target.mkdir(parents=True)  # reading a folder fails for every user, root included
    result = runner.invoke(main, ["config", "set", "model", "some/model"])
    assert result.exit_code == 1
    assert "sak doctor" in result.stderr
    assert target.is_dir()
    assert [p.name for p in target.parent.glob("config.toml*")] == ["config.toml"]
