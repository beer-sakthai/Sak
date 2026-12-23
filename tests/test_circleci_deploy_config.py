"""Guards for the CircleCI deploy, rollback and release-validation setup.

Covers .circleci/config.yml, .circleci/rollback.yml, scripts/ci/*.sh and the
Dockerfile base image the deploy builds.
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
ROLLBACK = REPO / ".circleci" / "rollback.yml"
SMOKE = REPO / "scripts" / "ci" / "release_smoke.sh"
SIGNAL = REPO / "scripts" / "ci" / "release_signal.sh"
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


def test_deploy_requires_every_gate_and_runs_only_on_main(ci: dict[str, dict]) -> None:
    deploy = ci["deploy-image"]
    assert set(_requires(deploy)) == set(GATES)
    assert all(s == ["success"] for s in _requires(deploy).values())
    assert deploy["filters"]["branches"]["only"] == "main"


@pytest.mark.parametrize("gate", GATES)
def test_failed_gate_parks_workflow_on_debug_hold(ci: dict[str, dict], gate: str) -> None:
    hold = ci[f"debug-hold-{gate}"]
    assert hold["type"] == "approval"
    assert _requires(hold) == {gate: ["failed"]}


def test_validation_and_cancel_follow_deploy(ci: dict[str, dict]) -> None:
    assert _requires(ci["validate-release"]) == {"deploy-image": ["success"]}
    assert _requires(ci["cancel-deploy"]) == {"deploy-image": ["canceled"]}


def test_deploy_marker_lifecycle_is_complete() -> None:
    text = CONFIG.read_text()
    assert "circleci run release plan sak-mcp-deploy" in text
    for status in ("running", "SUCCESS", "FAILED", "CANCELED"):
        assert f"--status={status}" in text
    assert 'scripts/ci/release_smoke.sh "$image"' in text
    assert "sak:stable" in text


def test_rollback_pipeline_uses_deploy_values() -> None:
    data = yaml.safe_load(ROLLBACK.read_text())
    job = data["jobs"]["rollback-component"]
    assert job["environment"]["TARGET_VERSION"] == "<< pipeline.deploy.target_version >>"
    text = ROLLBACK.read_text()
    assert "--rollback" in text and "release_smoke.sh" in text and "sak:stable" in text
    assert _requires(_jobs(data["workflows"]["rollback"])["cancel-rollback"]) == {
        "rollback-component": ["canceled"]
    }


def test_no_secret_values_committed() -> None:
    for path in (CONFIG, ROLLBACK, SMOKE, SIGNAL):
        assert not re.search(r"CCIVWH_[A-Za-z0-9_]{10,}|ghp_[A-Za-z0-9]{20,}", path.read_text()), (
            path
        )


def test_failure_marker_is_not_shell_sourced() -> None:
    config = CONFIG.read_text()
    rollback = ROLLBACK.read_text()
    assert "source failure_reason.env" not in config + rollback
    assert "sed -n 's/^FAILURE_REASON=//p' failure_reason.env" in config + rollback


def test_dockerfile_python_satisfies_requires_python() -> None:
    base = re.search(r"^FROM python:(\d+)\.(\d+)", (REPO / "Dockerfile").read_text(), re.M)
    assert base, "Dockerfile must build from a python:X.Y image"
    spec = re.search(
        r'requires-python = ">=(\d+)\.(\d+),<(\d+)\.(\d+)"', (REPO / "pyproject.toml").read_text()
    )
    assert spec
    ver = (int(base[1]), int(base[2]))
    assert (int(spec[1]), int(spec[2])) <= ver < (int(spec[3]), int(spec[4])), ver


@pytest.mark.parametrize("script", [SMOKE, SIGNAL])
def test_scripts_are_executable_bash(script: Path) -> None:
    assert script.stat().st_mode & stat.S_IXUSR
    subprocess.run(["bash", "-n", str(script)], check=True)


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
    assert not (tmp_path / "failure_reason.env").exists()


def test_smoke_fails_and_records_reason_when_recall_breaks(tmp_path: Path) -> None:
    broken = GOOD.replace("release smoke check", "nothing here")
    res = subprocess.run(
        ["bash", str(SMOKE), "img:1"],
        cwd=tmp_path,
        env=_fake_docker(tmp_path, broken),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    # CircleCI's mark-failed step reads this file with sed (never source); check that value.
    extracted = subprocess.run(
        ["bash", "-c", "sed -n 's/^FAILURE_REASON=//p' failure_reason.env | head -n 1"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert extracted == "Release smoke failed: tools/call recall did not read the fact back"
    marker = (tmp_path / "failure_reason.env").read_text().strip()
    assert (
        marker
        == "FAILURE_REASON=Release smoke failed: tools/call recall did not read the fact back"
    )


def test_signal_skips_without_secret(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CIRCLECI_DEPLOY_")}
    res = subprocess.run(
        ["bash", str(SIGNAL), "triggered", "sak-mcp", "production", "abc1234"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "skipping" in res.stderr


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


@pytest.mark.parametrize("config_path", [CONFIG, ROLLBACK], ids=["config", "rollback"])
def test_every_run_step_is_valid_bash(config_path: Path) -> None:
    """A truncated or duplicated shell block fails its job at parse time, not at run time.

    ``deploy-image`` failed on every push to main because a botched merge left an
    unterminated ``if`` in "Build and push image": CircleCI reports a fast job
    failure, so the deploy never got as far as ``ghcr-login``.
    """
    commands = _run_commands(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    assert commands, f"no run steps found in {config_path}"

    broken = []
    for label, command in commands:
        proc = subprocess.run(["bash", "-n"], input=command, text=True, capture_output=True)
        if proc.returncode != 0:
            broken.append(f"{label}: {proc.stderr.strip()}")

    assert not broken, "shell syntax errors in CircleCI run steps:\n" + "\n".join(broken)


@pytest.mark.parametrize("path", [CONFIG, ROLLBACK], ids=lambda p: p.name)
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


def test_release_signal_is_sent_once(tmp_path: Path) -> None:
    calls = tmp_path / "calls"
    env = _fake_command(tmp_path, "curl", f'echo call >> "{calls}"; printf 200')
    env |= {"CIRCLECI_DEPLOY_HOOK_SECRET": "placeholder", "CIRCLECI_DEPLOY_ORG_ID": "org"}
    result = subprocess.run(
        [str(SIGNAL), "resolved", "sak-mcp", "production", "abc1234"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "HTTP 200" in result.stdout
    assert calls.read_text().splitlines() == ["call"]


def test_smoke_failure_reason_is_one_line_without_image_output(tmp_path: Path) -> None:
    env = _fake_command(tmp_path, "docker", "echo from-the-image; echo second-line; exit 1")
    result = subprocess.run(
        [str(SMOKE), "sak:test"], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert result.returncode == 1
    assert "from-the-image" in result.stderr
    marker = (tmp_path / "failure_reason.env").read_text()
    assert marker.count("\n") == 1
    assert "from-the-image" not in marker
    assert marker.count("--version exited non-zero") == 1
