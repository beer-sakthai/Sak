# Test coverage audit — 2026-12-04

Sixth in the series, after [`2026-09-01`](./test-coverage-audit-2026-09-01.md).
Measured on `claude/test-coverage-analysis-0nytt4` at `10c8313`, before any
change in this round:

```bash
uv sync --all-extras
uv run pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-report=json
```

Python 3.11.18, 266 test files, 4,781 passed / 3 skipped / 6 deselected,
**96.1557% branch coverage**: 485 missing statements and 429 partial branches
out of 18,872 statements and 6,360 branches. 25,232 units, 24,262 covered,
24,223 needed for 96%: **headroom 39 units**.

| Measure | 31 Aug | 1 Sep | **4 Dec** |
|---|---:|---:|---:|
| Branch coverage | 96.211% | 96.211% | **96.156%** |
| Statements + branches | 10,320 | 10,320 | **25,232** |
| Uncovered statements | 191 | 191 | **485** |
| Partial branches | 156 | 156 | **429** |
| Test files | 106 | 106 | **266** |

The package grew 2.4× since September and the suite kept pace, so the
percentage barely moved. As in the 1 Sep round, the more useful question is
not which lines are uncovered but which covered lines are unverified.

PR #17 (`test/coverage-hardening`) merged into `main` after this measurement,
while this round was open. It covers several gaps found below; each section
says which. This branch then merged `main` and dropped its own tests for those
gaps, so §7 lists only what #17 does not cover.

---

## 0. Standing findings from 1 Sep

| Finding (1 Sep §) | Status |
|---|---|
| §1 `test_cli.py` downloads and runs npm packages | **Fixed.** `tests/conftest.py` points `SAKTHAI_MCP_CONFIG` at an empty manifest for every test. No `npx` child processes during this run. |
| §2 near-miss bearer tokens (M5/M6) | **Fixed.** `test_web_auth.py` has a near-miss matrix across all three credential channels. |
| §2 comma separator in `_is_sensitive_path` (M3) | **Fixed.** `test_guardrails_normalization.py` covers `src=/etc,dst=/x`. |
| §3 tests escape into the real `~/.sakthai` | **Fixed.** Autouse `_isolate_home`, guarded by `test_home_isolation.py`. |
| §4 no coverage floor outside the package | **Open.** `apps.yml` still runs `npm test` and the `workflow_engine` pytest with no coverage and no floor. |
| §5 unscoped `except` in `test_integration.py` | **Fixed.** Each live-provider call now skips only on auth, network and quota errors; the one broad `except` left guards an optional import. |
| §5 `make mutation` swallowed by `\|\| true` | **Open.** Still `\|\| true`, still in no workflow. |
| §5 `telegram/bot.py` `_is_authorized` untested | **Already fixed before this round** (§5 below). |
| §5 hardened layer is dead code | **Open.** `guardrails_hardened.py` is still imported only by tests. |

---

## 1. Mutation spot-check: three survivors in security seams

**Severity: high** · `agent/tools.py`, `mcp/http.py`, `config.py`

Six hand-written mutants, each run against the test files that own its seam,
in a separate worktree:

| | Mutant | Tests run | Result |
|---|---|---:|---|
| A | `_path_under_any_root`: `path.is_relative_to(root)` → `str(path).startswith(str(root))` | 841 (26 files) | **SURVIVED** |
| B | MCP HTTP `Origin`: loopback name match → `host.startswith("localhost")` | 118 (9 files) | **SURVIVED** |
| C | MCP HTTP tool filter leaks `run_command` | 24 | killed |
| D | `SECRET_PATTERN`: drop the `ASIA` (AWS STS) prefix | 772 (26 files) | **SURVIVED** |
| E | `register_secret`: minimum length 5 → 40 | 419 | killed |
| F | `giturl`: helper-transport regex made case-sensitive | 113 | survived, likely equivalent |

Each survivor was checked against the unmutated code, which behaves correctly.
The tests are what is missing:

- **A** lets `read_file` read `~/proj-secrets/` when the working directory is
  `~/proj`. `TestPathUnderAnyRoot` had a sibling test, but its sibling
  (`other`) shares no prefix with the root (`root`).
- **B** accepts `Origin: http://localhost.evil.example`, the exact shape a DNS
  rebinding page uses. The foreign-origin tests only used hosts with nothing
  loopback-like in them.
- **D** stops redacting AWS temporary credentials. The redaction tests cover
  `AKIA` and a handful of prefixes, but not one sample per regex alternative.

**F** is not counted. It lets `EXT::sh -c …` past the validator, but git
resolves a helper by running `git remote-<name>`, and there is no
`git remote-EXT` on a case-sensitive filesystem.

**Done in this round:** one test per survivor (§7). Each was re-run against its
mutant and fails, as does an extra mutant that drops `rk` from the prefix list.

---

