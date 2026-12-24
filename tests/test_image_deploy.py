"""Guards for the image deploy and rollback workflows, and the CircleCI gates.

Covers ci.yml's `deploy-image` job, image-rollback.yml, scripts/ci/release_smoke.sh,
the Dockerfile base image and .circleci/config.yml.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / ".circleci" / "config.yml"
CI = REPO / ".github" / "workflows" / "ci.yml"
ROLLBACK = REPO / ".github" / "workflows" / "image-rollback.yml"
SMOKE = REPO / "scripts" / "ci" / "release_smoke.sh"
GATES = ["test-3.11", "test-3.12", "lint", "security"]


def _jobs(workflow: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for entry in workflow["jobs"]:
        if isinstance(entry, str):
            out[entry] = {}
        else:
            ((name, body),) = entry.items()
            out[(body or {}).get("name", name)] = body or {}
    return out


def _requires(body: dict) -> dict[str, list[str]]:
    req: dict[str, list[str]] = {}
    for item in body.get("requires", []):
        if isinstance(item, str):
            req[item] = ["success"]
        else:
            ((name, statuses),) = item.items()
            req[name] = statuses if isinstance(statuses, list) else [statuses]
    return req


@pytest.fixture(scope="module")
def ci() -> dict[str, dict]:
    return _jobs(yaml.safe_load(CONFIG.read_text())["workflows"]["ci"])


def test_direct_test_run_and_coverage_gate_are_configured() -> None:
    # Smarter Testing was dropped: main runs tests/ directly. Its discovery also
    # collected persona copies and services/ trees, which fail in this config.
    text = CONFIG.read_text()
    assert "circleci testsuite" not in text
    assert "uv run --locked pytest tests/" in text
    assert "--cov-fail-under=99.8" in text


def test_matrix_names_match_gate_names(ci: dict[str, dict]) -> None:
    assert ci["test-<< matrix.python-version >>"]["matrix"]["parameters"]["python-version"] == [
        "3.11",
        "3.12",
    ]


@pytest.mark.parametrize("gate", GATES)
def test_failed_gate_parks_workflow_on_debug_hold(ci: dict[str, dict], gate: str) -> None:
    hold = ci[f"debug-hold-{gate}"]
    assert hold["type"] == "approval"
    assert _requires(hold) == {gate: ["failed"]}


def test_dockerfile_python_satisfies_requires_python() -> None:
    base = re.search(r"^FROM python:(\d+)\.(\d+)", (REPO / "Dockerfile").read_text(), re.M)
    assert base, "Dockerfile must build from a python:X.Y image"
    spec = re.search(
        r'requires-python = ">=(\d+)\.(\d+),<(\d+)\.(\d+)"', (REPO / "pyproject.toml").read_text()
    )
    assert spec
    ver = (int(base[1]), int(base[2]))
    assert (int(spec[1]), int(spec[2])) <= ver < (int(spec[3]), int(spec[4])), ver


def test_smoke_script_is_executable_bash() -> None:
    assert SMOKE.stat().st_mode & stat.S_IXUSR
    subprocess.run(["bash", "-n", str(SMOKE)], check=True)


def _fake_docker(tmp_path: Path, mcp_output: str) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "mcp.out").write_text(mcp_output)
    docker = bindir / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ " $* " == *" --version "* ]]; then echo "sakthai 2.0.0"; exit 0; fi\n'
        f'cat > /dev/null; cat "{tmp_path / "mcp.out"}"\n'
    )
    docker.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}


GOOD = "\n".join(
    [
        '{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"sakthai"}}}',
        '{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"recall"}]}}',
        '{"jsonrpc":"2.0","id":3,"result":{"content":[{"text":"Stored fact #1"}]}}',
        '{"jsonrpc":"2.0","id":4,"result":{"content":[{"text":"release smoke check"}]}}',
    ]
)


def test_smoke_passes_on_healthy_server(tmp_path: Path) -> None:
    res = subprocess.run(
        ["bash", str(SMOKE), "img:1"],
        cwd=tmp_path,
        env=_fake_docker(tmp_path, GOOD),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr


def test_smoke_fails_when_recall_breaks(tmp_path: Path) -> None:
    broken = GOOD.replace("release smoke check", "nothing here")
    res = subprocess.run(
        ["bash", str(SMOKE), "img:1"],
        cwd=tmp_path,
        env=_fake_docker(tmp_path, broken),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "tools/call recall did not read the fact back" in res.stderr


def _run_commands(workflow: dict) -> list[tuple[str, str]]:
    """Every shell snippet a workflow would execute, labeled for the failure message."""
    commands: list[tuple[str, str]] = []
    for job_name, job in (workflow.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            if not isinstance(step, dict) or "run" not in step:
                continue
            run = step["run"]
            if isinstance(run, str):
                commands.append((job_name, run))
            elif isinstance(run, dict) and run.get("command"):
                commands.append((f"{job_name}:{run.get('name', 'run')}", run["command"]))
    return commands


@pytest.mark.parametrize("config_path", [CONFIG, CI, ROLLBACK], ids=lambda p: p.name)
def test_every_run_step_is_valid_bash(config_path: Path) -> None:
    """A truncated or duplicated shell block fails its job at parse time, not at run time.

    The image deploy once failed on every push to main because a botched merge left
    an unterminated ``if`` in its build step.
    """
    commands = _run_commands(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    assert commands, f"no run steps found in {config_path}"

    broken = []
    for label, command in commands:
        proc = subprocess.run(["bash", "-n"], input=command, text=True, capture_output=True)
        if proc.returncode != 0:
            broken.append(f"{label}: {proc.stderr.strip()}")

    assert not broken, "shell syntax errors in run steps:\n" + "\n".join(broken)


@pytest.mark.parametrize("path", [CONFIG, CI, ROLLBACK], ids=lambda p: p.name)
def test_no_step_defines_the_same_key_twice(path: Path) -> None:
    """PyYAML silently keeps the last duplicate, so a bad merge can hide one."""

    def _check(node: yaml.Node) -> None:
        if isinstance(node, yaml.MappingNode):
            keys = [key.value for key, _ in node.value]
            assert len(keys) == len(set(keys)), f"line {node.start_mark.line + 1}: {keys}"
            for _, value in node.value:
                _check(value)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                _check(item)

    _check(yaml.compose(path.read_text(encoding="utf-8")))


def _fake_command(directory: Path, name: str, script: str) -> dict[str, str]:
    command = directory / name
    command.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    command.chmod(0o755)
    return {**os.environ, "PATH": f"{directory}{os.pathsep}{os.environ['PATH']}"}


def test_smoke_fails_when_the_image_does_not_start(tmp_path: Path) -> None:
    env = _fake_command(tmp_path, "docker", "echo from-the-image; exit 1")
    result = subprocess.run([str(SMOKE), "sak:test"], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert "from-the-image" in result.stderr
    assert "--version exited non-zero" in result.stderr


def _job(path: Path, name: str) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"][name]


def _step(job: dict, name: str) -> dict:
    return next(step for step in job["steps"] if step.get("name") == name)


def test_circleci_does_not_deploy(ci: dict[str, dict]) -> None:
    assert {name for name in ci if not name.startswith("debug-hold-")} == {
        "test-<< matrix.python-version >>",
        "lint",
        "security",
    }


def test_deploy_runs_only_for_main_after_the_gates() -> None:
    job = _job(CI, "deploy-image")
    assert job["if"] == "github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
    assert set(job["needs"]) == {"quality-gates", "security", "gitleaks", "contract"}
    assert _job(ROLLBACK, "rollback")["if"] == "github.ref == 'refs/heads/main'"


def test_only_the_smoke_tested_image_is_published() -> None:
    names = [step["name"] for step in _job(CI, "deploy-image")["steps"]]
    assert names[1:] == [
        "Build image",
        "Smoke-test the image",
        "Log in to ghcr.io",
        "Push image",
        "Point :stable at it",
    ]
    names = [step["name"] for step in _job(ROLLBACK, "rollback")["steps"]]
    assert names.index("Smoke-test the image") < names.index("Point :stable at it")


def test_deploy_and_rollback_never_overlap() -> None:
    rollback = yaml.safe_load(ROLLBACK.read_text(encoding="utf-8"))["concurrency"]
    assert _job(CI, "deploy-image")["concurrency"] == rollback
    assert rollback == {"group": "image-stable", "cancel-in-progress": False}


@pytest.mark.parametrize(
    ("tip", "code", "moved"),
    [("a" * 40, 0, True), ("b" * 40, 0, False), ("", 1, False)],
    ids=["current", "superseded", "unknown"],
)
def test_stable_moves_only_for_the_tip_of_main(
    tmp_path: Path, tip: str, code: int, moved: bool
) -> None:
    calls = tmp_path / "calls"
    _fake_command(tmp_path, "git", f'[ -z "{tip}" ] || printf "{tip}\\trefs/heads/main\\n"')
    env = _fake_command(tmp_path, "docker", f'echo "$@" >> "{calls}"') | {
        "GITHUB_SHA": "a" * 40,
        "GITHUB_SERVER_URL": "https://example.invalid",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "IMAGE": "img",
    }
    script = _step(_job(CI, "deploy-image"), "Point :stable at it")["run"]
    result = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == code, result.stderr
    assert calls.exists() == moved
    if moved:
        assert calls.read_text().split() == (
            ["buildx", "imagetools", "create", "-t", "img:stable", "img:aaaaaaa"]
        )


@pytest.mark.parametrize(
    ("version", "code"), [("7120024", 0), ("stable", 1), ("7120024x", 1), ("", 1)]
)
def test_rollback_accepts_only_a_short_sha(version: str, code: int) -> None:
    script = _step(_job(ROLLBACK, "rollback"), "Check the version")["run"]
    env = {**os.environ, "VERSION": version}
    assert subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode == code
