# Persona Mirror Noise Reduction (ADR-0001 Phase 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collapse the five mirrored persona package trees in GitHub PR diffs via `.gitattributes` (`linguist-generated=true`) and reject hand-edits to mirrored package copies in CI without adding a new PR workflow or altering ADR-0001's committed mirrors.

**Architecture:** Keep ADR-0001 Option B intact (canonical package at `personas/sakthai/`, five mirrors synced via `make sync-personas`). Add targeted `linguist-generated=true` rules to `.gitattributes` for mirrored package `.py` files under `personas/{sakking,saksee,saksit,sakjules,saktan}/` while explicitly exempting genuinely per-persona overlays (`SOUL.md`, `*.md`, `skills/**`, `config/**`, `evolution/**`, `reports/**`). Add `scripts/check_persona_mirror_edits.py` reusing `scripts/sync_personas.py`'s exact `COPIES` and `_is_parity_py()` classification to reject both drift and mirror-only diffs, and invoke it as a step inside existing `.github/workflows/ci.yml` so `PR_FANOUT_BUDGET = 33` stays unchanged.

**Tech Stack:** Git `.gitattributes`, Python 3.11+ (`subprocess`, `pathlib`), GitHub Actions (`ci.yml`), `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-04-cli-hardening-roadmap-design.md`

## Global Constraints

- Python 3.11+ (`requires-python = ">=3.11,<3.13"`), 4-space indentation, 100-char line length, clean `ruff check` & `ruff format --check` across `personas/sakthai` and `tests`, zero `bandit` findings (`uv run --locked bandit -c pyproject.toml -r personas/sakthai`).
- Core package branch+line coverage MUST remain ≥ 96.0000% (`uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/`).
- `tests/test_ci_consolidation_guards.py` enforces `PR_FANOUT_BUDGET = 33` and required-check uniqueness (`.github/required-checks.json`). Do NOT add a new `pull_request` workflow file.
- Adding new `tests/test_*.py` files requires running `make readme-metrics` and verifying `uv run --locked python scripts/gen_readme_metrics.py --check`.
- Keep ADR-0001 mirrors intact (`tests/test_persona_package_parity.py` continues to enforce byte-identity); never delete the five copies in this phase.
- Never auto-merge PRs (`gh pr merge` / `--auto`).

## Review Focus

1. **Per-persona overlay files (`SOUL.md`, `skills/**`, `config/**`, `evolution/**`, `reports/**`, `*.md`) under the five sibling personas:** Must NEVER be marked `linguist-generated=true` (verified via `git check-attr linguist-generated`), so real persona identity/skill/config edits stay expanded in PR diffs. (Pinned in Task 1)
2. **PR touching a mirrored `.py` file (`personas/sakking/cli/system.py`) while leaving canonical `personas/sakthai/cli/system.py` unchanged:** `check_persona_mirror_edits.py` must exit `1` and name the offending mirror path plus the fix (`edit personas/sakthai/... and run make sync-personas`), even before or alongside byte-parity drift checks. (Pinned in Task 2)
3. **PR deleting a canonical module and running `make sync-personas` (deletes the 5 mirrored `.py` files too):** Must be ACCEPTED (exit `0`), because both `personas/sakthai/<rel>` and `personas/<copy>/<rel>` appear in the diff and `sync_personas.py --check` reports zero drift. (Pinned in Task 2)
4. **Shallow CI checkout (`fetch-depth: 1` on `pull_request`) where `<base>...<head>` merge-base may not exist locally:** The `ci.yml` step must fetch `base_sha` cleanly or pass `--changed-files-file` / use `fetch-depth: 0` on the PR mirror-guard step without failing on `push` events where `github.event.pull_request` is absent. (Pinned in Task 3)
5. **CI workflow fan-out ratchet (`tests/test_ci_consolidation_guards.py` T1/T4/T5/T7):** Adding the mirror-guard step to `ci.yml` must keep all four CI consolidation guard tests passing without changing `PR_FANOUT_BUDGET`. (Pinned in Task 3)

