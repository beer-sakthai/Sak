# Test coverage audit — 2026-12-07

Eighth in the series, after [`2026-12-05`](./test-coverage-audit-2026-12-05.md).

**Method.** The first seven rounds re-ran the full suite and re-measured.
This round was written as a static analysis in an environment with no Python
toolchain, so it carried no new percentage. It has since been rebased and
re-verified: `uv` + CPython 3.12.16 are installed, the full suite was re-run at
`769554d`, and every static figure below was recounted at that same commit.
Figures carried over from the 5 Dec round are quoted as such; everything else is
counted or measured here.

Static counting used:

```bash
git log --oneline -1                        # 769554d
find personas/sakthai -name '*.py' -not -path '*/evolution/*' \
  -not -path '*/skills/*' -not -path '*/tests/*' | wc -l
diff -rq personas/sakthai personas/saksee   # drift, per persona
grep -rn 'def test_' tests/*.py | wc -l
```

The `find` exclusions are spelled out because `find` does not expand braces:
the earlier draft's `-not -path '*/{evolution,skills,tests}/*'` matched nothing,
which is why §1 mixed two counting bases.

The suite was re-run locally at `769554d`
(`uv run pytest --cov=sakthai --cov-branch tests/`): 5,544 items collected,
**99.2654%** branch coverage, and 10 failures that are environment-only — this
box keeps `git` outside `/usr/bin` (the install-script sandbox hardcodes
`PATH` to `/usr/bin:/bin`) and has no `gh` CLI, so `tests/test_install_script.py`
and `tests/test_workflow_cache_hygiene.py` cannot pass here. CI on the same
commit is green.

**Headline.** Coverage re-measured at `769554d`: **99.27%** branch coverage over
the canonical package (20,631 statements and branches, 73 uncovered statements,
128 partial branches), against 97.11% on 5 Dec — the rise is the coverage work
merged since, not a new test wave. The largest *apparent* gap — six copies of
the package, one measured — is already mitigated by ADR-0001 and a tree-wide
parity test, so it is a documented trade-off rather than an open hole. What
remains open is narrower: `apps/` has no coverage floor, three gates skip
`generate_report.py`, 12 modules have no direct test, and mutation testing
covers 13 modules — 8.6% of the files, 25% of the lines.

---

## 0. Standing findings from 5 Dec

Re-verified at `769554d`; no status changed.

| Finding (5 Dec §) | Status at `769554d` |
|---|---|
| §2 dashboard compares token with `===` | **Fixed.** `apps/sak_agent_dashboard/src/middleware.ts:5` defines `timingSafeEqual`; lines 31–32 use it for bearer and cookie. |
| §2 `api/gateway/{memory,team}/route.ts` untested | **Fixed.** `src/tests/gateway-memory-and-team-routes.test.ts` exists. |
| §0 mutmut `source_paths` omits 4 modules | **Fixed.** `pyproject.toml` now lists `mcp/http.py`, `web/server.py`, `config.py`, `giturl.py`. |
| §0 `make mutation` ends in `\|\| true` | **Fixed.** `Makefile:66` runs `scripts/run_mutation.py`, which exits 1 on survivors. `weekly-mutation.yml` runs it. |
| §5 smoke driver not in CI | **Fixed.** `ci.yml:148` runs `driver.py smoke` on 3.12. |
| §6 `config.sakthai_with_skills()` untested | **Fixed** (5 Dec round). |
| §6 property tests for the four pure security functions | **Fixed.** `tests/test_security_properties.py` covers `validate_git_url`, `redact_secrets`, `origin_is_allowed`. |
| §4 two shadowed guardrail blocks; §4 test-only modules | **Open.** Unchanged. |
| §5 coverage floors outside the package | **Open.** See §3 and §4. |

---

## 1. Persona duplication: already parity-guarded, not an open hole

**Severity: informational** · *verified by execution* · `personas/*/`

Each persona carries a full copy of the installable package. Only
`personas/sakthai` is installed (`[tool.setuptools.package-dir]`), so only it is
measured by coverage (`source = ["sakthai"]`) and type-checked (`packages =
["sakthai"]`).

Two bases, kept apart: the **package code** (the 18 installed subpackages plus
the top-level modules — the part that ships six times) and the **persona
overlay** (`tests/`, `skills/`, `evolution/` — the part that differs).

| Tree | Package code (files / lines) | Persona overlay (files / lines) | Coverage | mypy |
|---|---:|---:|---|---|
| `personas/sakthai` | 152 / 47,953 | 66 / 13,054 | measured | checked |
| `personas/sakjules` | 152 / 47,953 | 33 / 6,258 | none | none |
| `personas/sakking` | 152 / 47,953 | 50 / 9,332 | none | none |
| `personas/saksee` | 152 / 47,953 | 57 / 12,939 | none | none |
| `personas/saksit` | 152 / 47,953 | 33 / 6,063 | none | none |
| `personas/saktan` | 152 / 47,953 | 38 / 6,620 | none | none |

The package-code rows are identical because the copies are byte-identical; only
the overlay differs per persona. The previous round's table compared the
canonical row counted *without* its overlay against persona rows counted *with*
theirs, which made the copies look ~30% larger than the code they copy. Counting
the two bases separately is the fix.

This is **by design and already enforced**, per
[ADR-0001](../adr/ADR-0001-persona-package-duplication.md) (Option B shipped
2026-11-23):

- `tests/test_persona_package_parity.py` walks the whole canonical package and
  byte-compares every `.py` in each of the five copies, detects a module that
  exists in one tree only, and anchors the walk to a floor of 100 files so a
  misrooted walk fails rather than passing vacuously.
  **Verified:** 3 tests, 765 subtests, passing at `769554d` (21.4s on the
  machine used here).
- `scripts/sync_personas.py` (`make sync-personas`) mirrors canonical into the
  five copies; `--check` reports drift without writing. It uses the same
  exclusion set as the parity test.
- `scripts/export_agent_repo.py` builds every standalone persona repo from the
  **canonical** `personas/sakthai/` sources (`PACKAGE_SUBDIRS`/`PACKAGE_FILES`),
  so the five copies are not read by the build or the export.

Consequence, stated plainly: coverage is collected for one of the six identical
copies — 150 of the 1,189 Python files under `personas/` (12.6%), with
`generate_report.py` and `telegram/bot.py` omitted from the measurement — and
parity is what makes that acceptable: a bug fixed in canonical is present in all
six only while the copies match. Today they do. The residual risks are (a) a
change applied to a copy instead of canonical,
`scripts/check_persona_mirror_edits.py` (wired into `ci.yml`) already rejects
that, and (b) the copies cost ~905 tracked files of review noise. ADR-0001
**Option C** (generate the copies on demand, as `compose_persona.py` does for
skills) is still open and is the real fix; it is a design change, not a test
gap, and is out of scope here.

The three narrower parity tests (`test_persona_guardrails_parity.py`,
`test_persona_eval_parity.py`, `test_persona_web_server_parity.py`) are
subsumed by the tree-wide one, but kept: their failure messages name the
security consequence directly.

---

## 2. The five non-canonical `tests/` mirrors are never executed

**Severity: low** · *static* · `personas/*/tests/`

Each persona carries a `tests/` directory. These are the **evolution
subproject's** suite (`personas/sakthai/pyproject.toml`, `reportlab` and
friends) — not duplicates of the root `tests/`:

| Test tree | Files | Lines | Runs in CI |
|---|---:|---:|---|
| `personas/sakthai/tests` | 13 | 2,265 | yes — `agent-self-evolution.yml` (`working-directory: personas/sakthai`, Python 3.11 only, **no coverage gate**) |
| the other five copies | 65 | 11,325 | **no** |

`pyproject.toml` sets `testpaths = ["tests"]`, so `ci.yml` collects only the
root suite. `tests/` is also outside the parity surface (§1), so these 65 files
are not even drift-checked. And `export_agent_repo.py` copies the root `tests/`,
not a persona's.

The canonical copy *does* run, so the suite is not dead — the mirrors are. The
honest options:

1. Delete the five mirrors (11,325 lines of never-run, never-exported,
   never-compared files). Consistent with ADR-0001: `tests/` is per-persona, and
   only one persona is a build target.
2. Keep them and add `tests/` to the parity surface, so at least they stay
   identical to the copy that runs.
3. Keep them inert and document that in ADR-0001.

No signal is lost by option 1 today; it is still a 65-file deletion, which is a
maintainer decision rather than a test fix.

---

## 3. `apps/` has no coverage measurement

**Severity: medium** · *static*

`apps/sak_agent_dashboard`: 118 source files (`.ts`/`.tsx` under `src/`), 29 of
them test files, and `"test": "vitest run"`. `vitest.config.ts` declares no
`coverage` block, so the dashboard's tests are not measured at all, let alone
floored. `workflow_engine` was measured separately at 84% branch coverage in the
5 Dec round, with no floor. This is 5 Dec §5, item 5, still open.

Compare `services/patchflow`, which has a floor (`--cov-fail-under=85` in
`ci.yml:144`) and an agent_workflow floor of 84 (`ci.yml:441`). The dashboard is
the only first-party tree with tests and no ratchet.

Adding `@vitest/coverage-v8` plus a `coverage.thresholds` block is a
`package.json` + config change; it could not be exercised here (no
`node_modules`), so nothing was changed.

---

## 4. `generate_report.py` is measured by nothing

**Severity: medium** · *static*

| Gate | Treatment |
|---|---|
| coverage | `omit = ["*/generate_report.py"]` (`pyproject.toml:76`) |
| mypy | `exclude = ["generate_report\\.py$"]` (`pyproject.toml:122`) |
| pylint | filtered out by `grep -v` (`pylint.yml:75-76`) |

