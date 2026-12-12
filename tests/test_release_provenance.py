"""Regression tests for the release-policy tooling added for issue #70.

The policy decided on issue #70 (2026-12-12) is: start clean. Exactly one
bridge release covers the historical tag range, the remaining historical tags
stay bare, and every release states its build-provenance status.

These tests lock that policy in code, so a later change cannot quietly widen it
back into a bulk back-fill.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
BRIDGE = SCRIPTS / "bridge_release.sh"
ANNOTATE = SCRIPTS / "annotate_release_provenance.sh"
BACKFILL = SCRIPTS / "backfill_releases.sh"
CHECKLIST = REPO_ROOT / "docs" / "uf-release-checklist.md"


def _read(path: Path) -> str:
    assert path.is_file(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


def test_bridge_script_exists() -> None:
    assert BRIDGE.is_file(), "scripts/bridge_release.sh is missing"


def test_bridge_script_is_dry_run_by_default() -> None:
    body = _read(BRIDGE)
    assert "EXECUTE=false" in body
    assert "--yes" in body
    assert "Refusing to run in CI" in body


def test_bridge_script_creates_exactly_one_release() -> None:
    body = _read(BRIDGE)
    assert body.count("--method POST") == 1, "the bridge creates one release, not a loop"
    assert "gh release create" not in body, "the bridge must not use the bulk create path"


def test_bridge_script_keeps_latest_on_the_newest_version() -> None:
    body = _read(BRIDGE)
    assert "make_latest" in body, "the bridge must re-assert latest after publishing"


def test_bridge_script_states_the_missing_attestation() -> None:
    body = _read(BRIDGE)
    assert "attest-build-provenance.yml" in body
    assert "cannot be attested retroactively" in body


def test_annotate_script_is_idempotent() -> None:
    body = _read(ANNOTATE)
    assert "already carries the provenance line" in body
    assert "attest-build-provenance.yml" in body


def test_backfill_script_requires_an_explicit_policy_override() -> None:
    body = _read(BACKFILL)
    assert "--override-policy" in body
    assert "issue #70" in body
    assert "start clean" in body


def test_release_checklist_records_the_decision() -> None:
    checklist = _read(CHECKLIST)
    assert "start clean" in checklist
    assert "bridge_release.sh" in checklist
    assert "annotate_release_provenance.sh" in checklist