---

## File Structure

- **Modify:** `.gitattributes` — Add `linguist-generated=true` rules for mirrored package `.py` files under `personas/{sakking,saksee,saksit,sakjules,saktan}/` with explicit `-linguist-generated` negations for `PER_PERSONA_DIRS` (`skills/**`, `config/**`, `evolution/**`, `tests/**`) matching `scripts/sync_personas.py`.
- **Create:** `scripts/check_persona_mirror_edits.py` — Pure testable validator + CLI (`--base`, `--head`, `--changed-files`) checking both mirror-only edit rejection and `scripts/sync_personas.py --check`.
- **Create:** `tests/test_persona_mirror_hygiene.py` — `git check-attr` tests for `.gitattributes` coverage/exemptions + unit tests for `check_persona_mirror_edits.py` (mirror-only edit, synced edit, synced deletion, per-persona overlay edit, drift).
- **Modify:** `.github/workflows/ci.yml` — Add PR-only mirror-guard step invoking `uv run --locked python scripts/check_persona_mirror_edits.py` on `pull_request`.
- **Modify:** `docs/adr/ADR-0001-persona-package-duplication.md` — Record the `.gitattributes` `linguist-generated` + CI mirror-edit guard note under Option B hardening while leaving Option C open for standalone repo retirement.
- **Update:** `docs/metrics-snapshot.json` (via `make readme-metrics`) and `PLAN.md` (mark Phase 4 `[x] YYYY-MM-DD`).

---

### Task 1: Mark Persona Package Mirrors `linguist-generated=true` in `.gitattributes`

**Files:**
- Modify: `.gitattributes:1-3`
- Test: `tests/test_persona_mirror_hygiene.py`

**Interfaces:**
- Consumes: `scripts/sync_personas.py` (`COPIES`, `PER_PERSONA_DIRS`).
- Produces: `.gitattributes` rules verified by `git check-attr linguist-generated`.

- [ ] **Step 1: Write the failing `.gitattributes` test in `tests/test_persona_mirror_hygiene.py`**

```python
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
COPIES = ("sakking", "saksee", "saksit", "sakjules", "saktan")


def _linguist_generated(rel_path: str) -> str:
    out = subprocess.check_output(
        ["git", "check-attr", "linguist-generated", "--", rel_path],
        cwd=REPO_ROOT,
        text=True,
    ).strip()
    return out.rsplit(": ", 1)[-1]


@pytest.mark.parametrize("persona", COPIES)
def test_mirrored_package_py_marked_linguist_generated(persona: str) -> None:
    assert _linguist_generated(f"personas/{persona}/config.py") == "true"
    assert _linguist_generated(f"personas/{persona}/cli/__init__.py") == "true"
    assert _linguist_generated(f"personas/{persona}/agent/loop.py") == "true"


@pytest.mark.parametrize("persona", COPIES)
def test_per_persona_overlays_not_marked_linguist_generated(persona: str) -> None:
    for overlay in (
        f"personas/{persona}/SOUL.md",
        f"personas/{persona}/config/config.yaml",
        f"personas/{persona}/skills/README.md",
        f"personas/{persona}/evolution/core/constraints.py",
    ):
        assert _linguist_generated(overlay) != "true", f"{overlay} must not be collapsed"


def test_canonical_sakthai_package_never_marked_linguist_generated() -> None:
    assert _linguist_generated("personas/sakthai/config.py") != "true"
    assert _linguist_generated("personas/sakthai/cli/__init__.py") != "true"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_persona_mirror_hygiene.py -v`
Expected: FAIL (`_linguist_generated("personas/sakking/config.py")` returns `"unspecified"`, not `"true"`).

- [ ] **Step 3: Add mirror `linguist-generated=true` rules and per-persona negations to `.gitattributes`**