619 lines — about 3% of the canonical package — with one test,
`personas/sakthai/tests/test_generate_report.py`. That test **does** run, in
`agent-self-evolution.yml`, on Python 3.11 only and with no coverage
instrumentation. So the accurate statement is "tested but measured nowhere",
not "its only test never runs".

**Options.** Drop the three exclusions and let the existing test carry it;
delete the module; or record the exclusion reason next to the `omit` entry —
the current comment says nothing about why.

---

## 5. Twelve modules have no direct test reference

**Severity: medium** · *static* · `personas/sakthai/`

Measured by grepping `tests/*.py` for each canonical module's dotted path. These
are covered, if at all, only through CLI indirection — the same shape as the
5 Dec §3 finding, where a mutant in `run_command`'s guardrail call survived
1,325 tests.

Two of the previous round's fourteen are anchored now: `cli/wiki.py` by
`tests/test_cov_cli_wiki.py`, and `client/models.py` by
`tests/test_cov100b_gateway_cli_agent_engine.py` and
`tests/test_cov100c_guardrails_core.py` (both merged after the 5 Dec round).

| Module | Lines |
|---|---:|
| `client/manager.py` | 228 |
| `team/builtin_pipelines.py` | 193 |
| `lead/revenue.py` | 179 |
| `agent/quota/store.py` | 172 |
| `cli/lead.py` | 169 |
| `cli/cycle.py` | 133 |
| `cli/quota.py` | 110 |
| `agent/theme.py` | 89 |
| `cli/ci.py` | 78 |
| `telegram/workflow_executor.py` | 25 |
| `telegram/config.py` | 8 |
| `generate_report.py` | 619 |

