#!/usr/bin/env python3
"""Classify changed files for GitHub Actions path-scoped jobs in `.github/workflows/ci.yml`.

Replaces duplicated inline `git diff | grep` snippets across workflows with a single
stdlib-only, unit-tested detector (PLAN.md §39 Phase 3, T3).

Key safety properties:
- Uses `git diff --name-only --no-renames <base>...<head>` so moving/renaming a file
  out of a watched directory still triggers that scope's checks.
- Captures git output in Python rather than piping into `grep -q` (immune to SIGPIPE
  under `set -o pipefail`).
- Non-`pull_request` events (`push`, `workflow_dispatch`, etc.) return `true` for all
  scopes so default-branch and manual runs never skip checks.
- Missing `--base-sha` on a `pull_request` fails closed (non-zero exit).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

SELF_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.github/workflows/ci\.yml$"),
    re.compile(r"^scripts/ci_changes\.py$"),
)

SCOPE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "apps": (
        *SELF_PATTERNS,
        re.compile(r"^apps/"),
        re.compile(r"^personas/sakthai/web/contracts\.py$"),
        re.compile(r"^scripts/gen_dashboard_types\.py$"),
        re.compile(r"^docs/images/personas/"),
        re.compile(r"^package.*\.json$"),
        re.compile(r"^tsconfig.*\.json$"),
        re.compile(r"^\.github/apps-requirements\.(in|lock)$"),
    ),
    "contracts": (
        *SELF_PATTERNS,
        re.compile(r"^\.claude/agents/"),
        re.compile(r"^docs/sak-family-agent-github-actions-guide\.md$"),
        re.compile(r"^personas/[^/]+/SOUL\.md$"),
        re.compile(r"^personas/[^/]+/config/"),
        re.compile(r"^personas/[^/]+/skills/"),
        re.compile(r"^personas/shared/"),
        re.compile(
            r"^scripts/(compose_persona|diagnose_personas|export_agent_repo|validate_agent_definition)\.py$"
        ),
        re.compile(
            r"^tests/test_(soul_consistency|compose_persona|export_agent_repo|"
            r"persona_guardrails_parity|persona_security_config|persona_structure_parity)\.py$"
        ),
    ),
    "docker": (
        *SELF_PATTERNS,
        re.compile(r"^Dockerfile\.sandbox$"),
        re.compile(r"^pyproject\.toml$"),
        re.compile(r"^uv\.lock$"),
        re.compile(r"^personas/sakthai/"),
    ),
}


def _normalize_path(raw: str) -> str:
    path = raw.strip()
    while path.startswith("./"):
        path = path[2:]
    return path


def classify_changed_files(paths: Iterable[str]) -> dict[str, bool]:
    """Return `{scope: bool}` indicating which CI scopes intersect `paths`."""
    normalized = [_normalize_path(p) for p in paths if p and p.strip()]
    return {
        scope: any(pattern.search(path) for path in normalized for pattern in patterns)
        for scope, patterns in SCOPE_PATTERNS.items()
    }


def changed_files_for_range(
    base_sha: str,
    head_ref: str = "HEAD",
    *,
    cwd: Path | None = None,
) -> list[str]:
    """Return changed repository-relative paths between `base_sha` and `head_ref`.

    Passes `--no-renames` so moving a file out of a watched path emits both the
    deleted source path and the added destination path.
    """
    if not base_sha or not base_sha.strip():
        raise ValueError("base_sha is required for pull_request change detection")
    if not head_ref or not head_ref.strip():
        raise ValueError("head_ref must not be empty")
    proc = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base_sha.strip()}...{head_ref.strip()}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def format_github_outputs(flags: dict[str, bool]) -> str:
    """Format scope booleans as GitHub Actions `$GITHUB_OUTPUT` lines."""
    return "".join(
        f"{scope}={'true' if enabled else 'false'}\n" for scope, enabled in flags.items()
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--event-name",
        default=os.environ.get("EVENT_NAME", os.environ.get("GITHUB_EVENT_NAME", "")),
        help="GitHub Actions event name (non-pull_request events enable all scopes).",
    )
    parser.add_argument(
        "--base-sha",
        default=os.environ.get("BASE_SHA", ""),
        help="Base commit SHA for pull_request diffs.",
    )
    parser.add_argument(
        "--head-ref",
        default=os.environ.get("HEAD_REF", "HEAD"),
        help="Head git ref for pull_request diffs (default: HEAD).",
    )
    parser.add_argument(
        "--github-output",
        default=os.environ.get("GITHUB_OUTPUT", ""),
        help="Path to GitHub Actions GITHUB_OUTPUT file (defaults to stdout when empty).",
    )
    args = parser.parse_args(argv)

    if args.event_name != "pull_request":
        flags = {scope: True for scope in SCOPE_PATTERNS}
    else:
        try:
            changed = changed_files_for_range(args.base_sha, args.head_ref)
        except (ValueError, subprocess.CalledProcessError) as exc:
            print(f"ci_changes: failed to detect changed files: {exc}", file=sys.stderr)
            return 1
        flags = classify_changed_files(changed)

    rendered = format_github_outputs(flags)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write(rendered)
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