Append explicit rules for each of the five copies (`personas/sakking/**/*.py`, `personas/saksee/**/*.py`, `personas/saksit/**/*.py`, `personas/sakjules/**/*.py`, `personas/saktan/**/*.py` marked `linguist-generated=true`) followed immediately by `-linguist-generated` negations for each copy's `PER_PERSONA_DIRS` (`skills/**`, `config/**`, `evolution/**`, `tests/**`) so GitHub collapses only mirrored package `.py` files on `sync_personas.py`'s parity surface while keeping `personas/sakthai/**` and all persona overlays expanded.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --locked pytest tests/test_persona_mirror_hygiene.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .gitattributes tests/test_persona_mirror_hygiene.py
git commit -m "chore(git): mark mirrored persona package copies linguist-generated"
```

---

### Task 2: Hand-Edit Mirror Guard Script (`scripts/check_persona_mirror_edits.py`)

**Files:**
- Create: `scripts/check_persona_mirror_edits.py`
- Test: `tests/test_persona_mirror_hygiene.py`

**Interfaces:**
- Consumes: `scripts/sync_personas.py` (`CANONICAL`, `COPIES`, `PER_PERSONA_DIRS`, `_is_parity_py`, `parity_files`).
- Produces:
  - `find_hand_edited_mirrors(changed_files: Sequence[str]) -> list[str]` (pure function returning sorted offending mirror paths whose canonical `personas/sakthai/<rel>` is NOT in `changed_files`)
  - `main(argv: list[str] | None = None) -> int` CLI accepting `--base <ref> --head <ref>` or `--changed-files <path ...>` (runs `find_hand_edited_mirrors` AND `sync_personas.py --check`; exits `0` only if both pass)

- [ ] **Step 1: Add failing unit tests for `find_hand_edited_mirrors` in `tests/test_persona_mirror_hygiene.py`**

```python
import importlib.util


