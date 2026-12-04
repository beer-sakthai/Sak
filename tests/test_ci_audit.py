"""Unit tests for the CI workflow audit engine (personas.sakthai.ci.audit)."""

from __future__ import annotations

from pathlib import Path

from sakthai.ci.audit import (
    audit_workflow_file,
    audit_workflows,
)


def test_audit_workflow_item_parsing(tmp_path: Path) -> None:
    wf = tmp_path / "sample.yml"
    wf.write_text(
        """name: Sample Workflow
on:
  pull_request:
    types: [opened]

concurrency:
  group: sample-${{ github.ref }}
  cancel-in-progress: true

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
""",
        encoding="utf-8",
    )

    item = audit_workflow_file(wf)
    assert item.filename == "sample.yml"
    assert "pull_request" in item.triggers
    assert item.concurrency_group == "sample-${{ github.ref }}"
    assert item.unpinned_actions == []
    assert item.auto_merge_detected is False


def test_audit_workflow_detects_auto_merge_and_unpinned_action(tmp_path: Path) -> None:
    wf = tmp_path / "bad.yml"
    wf.write_text(
        """name: Bad Workflow
on:
  pull_request:

jobs:
  merge:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Auto Merge
        run: gh pr merge --auto --squash
""",
        encoding="utf-8",
    )

    item = audit_workflow_file(wf)
    assert item.auto_merge_detected is True
    assert len(item.unpinned_actions) >= 1
    assert "actions/checkout@v4" in item.unpinned_actions[0]


def test_audit_workflows_aggregate_report(tmp_path: Path) -> None:
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)

    (wf_dir / "pr.yml").write_text(
        """name: PR
on: [pull_request]
concurrency:
  group: pr
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: echo ok
""",
        encoding="utf-8",
    )

    report = audit_workflows(tmp_path)
    assert report.total_workflows == 1
    assert report.pr_workflows_count == 1
    assert report.unpinned_actions == []
    assert report.auto_merge_violations == []
    assert report.health_score == 100.0

    data = report.to_dict()
    assert data["total_workflows"] == 1
    assert "pr_workflows_count" in data

    md = report.to_markdown()
    assert "# GitHub Actions CI/CD Analytics Audit" in md
    assert "100% SHA-Pinned" in md
    assert "pull_request" in md


def test_audit_workflows_penalizes_unpinned_and_automerge(tmp_path: Path) -> None:
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)

    (wf_dir / "bad.yml").write_text(
        """name: Bad
on: [pull_request]
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: gh pr merge --auto
""",
        encoding="utf-8",
    )

    report = audit_workflows(tmp_path)
    assert len(report.unpinned_actions) == 1
    assert len(report.auto_merge_violations) == 1
    assert report.health_score == 93.0
    md = report.to_markdown()
    assert "Unpinned Action References" in md
    assert "Auto-Merge Policy Violations" in md


def test_audit_edge_cases_grades_and_malformed_workflows(tmp_path: Path) -> None:
    from sakthai.ci.audit import WorkflowAuditReport

    # Markdown health grade buckets: D (<70), C (<80), B (<90), A (<96), A+ (>=96)
    for score, expected_grade in (
        (65.0, "**D**"),
        (75.0, "**C**"),
        (85.0, "**B**"),
        (92.0, "**A**"),
        (98.0, "**A+**"),
    ):
        md = WorkflowAuditReport(health_score=score).to_markdown()
        assert f"Grade: {expected_grade}" in md

    # Missing .github/workflows returns empty default report (L241)
    empty_report = audit_workflows(tmp_path / "no-workflows-repo")
    assert empty_report.total_workflows == 0
    assert empty_report.health_score == 100.0

    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)

    # 1. Invalid YAML triggers parsing error branch (L152-L158)
    (wf_dir / "broken.yml").write_text("name: Broken\non: [unclosed\n", encoding="utf-8")
    broken_item = audit_workflow_file(wf_dir / "broken.yml")
    assert broken_item.issues and "YAML parsing error" in broken_item.issues[0]

    # 2. Non-dict YAML root falls back to empty dict (L150-L151)
    (wf_dir / "list_root.yml").write_text("- item1\n- item2\n", encoding="utf-8")
    list_item = audit_workflow_file(wf_dir / "list_root.yml")
    assert list_item.triggers == []

    # 3. String `on`, string `concurrency`, non-dict job/step shapes, and AUTO_MERGE_ACTIONS uses:
    sha = "a" * 40
    (wf_dir / "odd_shapes.yml").write_text(
        f"""name: Odd Shapes
on: push
concurrency: simple-group
jobs:
  not_a_dict: "invalid"
  bad_steps:
    runs-on: ubuntu-latest
    steps: "not-a-list"
  real_job:
    runs-on: ubuntu-latest
    steps:
      - "not-a-dict-step"
      - uses: ./local-action
      - uses: reitermarkus/automerge@{sha}
""",
        encoding="utf-8",
    )
    odd_item = audit_workflow_file(wf_dir / "odd_shapes.yml")
    assert odd_item.triggers == ["push"]
    assert odd_item.concurrency_group == "simple-group"
    assert odd_item.auto_merge_detected is True
    assert odd_item.unpinned_actions == []

    # 4. Non-dict jobs + schedule & workflow_dispatch triggers
    (wf_dir / "cron_dispatch.yaml").write_text(
        """name: Cron & Dispatch
on: [schedule, workflow_dispatch]
jobs: "not-a-dict"
""",
        encoding="utf-8",
    )

    report = audit_workflows(tmp_path)
    assert report.total_workflows == 4
    assert report.push_workflows_count == 1
    assert report.schedule_workflows_count == 1
    assert report.workflow_dispatch_count == 1
    assert len(report.auto_merge_violations) == 1

    # 5. Existing but empty .github/workflows dir (L287->292)
    empty_dir_repo = tmp_path / "empty-wf-dir"
    (empty_dir_repo / ".github" / "workflows").mkdir(parents=True)
    zero_report = audit_workflows(empty_dir_repo)
    assert zero_report.total_workflows == 0
    assert zero_report.health_score == 100.0
