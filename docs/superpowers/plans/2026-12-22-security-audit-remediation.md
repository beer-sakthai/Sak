# Security Audit Remediation Plan (2026-12-22)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Close the High and Medium findings of the 2026-12-22 audit of `44cb0c5` that can be fixed in code.

**Spec:** the finding text under each task. No separate spec file exists.

## Global Constraints

- Package is `personas/sakthai/`; run `make sync-personas` after editing it, never hand-edit copies.
- Test first, watch it fail. Coverage floor 98% with branch; mypy strict; ruff line length 100.
- Every new gate fails closed and names the setting that opens it.
- Never merge the PR (`AGENTS.md` rule 5).

## Task 1: Gateway (SEC-02, SEC-03, SEC-05, QUAL-02)

- [x] `/v1/tools/execute` refuses `requires_confirmation` tools unless `SAKTHAI_MCP_HTTP_WRITE_ALLOW` is on.
- [x] Team run/stream ignore a request's `gateway_url` (SSRF, and the env gateway token was sent to it).
- [x] `delegate_to_persona`, `decompose_and_dispatch`, `resolve_family_conflict`, `vacuum_family_databases` require confirmation.
- [x] `request_timeout` bounds socket reads; `rate_limit_per_minute` bounds authenticated POSTs (429).

Run: `uv run pytest tests/test_security_audit_gateway.py tests/test_gateway_router.py`. Expected: pass.

## Task 2: Agent loop and egress (SEC-04)

- [x] `read_url_content` / `web_fetch_resilient` reach only hosts in `SAKTHAI_EGRESS_ALLOW` (`*` allows any).
- [x] Unattended runs refuse confirm-required tools without `SAKTHAI_WRITE_ALLOW`, except those with their own opt-in (mail, shell, Telegram, calendar) or a bounded delegate.
- [x] Tool output cannot forge the untrusted-data markers.

Run: `uv run pytest tests/test_security_audit_agent.py tests/test_agent_loop.py`. Expected: pass.

## Task 3: Telegram logging and social approval (SEC-06, SEC-10)

- [x] `httpx` request URLs (they hold the bot token) stay out of the logs.
- [x] The approval token binds draft, content, channels and an expiry.

Run: `uv run pytest tests/test_security_audit_telegram.py tests/test_saksit_webhook_dispatcher.py`. Expected: pass.

## Task 4: Delegation (QUAL-01)

- [x] A failing delegate run is never repeated; the `SAKTHAI_MCP_CONFIG` override is hidden under a lock.

Run: `uv run pytest tests/test_agent_coordinator.py tests/test_cov100b_coordinator_hf_verify.py`. Expected: pass.

## Task 5: A2A bus and n8n webhook (SEC-07, SEC-01)

- [x] The bus needs `A2A_BUS_TOKEN` and a JSON content type, and sends no CORS header.
- [x] The n8n export verifies `X-Hub-Signature-256` and accepts only this repository.

Run: `uv run pytest tests/test_security_audit_integrations.py tests/test_operational_scripts.py`. Expected: pass.

## Task 6: Services (SEC-08, SEC-09)

- [x] teams-copilot-mcp: `execute_raw` is GET-only unless `TEAMS_MCP_RAW_WRITE=1`; path params are percent-encoded.
- [x] sak-mcp-gateway: tokens must be issued by the configured tenant; a multi-tenant alias is refused.

Run: each service's `uv run pytest`. Expected: pass.

## Task 7: CI and VM unit (SEC-11, SEC-13)

- [x] `/update` needs an OWNER, MEMBER or COLLABORATOR comment.
- [x] The Telegram unit runs the smoke-tested `:stable` image with shell access off.

Run: `uv run pytest tests/test_comment_router.py tests/test_security_audit_integrations.py`. Expected: pass.

## Task 8: Dashboard memory edit (SEC-12)

- [x] A gateway refusal is returned, not bypassed. (The SQLite fallback is a no-op mock, so it needs no guard.)

Run: `npm test` in `apps/sak_agent_dashboard`. Expected: pass.

## Final checks

- [x] Docs: `CLAUDE.md`, `docs/security-hardening.md`.
- [x] Full suite with `--cov-fail-under=98`, ruff, mypy, bandit, dashboard lint. Expected: all pass.

## Out of scope

Token rotation, log purging, IAM and Graph grants (operator actions); the Low findings; replay of an unexpired approval token (needs a store).