def _load_guard_module() -> object:
    spec = importlib.util.spec_from_file_location(
        "check_persona_mirror_edits", REPO_ROOT / "scripts" / "check_persona_mirror_edits.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guard_rejects_mirror_edit_without_canonical_edit() -> None:
    mod = _load_guard_module()
    offenders = mod.find_hand_edited_mirrors(["personas/sakking/cli/system.py"])
    assert offenders == ["personas/sakking/cli/system.py"]


def test_guard_accepts_synced_canonical_and_mirror_edits_or_deletions() -> None:
    mod = _load_guard_module()
    changed = [
        "personas/sakthai/cli/system.py",
        *[f"personas/{p}/cli/system.py" for p in COPIES],
    ]
    assert mod.find_hand_edited_mirrors(changed) == []


def test_guard_ignores_per_persona_overlay_edits() -> None:
    mod = _load_guard_module()
    assert (
        mod.find_hand_edited_mirrors(
            [
                "personas/sakjules/SOUL.md",
                "personas/sakjules/evolution/core/constraints.py",
                "personas/saksee/config/mcp.json",
                "personas/saksit/skills/SakSit-demo/helper.py",
            ]
        )
        == []
    )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_persona_mirror_hygiene.py -k "guard_" -v`
Expected: FAIL (`FileNotFoundError` for `scripts/check_persona_mirror_edits.py`).

- [ ] **Step 3: Implement `scripts/check_persona_mirror_edits.py`**

Reuse `CANONICAL`, `COPIES`, and `_is_parity_py` (importing cleanly with `sys.path` guard or sharing `scripts/` import). For each normalized POSIX path in `changed_files`, if it starts with `personas/<copy>/` where `<copy> in COPIES` and `_is_parity_py(rel)` is True, require `f"personas/{CANONICAL}/{rel.as_posix()}"` to be present in `changed_files`. In `main()`, obtain changed paths from `--changed-files` or `git diff --name-only --no-renames <base>...<head>`, fail with clear remediation (`Edit personas/sakthai/<rel> instead, then run 'make sync-personas'`) if any offenders exist, and also invoke `sync_personas.main()` in `--check` mode unless `--skip-parity-check` is passed (for unit testing pure diff logic).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_persona_mirror_hygiene.py tests/test_persona_package_parity.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/check_persona_mirror_edits.py tests/test_persona_mirror_hygiene.py
git commit -m "feat(ci): add mirror hand-edit guard script and hygiene tests"
```

---

### Task 3: Wire Mirror Guard into `.github/workflows/ci.yml`, Update ADR-0001 & Verify CI Guards

**Files:**
- Modify: `.github/workflows/ci.yml:40-80`
- Modify: `docs/adr/ADR-0001-persona-package-duplication.md`
- Update: `docs/metrics-snapshot.json`
- Modify: `PLAN.md` (mark Phase 4 `[x] YYYY-MM-DD`)
- Test: `tests/test_persona_mirror_hygiene.py`, `tests/test_ci_consolidation_guards.py`, `tests/test_workflow_cache_hygiene.py`

**Interfaces:**
- Consumes: `scripts/check_persona_mirror_edits.py` from Task 2, `.github/workflows/ci.yml`.
- Produces: PR-scoped mirror-guard step in `ci.yml` with zero increase to `PR_FANOUT_BUDGET = 33`.

- [ ] **Step 1: Add failing workflow assertion in `tests/test_persona_mirror_hygiene.py`**

```python
def test_ci_workflow_runs_persona_mirror_guard_on_pull_requests() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "scripts/check_persona_mirror_edits.py" in ci_text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_persona_mirror_hygiene.py::test_ci_workflow_runs_persona_mirror_guard_on_pull_requests -v`
Expected: FAIL.

- [ ] **Step 3: Wire mirror guard into `.github/workflows/ci.yml` and update ADR-0001**

In `.github/workflows/ci.yml` `test` job (gated to `if: github.event_name == 'pull_request' && matrix.python-version == '3.12'`), fetch `BASE_SHA` (`git fetch --no-tags --depth=1 origin "$BASE_SHA"` or set `fetch-depth: 0` on PR checkouts — use `git fetch --no-tags origin "$BASE_SHA"` only inside the guarded step to keep push checkouts fast) and run:
```bash
uv run --locked python scripts/check_persona_mirror_edits.py --base "$BASE_SHA" --head HEAD
```
(Pass `BASE_SHA: ${{ github.event.pull_request.base.sha }}` via `env:` — never interpolate `${{ ... }}` directly inside `run:` to satisfy Zizmor template-injection rules.)
Add a brief update note in `docs/adr/ADR-0001-persona-package-duplication.md` recording `.gitattributes` `linguist-generated=true` and the `ci.yml` mirror hand-edit guard while keeping Option C open for standalone repo retirement.

- [ ] **Step 4: Refresh metrics snapshot and run full CI verification gate**

Run:
```bash
make readme-metrics
uv run --locked python scripts/gen_readme_metrics.py --check
uv run --locked ruff check personas/sakthai tests scripts/check_persona_mirror_edits.py
uv run --locked ruff format --check personas/sakthai tests scripts/check_persona_mirror_edits.py
uv run --locked mypy
uv run --locked bandit -c pyproject.toml -r personas/sakthai
uv run --locked pytest tests/test_persona_mirror_hygiene.py tests/test_ci_consolidation_guards.py tests/test_workflow_cache_hygiene.py tests/test_persona_package_parity.py -v
uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/
```
Expected: All commands exit `0`, `PR_FANOUT_BUDGET = 33` passes, coverage ≥ 96.0000%.

- [ ] **Step 5: Mark Phase 4 complete in `PLAN.md` and commit**

```bash
git add .github/workflows/ci.yml docs/adr/ADR-0001-persona-package-duplication.md docs/metrics-snapshot.json PLAN.md tests/test_persona_mirror_hygiene.py
git commit -m "ci: enforce persona mirror hand-edit guard in ci.yml and update ADR-0001"
```
