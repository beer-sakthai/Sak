#!/usr/bin/env python3
"""Weekly CI/PR health audit for beer-sakthai/Sak (PLAN.md §39 Phase 5).

Reports, never gates (always exit 0):
1. Ruleset drift — required contexts in .github/required-checks.json vs the
   check names produced by pull_request workflows.
2. Open PRs whose head has failing or still-pending required checks.
3. Failed workflow runs in the last 50 on the default branch.

Stdlib only; talks to GitHub via `gh api --jq` (gh embeds jq, so no jq
binary is required on the runner). Usage: ci_pr_health.py [--repo OWNER/REPO]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_CHECKS_FILE = REPO_ROOT / ".github" / "required-checks.json"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def load_required_checks(path: Path = REQUIRED_CHECKS_FILE) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("contexts", []))


def produced_check_names(workflows_dir: Path = WORKFLOWS_DIR) -> set[str]:
    """Check names produced by jobs in pull_request-triggered workflows (best effort)."""
    import yaml  # type: ignore[import-untyped]

    names: set[str] = set()
    for path in sorted(workflows_dir.glob("*.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        on = data.get("on", data.get(True))
        triggers = set(on) if isinstance(on, list) else set(on) if isinstance(on, dict) else {on}
        if "pull_request" not in triggers:
            continue
        for job in (data.get("jobs") or {}).values():
            if isinstance(job, dict):
                names.add(str(job.get("name", "")))
    return {n for n in names if n}


def ruleset_drift(required: list[str], produced: set[str]) -> list[str]:
    """Required contexts with no pull_request workflow producing them."""
    return [c for c in required if c not in produced]


def summarize_runs(runs: list[dict]) -> dict:
    """Bucket workflow runs by conclusion and list the failures."""
    failures = [
        f"{r.get('name')} ({r.get('conclusion')}) on {r.get('head_branch')} {r.get('created_at', '')}"
        for r in runs
        if r.get("status") == "completed"
        and r.get("conclusion") not in ("success", "skipped", "neutral")
    ]
    counts: dict[str, int] = {}
    for r in runs:
        if r.get("status") == "completed":
            counts[r.get("conclusion", "?")] = counts.get(r.get("conclusion", "?"), 0) + 1
        else:
            counts["in_progress"] = counts.get("in_progress", 0) + 1
    return {"total": len(runs), "by_conclusion": counts, "failures": failures}


def gh_json(endpoint: str, jq: str, *, paginate: bool = True) -> list[dict]:
    """``jq`` must stream objects (``.[]``): gh prints one JSON value per line."""
    out = subprocess.run(
        ["gh", "api", endpoint, "--jq", jq, *(["--paginate"] if paginate else [])],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        raise RuntimeError(f"gh api failed for {endpoint}: {out.stderr.strip()}")
    return [json.loads(line) for line in out.stdout.split("\n") if line]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="beer-sakthai/Sak")
    args = parser.parse_args()

    required = load_required_checks()
    produced = produced_check_names()
    drift = ruleset_drift(required, produced)

    runs = gh_json(
        f"repos/{args.repo}/actions/runs?per_page=50", ".workflow_runs[]", paginate=False
    )
    summary = summarize_runs(runs)

    print(f"# CI PR Health Audit — {args.repo}")
    print(f"\n## Ruleset drift ({len(drift)})")
    if drift:
        for c in drift:
            print(f"- required check with no PR producer: {c}")
    else:
        print("- none: every required context has a pull_request producer")

    print(f"\n## Last {summary['total']} workflow runs")
    print(f"- by conclusion: {summary['by_conclusion']}")
    for f in summary["failures"]:
        print(f"- FAILURE: {f}")

    print("\n## Open PRs with failing required checks")
    prs = gh_json(
        f"repos/{args.repo}/pulls?state=open&per_page=100",
        ".[] | {number, title, head: .head.ref, sha: .head.sha}",
    )
    any_bad = False
    for pr in prs:
        checks = gh_json(
            f"repos/{args.repo}/commits/{pr['sha']}/check-runs?per_page=100",
            ".check_runs[] | {name, conclusion, status}",
        )
        bad = [
            c
            for c in checks
            if c["name"] in required and c["conclusion"] not in ("success", "skipped", None)
        ]
        pending = [
            c
            for c in checks
            if c["name"] in required and c["status"] != "completed"
        ]
        if bad or pending:
            any_bad = True
            print(f"- PR #{pr['number']} ({pr['head']}): failing={bad} pending={pending}")
    if not any_bad:
        print("- none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
