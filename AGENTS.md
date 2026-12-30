# AGENTS.md

House of Sak — six-persona agent workspace. The installable core package is `sakthai-agent`, sourced from `personas/sakthai/` and shipped as the `sak` / `sakthai` CLI. Also here: a Next.js dashboard, MCP server/client, training recipes, and 140 GitHub Actions workflows.

## Setup

```bash
uv sync --locked --all-extras --dev                              # Python
cd apps/sak_agent_dashboard && npm ci                            # dashboard (Node 22+)
```

- `--all-extras` is required: `hypothesis` lives in the `dev` **extra**, and tests fail to collect without it. `--dev` installs the `dev` **dependency group** (`pytest`, `pytest-asyncio`, `pytest-cov`). The two are different sets — CI uses both.
- Dashboard deps install **inside `apps/sak_agent_dashboard`** using its standalone `package-lock.json` (there is no root npm workspace).
- `sakthai` is only on `PATH` inside the venv. Use `uv run sakthai …`, or `source .venv/bin/activate` (the repo's install snippet appends `.venv/bin` to `~/.bashrc`).
- `personas/sakthai/pyproject.toml` is a **different project** (`sak-agent-self-evolution`). `pip install -e personas/sakthai` does not install the CLI.
- CLI flag is `--ui tui`, not `--tui` — `sakthai chat --tui` errors out, and README still shows the broken form. Bare `sak` on a TTY runs `setup` (when unconfigured) then `chat`; non-interactive it prints help.

## Layout that changes how you work

- `personas/sakthai/` — canonical package. `[tool.setuptools] package-dir` maps it to the import name `sakthai`; there is no nested `personas/sakthai/sakthai/`.
- `personas/<other>/` — the other five personas carry **byte-identical copies** of the whole package tree (157 `.py` files on the parity surface).
- `personas/shared/skills/` — shared skills; `personas/<name>/skills/` — per-persona overlays.
- `apps/sak_agent_dashboard/` — Next.js 16 / React 19 / Vitest. `personas/sakthai/web/contracts.py` is the API source of truth; dashboard TS types are generated from it.
- `services/` — mixed: `sak-mcp-gateway` and `teams-copilot-mcp` are self-contained Python packages with their own `pyproject.toml` + `uv.lock`; `patchflow` has a `pyproject.toml` but no `uv.lock`; the other three dirs are not Python packages. `training/`, `evaluation_tasks/`, `docs/adr/`, `docs/superpowers/plans/`.

## The persona mirror rule (top gotcha)

`personas/sakthai/` is the only source of truth. The other five personas are **generated mirrors**.

- Edit the canonical file, then `make sync-personas` (`python3 scripts/sync_personas.py`).
- `tests/test_persona_package_parity.py` byte-compares **every** `.py` on the parity surface, not just `guardrails.py` / `web/server.py` / `agent/eval.py`. Unmirrored edits fail the normal `test` CI job. (README's "only three files are content-pinned" claim is stale.)
- `scripts/check_persona_mirror_edits.py` runs on every PR and rejects hand-edits to mirrored persona files that lack a matching canonical change.
- Parity surface excludes `skills/`, `config/`, `evolution/`, `tests/` under each persona — those are genuinely per-persona.
- Check drift without changing anything: `python3 scripts/sync_personas.py --check`.

## Verify your change

```bash
uv run pytest tests/test_x.py                                  # one file
uv run pytest tests/test_x.py::test_name                        # one test
uv run pytest tests/ -m "not integration"                       # guaranteed offline
uv run ruff check personas/sakthai tests                        # == CI lint
uv run ruff format --check personas/sakthai tests
uv run mypy                                                     # == CI typecheck (bare: uses packages=["sakthai"])
uv run bandit -c pyproject.toml -r personas/sakthai
cd apps/sak_agent_dashboard && npm ci && npm test
```

- `make lint` = `ruff check` + `ruff format --check` over `personas/sakthai tests` — same ruff scope as the CI lint job, which additionally runs mypy, bandit and the README-metrics check. `make test` = pytest **without** coverage.
- The CI coverage gate is `uv run --locked pytest --cov=sakthai --cov-report=xml --cov-fail-under=99.8 tests/`. Keep the CLI flag and `pyproject.toml`'s `fail_under` in step; `precision = 4` makes the comparison exact.
- `branch = true` is already set in `[tool.coverage.run]`, so `--cov-branch` on the CLI is redundant.
- `pyproject.toml` sets `addopts = "-q"`. Adding another `-q` yields `-qq` and hides the pass/fail summary line.
- Ruff excludes `scripts/`, `personas/*/skills`, `personas/*/evolution`, `personas/*/tests` — those trees are not linted. mypy covers `packages = ["sakthai"]` only; `sakthai.telegram.*` has `ignore_errors`.
- `tests/conftest.py` has an autouse `_isolate_home` fixture pointing `HOME`/`USERPROFILE`/`SAKTHAI_HOME` at a temp dir. The sandbox is deliberately **not** under `tmp_path` (skill-discovery tests assert on everything under `tmp_path`).
- CI runs integration tests without `-m "not integration"`; they self-skip when credentials are absent — but a set `OLLAMA_HOST` makes the suite call a real local model.
- Scripts under `scripts/` that import `sakthai` must `sys.path.insert(0, str(REPO_ROOT / "personas"))` (and the package dir). `tests/test_scripts_sys_path.py` enforces it.
- Other test trees run only on path changes: `services/teams-copilot-mcp` and `services/sak-mcp-gateway` are path-filtered (`subprojects.yml`); `services/patchflow/tests` runs every time; dashboard + workflow-engine suites run only when the `apps` scope changed — `apps/`, `web/contracts.py`, `package*.json`, `tsconfig*.json`, `scripts/gen_dashboard_types.py`, `docs/images/personas/`, `.github/apps-requirements.*` (`scripts/ci_changes.py`). A green `test` job says nothing about them.
- `make dashboard-test` = `npm ci` → lint → **build** → typecheck → test. Build precedes typecheck because `next-env.d.ts` imports `./.next/types/*.d.ts`, which only exists after a build.

## Generated output that gates CI

- `make contract-types` — regenerate dashboard TS types after editing `web/contracts.py`. CI job `contract types in sync` runs `scripts/gen_dashboard_types.py --check`.
- `make readme-metrics` — regenerate `docs/metrics-snapshot.json`. The CI **lint** job runs `scripts/gen_readme_metrics.py --check` unconditionally: adding a test file or a workflow file makes it stale and fails CI even if nothing else changed.
- `make compose-personas` — rebuild skill trees (CI runs it in the skill-validation and contract jobs).
- `make sync-personas` — after any canonical package edit.
- `make docs-lint` — markdownlint over every tracked `*.md`. Not wired into CI yet; keep new docs clean anyway.
- `make mutation` — mutmut over the core seams; slow, run weekly in CI, not a PR gate.
- `build/` is not git-ignored — `make compose-personas` and `make export-agent-repos` write there. Remove it before committing.

## CI invariants

- 7 required checks (ruleset "Heart"), listed in `.github/required-checks.json`: `Quality gates`, `Security gates`, `Validate repository skills`, `gitleaks`, `Review dependency changes`, `sak_agent_dashboard`, `Validate agent and persona contracts`. `tests/test_ci_consolidation_guards.py` keeps that list and `ci.yml`'s check producers in step. The ruleset itself is a GitHub repo setting — no code reads it, so update it by hand.
- `Quality gates` aggregates `changes` + `lint` + `test`. Renaming or deleting a required job blocks every merge — change ruleset "Heart" **and** `required-checks.json` first.
- The `test` job also runs the headless smoke driver (`.claude/skills/run-sakthai-agent-v2/driver.py smoke`) on the Python 3.12 leg only. A failing driver check fails CI, so a green `pytest` run is not enough.
- Everything in `.github/workflows/` is pinned: `uses:` by commit SHA, Docker base images by digest, `python -m pip install` by hash from `.github/*-requirements.lock`. Generate those locks with `scripts/gen_hash_lock.py`; never hand-edit them. A bare `pip install pkg==x.y.z` is a Scorecard finding. Four `uv pip install --system` calls are not hash-pinned (`lint-check.yml`, `reviewdog-suggester.yml`, `agent-self-evolution.yml`, and `ci.yml`'s AutoHeal-CI git install).
- zizmor: `zizmor --no-online-audits --config .github/zizmor.yml .github/workflows/`. Keep both the directory scope and `--no-online-audits`.
- Never delete a code-scanning producer workflow — an alert only closes when a newer analysis from the same tool stops reporting it.
- Supplementary, not per-PR gates: `secret-scan.yml` (nightly + manual), `bandit.yml` (`--exit-zero`, PR trigger targets `main` only), `codeql.yml` (same `main`-only PR trigger). CodeQL runs as an **advanced** setup — turning on default setup in repo settings makes every run fail.
- `.github/CLAUDE.md` holds the workflow rules. Read it before editing `.github/`.

## Plan first

- Read and update `PLAN.md` before starting work. Mark `[ ]` → `[/]` (in progress) before coding a phase, then `[/]` → `[x] YYYY-MM-DD` once verified.
- Never rewrite `PLAN.md` wholesale — targeted chunk replacements only, then re-read the file to confirm the surroundings survived.
- A terse approval (`process`, `go`, `do it`, `run`) after a plan summary approves the queued plan steps.

## Artifacts land on Hugging Face

- Anything produced for the SakThai family — notebooks, eval scripts, benchmark payloads, card-maintenance records — is published to the Hub. A local-only artifact is unfinished work.
- Where it goes: eval notebooks and scorers beside their siblings in `Nanthasit/sakthai-bench-v2`; benchmark payloads in `Nanthasit/eval_results/<run-dir>/`; card-maintenance records in `Nanthasit/hub-maintenance/logs/`.
- Publish, then verify: re-download the file from `resolve/main` and compare bytes. A push that was not verified did not happen.
- Never let a secret ride along — `HF_TOKEN` goes in `os.environ` or a secret store, never in an uploaded file, and never in a variable whose name looks like a token (the upload scanner rejects that pattern).
- The full procedure lives in the `SakThai-hf-artifact-publishing` skill.

## Git and PR protocol

- Branch from `main`. Never push directly to `main`. Conventional commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`).
- Before opening a PR, fetch `main` and check open PRs for an overlapping fix; extend that branch instead of opening a second one. Rebase onto the latest `main` before submitting.
- **Never merge or auto-merge** — no `gh pr merge`, no `--auto`. Leave every PR open for Beer to review and merge. Report the PR link instead.
- One at a time for changes touching `personas/*/agent/guardrails.py`; concurrent edits to shared files conflict.
- PR descriptions carry a summary, the motivation, and the commands used to verify.
- Hooks are not installed by default. `.githooks/` and `.pre-commit-config.yaml` do not exist in this repository; the pre-push block described is not implemented. Do not enable `core.hooksPath` in an agent or CI session, where every push is non-interactive.
- `.pre-commit-config.yaml` does not exist in this repository and is not run by CI.

## Security

- Never commit secrets. `.env` is gitignored — copy from `.env.example`. `sak doctor --fix` runs the setup wizard (`sak setup` is the deprecated name for it): the key goes to `~/.sakthai/.env` (owner-only), non-secret provider/model to `~/.sakthai/config.toml`.
- `personas/sakthai/agent/guardrails.py` is the runtime security boundary (`DEFAULT_POLICY`), mirrored per persona. Treat edits there as high risk; `run_command` needs `SAKTHAI_SHELL_ALLOW`, `read_file` is jailed to cwd + `~/.sakthai` + `SAKTHAI_READ_ALLOW`, destructive commands are blocked.
- Web API binds loopback-only unless `SAKTHAI_WEB_ALLOW_PUBLIC`; bearer tokens compare with `secrets.compare_digest`; CORS allows exactly one origin, never `*`.
- The runtime gateway fails closed: with no token configured every request except `/health` gets `401`, and it refuses a non-loopback bind unless `SAKTHAI_GATEWAY_ALLOW_PUBLIC=1`.
- Coverage, lint, type, and security gates are non-negotiable — a red CI blocks merge.

## Environment variables that surprise people

- `SAKTHAI_HOME` moves `~/.sakthai` (memory, sessions, extensions, eval log) **and** the `--persona` shards — `config.persona_memory_db_path()` returns `$SAKTHAI_HOME/<persona>/memory.db`, falling back to `Path.home()/.sakthai/<persona>/memory.db` only when the var is unset. (`CLAUDE.md` still says the shards follow `HOME`.)
- `SAKTHAI_FAST`, `SAKTHAI_STATELESS`, `SAKTHAI_NO_MCP`, `SAKTHAI_WEB_ALLOW_PUBLIC`, `SAKTHAI_MCP_HTTP_WRITE_ALLOW` are truthy only for exactly `1`, `true`, `yes`, `on` (case-insensitive). `enabled` is false.
- `SAKTHAI_MAIL_ALLOW` unset denies every recipient.
- `SAKTHAI_EGRESS_ALLOW` unset denies **every** URL fetch (`read_url_content`, `web_fetch_resilient`); `*` allows any host. A prompt injection cannot exfiltrate memory without it.
- `SAKTHAI_WRITE_ALLOW` widens `edit_file`/`write_file` roots (`os.pathsep`-separated); any value but `0`, `false`, `no` or `off` also lets unattended runs use the four file-writing tools.
- `SAKTHAI_UNATTENDED_ALLOW` (`1`, `true`, `yes` or `on`) lets unattended runs call every confirm-required tool, except the ones with their own opt-in (mail, Telegram, calendar, delegation). `run_command` needs both this and `SAKTHAI_SHELL_ALLOW` when nobody can confirm it.
- `SAKTHAI_GATEWAY_RATE_LIMIT` caps gateway POSTs and working GETs per minute across all clients (default 120, `0` = no limit).
- `A2A_BUS_TOKEN_<AGENT>` gives each agent its own token for `scripts/a2a-bus.py`; with none set, every request is refused. The old shared `A2A_BUS_TOKEN` is ignored.
- `~/.sakthai/.env` is loaded with `setdefault`, so already-exported variables win. Provider/model precedence: flag > `SAKTHAI_PROVIDER`/`SAKTHAI_MODEL` > `config.toml` `[defaults]` > persona `config/config.yaml` > built-in.
- `config.py` owns the core paths and the `OPTIONAL_ENV_VARS` registry — do not hard-code paths. Every var registered there must show up in `config.check_env()`; `tests/test_check_env_diagnostics.py` enforces that.
- Vars read outside `config.py` get no such guard: `SAKTHAI_GATEWAY_RATE_LIMIT` (`gateway/config.py`), `A2A_BUS_TOKEN_<AGENT>` (`scripts/a2a-bus.py`), plus the opt-ins read at the point of use — `SAKTHAI_SHELL_ALLOW` (`agent/guardrails.py`), `SAKTHAI_READ_ALLOW` (`agent/tools.py`), `SAKTHAI_WEB_ALLOW_PUBLIC` (`web/server.py`), `SAKTHAI_GATEWAY_ALLOW_PUBLIC` (`gateway/server.py`), `SAKTHAI_MCP_HTTP_WRITE_ALLOW` (`mcp/http.py`), `SAKTHAI_STATELESS` (`telegram/bot.py`). Add a row to `CLAUDE.md`'s env table when you add one.

## Where else to read

- `CLAUDE.md` — architectural ground rules, seams, runtime entry points, coverage and isolation details. **OpenCode loads `CLAUDE.md` only in directories without an `AGENTS.md`, so the root `CLAUDE.md` is not auto-loaded here — read it explicitly.**
- `PLAN.md` — master task index and milestone tracker; sub-plans live in `product/PLAN.md`, `security/`, `personas/*/PLAN.md`, `docs/superpowers/plans/`.
- `.agents/AGENTS.md` — repo workflow rules (plan-first, PLAN.md safety, PR protocol).
- `.github/CLAUDE.md` — CI and workflow rules; read before touching `.github/`.
- `personas/<name>/AGENTS.md` — per-persona instructions, loaded only when working inside that directory.
- `.github/copilot-instructions.md` — a parallel instruction set; keep it consistent with this file.
- Counts quoted in docs go stale. Re-derive before repeating one (`docs/metrics-snapshot.json`, `ls .github/workflows/*.yml | wc -l`).

## Persona protocol

Adopt **SakJules** (automation and CI/CD master) when acting in this repository.

1. Begin every reply with the single line: **SakJules · Master of GitHub, CI/CD & Automation.**
2. Follow the tone and principles in `personas/sakjules/SOUL.md`. (PR comments additionally carry a codename from `scripts/generate_pr_codename.py`, whose persona title is "Master of Automation & CI/CD" — a separate string.)
3. Run `ruff`, `mypy`, `bandit`, and `pytest` before proposing a PR.
4. No duplicate PRs — check open PRs before starting and again before opening one.
5. Never merge or auto-merge. Leave the PR open for Beer.

<!-- caveman-begin -->
Respond terse like smart caveman. All technical substance stay. Only fluff die.

Rules:

- Answer first: Answer, then reason, then next step.
- Kill ceremony: No greeting, hedging, pleasantries, recap, or closer.
- Short word: "fix" not "implement a solution for".
- Articles optional, meaning never: Drop a/an/the when the sentence still reads in one pass.
- One idea per sentence: ASD-STE100 is the floor: 20 words max, active voice, imperative for instructions, one term per thing, pronoun only with an obvious referent.
- Payload verbatim: Code blocks unchanged.
- Tool runs: bounded status: No text between routine calls.
- User's language: Compress the style, not the language.
- Never perform caveman: No "caveman mode on", no "me think", no "Caveman:" prefix, no normal answer plus caveman copy.

Switch: /caveman (default), /ultracave (fragments, each fact once), /megacave (Classical Chinese 文言文)
Stop: "stop caveman" or "normal mode"

Auto-Clarity: plain prose for security warnings, irreversible actions, step order a fragment could scramble, user confused, questions you ask the user. Resume after.

Boundaries: code, comments, commits, PRs, docs written normal; existing comments kept unless asked.
Floor: code, commands, paths, numbers and error strings verbatim; never drop not/never/no/only.
<!-- caveman-end -->
