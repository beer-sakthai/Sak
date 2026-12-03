# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`sakthai-agent` **v2.0** — a personal learning agent with persistent memory. It
gives a Claude or Gemini agent a durable SQLite memory it can read and write
across sessions, plus a shared tool registry and an MCP stdio server so the same
memory is reachable from other runtimes.

This is a **clean, from-scratch rewrite** of the original `SakThai-Agent` (the
"OG"). The OG is a read-only blueprint: consult it for intent, but never copy its
code or layout into this repository — re-derive everything. The OG's Google
ADK / Vertex AI cloud agent is **not** part of v2: there is **no `app/` cloud
bundle, no `sync-app-package.sh` sync step, and no `sakthai/cloud/` module** here.
v2 is local-first — the CLI, the agent loop, and the MCP stdio server.

### Claude Code-Specific Notes

This file is designed for Claude Code sessions (`claude.ai/code`). Key context:
- Always run `make sync-personas` after editing any file in `personas/sakthai/` (except `skills/`, `config/`, `evolution/`)
- The package lives at `personas/sakthai/`, not at the repo root
- Two required status checks in CI: `Quality gates` (ruff/mypy/pytest/coverage) and security/quality workflows

---

## Related repositories

Three repos under `beer-sakthai` make up the family; this one is the hub. When a
task spans more than the agent runtime, check which repo actually owns the code:

