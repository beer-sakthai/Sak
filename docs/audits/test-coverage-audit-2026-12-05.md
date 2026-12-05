# Test coverage audit — 2026-12-05

Seventh in the series, after [`2026-12-04`](./test-coverage-audit-2026-12-04.md).
Measured on `main` at `b33def1`, before any change in this round:

```bash
uv sync --all-extras
uv run pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-report=json
```

Python 3.12.3, 279 test files, 5,044 passed / 3 skipped / 6 deselected,
**97.1055% branch coverage**: 361 missing statements and 341 partial branches
out of 19,228 statements and 6,338 branches. 25,566 units, 24,826 covered,
24,544 needed for 96%: **headroom 282 units**.

| Measure | 4 Dec, before | 4 Dec, after | **5 Dec** |
|---|---:|---:|---:|
| Branch coverage | 96.156% | 97.285% | **97.106%** |
| Statements + branches | 25,232 | — | **25,566** |
| Uncovered statements | 485 | 331 | **361** |
| Partial branches | 429 | 322 | **341** |
| Test files | 266 | — | **279** |

The package gained 334 units since `10c8313`, and the percentage slipped
0.18pp from the close of the last round. The headroom (282 units) is still
seven times what it was on 4 Dec, so this round spends no effort on the number.

The last round asked which covered lines are unverified. This one asks what the
suite lets through that a line count cannot show: a hang, a call site nobody
pins, and the code that sits outside the package.

---

## 0. Standing findings from 4 Dec

| Finding (4 Dec §) | Status |
|---|---|
| §1 mutants A, B, D survived | **Fixed in that round.** |
| §2 security opt-in flags treat any value as "on" | **Fixed** in that round's follow-up. |
| §4 two shadowed guardrail blocks | **Open.** Still zero executions: container `cp` (`guardrails.py:1260`) and the `find -exec` target check (`1531-1548`). |
| §5 no test checks that a new Telegram handler calls `_is_authorized` | **Open.** |
| §6 property tests for `validate_git_url`, `redact_secrets`, `origin_is_allowed`, `telegram_allowed_user_ids` | **Open.** `hypothesis` is still used only by the store and guardrail property tests. |
| §6 `config.sakthai_with_skills()` untested | **Fixed** (2026-12-05). |
| §6 mutmut scope | **Open.** `source_paths` still omits `mcp/http.py`, `web/server.py`, `config.py` and `giturl.py`. `make mutation` still ends in `\|\| true`, and no workflow runs it. |
| Suggested order 5: coverage floors on `apps/` | **Open** (§5). |

---

## 1. `StdioMCPClient.close()` waited for a hung server to exit

**Severity: high** · `mcp/client.py` · **fixed in this round**

`--durations` showed `test_hung_server_times_out` as the slowest test in the
suite, at 60.03 s, though it sets a 1 s timeout. The fake server sleeps for
60 s. The test passed because the call timed out on time. Then the `with`
block's `close()` waited out the rest of the sleep.

`close()` closed stdin, then stdout and stderr, and only then terminated the
process. The reader thread was blocked in `readline()` on stdout and held that
stream's internal lock. `stdout.close()` needs the same lock, so it blocked
until the server wrote a line or exited. `terminate()` never ran in time.

This is not confined to tests. `connect_servers()` (`mcp/manager.py`) calls
`close()` when a server fails to start, so it can skip that server, and again
for every server when `run` or `chat` exits. Probe on `b33def1`, with a server
that reads `initialize` and then sleeps 20 s:

```console
start failed after 1.0s: hang: timed out after 1.0s waiting for reply
close took 19.0s
```

The timeout fired on schedule, and then startup waited for the server anyway.
A server that never exits would have stalled `sakthai run` for good, instead of
being skipped with a warning.

A second shape hangs even after the server dies: a launcher (`npx`, `uvx`)
whose child inherits stdout. Killing the launcher does not close the pipe, so
the reader never sees EOF.

**Fix.** Stop the server before closing its output streams. Following MCP's
stdio shutdown order, `close()` closes stdin, waits up to 2 s for the server to
exit, then sends SIGTERM, then SIGKILL after 5 s more. It then joins each
reader thread for up to 2 s. A stream is closed only once its reader has
exited. One whose reader is still blocked is left to the daemon thread, because
closing it would block on the same lock.

