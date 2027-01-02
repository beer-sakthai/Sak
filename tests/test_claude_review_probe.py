"""Run the "Explain a failed review" step of claude-code-review.yml against a stub CLI.

The step prints CLI output to a public log, so its redaction and its muting of
workflow commands are a security boundary.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "claude-code-review.yml"
REJECTED = "::notice::CLAUDE_CODE_OAUTH_TOKEN is rejected"
LIMITED = "::notice::The Claude plan behind this token is rate-limited"
WORKS = "::notice::The token works"


def _run_probe(tmp_path: Path, output: str, exit_code: int) -> str:
    """Run the real step as the runner does (`bash -e`) and return its stdout."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["claude-review"]["steps"]
    script = next(s["run"] for s in steps if s.get("name") == "Explain a failed review")

    (tmp_path / "output.txt").write_text(output + "\n", encoding="utf-8")
    cli = tmp_path / ".local" / "bin" / "claude"
    cli.parent.mkdir(parents=True)
    cli.write_text(f'#!/bin/bash\ncat "$HOME/output.txt"\nexit {exit_code}\n', encoding="utf-8")
    cli.chmod(0o755)

    proc = subprocess.run(
        ["bash", "-e", "-c", script],
        env={"HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.mark.parametrize(
    ("output", "exit_code", "notice"),
    [
        ("Failed to authenticate: OAuth token revoked.", 1, REJECTED),
        ("API Error: 401 nope", 1, REJECTED),
        ("HTTP 429 Too Many Requests", 1, LIMITED),
        ("You've hit your limit, resets 3pm", 1, LIMITED),
        ("5-hour limit reached", 1, LIMITED),
        ("ok", 0, WORKS),
        # Digits inside a request ID are not a status code.
        ("API Error: 500 req_011401abc429", 1, None),
    ],
)
def test_probe_names_the_cause(
    tmp_path: Path, output: str, exit_code: int, notice: str | None
) -> None:
    stdout = _run_probe(tmp_path, output, exit_code)
    assert output in stdout
    for candidate in (REJECTED, LIMITED, WORKS):
        assert (candidate in stdout) is (candidate == notice)


def test_probe_prints_the_cause_among_other_matching_lines(tmp_path: Path) -> None:
    cause = "Failed to authenticate: OAuth token revoked."
    stdout = _run_probe(tmp_path, "\n".join([cause, "unknown model setting", *["."] * 8]), 1)
    assert cause in stdout


def test_probe_redacts_emails_and_tokens(tmp_path: Path) -> None:
    # Assembled here so that secret scanners do not flag the file.
    secrets = ["person@example.com", "sk-" + "ant-" + "x" * 20, "ghp" + "_" + "y" * 36]
    secrets.append("github" + "_pat_" + "z" * 30)
    secrets.append("oauth" + "_token_" + "w" * 30)
    stdout = _run_probe(tmp_path, "error: " + " ".join(secrets), 1)
    assert "error: <email> <token> <token> <token> <token>" in stdout
    for secret in secrets:
        assert secret not in stdout


def test_probe_output_cannot_issue_workflow_commands(tmp_path: Path) -> None:
    forged = "::error::forged"
    lines = _run_probe(tmp_path, forged, 1).splitlines()
    stop = next(i for i, line in enumerate(lines) if line.startswith("::stop-commands::"))
    token = lines[stop].removeprefix("::stop-commands::")
    assert re.fullmatch(r"[0-9a-f]{32}", token)
    assert stop < lines.index(forged) < lines.index(f"::{token}::")