## 2. Security opt-in flags treat any value as "on"

**Severity: medium** · `mcp/http.py:114`, `web/server.py:569` · **fixed in a follow-up**

```python
return bool(os.environ.get("SAKTHAI_MCP_HTTP_WRITE_ALLOW", "").strip())
if not _is_loopback_host(host) and not os.environ.get("SAKTHAI_WEB_ALLOW_PUBLIC"):
```

`SAKTHAI_MCP_HTTP_WRITE_ALLOW=false` exposes all 8 confirmation-required tools
over HTTP (`run_command`, `write_file`, `forget`, `run_agent_loop`,
`delegate_to_persona`, …). Verified:

```console
$ SAKTHAI_MCP_HTTP_WRITE_ALLOW=false python -c '...'
confirm-required tools total: 8
exposed with WRITE_ALLOW=false: 8
```

`SAKTHAI_WEB_ALLOW_PUBLIC=0` likewise permits a non-loopback bind of the
personal-memory API. Both are documented as "is set", so this is the stated
behavior, but it is the opposite of `SAKTHAI_FAST`, `SAKTHAI_NO_MCP` and
`SAKTHAI_STATELESS`, which accept only `1`/`true`/`yes`/`on`. The tests only
ever set `"1"` or unset the variable, so neither reading is pinned.

**Not changed in this round.** Pick a semantics, then pin it with `0`/`false`
cases. The fail-closed reading matches the rest of `config.py`.

**Follow-up, same day:** Beer chose fail-closed. Both flags, and the copy of
the bind check in `scripts/serve_api.py`, now accept only `1`, `true`, `yes`
or `on` (case-insensitive, surrounding whitespace ignored), the same set as
`SAKTHAI_FAST`. `test_mcp_http.py` and `test_web_server.py` pin `0`, `false`,
`no`, `off`, blank and `enabled` as off.

---

## 3. Security branches that work but no test reaches

**Severity: medium** · **new**

Each was probed by hand and behaves correctly. Nothing in the suite executes it.

| Branch | Why it was never reached | Probe |
|---|---|---|
| `tools.py:689-690`, `grep_search`/`glob_files` skip `.env`, keys and credentials inside the searched tree | Tests search trees with no secret files in them | `.env`, `id_rsa` skipped; only `notes.txt` matched |
| `guardrails.py:800-805`, Makefile recipe scan | The one "destructive recipe" test (`test_guardrails_sentinel_bypasses.py`) uses `rm -rf /etc`, which the sensitive-path regex over the makefile text denies first | `make -f m.mk` with recipe `-rm -rf *` → DENY "makefile recipe" |
| `guardrails.py:733-740`, attached `make -C/dir`, `-f/file` | Only the spaced forms were tested | `make -C/etc` → DENY |
| `gateway/server.py:262-273`, HF webhook body limits (413, short body, bad JSON) | Webhook tests only send valid bodies | Each returns its status. This route skips the bearer check, so these limits are what an unauthenticated caller reaches first |
| `gateway/server.py:374-379`, `POST /v1/memory/facts/delete` alias | Tests use `DELETE /v1/memory/facts/{id}` | Not probed |

**Rows 1 and 4: tests added in this round** (§7). **Rows 2, 3 and 5: covered
by #17**, in `test_guardrails_properties.py` (attached `-C/etc`, `-f/etc/…`,
and a path-free recipe through `-C proj -f custom.mk`) and
`test_gateway_server.py` (the POST alias). #17 also sends an oversized and a
malformed body to the webhook route. This round adds the short body and checks
that no case reaches the webhook handler.

---

## 4. Guardrail code that never runs: one live, two shadowed

**Severity: medium** · `agent/guardrails.py`

Three blocks inside `_check_destructive_tokens` had zero executions. An earlier
generic loop in the same function denies any sensitive token after `docker`,
`podman`, `kubectl` or `find`, so the dedicated blocks below it look dead. They
are not all dead:

| Block | Reachable? | Evidence |
|---|---|---|
| Container mounts, `1215-1253` | **Yes.** The generic loop treats these binaries as exfiltration tools and passes `allow_local=True`; the mount check uses the default `False`, under which a bare `.` is sensitive | `docker run -v .:/data alpine` → DENY "volume mount targeting '.:/data'". Nothing else blocks mounting the whole working directory. |
| Container `cp`, `1257-1260` | No | `docker cp * c:/x` and `kubectl cp . pod:/x` are denied by the generic loop first |
| `find -exec` on a sensitive target, `1531-1548` | No | The target predicate is the same `_is_sensitive_path(p, allow_local=True)` the generic loop already applied |

At `10c8313` the mount block was live policy with no test, and the only thing
that stops an agent mounting the repository (`.env` included) into a container.
**Covered by #17:** `test_guardrails_properties.py` denies ten whole-cwd
`-v`/`--volume`/`--mount` forms and allows subdirectory mounts. The two
shadowed blocks are left as they are. Removing them is a production change for
a later round.