**Tests.** `test_mcp_client_resilience.py` adds three:

- a hung server and a grandchild holding stdout, each asserting `close()`
  returns within 10 s. Before the fix both took 59 s; after, 3.02 s and 7.02 s.
  The 2 s grace and the 2 s reader joins account for that time.
- a server that writes a file after stdin closes, asserting it is not killed
  first. The first version of this fix sent SIGTERM straight after closing
  stdin and failed it. The old code passed only by accident, because it blocked
  until the server exited.

`test_hung_server_times_out` dropped from 60.03 s to 3.02 s. The probe above now
prints `close took 2.0s`.

---

## 2. The dashboard's API auth middleware had no tests

**Severity: medium** · `apps/sak_agent_dashboard/src/middleware.ts` · **tests added in this round**

The middleware gates every `/api` route of the dashboard: 19 route handlers. It
exempts exactly `/api/health`, answers 503 when `SAKTHAI_DASHBOARD_TOKEN` is
unset or blank, and otherwise requires the token as a bearer header or the
`sakthai_dashboard_token` cookie. No test imported it.

`src/tests/middleware.test.ts` adds 21 tests. Each of five hand-written mutants
fails at least one:

| Mutant | Tests failed |
|---|---:|
| Pass through when no token is configured | 3 |
| Exempt every path that starts with `/api/health` | 1 |
| Accept any prefix of the token | 1 |
| Compare case-insensitively | 1 |
| Drop the cookie path | 2 |

**Open:** the comparison is `===`, which is not constant-time. The Python web
server uses `secrets.compare_digest` for the same job. Web Crypto, which is what
the Edge runtime provides, has no `timingSafeEqual`, so the fix is a short
constant-time loop. That is a
production change, left for its own PR.

**Open:** two route handlers have no test that imports them:
`api/gateway/memory/route.ts` and `api/gateway/team/route.ts`. Their
sub-routes (`memory/edit`, `memory/mutate`, `team/stream`, …) are tested.

---

## 3. Nothing pinned `run_command`'s DataLossGuardrail call

**Severity: medium** · `agent/tools.py:897` · **test added in this round**

After the `SAKTHAI_SHELL_ALLOW` allow-list check, `run_command` passes the
command to `DataLossGuardrail`, which refuses a recursive delete unless the call
carries that command's approval token. The guardrail has its own tests. The
call site had none.

Mutant on `b33def1`: `if safety_res.blocked:` → `if False:`. It survived all
1,325 tests in the 37 test files that mention `run_command` or `DataLoss`. With
`rm` on the allow-list, the handler then runs `rm -rf build` with no approval token.

`test_tools.py` adds
`test_run_command_refuses_recursive_delete_of_allow_listed_program`, with no
token and with a wrong one. Both cases fail under the mutant with
`DID NOT RAISE`. Both also check that the directory is still there.

---

## 4. Tested code that no production path runs

**Severity: low** · *widens 4 Dec §4 and §6*

These modules are imported only by tests, yet count toward the gate:

| Module | Units | Coverage |
|---|---:|---:|
| `agent/guardrails_hardened.py` | 200 | 94% |
| `agent/prompt_builder.py` | 62 | 100% |
| `agent/context_manager.py` | 18 | 100% |
| `telegram/workflow_executor.py` | 32 | 100% |

That is 312 units, 1.22% of the total. They raise the percentage without
protecting anything a user runs. The two shadowed guardrail blocks in §0 are
the same problem inside a live module. Each needs a decision, either wire it in
or delete it. Not changed in this round.

---

## 5. What CI never runs

- **Live providers.** `test_integration.py` skips itself in CI, because
  `ci.yml` sets no `ANTHROPIC_API_KEY`, `OLLAMA_HOST` or similar. It has no
  Hugging Face case at all, though `huggingface` is one of the six providers.
- **The smoke driver.** `.claude/skills/run-sakthai-agent-v2/driver.py` runs
  the CLI, the dry-run preflight, the web API and the MCP server end to end. No
  workflow runs it. Locally it passes 20 of 21 checks. The failure is
  `run --dry-run --with-skills`, which asks for a skill that doesn't exist.
