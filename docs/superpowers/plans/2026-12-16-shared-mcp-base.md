# Shared base `mcp.json` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One `personas/shared/config/mcp.json` holds the MCP servers common to all six personas; the loader merges it under each persona's own manifest, and personas can only add to it.

**Architecture:** `load_server_specs` gets one new lowest-precedence layer (just above built-ins) that reads the shared base when a persona is active. Persona `config/mcp.json` files drop the two duplicated entries. The persona-security test is taught to read the base so its HTTPS and reviewed-host checks still cover those servers, and a drift guard keeps the entries from coming back.

**Tech Stack:** Python 3.11/3.12, pytest, ruff, mypy strict, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-16-shared-mcp-base-design.md`

## Global Constraints

- Persona package lives at `personas/sakthai/`; after editing a `.py` there, run `make sync-personas` (parity tests fail CI otherwise).
- Never edit persona package copies by hand; `config/` is exempt from sync.
- Base applies **only when a persona is active** (`persona` argument or `SAKTHAI_PERSONA`, name in `PERSONA_NAMES`); non-persona runs are unchanged.
- Personas can only add: no opt-out syntax. Same-name entry in a higher layer still wins (existing merge-by-name).
- Coverage floor 98% with branch (`--cov-fail-under=98`); mypy strict; ruff line length 100.
- Mark the `PLAN.md` task `[/]` before any code, `[x] 2026-12-16` after verification. Edit only that line; re-read after.
- Never merge the PR (`AGENTS.md` rule 5). Open it as a draft, mirror `.github/pull_request_template.md`.

## Deviations from the spec (found while planning)

- **No `effective_persona_manifest` helper.** Only one reader needed it (the security test), which can read the base directly. YAGNI.
- **`scripts/diagnose_personas.py` is unchanged.** `configured_mcp_servers` lists only servers with a `command`; the base holds only URL servers.
- **`export_agent_repo.py` is unchanged.** It already copies the whole `personas/shared/` tree; the plan adds a test instead.
- The spec's open question is resolved: `connect_servers(persona=…)` and `load_server_specs(persona=…)` already receive the persona (`cli/agent.py`, `agent/coordinator.py`).

## Review Focus

1. Unknown persona name (or none) → no base servers; no crash.
2. Base file missing (stripped export) → loader silent, persona servers still load.
3. Base file malformed JSON → loader logs and continues; persona servers still load.
4. User's `~/.sakthai/mcp.json` entry of the same name overrides the base (user keeps control).
5. A persona file re-declaring a base server → it overrides at load, and the drift guard fails the suite so the duplicate cannot return.

---

### Task 1: Loader layer for the shared base

**Files:**
- Modify: `personas/sakthai/config.py`, `personas/sakthai/mcp/servers.py`
- Test: `tests/test_mcp_servers.py`
- Modify: `PLAN.md` (one line)

**Interfaces:**
- Produces: `config.shared_mcp_config_path() -> Path` returning `PERSONAS_DIR / "shared" / "config" / "mcp.json"`; imported into `mcp/servers.py` by name so tests can monkeypatch `sakthai.mcp.servers.shared_mcp_config_path`.
- Produces: `load_server_specs` includes base servers when `persona or os.environ.get("SAKTHAI_PERSONA")` is in `PERSONA_NAMES`.

- [ ] **Step 1: Mark the task in progress.** In `PLAN.md`, add under "Open & Uncompleted Tasks" a line `- [/] **Shared base mcp.json for personas** — ([plan](./docs/superpowers/plans/2026-12-16-shared-mcp-base.md))`. Re-read the file around it to confirm nothing else moved.
- [ ] **Step 2: Write failing tests** in `tests/test_mcp_servers.py`, using the existing `_write_manifest(path, name, command)` helper and `sakthai_home` fixture. Each monkeypatches `sakthai.mcp.servers.shared_mcp_config_path` to a tmp file:
  - `test_shared_base_loads_for_persona`: `load_server_specs(persona="sakthai")` contains `base-srv`.
  - `test_shared_base_loads_for_env_persona`: `SAKTHAI_PERSONA=saksee`, no argument → contains `base-srv`.
  - `test_shared_base_skipped_without_persona` and `..._for_unknown_persona` (`persona="nope"`): `base-srv` absent.
  - `test_persona_override_adds_and_overrides_base`: `SAKTHAI_MCP_CONFIG` file defines `own-srv` and a `base-srv` with a different command → result has both names and `base-srv.command` is the override.
  - `test_home_config_overrides_shared_base`: `sakthai_home / "mcp.json"` redefines `base-srv` → its command wins.
  - `test_shared_base_missing_is_silent`: path points at a nonexistent file; persona override servers still load.
  - `test_shared_base_malformed_is_skipped`: base file contains `{not json`; persona override servers still load, no exception.
- [ ] **Step 3: Run** `uv run pytest tests/test_mcp_servers.py -k shared_base -v`. Expected: FAIL (`shared_mcp_config_path` not importable / base not loaded).
- [ ] **Step 4: Implement** `shared_mcp_config_path() -> Path` in `config.py` (next to `persona_mcp_config_path`), then in `load_server_specs` add a layer after step 0 (built-ins) and before step 1 (gemini extensions): resolve `active_persona`, and if it is in `PERSONA_NAMES` and the path `is_file()`, load it with `_load_manifest`. Reuse the `active_persona` computation already used by step 2b rather than duplicating it. Update the docstring's precedence list and its "persona's mcp.json wins over the shared config" sentence to mention the new layer.
- [ ] **Step 5: Run** the same pytest command, then the whole file `uv run pytest tests/test_mcp_servers.py`. Expected: PASS (existing exact-set assertions unaffected because they pass no persona).
- [ ] **Step 6: Sync and commit.**
  ```bash
  make sync-personas
  uv run ruff check personas/sakthai tests && uv run ruff format --check personas/sakthai tests && uv run mypy personas/sakthai
  git add PLAN.md personas tests/test_mcp_servers.py
  git commit -m "feat(mcp): load shared base manifest under persona manifests"
  ```

### Task 2: Move the common servers into the base

**Files:**
- Create: `personas/shared/config/mcp.json`
- Modify: `personas/{sakking,sakthai,saksee,saksit,sakjules,saktan}/config/mcp.json`
- Test: `tests/test_persona_security_config.py`

**Interfaces:**
- Consumes: `config.shared_mcp_config_path()` from Task 1.
- Produces: base file with `mcpServers` keys exactly `microsoft-learn` and `gemini-api-docs`.

- [ ] **Step 1: Write failing tests** in `tests/test_persona_security_config.py`:
  - Change `_mcp_servers(persona)` to also append `(f"shared mcp.json:{name}", spec)` for every entry in the base file, so the existing HTTPS, reviewed-host and pinned-`npx` tests cover the base. Read it with `json.loads(config.shared_mcp_config_path().read_text(encoding="utf-8"))["mcpServers"]`.
  - `test_shared_mcp_base_declares_the_common_servers`: set of base server names `== {"microsoft-learn", "gemini-api-docs"}`.
  - `test_persona_manifests_do_not_repeat_shared_servers` (parametrized over `PERSONA_NAMES`): the persona file's `mcpServers` names are disjoint from the base's. Failure message names the persona and server.
- [ ] **Step 2: Run** `uv run pytest tests/test_persona_security_config.py -v`. Expected: FAIL (base file missing).
- [ ] **Step 3: Create the base file** with a `_comment` (what it is, "personas add to it, never remove") and the two entries copied **verbatim** from `personas/sakthai/config/mcp.json`: `microsoft-learn` (`url` `https://learn.microsoft.com/api/mcp`, tools `microsoft_docs_search`, `microsoft_code_sample_search`, `microsoft_docs_fetch`) and `gemini-api-docs` (`url` `https://gemini-api-docs-mcp.dev`, tools `gemini_search_docs`, `gemini_get_doc`). Keep the `type`/`transport` keys exactly as in the persona files.
- [ ] **Step 4: Remove those two entries** from all six persona `config/mcp.json` files. Each keeps its other servers and `_comment`; update each `_comment` to say shared servers come from `personas/shared/config/mcp.json`.
- [ ] **Step 5: Run** `uv run pytest tests/test_persona_security_config.py tests/test_persona_structure_parity.py tests/test_mcp_servers.py tests/test_diagnose_personas.py -v`. Expected: PASS.
- [ ] **Step 6: Prove no persona lost a server.** Run `uv run python -c "from sakthai.mcp.servers import load_server_specs as l; [print(p, sorted(s.name for s in l(persona=p))) for p in ('sakking','sakthai','saksee','saksit','sakjules','saktan')]"` with `SAKTHAI_MCP_CONFIG` unset, and again per persona with `SAKTHAI_MCP_CONFIG=personas/<p>/config/mcp.json`. Expected: with the override set, each persona's list contains `microsoft-learn` and `gemini-api-docs` plus its own extras (compare against `git show HEAD~1:personas/<p>/config/mcp.json`).
- [ ] **Step 7: Commit** (`git add personas/shared/config personas/*/config/mcp.json tests/test_persona_security_config.py`; message `refactor(mcp): move common persona servers to shared base`).

### Task 3: Export test, docs, final gates

**Files:**
- Test: `tests/test_export_agent_repo.py`
- Modify: `docs/mcp-roadmap.md`, `docs/superpowers/specs/2026-12-16-shared-mcp-base-design.md`, `CLAUDE.md`, `PLAN.md` (one line)

- [ ] **Step 1: Write the test** `test_export_includes_shared_mcp_base` in `tests/test_export_agent_repo.py`, following `test_export_creates_persona_specific_repo`: add `personas/shared/config/mcp.json` to the `source_tree` fixture content (or write it in the test), export, assert `out / "personas" / "shared" / "config" / "mcp.json"` exists. Expected: PASS without script changes (the script already copies `personas/shared/`); if it fails, fix `export_agent_repo.py` minimally.
- [ ] **Step 2: Docs.** Move roadmap item 1 to "Shipped" in `docs/mcp-roadmap.md` and correct "three" to "two"; update the spec's Design section with the three deviations above; in `CLAUDE.md` extend the `servers.py` bullet under "Outbound" to mention the shared base layer. If `docs/mcp-support-matrix.md` lists manifest sources, add the layer; otherwise leave it. Run `make docs-lint`.
- [ ] **Step 3: Full gates.**
  ```bash
  make sync-personas && python3 scripts/sync_personas.py --check
  uv run ruff check personas/sakthai tests && uv run ruff format --check personas/sakthai tests
  uv run mypy personas/sakthai && uv run bandit -c pyproject.toml -r personas/sakthai
  uv run pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-fail-under=98
  ```
  Expected: all green; coverage ≥ 98.
- [ ] **Step 4: Mark done.** In `PLAN.md` change only the `[/]` line to `[x] 2026-12-16`; re-read to verify.
- [ ] **Step 5: Commit, push, open a draft PR** on `claude/admiring-mendel-q51yhx` mirroring `.github/pull_request_template.md`. Do not merge.