---

## 5. Telegram handlers

**Severity: low** · `telegram/bot.py` · *carried from 1 Sep §5*

**Already tested; the 1 Sep finding was stale.** `bot.py` is omitted from
coverage, which hid it, but
`tests/test_telegram_bot.py::test_unauthorized_user_gets_only_the_refusal`
was already in the base. It sends a stranger to each of the eight gated
handlers, with and without an allowlist. The first draft of this audit missed
that test and added a duplicate, since dropped.

PR #17 added `test_bot_main_token_validation_and_handler_registration`, which
pins the number of registered handlers at 11. A new handler changes that count. No
test checks that a new handler calls `_is_authorized`; the gated list is
maintained by hand.

---

## 6. Other observations

- **Property-based testing is still rare.** At `10c8313`, `hypothesis` was
  used only by `test_store_properties.py`. #17 added
  `test_guardrails_properties.py`, which covers `_is_sensitive_path` and
  `_check_command_string`. Four small pure security functions still have none:
  `validate_git_url`, `redact_secrets`, `origin_is_allowed`,
  `telegram_allowed_user_ids`.
- **`config.sakthai_with_skills()` has no test.** `telegram/bot.py:119` uses it.
  The other deployment readers CLAUDE.md lists now have tests in
  `test_config_deployment_env.py` and `test_config_reports.py`.
- **Assertion hygiene is good.** At `10c8313`, an AST pass over 3,812
  `def test_*` found 16 with no failure check, mostly deliberate "does not
  raise" tests. One could not fail at all:
  `test_security_hardening.py::test_detects_dangerous_symlinks` had no
  assertion and swallowed `OSError`. #17 rewrote it to assert a high-severity
  `symlink_traversal` event.
- **Mutation scope.** `[tool.mutmut] source_paths` omits `mcp/http.py`,
  `web/server.py`, `config.py` and `giturl.py`, which hold three of the four
  seams where mutants survived in this and the previous round.
- **Largest holes by uncovered units** at `10c8313` (missing statements plus
  missing branch exits, from `coverage json`):

  | Module | Uncovered | Coverage |
  |---|---:|---:|
  | `agent/guardrails.py` | 100 | 91.4% |
  | `agent/tools.py` | 95 | 93.9% |
  | `agent/chat.py` | 53 | 88.5% |
  | `agent/tui.py` | 46 | 87.4% |
  | `gateway/server.py` | 43 | 90.7% |
  | `cli/wiki.py` | 40 | 90.7% |
  | `cli/eval.py` | 39 | 94.8% |
  | `gateway/memory.py` | 28 | 87.8% |
  | `ci/audit.py` | 27 | 88.5% |
  | `agent/quota/sentinel.py` | 20 | 84.3% |

---

## 7. Changed in this round

Tests only. No production code changed.

| File | Adds | Closes |
|---|---|---|
| `tests/test_tools.py` | sibling-with-shared-prefix cases for `_path_under_any_root` and `read_file` | §1 A |
| `tests/test_mcp_http.py` | five loopback-lookalike `Origin` values | §1 B |
| `tests/test_memory_secrets_redaction.py` | one sample per `SECRET_PATTERN` alternative (11) | §1 D |
| `tests/test_coding_tools.py` | secret files inside a searched tree are neither read nor listed | §3 row 1 |
| `tests/test_hf_webhooks.py` | 413, malformed JSON and short body on the webhook route, with dispatch asserted not called | §3 row 4 |

§3 rows 2, 3 and 5, §4 and §5 need nothing more from this round (see each
section).

This round adds 20 tests. After merging `main` (with #17), with CI's exact
command (`uv run pytest tests/ --cov=sakthai --cov-branch --cov-fail-under=96`)
on Python 3.11.18: 4,851 passed / 9 skipped, **97.2852%**, 331 missing
statements and 322 partial branches, **headroom 324 units** (was 39). Most of
the gain is #17's. `main` alone was not measured, so this round's share is not
split out. `agent/guardrails.py` went from 100 uncovered units to 29.

---

## Suggested order for what remains

1. ~~**Decide §2** and pin `0`/`false` for both flags.~~ Done (§2).
2. **Add `mcp/http.py`, `web/server.py`, `config.py`, `giturl.py` to mutmut**,
   drop `|| true`, and run it weekly. Hand-written mutants found survivors in
   two consecutive rounds.
3. **Property tests** for the four pure functions in §6.
4. ~~**Test `sakthai_with_skills()`.**~~ Done (2026-12-05).
5. **Coverage floors on `apps/`**, set at today's measurement as a ratchet
   (carried from 1 Sep §4).
6. **Decide the shadowed blocks in §4** and the hardened layer: delete or keep.
   Either way, stop counting unreachable code against the gate.