- **Mutation testing.** See §0.
- **Scripts that workflows run, with no tests:**
  `scripts/audit_workflow_concurrency.py` and
  `scripts/patch_agentic_commands_concurrency.py` (both in
  `daily-actions-security-audit.yml` and `reconstruction.yml`), and
  `scripts/daily_pr_review.sh` (`daily-pr-review.yml`).
- **Coverage outside the package.** The dashboard has no coverage configured:
  88 source files, 28 test files. `apps/sak_agent_dashboard/workflow_engine`
  measures 84% branch coverage, with no floor:

  | Module | Coverage |
  |---|---:|
  | `cli.py` | 76% |
  | `parser.py` | 80% |
  | `persistence.py` | 83% |
  | `executor.py` | 84% |
  | `dag.py` | 85% |
  | `models.py` | 87% |
  | `state.py` | 87% |

---

## 6. Other observations

- **Largest holes** at `b33def1`, by uncovered units:

  | Module | Uncovered | Coverage |
  |---|---:|---:|
  | `agent/tools.py` | 68 | 95.68% |
  | `agent/tui.py` | 46 | 87.36% |
  | `cli/wiki.py` | 37 | 91.31% |
  | `agent/eval.py` | 32 | 97.42% |
  | `cli/eval.py` | 31 | 94.74% |
  | `agent/guardrails.py` | 29 | 97.51% |
  | `cli/client.py` | 26 | 83.44% |
  | `mcp/client.py` | 25 | 96.23% |

  Four files sit under 90%: `cli/client.py` (83.44%), `cli/write.py` (86.08%),
  `agent/tui.py` (87.36%) and `scripts/verify_hf_upload.py` (88.68%).
- **Assertion hygiene is still good.** An AST pass over 3,946 `def test_*`
  finds 11 with no failure check. Two are fixtures that happen to be named
  `test_*` (`test_cli_gateway.py::test_server`,
  `test_guardrails_nested_args.py::test_tool`). The other nine are deliberate:
  five "does not raise" checks, two import smoke tests, one benchmark, and one
  that relies on `date.fromisoformat` raising.
- **Slowest tests** after the §1 fix:
  `test_cli_eval.py::test_eval_skills_times_10_and_json` (10.91 s), then §1's
  grandchild test (7.03 s, by design: the 2 s grace plus two 2 s reader joins),
  then `test_eval.py::TestSkillsHealth::test_evaluate_skills_trials_10x`
  (5.33 s). Nothing else takes over 5 s.
- **Strengths worth keeping:** the store's concurrency, migration-race and
  property tests, and the provider wire-contract tests built on
  `httpx.MockTransport`.

---

## 7. Changed in this round

| File | Change | Closes |
|---|---|---|
| `personas/sakthai/mcp/client.py`, plus the five persona copies | `close()` stops the server before closing its streams | §1 |
| `tests/test_mcp_client_resilience.py` | hung-server, grandchild-holds-stdout and clean-shutdown `close()` tests | §1 |
| `apps/sak_agent_dashboard/src/tests/middleware.test.ts` | 21 tests for the API auth middleware | §2 |
| `tests/test_tools.py` | `run_command` refuses an allow-listed recursive delete without its token (2 cases) | §3 |

After the round, with CI's exact command
(`uv run pytest tests/ --cov=sakthai --cov-branch --cov-fail-under=96`) on
Python 3.12.3: 5,049 passed / 9 skipped, **97.1291%**, 358 missing statements
and 338 partial branches, **headroom 288 units**. `mcp/client.py` went from
96.23% to 96.84%. Dashboard: 28 test files, 666 tests, all passing.

---

## Suggested order for what remains

1. **Constant-time token compare in the dashboard middleware** (§2). Small, and
   it brings the dashboard in line with the Python server.
2. **Mutation testing that can fail** (§0): add the four seam modules to
   `source_paths`, drop `|| true`, and run it weekly. Carried from two rounds.
3. **Run the smoke driver in CI** (§5), after fixing its stale skill name.
4. **Property tests** for the four pure security functions (§0).
5. **Coverage floors outside the package** (§5), set at today's measurement as
   a ratchet: `workflow_engine` at 84%, and the dashboard once it is measured.
6. **Decide the tested-but-unused code** (§4) and the shadowed guardrail
   blocks. Either way, stop counting unreachable code against the gate.
