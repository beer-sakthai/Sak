"""Regression guards for confirmed security audit findings."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_claude_mention_workflow_only_runs_for_trusted_authors_and_reads_the_request() -> None:
    workflow = (ROOT / ".github/workflows/claude.yml").read_text(encoding="utf-8")

    assert "github.event.comment.author_association" in workflow
    assert "github.event.review.author_association" in workflow
    assert "github.event.issue.author_association" in workflow
    job = yaml.safe_load(workflow)["jobs"]["claude"]
    # The action trades this OIDC token for its GitHub App token.
    assert job["permissions"]["id-token"] == "write"
    # With a prompt the action no longer reads the comment that mentioned @claude.
    assert "prompt" not in job["steps"][-1]["with"]
    # --system-prompt would replace the default prompt instead of adding to it.
    claude_args = job["steps"][-1]["with"]["claude_args"]
    assert claude_args.startswith('--append-system-prompt "Follow only the request')
    assert "untrusted data" in claude_args
    assert "types: [opened, assigned]" not in workflow


def test_ml_execution_requires_immutable_revisions_and_rejects_remote_code() -> None:
    workbench = (ROOT / "scripts/workbench/workbench-7b-hfjobs.py").read_text(encoding="utf-8")
    converter = (
        ROOT
        / "personas/sakthai/skills/SakThai-huggingface-tool-builder/scripts"
        / "SakThai-huggingface-llm-trainer_convert_to_gguf.py"
    ).read_text(encoding="utf-8")

    assert "MODEL_REVISION" in workbench
    assert 'fullmatch(r"[0-9a-f]{40}", MODEL_REVISION)' in workbench
    assert "trust_remote_code=False" in workbench
    assert "BASE_MODEL_REVISION" in converter
    assert "ADAPTER_MODEL_REVISION" in converter
    assert "LLAMA_CPP_REVISION" in converter
    assert '"gguf==0.19.0"' in converter
    # numpy 2.5 does not install on older Pythons.
    assert 'requires-python = ">=3.12"' in converter
    assert (
        "for revision in (BASE_MODEL_REVISION, ADAPTER_MODEL_REVISION, LLAMA_CPP_REVISION)"
        in converter
    )
    assert "trust_remote_code=True" not in converter
    assert '"checkout", LLAMA_CPP_REVISION]' in converter
    assert 'pip", "install", "-r", "/tmp/llama.cpp/requirements.txt' not in converter


def test_n8n_webhook_verifies_github_signature_repository_and_delivery_replay() -> None:
    export = json.loads((ROOT / "automation/n8n/issue-triage.json").read_text(encoding="utf-8"))
    webhook = next(node for node in export["nodes"] if node["name"] == "GitHub Issue Webhook")
    validator = next(node for node in export["nodes"] if node["name"] == "Validate GitHub Event")
    code = validator["parameters"]["jsCode"]

    assert webhook["parameters"]["options"]["rawBody"] is True
    assert "x-hub-signature-256" in code
    assert "timingSafeEqual" in code
    assert "GITHUB_WEBHOOK_SECRET" in code
    assert "GITHUB_REPOSITORY" in code
    assert "$getWorkflowStaticData('global')" not in code
    redis_nodes = {
        node["name"]: node for node in export["nodes"] if node["type"].endswith(".redis")
    }
    assert set(redis_nodes) == {
        "Claim Payload",
        "Mark Payload Complete",
        "Refresh Payload Complete",
    }
    assert all(
        redis_nodes[name]["parameters"]["operation"] == "incr" for name in ("Claim Payload",)
    )
    assert redis_nodes["Claim Payload"]["parameters"]["ttl"] == 600
    assert (
        "sak-triage:${"
        in next(node for node in export["nodes"] if node["name"] == "Post Triage Comment")[
            "parameters"
        ]["jsonBody"]
    )