`client/manager.py` is the largest file outside the guardrail seam with no
direct test. `agent/quota/store.py` is quota accounting — cheap to test,
expensive to get wrong.

---

## 6. Mutation testing covers 13 modules — 8.6% of the files, 25% of the lines

**Severity: medium** · *static*

`source_paths` (13 modules, 11,967 lines) now runs weekly and fails on
survivors, which is a real improvement over the 5 Dec state. Against the
canonical package that is 13 of 152 files (8.6%) but 11,967 of 47,953 lines
(25.0%) — the previous round's "10% of the package" mixed the two units. Scope,
though, is
`memory/store.py`, `agent/{loop,tools,registry,guardrails}`, `mcp/*`,
`web/server.py`, `config.py`, `giturl.py`, `auth.py`, `sandbox.py`.

Not mutated: `gateway/` (2,752 lines), `team/` (2,448), `cli/` (9,589),
`client/` (908), `telegram/` (578). `gateway/` and `team/` are the two largest
untested surfaces that handle inbound requests.

---

## 7. Flake surface

**Severity: low** · *static*

| Pattern | Occurrences in `tests/` |
|---|---:|
| `monkeypatch.chdir` / `os.chdir` | 40 |
| literal `port=NNNN` | 14 |
| `time.sleep(` | 7 |
| direct `os.environ[...]` writes | 19 |