| Repo | Owns | Boundary with this repo |
|---|---|---|
| `beer-sakthai/Sak` | **This repo.** The `sakthai` package, the six personas, memory, MCP, web API, and the `training/` HF Jobs definitions. | — |
| `beer-sakthai/openenv-rl-training` | The SFT (QLoRA on Qwen2.5) and RL (GRPO over OpenEnv via TRL's `environment_factory`) training pipeline, the agentic-eval harness, and `FINDINGS.md`. | `training/sakthai-7b-lora/train.py` here pushes `Nanthasit/sakthai-context-7b-tools`; that adapter is the GRPO base there. The two repos share **no code** and have deliberately incompatible dependency pinsets — do not cross-import, and do not restate that repo's benchmark numbers here (`FINDINGS.md` and its workspace READMEs are the durable records). |
| `beer-sakthai/codeql-action` | A fork of `github/codeql-action` carrying local dependency-advisory remediation against the action's own dev-dependency tree. | Not referenced by any workflow here. `codeql.yml`, `bandit.yml`, `ossar.yml` and `scorecard.yml` pin **upstream** `github/codeql-action` by commit SHA — repointing them at the fork would break Scorecard's Pinned-Dependencies expectations and is not the intent of the fork. |

---

## Monorepo Structure

This repo is the shared source workspace for the whole Sak family, not just one
package. Only `personas/sakthai/` is a build target; everything else is
personas, deployment config, training assets, or docs.

```
personas/          the six agents, each a full copy of the package (see below)
tests/             the one pytest suite (imports `sakthai`, 181 test files)
library/           31 curated skills across 11 categories (a live skill root)
docs/              architecture, security, plans/specs under docs/superpowers/
scripts/           dev + maintenance scripts (compose_persona, export_agent_repo, …)
infra/             vm-agents systemd/env, pw-poc (npm), servicequotebot,
                   sakthai-training-space
services/          servicequotebot, inference-endpoint, HF dataset publishing, teams-copilot-mcp
apps/              sak_agent_dashboard (with embedded workflow_engine/)
training/          LoRA/model runs, HF jobs, serving configs
evaluation_tasks/  lm-evaluation-harness task YAML + datasets (run-evals.yml)
sakthai-chat-cli/  folded-in copy of the standalone chat-CLI repo (see below)
product/ security/ profiles/ data/ bin/ dataset-cards/
```

`assets/` still exists on disk (two large branding PNGs) but is untracked — see
[`docs/repo-audit-2026-08-08.md`](docs/repo-audit-2026-08-08.md). The orphaned
root `skills/` directory and `migrated-repos-archive/` were removed in that same
cleanup; git history still has them.

**Every count in this file goes stale.** Re-derive rather than trust, especially
before quoting a number back to someone:

```bash
# persona skill count
find personas/<persona>/skills -maxdepth 1 -mindepth 1 -type d | wc -l
# code divergence between the canonical package and a persona's copy
diff -rq personas/sakthai personas/<persona> -x skills -x config -x '*.md' -x evolution -x __pycache__
# test files, then test count + real coverage
ls tests/test_*.py | wc -l
uv run pytest tests/ -q --cov=sakthai --cov-branch   # 3,320 pass, 9 skip
```

The package layout, test, workflow and coverage figures below were re-measured on
2026-11-21 at `e603791`; other counts date from 2026-08-28 at `8e6d785`.

### The persona package copies (read this before editing `sakthai/`)

`personas/sakthai/` is **the** package: it is what `pyproject.toml`
installs (`[tool.setuptools.package-dir] sakthai = "personas/sakthai"`), what
`import sakthai` resolves to, and what mypy/ruff/bandit/pytest run against.
Treat it as the source of truth for anything you are actually running.

There is no nested `personas/sakthai/sakthai/` directory, no
`personas/shared/sakthai/` copy and no symlinked package any more. Each of the
other five personas (`personas/<persona>/`) is a **full real copy** of the
package tree — `agent/`, `cli/`, `memory/`, `mcp/`, `web/` and the rest — next
to its own `SOUL.md`, `skills/`, `config/` and `evolution/`. As of 2026-11-21
the code in all five copies is identical to `personas/sakthai/` (check with the
`diff -rq` command above). Only `personas/sakthai/` is installed and run; the
copies are not.

What enforces that, and what does not:

- `tests/test_persona_guardrails_parity.py` and
  `tests/test_persona_web_server_parity.py` fail CI if `agent/guardrails.py` or
  `web/server.py` drifts in any copy.
- `tests/test_persona_structure_parity.py` checks that every persona has the
  same top-level items.
- `tests/test_persona_package_parity.py` walks the **whole** canonical package
  tree and byte-compares every `.py` on the parity surface — everything except
  `skills/`, `config/`, `evolution/` and each persona's non-runtime `tests/`.
  It also fails when a copy carries a module the canonical tree no longer has,
  so a new or deleted module is covered without anyone extending a list.
  ADR-0001 (`docs/adr/ADR-0001-persona-package-duplication.md`) records why.
- **Sync with `make sync-personas`** (`scripts/sync_personas.py`), not by hand.
  `python3 scripts/sync_personas.py --check` reports drift without changing
  anything.

### Personas

Six agents on disk (`config.PERSONA_NAMES`: sakking, sakthai, saksee, saksit,
sakjules, saktan); **SakThai is lead**. Each persona directory has:

- `SOUL.md` — identity, injected as a system-prompt prefix by `run/chat --persona`.
  Cross-persona consistency is CI-enforced by `tests/test_soul_consistency.py`.
- `skills/` — that persona's own skill overlay, one directory per skill directly
  under `skills/` (no category subdirectories, no duplicate-named skill folders).
  Counts on disk: SakThai 170, SakSee 106, SakKing 59, SakJules 56, SakSit 45,
  SakTan 26 (+ 19 universal shared skills under `personas/shared/skills/`). A skill directory may
  itself contain a documented "umbrella" sub-skill (see
  `SakThai-environment-automation`'s `cron-watchdog-self-heal`) reached by direct
  file reads rather than the skill index.
- `config/` — `config.yaml` (default model/provider), `mcp.json`,
  `gateway_voice_mode.json`, and for some personas `workspace.yaml`.
- `evolution/` (plus `evolve_agent.sh`) — the self-evolution subproject, a real
  directory in every persona; only SakThai's is built by
  `agent-self-evolution.yml`.
- `PLAN.md`, `CYCLE.md`, `MEMORY.md`, `HANDOFF.md`, `BACKPACK.md` — working
  notes beside the SOUL: task roadmap, cycle record, how its memory is read and
  written, the hand-offs it receives and sends, and its equipment. SakJules' and
  SakSee's describe Beer's machine; the other four were filled from their own
  SOUL and config files. No code reads them, but the auto-cycle skill dispatches
  from `PLAN.md`, and `tests/test_soul_consistency.py` fails if one is missing or
  tells an agent to `npx -y` a package `@latest`.

Configured default models (`config/config.yaml`, consumed by
`config.persona_model_defaults()`): SakThai, SakSee and SakJules `huggingface` /
`deepseek-ai/DeepSeek-V4.1-Flash`, SakKing `huggingface` /
`Qwen/Qwen3-Coder-30B-A3B-Instruct`, SakSit `huggingface` /
`deepseek-ai/DeepSeek-V4-Flash`, SakTan `ollama` / `sakthai`. The Hugging Face
router needs the full `org/model` repo ID, and only models published on the Hub
can be served (no Gemini). The VM deployment overrides all of these with Azure
OpenAI models in `infra/vm-agents/sakthai-agent-run.sh`.

**Shared resources:** `personas/shared/` holds `skills/` (19 `Sak-*` skills,
shared by all personas), `config/`, and `model_roster`.

**Skill naming:** `Sak-` prefix for shared skills, `Sak<Name>-` for per-persona
skills — enforced by `sakthai skills validate --naming`.

### `sakthai-chat-cli/`

A self-contained folded-in copy of the standalone `sakthai-chat-cli` repo
(migrated 2026-08-01, see its `MIGRATION_NOTE.md`). It is deliberately **not**
merged into the canonical package: it has a Textual TUI redesign of `chat` the
canonical package lacks, while the canonical package has the `huggingface`
provider, guardrails hardening, and the dashboard subpackage it lacks. It has its
own `CLAUDE.md` and its own (stale) docs — notably it still describes a
five-persona roster. Don't sync the two trees casually, and don't treat its docs
as authoritative for this repo.

Everything below this point describes the SakThai agent package itself.

---

## Commands

```bash
# Setup (Python >=3.11)
cp .env.example .env      # then fill in ANTHROPIC_API_KEY
uv sync --all-extras      # install all project and optional dependencies

# Test / lint / type-check / security (mirrors .github/workflows/ci.yml)
uv run pytest tests/ -q                      # full unit suite (no network, no GCP)
uv run pytest tests/test_memory_store.py -q  # a single test file
uv run pytest -m "not integration" -q        # exclude network tests
uv run ruff check personas/sakthai tests              # lint
uv run ruff format --check personas/sakthai tests     # format check (drop --check to apply)
uv run mypy personas/sakthai                          # strict type-check
uv run bandit -c pyproject.toml -r personas/sakthai   # security scan
make mutation                                # mutmut on core seam modules (slow, local-only, not in CI)
```

### Quick Command Reference (Most Common)

The commands you'll run most often during development:

```bash
uv sync --all-extras              # First setup: install all dependencies
uv run pytest tests/ -q           # Full test suite (enforces ≥96% coverage)
uv run pytest tests/test_memory_store.py -q  # Single test file
uv run pytest -m "not integration" -q  # CI-default: exclude network tests
make lint                         # Ruff check + format
uv run mypy personas/sakthai      # Strict type check
make sync-personas                # Mirror edits from personas/sakthai/ to five persona copies
make dashboard-dev                # Start Next.js (3000) + Python API (3001) with CORS
sakthai run "explain docs/architecture.md"  # Try the agent
```

> **Hermetic Tests (CI default):** `uv run pytest -m "not integration" -q` excludes network tests. Integration tests are marked with `@pytest.mark.integration` and auto-skip when credentials are absent.

---

`uv sync --all-extras` (not plain `uv sync`) is required: `hypothesis` lives in
the `dev` extra and `tests/test_store_properties.py` fails collection without it,
which aborts the whole run.

Other `make` targets: `compose-personas` (rebuild full skill trees into
`build/personas/`), `export-agent-repos` / `export-agent-repo PERSONA=<name>`
(materialize standalone per-persona repo snapshots), `test`, `lint`, and four
for the dashboard seam — `system-snapshot` (regenerate
`apps/sak_agent_dashboard/src/data/system-snapshot.json`, the repo snapshot behind
the dashboard's System view — the only section with real data on the Vercel
deploy; deliberately not a CI gate, since skills land constantly),
`contract-types` (regenerate the TypeScript types from
`web/contracts.py`; `apps.yml` fails on drift), `dashboard-test` (the
`apps/sak_agent_dashboard` npm lint/build/tsc/test chain), and `dashboard-dev`
(runs `sakthai web serve` on :3001 with `SAKTHAI_WEB_CORS_ORIGIN` set and
`next dev` on :3000, wiring the token through automatically).

> **Dashboard Development:** Use `make dashboard-dev` to start both Next.js (port 3000) and Python API (port 3001) with CORS configured for local development. For standalone Next.js-only work, see `apps/sak_agent_dashboard/` and run `npm run dev` directly.

`.githooks/` holds a `pre-commit` hook that fails if `uv.lock` is out of sync with
`pyproject.toml`, and a `pre-push` hook. Opt in with
`git config core.hooksPath .githooks`.

### CI

About 180 workflows live in `.github/workflows/` (`ls .github/workflows/*.yml | wc -l`).
The ones that gate a change:

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | push/PR to `main` | ruff check + format → mypy + bandit → pytest with coverage, on Python **3.11 and 3.12**; uploads `coverage.xml` per matrix leg |
| `pylint.yml` | push/PR to `main` | pylint over `personas/sakthai` + `tests` |
| `repository-security-quality.yml` | PR to `main` | skill validation (library frontmatter + persona `skills validate --naming`) + `make compose-personas`; `Quality gates` (a **required status check** — see below); zizmor over **every** workflow; tracked-secret-file check |
| `dependency-review.yml` | PR to `main` | blocks PRs introducing known-vulnerable deps (`fail-on-severity: high`) |
| `secret-scan.yml` | push to `main`, all PRs, daily | gitleaks (config `.gitleaks.toml`, which allowlists persona docs). The daily run scans full history; its known historical hits are baselined by fingerprint in `.gitleaksignore`, so only a new leak turns it red |
| `dependency-audit.yml` | PRs touching `pyproject.toml`/`uv.lock`/the training locks/`training/**/*.py`, weekly | pip-audit over `uv.lock`, the three `infra/sakthai-training-space/*.lock` files, and every PEP 723 script under `training/` (Dependabot reads neither of the last two). Local version tags (`+cpu`, `+cuNNN`) are stripped first: pip-audit skips `torch==…+cpu` as "not found on PyPI" and still reports clean |
| `ossar.yml` | push/PR to `main`, weekly | open-source static analysis |
| `sonarcloud.yml` | push to `main` | SonarCloud analysis |
| `agent-self-evolution.yml` | push/PR touching `personas/sakthai/evolution/**`, `personas/sakthai/tests/**` or `evolve_agent.sh` | that subproject's own suite |
| `apps.yml` | push/PR touching `apps/**`, `web/contracts.py`, `scripts/gen_dashboard_types.py` | builds and tests the two projects under `apps/`, which `ci.yml` does not cover; fails on generated-TypeScript drift |
| `subprojects.yml` | push/PR touching `sakthai-chat-cli/**`, `services/teams-copilot-mcp/**` | runs each tree's own pytest suite from its own `uv.lock` (`uv sync --frozen`); tests only, no lint/coverage |
| `labeler.yml` | `pull_request_target` | PR labeling |
| `bandit.yml` | push/PR to `main`, weekly | bandit SARIF to code scanning |
| `codeql.yml` | push/PR to `main`, weekly | CodeQL (advanced setup) |

Scheduled / manual only, so they never block a PR: `continuous-security.yml`
(`workflow_dispatch` only; needs an `ANTHROPIC_API_KEY` repository secret),
`verify-assets.yml` (daily HF asset check), `run-evals.yml` (weekly lm-eval,
installs the `evals` dependency group), `stale.yml` (daily), `summary.yml` (on new issues), `manual.yml`,
`scorecard.yml` (push to `main` + weekly), `code-scanning-cleanup.yml`
(`workflow_dispatch` only), `branch-cleanup.yml` (`workflow_dispatch` only —
deletes branches whose merge into `main` would change nothing, dry-run unless
`apply` is checked; see below).

**`branch-cleanup.yml` asks whether a branch still has anything to give.**
Not "is its tip an ancestor of `main`" — that misses the common case here, a
branch whose content already landed under a different PR but which has since
merged `main` back into itself, leaving a tip that is an ancestor of nothing and
a merge that changes nothing (both `alert-autofix-15365` and
`claude/dashboard-vercel-ui-9akuov` looked like that during the round-3
consolidation). The test is `git merge-tree --write-tree main <branch>`: if the
merge resolves to `main`'s own tree, the branch contributes nothing and is
eligible. A conflict or a different tree keeps it, reported with the reason.
Protected branches and open-PR heads are never eligible, whatever the tree says;
`force_branches` overrides only the tree test, never those two.

**The code-scanning producers have to keep running.** A SARIF alert only closes
when a *newer* analysis from the same tool stops reporting it, so deleting the
workflow that produces it freezes its alerts open forever — findings against
files that no longer exist included. `b330e2f` deleted `scorecard.yml`,
`bandit.yml` and `codeql.yml` along with the eight `.github/workflows/*.lock.yml`
files Scorecard had flagged, which is why 41 Scorecard alerts sat open with
nothing left to fix; #1183 restored the producers. Don't delete one to silence
its alerts.

Inside `.github/workflows/`, everything Scorecard's Pinned-Dependencies check
re-scans is pinned by digest: every `uses:` by commit SHA, both Dockerfiles'
base images by image digest, and the pip installs by hash rather than by
version — `bandit` from `.github/bandit-requirements.lock`, `pylint` from
`.github/pylint-requirements.lock`, `zizmor` from
`.github/zizmor-requirements.lock`, and `apps.yml`'s two Python jobs from
`.github/apps-requirements.lock`, all generated by `scripts/gen_hash_lock.py`
(never hand-edited; the command is in each lock's header). A bare
`pip install pkg==x.y.z` is still a finding.

**`Quality gates` is a required status check, and it duplicates `ci.yml`.**
That job in `repository-security-quality.yml` runs the same
ruff/ruff-format/mypy/pytest chain at the same `--cov-fail-under=96` that
`ci.yml` already runs across **3.11 and 3.12**, so it is a strict subset and
every PR pays for the suite twice. Deleting it does **not** relax the
requirement — it strands it, and GitHub refuses the merge with
`Required status check "Quality gates" is expected.` (HTTP 405). This was tried
and reverted in #1402. Removing the duplication needs a repository *settings*
change first: drop `Quality gates` from the required-checks list for `main`
(Settings → Branches), which no commit can do. Do that, then delete the job —
`ci.yml` covers everything it did, on both Python versions.

**zizmor audits every workflow, offline.** `repository-security-quality.yml`
runs `zizmor --no-online-audits --config .github/zizmor.yml .github/workflows/`.
Two things are load-bearing and easy to undo by accident. It scans the
*directory*: it previously named one file — itself — so 25 of 26 workflows were
never audited. And `--no-online-audits` is deliberate: zizmor's online audits
call the GitHub API and abort the entire run on any failure there, so a
transient API blip would read as a security regression. It runs at the default
persona, not `--pedantic`; pedantic adds ~50 findings that are almost entirely
style (`undocumented-permissions`, `template-injection` on `${{ matrix.* }}`).
`.github/zizmor.yml` carries exactly two suppressions, each with its reason —
`labeler.yml`'s `pull_request_target` (safe: no checkout of PR head) and
`sonarcloud.yml`'s archived action (a real finding, pending migration). Dependabot's
`uv`/`npm`/`github-actions`/`docker` ecosystems are what keep those pins current.

**Do not read that as "Scorecard is clean".** Re-derive the live picture rather
than trusting this paragraph — the run on `e9c9bfc` reported **46** findings,
not the two this file used to claim. Pull the SARIF from the latest
`ossar.yml` run on `main` (the GitHub Security tab needs a `security_events`
token that agent sessions do not get, but the workflow's `SARIF file` artifact
is readable through the Actions API):

```bash
curl -sS -H "Authorization: Bearer $GH_TOKEN" \
  "https://api.github.com/repos/beer-sakthai/Sak/actions/artifacts?per_page=20"
# then download the "SARIF file" artifact's zip and read runs[].results[]
```

As of 2026-09-15 that leaves **~34 open Pinned-Dependencies findings outside
`.github/`** — `pipCommand`/`npmCommand`/`downloadThenRun` in `Dockerfile`s
under `infra/`, persona skill setup scripts (`SakKing-comfyui`,
`Sak*-github-auth`, `agent-self-evolution/evolve_agent.sh`), `scripts/bootstrap.sh`,
`scripts/setup-extensions.sh`, and the `sakthai-chat-cli/` copies of several of
those. They are untouched on purpose: those scripts are developer-run setup, not
CI, and `sakthai-chat-cli/` is a folded-in tree that is deliberately not synced.
Two `pip install -e ".[dev]"` findings (`pylint.yml`, `agent-self-evolution.yml`)
also remain — the editable local install is pinned by construction, but the dev
extra it resolves is not.

Branch-Protection, Code-Review, CII-Best-Practices and Fuzzing are repository
*settings* or programme choices, not repository content — no commit closes them.

CodeQL runs as an *advanced* setup (`codeql.yml`), which requires default setup
to stay **disabled** in repository settings — the two cannot coexist, and every
advanced run fails while default setup is on. See the header of `codeql.yml`.
**No smoke-test job is wired into any workflow**, despite
`.claude/skills/run-sakthai-agent-v2/driver.py` existing — treat that as
available tooling, not an enforced gate.

Coverage floor is **96%** (branch coverage on) over the `sakthai` package,
with `telegram/bot.py` omitted from measurement. The suite sits at **96.63%**
(258 uncovered statements and 225 partial branches out of 11,657 measured
statements / 3,880 branches, measured 2026-11-21) — above the floor, with
0.63pp of headroom.

**The gate is `--cov-fail-under=96` on `ci.yml`'s pytest step, not
`pyproject.toml`.** `[tool.coverage.report] fail_under` alone printed
`FAIL Required test coverage of 96.0% not reached` while the step still
concluded success, so the floor went unenforced across ~76 commits — the
finding common to all three audits
([26th](docs/test-coverage-audit-2026-08-26.md),
[27th](docs/test-coverage-audit-2026-08-27.md),
[28th](docs/test-coverage-audit-2026-08-28.md)). The command-line flag is what
actually fails the build; keep the two numbers in step when changing either.

**The figure used to depend on your home directory; it no longer does.** Finding
1 of [`docs/test-coverage-audit-2026-08-31.md`](docs/test-coverage-audit-2026-08-31.md)
was that the suite wrote outside its sandbox: `tests/test_agent_coordinator.py`
called `run_persona_task()` without patching `HOME`, creating
`~/.sakthai/{sakking,saksee}/memory.db` — real persona shards, at the paths a
deployed persona uses. `memory/store.py:211-217` forks on whether the DB file
already exists (create at `0600` vs `chmod`), so a pristine home measured one
branch and the next run measured the other. That was the ±0.02pp drift all four
audits recorded and none explained.

`tests/conftest.py` now has an autouse `_isolate_home` fixture that points
`HOME`, `USERPROFILE` and `SAKTHAI_HOME` at a per-test temp directory, and
`tests/test_home_isolation.py` fails if a run creates a persona shard under the
real `~/.sakthai`. Two consecutive full runs now report identical per-file
coverage. Three things to know before touching it:

- **`HOME` is the knob, not `SAKTHAI_HOME`.** `config.persona_memory_db_path()`
  resolves from `Path.home()` *deliberately independent* of `SAKTHAI_HOME`, so
  the latter alone cannot contain it.
- **The sandbox is not under `tmp_path`.** Several tests hand `tmp_path` to
  skill discovery and assert on everything under it, so a home nested there
  shows up as a bogus skill directory.
- **Opt out explicitly when a test needs the real fallback.**
  `test_memory_merged.py::test_omitting_the_shared_key_is_not_how_you_exclude_it`
  does `monkeypatch.delenv("SAKTHAI_HOME")` because it exercises the
  `Path.home()` fallback that `SAKTHAI_HOME` would otherwise shadow.

**Current coverage headroom: ~0.63pp** (about 100 statements-or-branches). Treat this as the working budget — raise coverage rather than lowering the floor. A new feature that drops coverage below 96% will fail CI.

Run the lint→pytest sequence locally before pushing — a drop below the floor now
turns CI red rather than passing quietly. The command is:
```bash
uv run pytest tests/ -q --cov=sakthai --cov-branch --cov-fail-under=96
```

---

## Runtime entry points

One package, four ways in — all sharing `~/.sakthai/memory.db` by default
(override the root with `SAKTHAI_HOME`). On the VM deployment, each persona's
process sets its own `SAKTHAI_HOME=$HOME/.sakthai/$AGENT`, so each persona
naturally gets its own memory shard at `~/.sakthai/<persona>/memory.db`. For
local dev, pass `--persona <name>` to `learn`/`recall`/`run`/`chat`/`memory` to
get the same per-persona shard without setting `SAKTHAI_HOME` yourself — see
"Per-persona memory sharding" below.

1. **CLI** — `sakthai <cmd>` (entry point `sakthai.cli:main`, wired in
   `cli/__init__.py`). Commands:
   - Memory: `learn`, `recall`, and the `memory` group —
     `show|stats|search|forget|forget-obs|backup|healthcheck|export|import|consolidate|consolidate-sessions|deduplicate|family|sync|pull`.
     `--persona <name>` is a **group-level** option on `memory` (and a plain
     option on `learn`/`recall`); `sync` and `pull` explicitly reject it (git/HTTP
     sync always targets the unscoped `memory.db`), and `family` merges across
     every persona's shard (or a `--personas a,b,c` subset) into one read-only view.
   - Agent: `run "<task>"` — `--provider`/`-p`
     (anthropic/google/openai/ollama/gateway/huggingface), `--model`,
     `--max-tokens`, `--max-iterations`, `--max-seconds`, `--with-skills <name>`
     (repeatable), `--no-mcp`, `--dry-run` (validate config, no API call),
     `--stream`, `--fast` (skip the 6-stage cycle), `--stateless` (don't
     load/append memory), `--caveman lite|full|ultra|wenyan-*` (token-compression
     skill), `--sandbox` (run inside the `Dockerfile.sandbox` container; only
     `memory.db` is bind-mounted; not combinable with `--persona`),
     `--persona <name>`, `-v/--verbose`.
   - Chat: `chat` — interactive multi-turn REPL over the same loop and memory.
   - Server: `mcp` (start the MCP stdio server `serve`, plus `list`, `ping`,
     `tools`, and the `registry` group — `sync|search|check` against the MCP
     Registry; `check` exits non-zero when a configured server has been
     withdrawn upstream).
   - Web: `web setup` (print/create the API bearer token), `web regen-token`,
     `web serve [--host 127.0.0.1] [--port 3001]` (serve the read-only API).
   - Cycle: `cycle status|next|set|list`
   - Skills: `skills list|show|validate|create|sync-sakking`
   - Extensions: `extensions install|list|remove`
   - Sessions: `sessions list|show|clean`
   - Eval: `eval summary [--limit N] [--persona NAME] [--all-personas] [--json]`, `eval personas [--persona NAME] [--json]`, `eval audit [--persona NAME] [--json]`, `eval soul [--persona NAME] [--json]`, `eval skills [--persona NAME] [--json]`, `eval safety [--persona NAME] [--json]`, `eval tasks [--json]`, `eval bench [--dry-run]`
   - Team: `team list|show|run` — declarative multi-agent pipelines
     (`team/engine.py`, `team/builtin_pipelines.py`)
   - Client: `client list|show|onboard|test` — ServiceQuoteBot client
     provisioning and verification (`client/manager.py`, `client/verifier.py`)
   - Hugging Face: `hf info|download <repo_id>`
   - System: `doctor`, `setup`, `status`, `tools`
   - Dashboard: `dashboard dev|build|test|install|gen-types` — manages and builds the Next.js agent dashboard in `apps/sak_agent_dashboard/`.
   - Gateway: `gateway serve|status|models|chat` — manages and serves the live OpenAI-compatible and REST API Runtime Gateway.
   - Telegram: `telegram send|status`
   - Train: `train status|start|eval`
   - Lead: `lead list|show|stats|export`
   - Platform: `platform list|stats|export|sync`
   - Repo: `repo register|list|status|update`

2. **Agent loop** — `sakthai run` drives a provider-agnostic tool-using loop
   (Claude, Gemini, or any OpenAI-compatible/Ollama/gateway/HF endpoint).

3. **Chat REPL** — `sakthai chat` drives the same loop turn by turn.

4. **MCP server** — `sakthai mcp` serves the same tools over JSON-RPC stdio.

`sakthai run` can also reach *out* to external MCP servers: tools discovered from
them are merged into the registry (namespaced `<server>__<tool>`) for that run.

A task starting with `/plugin:command` is treated as a **slash command**:
`_parse_slash_command()` in `agent/loop.py` resolves
`<root>/<plugin>/commands/<command>.md` across the skill roots, strips its
frontmatter, substitutes `$ARGUMENTS`/`$FEATURE`, and injects the body as a
system-prompt block.

---

## Architecture (the big picture)

A small, strictly layered package — each layer has one job. Data flows
CLI/MCP → agent loop → guardrails → tool registry → MemoryStore → SQLite. See
[`docs/architecture.md`](docs/architecture.md) for the full diagram.

### Core modules

- **`config.py`** — single source of truth for paths and env-var names
  (`sakthai_home`, `memory_db_path`, `persona_memory_db_path`, `sessions_dir`,
  `eval_log_path`, `persona_skills_dir`, `persona_mcp_config_path`,
  `persona_model_defaults`, `check_env`). Also owns secret handling:
  `SECRET_PATTERN`, `register_secret()`, `redact_secrets()` — used by the loop,
  the eval log, and the guardrails' output filter. Nothing else hard-codes a
  path; new paths and env-var names go here.
- **`auth.py`** — credential resolution. Always call `resolve_anthropic_client()`
  rather than constructing a client. Anthropic chain: `ANTHROPIC_API_KEY` →
  `ANTHROPIC_AUTH_TOKEN` → Claude CLI OAuth token. Google uses the Gemini CLI
  OAuth token. OpenAI/Ollama uses `resolve_openai_credentials` to locate the base
  URL and API key. Raises `AuthError` when no credentials are found.
- **`sandbox.py`** — backs `sakthai run --sandbox`. Builds/reuses a Docker image
  from `Dockerfile.sandbox` (layer-cached) and re-executes the task inside it;
  only `memory.db` is bind-mounted from the host. Egress is on by default (the
  model provider needs it) — set `SAKTHAI_SANDBOX_NETWORK` (e.g. `none`) to
  restrict it. Raises `SandboxError` if Docker isn't on `PATH`.
- **`giturl.py`** — `validate_git_url()`. Every user-supplied URL handed to a git
  subprocess (memory sync remotes, extension clone URLs) goes through it: it
  rejects `-`-leading values (option smuggling), remote-helper transports
  (`ext::…` runs arbitrary commands), and schemes outside http(s)/ssh/git/file.
- **`hf.py`** — Hugging Face Hub info/download; `huggingface_hub` is imported
  lazily so the package and test suite work without it installed.
- **`sakking_skills.py`** — idempotent import of SakKing's *learned* skills from
  `~/.sakking` into this repo as `SakKing-` prefixed skills (`skills sync-sakking`).

### Memory subsystem (`memory/`)

- **`memory/store.py`** — `MemoryStore` is the **only** code that touches SQLite.
  It holds *facts* (`Fact` dataclass: `id`, kind, key, value, source_session,
  created_at, updated_at, tags) and *observations* (`Observation` dataclass: `id`,
  summary, evidence_session_id, weight, confidence, created_at). Features:
  WAL concurrency, additive migrations in `_migrate_schema()` (ALTER TABLE only,
  under `BEGIN IMMEDIATE`), snapshot export/import (JSONL/CSV), deduplicate, and
  consolidate. `render_prompt_block()` injects memory into the system prompt.
- **`memory/provider.py`** — `SakThaiMemoryProvider` adapts the store to
  system-prompt blocks with context-window limiting.
- **`memory/backup.py`** — timestamped copy of `memory.db`, or of an explicit
  `db_path` (used to back up a persona's own shard).
- **`memory/sync.py`** — git-based JSONL export/import (multi-agent sync) and
  HTTP backup to a configured endpoint.
- **`memory/merged.py`** — `FamilyMemoryView`, a read-only view across every
  persona's memory shard plus the legacy unscoped `memory.db`, deduplicated and
  grouped by persona. Backs `sakthai memory family`.
- **`memory/session_search.py`** — content search over the JSON session logs in
  `~/.sakthai/sessions/`; backs the `search_sessions` tool and
  `sakthai sessions`.

### Per-persona memory sharding

Each of the six personas gets its own memory shard, `~/.sakthai/<persona>/memory.db`,
distinct from the legacy unscoped `~/.sakthai/memory.db`. This isn't a new
mechanism: it's the same convention already used in production by
`infra/vm-agents/sakthai-agent-run.sh`, which runs each deployed persona with
`SAKTHAI_HOME=$HOME/.sakthai/$AGENT` — `memory_db_path()` (which does honor
`SAKTHAI_HOME`) already resolved to that persona's shard for any process running
that way. What's new is `config.persona_memory_db_path(persona)`, which computes
the same `~/.sakthai/<persona>/memory.db` path directly from `Path.home()`,
**independent of the current process's own `SAKTHAI_HOME`**. That's what makes
two things possible that weren't before:

- **Local CLI parity** — `learn`/`recall`/`run`/`chat`/`memory <subcommand>` all
  accept `--persona <name>` so a local dev shell (which isn't running with a
  persona-scoped `SAKTHAI_HOME`) can still read/write a specific persona's shard.
  `run`/`chat --persona` additionally inject that persona's `SOUL.md` as a
  system-prompt prefix, resolve `--with-skills`/caveman/slash-commands against
  that persona's own skill overlay instead of SakThai's, auto-load its own
  `config/mcp.json` when `SAKTHAI_MCP_CONFIG` isn't already set, and default
  `--model`/`--provider` from its own `config/config.yaml` when those flags are
  left at their CLI defaults (for `chat`, as a pair and only when neither flag
  is passed, so one explicit flag never mixes Ollama with a Hub model).
  `memory sync`/`memory pull` reject `--persona`
  (they always target the unscoped `memory.db` — no per-persona git/HTTP sync
  exists). `run --persona` can't combine with `--sandbox` (the sandbox only
  bind-mounts the unscoped `memory.db`).
- **The merged family view** — `FamilyMemoryView` (`memory/merged.py`) opens
  every persona's shard (skipping ones that don't exist yet) plus the legacy
  `memory.db` at once, regardless of which single persona the current process
  would otherwise be scoped to, and merges/dedups facts and observations across
  them. `sakthai memory family [--personas a,b,c] [--limit N] [--json]` is the
  CLI surface for it. Give it a `QUERY` and/or repeated `--tag` to find the
  newest matching facts in any shard instead (`find_facts`, not deduped): this
  is how a persona reads a hand-off note a sibling wrote to its own shard, and
  what the SOULs' charge/deputy/conservation reads use.

A persona's shard file only comes into existence on first write (`learn
--persona X`, or any `run`/`chat --persona X` that calls a memory-writing
tool) — an unwritten-to persona is simply absent from `memory family` output,
not an error.

### Agent subsystem (`agent/`)

- **`agent/tools.py`** — defines `BUILTIN_TOOLS` (23 tools, one schema + handler
  each): `learn`, `huggingface_inference`, `ingest_document`, `capture_lead`, `recall`, `search`,
  `search_sessions`, `forget`, `read_file`, `edit_file`, `write_file`,
  `grep_search`, `glob_files`, `run_command`,
  `send_telegram_message`, `send_outlook_mail`, `read_outlook_mail`,
  `list_calendar_events`, `create_calendar_event`, `run_agent_loop`,
  `family_recall`, `family_search`, `delegate_to_persona`. Add a tool here and it appears in both the agent loop and
  the MCP server automatically. Note: `run_agent_loop` is filtered out of the
  in-loop tool set (it's MCP-only) and additionally guards on the
  `SAKTHAI_AGENT_ACTIVE` env var to block indirect recursion. The four Graph
  tools share `_graph_access_token()` / `_graph_request()` / `_graph_safe()`
  helpers: a refresh token (env `MS_GRAPH_REFRESH_TOKEN` or cached at
  `~/.sakthai/graph_token.json`, seeded via `scripts/graph_device_login.py`) is
  exchanged for a short-lived access token on every call.
- **`agent/registry.py`** — `ToolRegistry` keys tools by name; `with_tools()`
  merges sets (later tool wins on name clash, so plugins can shadow built-ins).
- **`agent/loop.py`** — `run_agent()` is the main orchestration loop. Injects
  `store.render_prompt_block()` into the system prompt, resolves slash commands,
  applies the context filter, dispatches every tool call through the guardrail
  policy, appends an `EvalRecord` per run, and writes session logs to
  `~/.sakthai/sessions/`. Returns `AgentResult` (iterations, stop_reason,
  tool_calls, usage). `client`, `store`, `guardrail_policy`, and `context_filter`
  are all injectable for testing. Defaults live here: `DEFAULT_MODEL =
  "claude-opus-4-8"`, `DEFAULT_MAX_TOKENS = 16000`, `DEFAULT_MAX_ITERATIONS = 12`,
  and `DEFAULT_MAX_SECONDS = None` — the wall-clock budget is opt-in via
  `--max-seconds`.
- **`agent/chat.py`** — the interactive REPL behind `sakthai chat`. Keeps
  `rich`/`prompt_toolkit` I/O at the module edges (renderers take an injected
  `Console`, the loop takes an injected `read_input`) so conversation flow is
  testable without a terminal.
- **`agent/eval.py`** — local model-eval / MLOps logging. Every `run_agent` call
  appends one `EvalRecord` (model, provider, latency, usage, outcome) to
  `eval_log_path()` (default `~/.sakthai/eval.jsonl`); `summarize_evals()` backs
  `sakthai eval summary`. No cloud dependency.
- **`agent/usage.py`** — `UsageTracker` / `extract_usage()` for token counting.
- **`agent/context_filter.py`** — the `ContextFilter` protocol plus
  `TurnSummarizationFilter` (currently truncates older long turns rather than
  LLM-summarizing them) and `DEFAULT_CONTEXT_FILTER`, wired into `run_agent`.
- **`agent/coordinator.py`** — depth-bounded, cycle-safe in-process delegation
  between personas. `run_persona_task()` runs `run_agent` under a target
  persona's shard, skills, MCP config and model defaults; a `ContextVar`
  delegation chain enforces `DEFAULT_MAX_DELEGATION_DEPTH = 2` and raises
  `DelegationDepthError` / `DelegationCycleError` on overflow or an `A -> B -> A`
  loop. It backs the `delegate_to_persona` tool, `team/engine.py`, and
  `client/verifier.py`; tested in `tests/test_agent_coordinator.py`.
- **`agent/prompt_builder.py`** / **`agent/context_manager.py`** — an extracted
  prompt-assembly seam (`build_system_prompt`, `render_skills_prompt_block`,
  `ContextManager`). Both are tested (`tests/test_prompt_builder.py`,
  `tests/test_context_manager.py`), but note that `agent/loop.py` still imports
  `render_skills_prompt_block` straight from `skills.py` — the loop has not been
  migrated onto `ContextManager` yet.
- **`agent/providers/`** — provider abstraction:
  - `base.py` — shared types (`Block`, `Response`), retry logic via `tenacity`
  - `anthropic_provider.py` — Claude via the `anthropic` SDK
  - `gemini_provider.py` — Gemini via `google-genai`
  - `openai_provider.py` — OpenAI-compatible APIs, Ollama, the `gateway`
    provider (OpenRouter/LiteLLM/Vercel/Cloudflare AI gateways), and the
    `huggingface` provider (HF Inference Providers router, via `HF_TOKEN`) — all via `httpx`
  - `__init__.py` — provider detection and client factory

### Security subsystem (`agent/guardrails*.py`, `agent/security_hardening.py`)

This is the largest single body of code in the package and the most actively
attacked surface — several rounds of Sentinel audits landed here.

- **`agent/guardrails.py`** (~1,400 lines) — `GuardrailPolicy` with pre- and
  post-execution checks around every tool call; `DEFAULT_POLICY` is what
  `run_agent` uses. Enforces: `run_command` blocked unless `SAKTHAI_SHELL_ALLOW`
  is set, dangerous/destructive shell commands, sensitive-path arguments
  (`_is_sensitive_path` over `_SENSITIVE_BASENAMES` / `_SENSITIVE_DIRS` /
  `_SENSITIVE_KEY_STEMS` / `_CRITICAL_ROOTS`, matched case-insensitively, across
  separators, for relative as well as absolute paths, including `make` recipe
  and `-C`/`-f` resolution), and secret-bearing tool output. A `GuardrailResult`
  carries a `GuardrailAction` (`ALLOW`/`DENY`) plus possibly-rewritten args.
- **`agent/security_hardening.py`** — defense-in-depth primitives: environment
  pinning/verification, MCP server validation and allowlisting,
  `EnhancedPathValidator`, `SymlinkDetector`, `ConfigFileIntegrity`, TOCTOU
  prevention, `ShellCommandHardener`, and an audit logger.
- **`agent/guardrails_hardened.py`** — wires those primitives on top of the base
  policy.

**`security_hardening.py` is partly live; `guardrails_hardened.py` is still
unused.** `mcp/manager.py` imports `MCPServerValidator` and `SecurityLevel` from
`security_hardening.py`: it validates each external MCP server spec and applies
`get_sandbox_wrapper()`, so changes to those parts affect runtime. Nothing outside
tests imports `guardrails_hardened.py`, and the agent loop still runs
`DEFAULT_POLICY` from the base `guardrails.py`, not the hardened policy. Several
of the hardened modules' tests assert nothing (they call a function and discard
the result), so they cannot fail. See findings 5 and 6 of
[`docs/test-coverage-audit-2026-08-28.md`](docs/test-coverage-audit-2026-08-28.md).

**When you change guardrails, you must sync the file.** `guardrails.py` is
copied per persona and `tests/test_persona_guardrails_parity.py` fails CI the
moment any copy drifts from `personas/sakthai/agent/guardrails.py`
(it checks all six personas). Roughly 15 test files
(`test_guardrails_*.py`, `test_sentinel_*.py`, `test_security_*.py`) cover this
area; add a regression test for every new bypass you close.

**`web/server.py` has the same copy-per-persona property, and now its own
parity test.** It carries the bearer-token auth and took two code-scanning
autofixes (#1214, #1219) for cookie construction from user-supplied input —
exactly the class of fix that must not land in one copy only. The copies had
drifted 147 lines behind (no CORS, no dashboard routes) before they were synced;
`tests/test_persona_web_server_parity.py` now fails CI the moment any of
sakjules, saktan, sakking, saksee or saksit differs from the canonical file.
Run `make sync-personas` whenever you change it.

### MCP subsystem (`mcp/`)

- **`mcp/server.py`** — **inbound** JSON-RPC 2.0 stdio server. `handle_request`
  is a **pure function**, testable without a process. Reuses `BUILTIN_TOOLS` so
  behavior matches the agent loop exactly. **Negotiates** a protocol version
  across `2024-11-05` → `2025-11-25` (the table lives in `mcp/protocol.py`,
  which is the single source for both the server and the client) and answers
  with `2025-11-25` for anything it cannot speak — it never echoes the client's
  value back. Handles tools (`tools/list`, `tools/call`), resources
  (`resources/list`, `resources/read`, served from the registry in
  `mcp/resources.py`), and prompts (`prompts/list`, `prompts/get`).
- **`mcp/protocol.py`** — the supported-revision table and
  `negotiate_protocol_version()`. `2026-07-28` is deliberately excluded: it
  removes `initialize`, `ping`, sessions, roots and sampling, so adopting it is
  a rewrite rather than a bump. See `docs/mcp-roadmap.md`.
- **`mcp/http.py`** — the inbound Streamable HTTP transport, served at
  `POST /v1/mcp` by `gateway/server.py`. Sessions, `MCP-Protocol-Version`
  validation, an `Origin` check against DNS rebinding, and a filter that hides
  `requires_confirmation` tools unless `SAKTHAI_MCP_HTTP_WRITE_ALLOW` is set.
- **`mcp/resources.py`** — the resource registry, including the `ui://` MCP App
  view (`io.modelcontextprotocol/ui`, Draft) behind `SAKTHAI_EXPERIMENTAL`.
- **`mcp/registry.py`** — client for the MCP Registry. `sakthai mcp registry
  sync|search|check`; `check` and `sakthai doctor` report configured servers the
  registry marks `deprecated` or `deleted`. See `docs/mcp-registry.md`.
- **`mcp/lifecycle.py`** — the feature lifecycle registry (Active / Deprecated /
  Removed, twelve-month notice), published to `docs/mcp-deprecations.md` by
  `scripts/gen_mcp_deprecations.py` with a drift test.
- **`mcp/client.py`** — **outbound** client supporting both stdio (`StdioMCPClient`)
  and remote HTTP/SSE endpoints (`RemoteMCPClient`), with `ping()` responsiveness checks,
  URL scheme enforcement, and tool filtering (`allowed_tools`). Wraps server tools as
  local `Tool` objects, auto-namespaces as `<server>__<tool>`.
- **`mcp/manager.py`** — `connect_servers()` context manager starts all configured
  servers (stdio or remote), filters tools according to allowlists, fails soft on
  errors, merges tools, cleans up on exit.
- **`mcp/servers.py`** — `MCPServerSpec` dataclass + `load_server_specs()`:
  discovers external server specs from `~/.sakthai/mcp.json` (or
  `SAKTHAI_MCP_CONFIG`, or the persona's own `config/mcp.json`) and extensions.
  Supports dual-format manifests (`mcpServers` dict and `servers` list/dict).

External MCP server config format (supports stdio commands and remote SSE endpoints):

```json
{
  "mcpServers": {
    "local-server": { "command": "npx", "args": ["-y", "my-mcp-pkg"], "tools": ["tool1"] },
    "remote-server": { "url": "http://127.0.0.1:8000/sse", "transport": "sse" }
  }
}
```

### CLI subsystem (`cli/`)

Click commands split by area; all sub-files imported by `cli/__init__.py`, which
binds groups under `*_cmd` aliases on purpose so `sakthai.cli.<name>` keeps
resolving to the *module* rather than the command object:

- `agent.py` — `run`, `mcp` (group with default `serve`, plus `list`, `ping`, `tools`)
- `chat.py` — `chat`
- `memory.py` — `learn`, `recall`, `memory` group
- `system.py` — `doctor`, `setup`, `status`, `tools`, `web` group
- `skills.py` — `skills` group
- `cycle.py` — `cycle` group
- `extensions.py` — `extensions` group
- `eval.py` — `eval` group
- `sessions.py` — `sessions` group
- `hf.py` — `hf` group
- `team.py` — `team` group
- `client.py` — `client` group
- `dashboard.py` — `dashboard` group (`dev`, `build`, `test`, `install`, `gen-types`)
- `telegram.py` — `telegram` group
- `train.py` — `train` group
- `lead.py` — `lead` group
- `platform.py` — `platform` group
- `repo.py` — `repo` group

### Other subsystems

- **`cycle/`** — six-stage Dream → Hope → Care → Joy → Trust → Growth state
  machine. `stages.py` defines the `Stage` StrEnum plus a `StageInfo` table
  (goal, commands, guidance per stage); `state.py` persists the current stage as
  a single fact in the store (kind=`cycle`, key=`current_stage`).
- **`skills.py` + `library/` + `personas/*/skills/`** — parse/catalog/validate
  `SKILL.md` files. `default_skill_roots(persona=None)` returns, in order:
  the persona's own overlay (`persona_skills_dir(persona)`, else `SKILLS_DIR` =
  `personas/sakthai/skills/`), `personas/shared/skills/`
  (19 skills shared by all personas — `config.py` defines both
  `SHARED_SKILLS_DIR` and `LIBRARY_DIR` as that same path and
  `default_skill_roots()` lists both, so this root appears twice in the returned
  tuple; harmless, but don't read it as two directories), root
  `library/` (`CURATED_LIBRARY_DIR`, 31 curated skills across 11 categories,
  pre-dating the `Sak-`/`SakThai-` convention), `~/.sakthai/extensions`, and the
  Gemini extensions dir if it exists. The **root-level `skills/` directory is not
  a root** — it's orphaned content. Skills reach the system prompt via
  `render_skills_prompt_block()`.
- **Dashboard — backend and CLI runner.** The CLI's `dashboard` command group
  delegates to the modern Next.js frontend in `apps/sak_agent_dashboard/`
  (which also embeds `workflow_engine/`). In the Python core,
  `personas/sakthai/dashboard/data.py` collects KPI/lead/revenue metrics from the
  memory store and is served by `web/server.py`'s `/api/stages` endpoint
  (covered by `tests/test_dashboard_data.py`). `_find_static_root()` walks up from
  `web/server.py` for the first `dashboard/dist/` that exists and otherwise
  falls back to the repo-root `dashboard/dist/`; neither is present, so the web
  server runs API-only and static requests fall through to 404. The frontend
  that consumes the API is `apps/sak_agent_dashboard/` (Next.js 15+).
- **`web/server.py`** — HTTP API server exposing `/health`, `/api/stages`,
  `/api/ecosystem`, and the dashboard endpoints `/api/personas`,
  `/api/metrics`, `/api/sessions`, `/api/memory`, `/api/audit`,
  `/api/workflows`. Refuses non-loopback binds unless `SAKTHAI_WEB_ALLOW_PUBLIC`
  is set. **Every path except `/health` now requires the bearer token** —
  `/api/*` answers 401/403 as JSON, and static paths get a plaintext 401, closing
  the gap described in
  `docs/superpowers/specs/2026-08-03-sakthai-web-auth-design.md`. The token comes
  from `_get_or_create_bearer_token()` (stored as a `web_auth` fact in
  `memory.db`, managed with `sakthai web setup` / `web regen-token`;
  `sakthai web serve` starts the server). `_is_authenticated()` accepts the
  token from three places, each compared with `secrets.compare_digest`: an
  `Authorization: Bearer` header, a `token`/`bearer_token` query parameter, or a
  `token`/`bearer_token` cookie — a successful query-param auth sets that cookie
  so follow-up static requests work. **Build the `Set-Cookie` value from the
  server-side token, never from the request string**: interpolating the
  user-supplied value is what CodeQL flags as "construction of a cookie using
  user-supplied input", and it was reported once per persona copy before
  `7657cd4` fixed all five. CORS is off unless `SAKTHAI_WEB_CORS_ORIGIN` names
  exactly one origin to echo (never `*`, and `Allow-Credentials` is deliberately
  never sent); it exists so `next dev` on :3000 can call the API on :3001.
  Static serving additionally canonicalises the request path against
  `_STATIC_ROOT` before delegating.
- **`web/api.py`** — builds the dashboard payloads by reusing the existing eval,
  session, and store parsers. **`web/contracts.py`** is the single definition of
  those payload shapes; `scripts/gen_dashboard_types.py` generates the
  TypeScript types from it and `apps.yml` fails CI on drift.
- **`team/`** — declarative multi-agent pipelines behind `sakthai team`:
  `models.py` (`PipelineStep`/`StepResult`), `engine.py` (the runner, which
  dispatches each step through `agent/coordinator.run_persona_task`), and
  `builtin_pipelines.py` (the shipped pipeline definitions).
- **`client/`** — ServiceQuoteBot client provisioning behind `sakthai client`:
  `models.py`, `manager.py` (onboarding; `get_clients_base_dir()` defers to
  `config.clients_dir()`, so the workspace root follows `SAKTHAI_CLIENTS_DIR`
  first and `SAKTHAI_HOME` otherwise), and `verifier.py` (the pre-flight checks behind `client test`, which also go
  through `run_persona_task`). `manager.py` writes `SAKTHAI_DEFAULT_MODEL` /
  `SAKTHAI_DEFAULT_PROVIDER` into each provisioned client's env file.
- **`extensions/install.py`** — clones skill/MCP bundles from git into
  `~/.sakthai/extensions` (URLs validated via `giturl.py`, removal containment-
  checked); `list`/`remove` manage installed bundles.
- **`learn/capture.py`** — `learn()` one-shot fact capture used by `sakthai learn`.
  **`learn/ingest.py`** — `ingest_document`, splitting Markdown/text/CSV into facts.
  **`lead/capture.py`** — `capture_lead()`, storing a structured lead fact.
- **`telegram/`** — a standalone `python-telegram-bot` polling bot (`bot.py`,
  `config.py`, `workflow_executor.py`). `bot.py`'s `/workflow <name>` handler
  runs `run_agent()` **in-process** via `asyncio.to_thread` — it does not shell
  out. `workflow_executor.py`'s `run_workflow()`/`_workflow_command()` (which
  *do* shell out to `python -m sakthai run ... --with-skills <name> --fast
  --stateless`) are unit-tested but currently unused by `bot.py` (only
  `get_available_workflows()` is called from there). `telegram/config.py`
  re-exports `ALLOWED_USER_IDS`/`TELEGRAM_BOT_TOKEN` from the central
  `config.py`. `workflow_executor.py`'s skill discovery is persona-aware: it uses
  `config.persona_skills_dir(config.sakthai_persona())` when `SAKTHAI_PERSONA` is
  set (see `infra/vm-agents/env-templates/*.env.example`), falling back to
  `config.SKILLS_DIR`. This subpackage is the one part of the package held to a
  lower bar: mypy skips it and coverage omits `bot.py`.

---

## Tests

Tests live in `tests/` (181 `test_*.py` files, 3,320 passing tests as of
2026-11-21). This is the only suite for the `sakthai`
package — there is no per-persona test tree. Two files in `tests/` are not test
modules: `conftest.py` and `security_audit.py` (a helper, not collected).

It is not, however, the repo's only test tree. Four others exist:

| Tree | Files | Run by |
|---|---:|---|
| `tests/` | 181 | `ci.yml` |
| `apps/agent_workflow_framework/tests/` | 9 | `apps.yml` (no coverage measured) |
| `apps/sak_agent_dashboard` (TypeScript) | 14 | `apps.yml` |
| `sakthai-chat-cli/` | 86 | `subprojects.yml` (tests only; not linted in CI) |
| `services/teams-copilot-mcp/tests/` | 3 | `subprojects.yml` (tests only; not linted in CI) |

`subprojects.yml` is path-filtered, so a green `ci.yml` still says nothing about
those two trees — check that workflow's run when you touch them. Before it
existed, the chat-CLI suite went unexecuted and accumulated 7 failures and a
collection error (fixed in #1458).

All tests are hermetic: no network, no GCP credentials. Integration tests that
may hit real endpoints (Ollama, Anthropic) are marked `@pytest.mark.integration` and self-skip when credentials/endpoints
are absent. Note that `ci.yml` does **not** pass `-m "not integration"` — the
markers' self-skip is what keeps CI hermetic.

Key test areas:

- **Memory** — `test_memory_store.py`, `test_memory_sync.py`, `test_memory_aux.py`,
  `test_memory_concurrent.py`, `test_memory_merged.py`,
  `test_memory_secrets_redaction.py`, `test_store_migrations.py`,
  `test_store_properties.py` (hypothesis)
- **Agent** — `test_agent_loop.py`, `test_agent_loop_failure_seams.py`,
  `test_tools.py`, `test_tools_overrides.py`, `test_registry.py`, `test_usage.py`,
  `test_chat.py`, `test_eval*.py`, `test_context_filter.py`,
  `test_context_manager.py`, `test_prompt_builder.py`,
  `test_agent_coordinator.py`, `test_providers*.py`,
  `test_provider_contracts.py`, `test_provider_resilience.py`
- **Security** — `test_guardrails*.py` (10 files), `test_sentinel_*.py` (6 files),
  `test_security_hardening.py`, `test_security_sentinel.py`,
  `test_persona_guardrails_parity.py`, `test_persona_web_server_parity.py`,
  `test_persona_security_config.py` (all six personas' `config/` files: `npx`
  MCP servers version-pinned, no pre-approved dangerous commands, a fail-closed
  `security` block),
  `test_sakking_skill_security.py`, `test_giturl.py`, `test_web_auth.py`
- **MCP** — `test_mcp_server.py`, `test_mcp_client.py`,
  `test_mcp_client_resilience.py`, `test_mcp_manager.py`, `test_mcp_servers.py`,
  `test_mcp_main.py`
- **CLI** — `test_cli.py`, `test_cli_system.py`, `test_cli_eval.py`,
  `test_cli_consolidate_sessions.py`, `test_sessions_cli.py`, `test_entrypoint.py`
- **Repo/persona invariants** — `test_soul_consistency.py`,
  `test_compose_persona.py`, `test_export_agent_repo.py`,
  `test_persona_workspace_workflows.py`, `test_train_configs.py`
- `conftest.py` — shared fixtures: in-memory `MemoryStore`, temp dirs,
  mock Anthropic clients

**Pattern for new tests:** inject a fresh `MemoryStore(":memory:")` (SQLite
in-memory); mock the Anthropic/Gemini/OpenAI client at the boundary; never
reach out to a real endpoint. Use `tmp_path` fixtures for file I/O.

---

## Conventions specific to this repository

- **The memory store is the seam.** Anything touching SQLite goes through
  `MemoryStore`; anything an agent or MCP client can do goes through the
  `agent/tools.py` registry. Don't bypass either.
- **Config centralization.** No module hard-codes a path — everything goes through
  `config.py`. New paths and env-var names belong there.
- **Dependency injection over global state.** `run_agent()` and `handle_request()`
  accept injectable client, store, policy, and filter arguments; this is what
  makes them testable. Don't use module-level globals for these.
- **Tests assume no network and no GCP credentials.** Keep them hermetic; inject
  clients/stores instead of reaching out.
- **Sandbox defaults are deliberate.** `read_file` is restricted to cwd +
  `~/.sakthai` + `SAKTHAI_READ_ALLOW`; `run_command` is **opt-in** via
  `SAKTHAI_SHELL_ALLOW`. Don't widen these without reason.
- **Guardrail changes must be synced across personas.** Copy the canonical
  `personas/sakthai/agent/guardrails.py` to every persona copy, or
  `tests/test_persona_guardrails_parity.py` fails CI. `web/server.py` needs the
  same sync, enforced by `tests/test_persona_web_server_parity.py`.
- **Not linted / not type-checked:** ruff excludes `library/` and `scripts/`;
  mypy covers only `personas/sakthai`. Don't "fix" lint/types in the
  other trees.
- **mypy is `strict`** over the package, with exactly one exemption:
  `sakthai.telegram.*` is `ignore_errors = true` (an early-stage standalone
  prototype). Keep all other new code strict-clean.
- **Schema migrations are additive.** Use `ALTER TABLE` only, under
  `BEGIN IMMEDIATE`. Never drop columns or tables in a migration.
- **Tool registry is the MCP server.** `BUILTIN_TOOLS` in `agent/tools.py` is
  the single definition; `mcp/server.py` reuses it directly. Add a tool once and
  it appears in both surfaces.
- **Later tool wins on name clash.** In `ToolRegistry.with_tools()`, a plugin or
  external MCP server tool can shadow a built-in by registering under the same
  name.
- **Ollama uses 127.0.0.1, not localhost.** IPv6 resolution for `localhost` breaks
  some environments; the OpenAI provider explicitly connects to `127.0.0.1`.
- **Scripts must fix up `sys.path`.** There is no root-level `sakthai/` package;
  `import sakthai` only works because of the editable install. Any script under
  `scripts/` that must run outside the installed env has to
  `sys.path.insert(0, str(REPO_ROOT / "personas" / "sakthai"))` first.

---

## Workflow: Plan First

- **Always read and update `PLAN.md` before starting any work** in this repository.
  - Mark tasks `[ ]` → `[/]` (in progress) at the start of a phase.
  - Mark `[/]` → `[x] YYYY-MM-DD` (done with date) once the work is verified.
- **Never start coding a phase until it is checked off in PLAN.md** as in-progress.
- Terse one-word or short user approvals like `process`, `go`, `do it`, `run` after a plan summary = explicit approval to execute all queued plan steps.

### PLAN.md Safety

- **Never overwrite `PLAN.md` entirely.** Use targeted chunk replacements only.
- When marking tasks complete, find and replace only the specific `- [ ]` or `- [/]` line(s) — not whole sections.
- After any edit to `PLAN.md`, immediately re-read it to verify the surrounding content is intact before continuing.

`PLAN.md` is the master index; sub-plans live in `product/PLAN.md`,
`security/SECURITY_FIXES_PLAN.md`, `personas/*/PLAN.md`, and
`docs/superpowers/plans/`. Link, don't duplicate.

---

## Key environment variables

| Variable | Purpose |
|----------|---------|
| `ANTHROPIC_API_KEY` | Anthropic auth for `sakthai run` / `mcp` (or `ANTHROPIC_AUTH_TOKEN`, or Claude CLI OAuth) |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | Gemini auth (or Gemini CLI OAuth token) |
| `OPENAI_API_KEY` | Key for OpenAI-compatible gateway (defaults to `nokey`) |
| `OPENAI_API_BASE` / `OPENAI_BASE_URL` | Base URL for OpenAI-compatible endpoint |
| `OLLAMA_HOST` | Ollama server address (default: `http://127.0.0.1:11434`) |
| `SAKTHAI_GATEWAY_URL` | Base URL of an OpenAI-compatible AI gateway (OpenRouter/LiteLLM/Vercel/Cloudflare) — enables the `gateway` provider |
| `SAKTHAI_GATEWAY_API_KEY` | Bearer token for the AI gateway (defaults to `nokey`) |
| `HF_TOKEN` | Hugging Face access token — used by `sakthai hf` and the `huggingface` provider |
| `SAKTHAI_HF_API_BASE` | HF Inference Providers router base URL (default: `https://router.huggingface.co/v1`) |
| `SAKTHAI_HOME` | Override the `~/.sakthai` root (memory db, sessions, extensions, eval log) |
| `SAKTHAI_PERSONA` | Persona identity for systemd/Telegram launches — scopes skill discovery |
| `SAKTHAI_MODEL` / `SAKTHAI_PROVIDER` | Default model/provider for non-interactive launches. Blank string reads as unset (`value or None`) |
| `SAKTHAI_FAST` / `SAKTHAI_STATELESS` / `SAKTHAI_NO_MCP` | Env equivalents of `--fast` / `--stateless` / `--no-mcp`. Truthy set is exactly `{1, true, yes, on}` after `.strip().lower()` — `SAKTHAI_FAST=True` works, `SAKTHAI_FAST=enabled` silently does not |
| `SAKTHAI_WITH_SKILLS` | Skill names injected into the system prompt. Comma **or** space separated — the reader does `raw.replace(",", " ").split()`, so `"a,b"`, `"a b"` and `"a, b"` are equivalent |
| `SAKTHAI_SYSTEM_PROMPT` / `SAKTHAI_SYSTEM_PROMPT_FILE` | Inline or file-backed system-prompt prefix |
| `SAKTHAI_READ_ALLOW` | `os.pathsep`-separated extra paths the `read_file` tool may read |
| `SAKTHAI_SHELL_ALLOW` | Any non-empty value enables the `run_command` tool |
| `SAKTHAI_MAIL_ALLOW` | Recipients `send_outlook_mail` may email — full addresses or `@domain`, comma/space separated. **Unset denies every recipient** (the recipient comes from the model, so a prompt injection must not choose it) |
| `SAKTHAI_SANDBOX_NETWORK` | Docker `--network` value for `run --sandbox` (e.g. `none` to cut egress) |
| `SAKTHAI_MCP_CONFIG` | Override the external MCP server config path |
| `SAKTHAI_MCP_TIMEOUT` | Seconds to wait for an external MCP server reply (default: 30) |
| `SAKTHAI_MCP_ENV_PASSTHROUGH` | Env vars forwarded to spawned MCP servers |
| `SAKTHAI_MCP_SECURITY_LEVEL` | How strictly external MCP servers are validated: `strict`, `balanced` (default), `permissive`. `strict` consults the approved list below |
| `SAKTHAI_APPROVED_MCP` | Server names allowed under `strict`, comma/space separated. Unset under `strict` denies every server — the fail-closed direction |
| `SAKTHAI_MCP_HTTP_WRITE_ALLOW` | Expose `requires_confirmation` tools over the HTTP MCP endpoint. Unset hides them: there is no host to confirm with over a socket |
| `SAKTHAI_MCP_HTTP_ORIGIN` | Extra `Origin` hosts the HTTP MCP endpoint accepts beyond loopback (DNS-rebinding defense) |
| `SAKTHAI_MCP_REGISTRY_URL` | Base URL of the MCP registry to sync from; point it at a private subregistry to curate discovery |
| `SAKTHAI_EXPERIMENTAL` | Offer draft-track MCP extensions — currently MCP Apps (`io.modelcontextprotocol/ui`) and its `ui://` views |
| `SAKTHAI_EVAL_LOG` | Override the eval/MLOps JSONL log path (default `SAKTHAI_HOME/eval.jsonl`) |
| `SAKTHAI_WEB_ALLOW_PUBLIC` | Opt-in to non-loopback binds for the web server (default: refused — loopback-only) |
| `SAKTHAI_WEB_CORS_ORIGIN` | The single origin the web API echoes in CORS headers; unset = CORS off (used by `make dashboard-dev`) |
| `SAKTHAI_AGENT_ACTIVE` | Set by the loop itself; the `run_agent_loop` recursion guard reads it |
| `SAKTHAI_DEFAULT_MODEL` / `SAKTHAI_DEFAULT_PROVIDER` | Written into a provisioned client's env file by `client/manager.py` — not read by the package itself |
| `SAKTHAI_CLIENTS_DIR` | Override where `sakthai client` stores provisioned client workspaces (default `SAKTHAI_HOME/clients`, i.e. `~/.sakthai/clients` when `SAKTHAI_HOME` is unset) |
| `SAKKING_HOME` | Override the SakKing data dir (default `~/.sakking`) for `skills sync-sakking` |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` / `TELEGRAM_ALLOWED_USER_IDS` | Telegram gateway and the `send_telegram_message` tool |
| `MS_GRAPH_CLIENT_ID` / `MS_GRAPH_TENANT_ID` / `MS_GRAPH_REFRESH_TOKEN` | Microsoft Graph mail + calendar tools (seed via `scripts/graph_device_login.py`) |

**Nine of these variables have zero test references** — `SAKTHAI_FAST`,
`SAKTHAI_NO_MCP`, `SAKTHAI_WITH_SKILLS`, `SAKTHAI_MODEL`, `SAKTHAI_PROVIDER`,
`SAKTHAI_STATELESS`, `SAKTHAI_EVAL_LOG`, `SAKTHAI_DEFAULT_MODEL` /
`SAKTHAI_DEFAULT_PROVIDER`, and `MS_GRAPH_TENANT_ID` — and `config.py`'s
uncovered statements are precisely those reader functions. These are not obscure:
`infra/vm-agents/env-templates/*.env.example` sets four of them, and they are how
each deployed persona is configured. Tread carefully when changing a reader, and
add the test while you are there (finding 2 of the 28 Aug coverage audit).

---

## Local skills for this repo

- `run-sakthai-agent-v2` — use when asked to build, run, drive, or smoke-test the SakThai CLI/agent loop/MCP server/web API in this monorepo.
- `Sak-family-auto-cycle` — use when asked to run the six-persona (SakKing/SakThai/SakSee/SakSit/SakTan/SakJules) auto-cycle or dispatch them as a team.

## Skills format

A skill is a directory containing a `SKILL.md` with a YAML frontmatter block:

```yaml
---
name: my-skill
category: coding
description: One-line summary of what this skill does
version: "1.0"
platforms: [linux, macos, windows]   # host OSes the skill supports
metadata:
  sakthai:
    tags: [python, testing]
    related_skills: [other-skill]
---

Skill body goes here. This is injected into the agent system prompt when the
skill is active.
```

Note: `tags`/`related_skills` belong under `metadata.sakthai`. The parser in
`skills.py` falls back to `metadata.hermes` (skills written for the Hermes
runtime) and then to flat top-level fields, so older skills still show theirs;
it used to ignore both, which hid the tags of 75 skills.

Discovery roots are listed under "Other subsystems" above. Run
`sakthai skills list` to see everything discovered, and `sakthai skills validate
--naming` to check the `Sak-`/`Sak<Name>-` prefix convention.
`sakthai run --dry-run` validates `--with-skills` names and fails on
unresolved ones; a live run warns and skips them.

A skill directory may also carry `commands/<name>.md` files, which become
`/skill:command` slash commands for `sakthai run` (see "Runtime entry points").

---

## Adding a new built-in tool

1. Add a `Tool(name=..., description=..., input_schema=..., handler=..., annotations=...)` to
   `BUILTIN_TOOLS` in `personas/sakthai/agent/tools.py`. `annotations` is built with
   `_annotations(...)` and is advertised to MCP clients in `tools/list`;
   `tests/test_mcp_server.py` fails if a built-in omits it. Then run
   `make sync-personas` to mirror it into the five persona copies —
   `tests/test_persona_package_parity.py` fails CI otherwise.
2. The tool automatically appears in both `sakthai run` (agent loop) and
   `sakthai mcp` (MCP server) — no other wiring needed.
3. Write a test in `tests/test_tools.py` using an injected `MemoryStore(":memory:")`.
4. If the tool touches the filesystem or network, sandbox it appropriately
   (follow the `read_file` / `run_command` patterns) and check whether
   `agent/guardrails.py` needs a matching rule.

---

## Docs

| File | Contents |
|------|---------|
| `docs/architecture.md` | Full layer diagram and SQLite schema |
| `docs/capabilities.md` | Feature list |
| `docs/plugins.md` | Skills and MCP extensibility |
| `docs/replication.md` | Multi-agent memory sync |
| `docs/runtimes.md` | CLI / agent loop / MCP server |
| `docs/workspace.md` | Dev environment setup |
| `docs/og_parity_audit.md` | Comparison with original SakThai |
| `docs/integrations.md` | Composio and cross-agent communication recipes |
| `docs/skill-naming.md` | The `Sak-` / `Sak<Name>-` naming convention |
| `docs/mcp-builtin-servers.md` | The four code-defined built-in MCP servers (genkit, google_dev_knowledge, figma, huggingface): per-persona loadouts, startup gates, and the `--builtins` inspection gap |
| `docs/mcp-support-matrix.md` | Which MCP features each of the four surfaces implements, and which absences are decisions |
| `docs/mcp-threat-model.md` | MCP architecture and attack flows, each with the control that closes it |
| `docs/mcp-registry.md` | Registry aggregators and subregistries; the `deleted`-status supply-chain check |
| `docs/mcp-roadmap.md` | What is next, and why `2026-07-28` is deferred |
| `docs/mcp-deprecations.md` | **Generated** from `mcp/lifecycle.py` — do not edit by hand |
| `docs/agent-diagnosis.md` | Standalone run checklist and runtime notes |
| `docs/SOUL.md` · `docs/USER.md` · `docs/OPERATING_CONTRACT.md` | Team identity · Beer's profile · agent operating rules |
| `docs/SECURITY.md` · `docs/security-hardening.md` · `docs/SECURITY_HARDENING_IMPLEMENTATION.md` | Security policy/architecture · audit findings and the prevention pattern + regression test for each · implementation notes |
| `docs/security_audit_2026-07-11.md` · `docs/security_audit_2026-07-12.md` | Point-in-time audit reports |
| `docs/test-coverage-audit-2026-08-{26,27,28,31}.md` | The coverage-debt series; the 31st is current |
| `docs/repo-audit-2026-08-08.md` | The cleanup that removed root `skills/` and `migrated-repos-archive/`, and left `assets/` untracked |
| `docs/superpowers/plans/` · `docs/superpowers/specs/` | Dated feature plans and design specs |
| `AGENTS.md` | Repo guidelines + the SakJules PR protocol |
