# Shared base `mcp.json` for persona MCP manifests

Status: approved and implemented. Roadmap item 1 in `docs/mcp-roadmap.md`.

## Intent

Two remote docs servers, `microsoft-learn` and `gemini-api-docs`, are copied
byte-for-byte into all six `personas/<name>/config/mcp.json` files. Six copies
of one fact is six places to forget. Move them into one shared file that every
persona inherits, so a persona's own file lists only what is specific to it.

(The roadmap says "three" servers; only two are common to all six.
`huggingface` is SakThai-only, `microsoft365` is in three personas.)

## Goals

- One `personas/shared/config/mcp.json` holds the baseline servers.
- Every persona gets the baseline automatically; personas can only **add**.
- A persona file defining a server of the same name still wins (the existing
  merge-by-name rule), but nothing removes a baseline server.
- Drift cannot return: a test fails if a baseline entry reappears in a persona
  file.
- Existing safety checks (pinned `npx`, no dangerous pre-approved commands,
  tool allowlists) cover the baseline as they cover persona files today.

## Non-goals

- No opt-out or "remove this shared server" syntax.
- No change to the merge rule, precedence of `~/.sakthai/mcp.json`, extensions,
  or `SAKTHAI_MCP_CONFIG`.
- Not moving `microsoft365`, `playwright` or other servers that only some
  personas use.
- Roadmap items 2 (outbound resources/prompts) and 3 (OAuth) are separate.

## Anti-goals

- A persona silently losing a server it has today.
- A standalone exported persona repo that loads fewer servers than the
  in-repo persona.
- Safety tests going quiet because they no longer see the baseline entries.

## Constraints

- A persona's `config/mcp.json` is loaded only through `SAKTHAI_MCP_CONFIG`
  (highest precedence), not by name, in `mcp/servers.py:load_server_specs`.
- `scripts/sync_personas.py` skips `config/`, so the base file needs no sync.
  The loader change in `personas/sakthai/` does: run `make sync-personas`.
- Coverage floor 98% with branches; mypy strict; parity tests.
- `PLAN.md` entry marked in progress before any code.

## Approaches considered

- **A. Merge at load time (chosen).** New loader layer plus one helper for the
  effective manifest; readers use the helper. Real inheritance; touches loader,
  three readers, export script.
- **B. Generate the copies.** A script writes the shared entries into each
  persona file, checked in CI. Runtime unchanged but six copies remain on disk.
- **C. Guard only.** A test asserts the common entries are identical. Smallest,
  but duplication stays.

Beer chose A.

## Design

**Files**

- `personas/shared/config/mcp.json`: new, `mcpServers` with the two baseline
  entries copied verbatim from the current persona files.
- `config.py`: `shared_mcp_config_path()` returning
  `PERSONAS_DIR / "shared" / "config" / "mcp.json"`.
- `mcp/servers.py`: `load_server_specs` gains a layer for the shared base,
  placed just above built-ins and below gemini and sakthai extensions, so
  `~/.sakthai/mcp.json`, extensions and the persona file all override it by
  name. The layer applies only when a persona is active (the `persona`
  argument or `SAKTHAI_PERSONA`), so plain non-persona runs are unchanged.
- A helper `effective_persona_manifest(persona)` returns the base servers
  merged under the persona's own file. Used by the checks below.
- Persona files: remove `microsoft-learn` and `gemini-api-docs` from all six.
  Each keeps its other servers and its `_comment`.

**Readers moved to the helper**

- `tests/test_persona_security_config.py` (reads each persona file directly).
- `scripts/diagnose_personas.py` (lists a persona's stdio servers).
- `agent/eval.py` and `cycle/ops_daemon.py` only check that a valid persona
  file exists; they need no change, and the file must keep existing.

**Export**

- `scripts/export_agent_repo.py` copies `personas/shared/config/mcp.json` into
  the standalone snapshot next to `personas/shared/skills/`.

**Docs**

- Move item 1 to "Shipped" in `docs/mcp-roadmap.md`; correct "three" to "two".
- Note the new layer in the `load_server_specs` docstring and, if listed,
  `docs/mcp-support-matrix.md`.

## Tests

- Base servers load for a persona; none load with no persona.
- A persona file entry of the same name overrides the base.
- A persona adds a server without losing the baseline.
- `~/.sakthai/mcp.json` entry of the same name overrides the base.
- The base file passes the same checks as persona files (pinned, allowlist,
  `MCPServerValidator`).
- No baseline server name appears in any persona's own file (drift guard).
- Export snapshot contains the base file.
- Parity tests and `sync_personas.py --check` stay green.

## Left to the builder

- Confirm how `--persona` reaches `load_server_specs` (argument vs
  `SAKTHAI_PERSONA`), and apply the base in the same cases.
- Exact shape of `effective_persona_manifest` and where it lives.
- Whether the support matrix mentions persona manifests at all.

## Changes found while planning

- No `effective_persona_manifest` helper: only the security test needed the
  merged view, and it reads the base file directly.
- `scripts/diagnose_personas.py` is unchanged: it lists only servers with a
  `command`, and the base holds only URL servers.
- `scripts/export_agent_repo.py` is unchanged: it already copies all of
  `personas/shared/`. A test now pins that.
- The open question is settled: `connect_servers(persona=...)` and
  `load_server_specs(persona=...)` already receive the persona.
- The base loads only when a persona is *named* (`--persona <name>` or
  `SAKTHAI_PERSONA`). Pointing `SAKTHAI_MCP_CONFIG` at a persona file without
  naming the persona no longer yields the two shared docs servers; the persona
  files' `_comment` fields say so. Chosen over inferring the persona from the
  manifest path, which would add a heuristic to the loader.
- `mcp registry check --persona X` now passes the persona to the loader, so a
  withdrawn base server still fails the check.
- Delegated personas (`agent/coordinator.py`) now receive the base servers,
  though not their own `config/mcp.json`, which they did not load before either.