Counted as regex matches across `tests/*.py` (316 files at `769554d`):
`monkeypatch\.chdir|os\.chdir`, `port\s*=\s*\d{2,5}`, `time\.sleep\(` and
`os\.environ\[[^\]]+\]\s*=`. The `chdir`, `port` and `os.environ` counts moved
with the coverage tests merged since the 5 Dec round.

`conftest.py` already isolates `HOME`, MCP config and the Ollama probe with
autouse fixtures, which is why the suite is as stable as it is. The remaining
exposures are literal ports (parallel-run collisions) and `sleep`-based
synchronisation (the shape that produced the 5 Dec §1 60-second test).

---

## 8. Code trees with no tests at all

**Severity: low** · *static*

| Tree | Python files | Test files |
|---|---:|---:|
| `infra/` | 6 | 0 |
| `training/` | 12 | 0 |
| `evaluation_tasks/` | 6 | 0 |
| `automation/` | 1 | 0 |
| `personas/shared/` | 6 | 0 |

`scripts/audit_workflow_concurrency.py` and
`scripts/patch_agentic_commands_concurrency.py` still run from workflows with no
tests (5 Dec §5, unchanged).

---

## 9. Changed in this round

| File | Change |
|---|---|
| `docs/audits/test-coverage-audit-2026-12-07.md` | This document |
| `docs/audits/README.md` | Indexed under the measured series; the standing-findings paragraph refreshed |

No production code changed, and no test was added: my first draft of this round
proposed a new tree-wide persona parity test, and verification showed
`tests/test_persona_package_parity.py` has covered exactly that surface since
2026-11-23 (§1). It was dropped rather than shipped as a duplicate. The same
check corrected two draft claims that are wrong and are not repeated here:
parity is *not* limited to four modules, and `test_generate_report.py` *is*
collected by `agent-self-evolution.yml` (§4).

Re-verification at `769554d` — the base this round was rebased onto — changed
four numbers the first draft had wrong: the §1 table mixed two counting bases,
the §3 dashboard file counts did not reproduce at either base, the §5 "fourteen
modules" list is down to twelve because `cli/wiki.py` and `client/models.py`
gained direct tests in PRs #49–#52, and §6's "10% of the package" mixed files
with lines.

---

## Suggested order for what remains

1. **Decide the five persona `tests/` mirrors** (§2) — delete, parity-guard, or
   document. Cheapest real reduction in repository noise.
2. **Floor the dashboard** (§3). Add `@vitest/coverage-v8`, ratchet at today's
   number, then raise. It is the only first-party tree with tests and no gate.
3. **Resolve `generate_report.py`** (§4). Measure, delete, or document.
4. **Direct tests for the top unanchored modules** (§5), starting
   `client/manager.py` (228 lines) and `agent/quota/store.py`.
5. **Widen mutation to `gateway/` and `team/`** (§6).
6. **Ephemeral port fixture** plus a guard test banning literal ports (§7).
7. **Decide the tested-but-unused modules** and the shadowed guardrail blocks
   (5 Dec §4) — still open, still counting toward the gate.
8. **ADR-0001 Option C** (§1) — generate the persona copies instead of
   committing them. The only change that removes the duplication itself rather
   than guarding it.
