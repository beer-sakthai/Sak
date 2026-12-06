# Tested-But-Unused Code, Guardrails Hardening & Mutmut Staging Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** Resolve all tested-but-unused core modules and shadowed guardrail blocks identified in the 2026-12-04 and 2026-12-05 test coverage audits, eliminate `guardrails.py` 62 MB mutant AST blowup, and land the E2E-verified staged `mutmut` runner.

**Architecture:** Fold Unicode normalization, heredoc/CRLF continuation checks, and `find -exec` `allow_local=False` fixes into live `personas/sakthai/agent/guardrails.py`, hoist its huge inline tuples to module level, and drop dead container `cp`. Delete `guardrails_hardened.py`, prune the 6 unused classes from `security_hardening.py` (keeping `SecurityLevel`, `SecurityEvent`, `MCPServerValidator`, `AuditLogger`, `get_audit_logger`), wire `prompt_builder.build_system_prompt()` into `loop.py:_build_system()`, delete `context_manager.py`, prune dead subprocess execution from `telegram/workflow_executor.py`, sync all five persona mirrors, and refresh metrics/PLAN.

**Authority / Audits:** `docs/audits/test-coverage-audit-2026-12-04.md` (§4, §6), `docs/audits/test-coverage-audit-2026-12-05.md` (§0, §4), and Beer's `/grill-me` decisions.

## Global Constraints

- Canonical package is `personas/sakthai/`; sibling copies (`sakking`, `saksee`, `saksit`, `sakjules`, `saktan`) must ONLY be updated via `uv run --locked python scripts/sync_personas.py` (in Task 5), never hand-edited.
- No new dependencies. `scripts/run_mutation.py` uses Python stdlib only and must NOT contain `"import sakthai"` or `"from sakthai"` (enforced by `tests/test_scripts_sys_path.py`).
- Keep `personas/sakthai/web/contracts.py` untouched (do not break `AuditLogger` / `audit.log` schema contract).
- Keep `SecurityLevel`, `SecurityEvent`, `MCPServerValidator`, `AuditLogger`, `get_audit_logger` in `personas/sakthai/agent/security_hardening.py`.
- Keep all 5 evolvable section constants (`DEFAULT_AGENT_IDENTITY`, `MEMORY_GUIDANCE`, `SESSION_SEARCH_GUIDANCE`, `SKILLS_GUIDANCE`, `PLATFORM_HINTS`) and `build_system_prompt()` in `personas/sakthai/agent/prompt_builder.py` (consumed by `personas/sakthai/evolution/prompts/prompt_module.py`).
- Keep `_build_skills_block()` in `personas/sakthai/agent/loop.py` referencing `loop.py`'s own `default_skill_roots` and `find_skill` imports so existing `tests/test_agent_loop.py` monkeypatches keep working.
- Keep `tests/test_guardrails_wrappers.py::test_find_exec_spawning_second_find_on_sensitive_root_blocked` preserving the nested denial reason (`"'find' command on '/etc'"`).
- `ruff check`, `ruff format --check`, strict `mypy personas/sakthai`, `bandit -c pyproject.toml -r personas/sakthai` must all pass with 0 errors; core branch coverage must remain >= 96% (`--cov-fail-under=96`).
- Never auto-merge PRs (`gh pr merge` / `--auto` forbidden).

## Review Focus

1. Unicode NFKC/NFC normalization and CRLF/heredoc interpreter scanning in live `guardrails.py` without breaking ordinary non-ASCII project paths or here-strings (`<<<`). (Task 2)
2. `find -exec` `allow_local=False` catches `find . -exec rm -rf {} +` and `find -exec rm -rf {} +` while preserving `find ./src -exec rm -rf {} +` allow and nested `find . -exec find /etc \;` denial reason (`"'find' command on '/etc'"`). (Task 2)
3. Removing `guardrails_hardened.py` and pruning the 6 unused classes from `security_hardening.py` keeps `MCPServerValidator` and `AuditLogger`/`audit.log` contracts intact and tests `DataLossGuardrail` + live `run_command` handler instead of deleted wrappers. (Task 3)
4. `loop.py:_build_system()` delegates to `prompt_builder.build_system_prompt()` without breaking existing `test_agent_loop.py` monkeypatches or `evolution/prompts/prompt_module.py`. (Task 4)
5. Persona mirrors synced exclusively via `scripts/sync_personas.py`, coverage >= 96%, and `guardrails.py` mutant AST size sharply reduced below 15 MB. (Task 5)

---

### Task 1: Staged `mutmut` Runner & Weekly Mutation Workflow Fix

**Files:**
- Modify: `.github/workflows/weekly-mutation.yml`, `Makefile`, `pyproject.toml`
- Create: `scripts/run_mutation.py`, `tests/test_run_mutation_script.py`

**Requirements:**
1. Stage/verify the 5 pre-verified `mutmut` runner files popped from the `mutmut-staged-runner` stash (`scripts/run_mutation.py`, `tests/test_run_mutation_script.py`, `Makefile`, `pyproject.toml`, `.github/workflows/weekly-mutation.yml`). Do not alter `scripts/run_mutation.py` or `tests/test_run_mutation_script.py` unless a verification check below fails.
2. Confirm `scripts/run_mutation.py` uses Python stdlib only and contains no `"import sakthai"` or `"from sakthai"` substrings.
3. Run all Task 1 verification commands from repo root:
   - `uv run --locked ruff check scripts/run_mutation.py tests/test_run_mutation_script.py`
   - `uv run --locked ruff format --check scripts/run_mutation.py tests/test_run_mutation_script.py`
   - `uv run --locked pytest tests/test_run_mutation_script.py tests/test_scripts_sys_path.py tests/test_ci_consolidation_guards.py -q`
   - `uv run --locked python scripts/lint_workflow_permissions.py`
   - `uv run --locked python scripts/audit_workflow_concurrency.py --output /tmp/wf-audit.md --fail-on-high && rm -f /tmp/wf-audit.md`
   - `uv run --locked python -c 'import subprocess, yaml; wf = yaml.safe_load(open(".github/workflows/weekly-mutation.yml")); subprocess.run(["bash", "-n"], input=wf["jobs"]["mutation"]["steps"][5]["run"], text=True, check=True); print("bash -n ok")'`
   - `make -n mutation`
4. Commit these 5 files with message:
   `fix(ci): stage mutmut under src/sakthai, scope core tests, and export stats`

---

### Task 2: Live `guardrails.py` Refactor (Hoist Constants, Fold Unicode & Heredoc/CRLF Defenses, Remove Dead Container `cp`, Fix `find -exec`)

**Files:**
- Modify: `personas/sakthai/agent/guardrails.py`
- Test: `tests/test_guardrails_normalization.py`, `tests/test_guardrails_shell_structure.py`, `tests/test_guardrails_wrappers.py`

**Requirements:**

**Step 1 (TDD Red):** Add failing tests BEFORE modifying `personas/sakthai/agent/guardrails.py` and run them to confirm RED:
1. In `tests/test_guardrails_normalization.py`:
   - Add parametrized tests asserting `_is_sensitive_path(...)` returns `True` for Unicode compatibility/decomposed bypasses: `"\uff0e\uff53\uff53\uff48/id_rsa"`, `"\uff0fetc\uff0fpasswd"`, `"\uff0e\uff0e/etc/passwd"`, `unicodedata.normalize("NFD", "/root/.ssh/id_rsa")`, `"src=\uff0fetc,dst=/x"`.
   - Assert `_is_sensitive_path("docs/\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35.md", allow_local=True)` returns `False`.
2. In `tests/test_guardrails_shell_structure.py`:
   - CRLF line continuation: assert `_check_command_string("cat \\\r\n/etc/passwd").action == GuardrailAction.DENY` and `_delete_line_continuations("echo a\\\r\nb") == "echo ab"`.
   - Interpreter heredoc body scanning:
     - `sh -c "python3 <<EOF\nimport pathlib\nprint(pathlib.Path('/etc/passwd').read_text())\nEOF"` -> `DENY`
     - external `shell__run_command` with `"cat <<EOF | python3\nopen('~/.ssh/id_rsa').read()\nEOF"` -> `DENY`
     - external `shell__run_command` with `"node <<'END'\nrequire('fs').readFileSync('/etc/shadow')\nEND"` -> `DENY`
     - benign `sh -c "python3 <<EOF\nprint('hello')\nEOF"` -> `ALLOW`
     - benign `sh -c "cat <<EOF\nhello world\nEOF"` -> `ALLOW`
     - here-string `sh -c "python3 -c 'print(1)' <<< 'hello'"` -> `ALLOW`
3. In `tests/test_guardrails_wrappers.py`:
   - Assert `_check_command_string(...)` / `DEFAULT_POLICY.check_pre_execution(...)`:
     - `"find . -exec rm -rf {} +"` -> `DENY` with reason `"destructive 'find -exec' on sensitive path blocked."`
     - `"find ./ -execdir rm {} \\;"` -> `DENY` with reason `"destructive 'find -execdir' on sensitive path blocked."`
     - `"find -exec rm -rf {} +"` (implicit `.`) -> `DENY`
     - `"find . -exec cat {} +"` -> `DENY`
     - `"find ./src -exec rm -rf {} +"` -> `ALLOW`
   - Keep existing `"find . -exec find /etc \\;"` returning `DENY` with `"'find' command on '/etc'"` in reason, and `"find . -exec echo {} ;"` returning `ALLOW`.

Run the targeted new tests to verify RED (`test_guardrails_normalization.py`, `test_guardrails_shell_structure.py`, `test_guardrails_wrappers.py`) before editing `guardrails.py`.

**Step 2 (Implementation in `personas/sakthai/agent/guardrails.py`):**
1. Import `unicodedata`.
2. Hoist all large inline constant tuples/lists out of `_check_destructive_tokens()` and `_block_output_with_secrets()` to module level to eliminate mutmut's 62 MB AST blowup:
   - `_SHELL_BINARIES` (`("bash", "sh", "zsh", "dash", "ksh", "fish", "ash", "csh", "tcsh")`)
   - `_INTERPRETERS_WITH_EVAL_FLAG` (`("python", "node", "perl", "ruby", "php", "tsx", "ts-node")`)
   - `_DESTRUCTIVE_BINARIES`
   - `_EXFILTRATION_BINARIES`
   - `_INTERPRETER_BINARIES`
   - `_CONTAINER_BINARIES` (`("docker", "podman", "kubectl")`)
   - `_TRANSPARENT_WRAPPERS`
   - `_SUBCOMMAND_WRAPPERS`
   - `_WRAPPER_ARG_FLAGS: tuple[tuple[str | tuple[str, ...], frozenset[str]], ...]` (fix `chrt`'s `("-p")` string literal bug to `frozenset({"-p"})`)
   - `_UNSHARE_PATH_FLAGS = frozenset({"--root", "--wd", "--mount-proc"})`
   - `_SECRET_ENV_KEYS`
3. In `_is_sensitive_path(path: str, allow_local: bool = False, *, _unicode_normalized: bool = False) -> bool`:
   - Right after `path = path.strip(" \t\n\r\"'")`, if `not _unicode_normalized and not path.isascii()`:
     iterate `for form in ("NFKC", "NFC"):`, compute `norm = unicodedata.normalize(form, path)`, and if `norm != path` and `_is_sensitive_path(norm, allow_local=allow_local, _unicode_normalized=True)`, return `True`.
4. In `_delete_line_continuations(command: str)`:
   - When `ch == "\\" and quote != "'"`: check `if command.startswith("\\\r\n", i): i += 3; continue` before checking `command[i + 1 : i + 2] != "\n"`.
5. Add module-level `_HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z_][A-Za-z0-9_]*))")` and helper `_check_heredoc_bodies(command: str) -> GuardrailResult`:
   - Walk lines of `command.splitlines()`. When a line matches `_HEREDOC_RE`:
     - Extract `strip_tabs = bool(m.group(1))` and `delim = m.group(2) or m.group(3) or m.group(4)`.
     - Check whether any token on the header line (`re.split(r"[\s|;&()]+", line)`) matches `_is_binary(tok, _INTERPRETER_BINARIES)`.
     - Collect subsequent lines until `(line.lstrip("\t") if strip_tabs else line).strip() == delim` (or end of input), advancing the outer index past the delimiter line.
     - If the header invoked an interpreter, scan the joined body with `re.finditer(_SENSITIVE_SCRIPT_PATH_RE, body)` and if `_is_sensitive_path(candidate)` return `GuardrailResult(GuardrailAction.DENY, reason=f"Potentially dangerous heredoc script targeting {candidate!r} blocked.")`.
   - Call `_check_heredoc_bodies` in `_check_command_string()` when `shell_syntax and "<<" in command` (after line continuation normalization or on `command` before segment splitting).
6. Delete the dead container `cp` block inside section 6 (`if subpart == "cp": ...`). Step 2 already handles `part == "cp"` with `allow_local=False`.
7. Fix `find -exec` in section 7 (`if part in ("-exec", "-execdir", "-ok", "-okdir") ...`):
   - Extract `find` path arguments between `find_idx + 1` and `i`: skip leading `-H`, `-L`, `-P`, then collect tokens until a token starting with `-`, `!`, or `(`.
   - Set `targets_sensitive = (not find_paths) or any(_is_sensitive_path(p, allow_local=False) for p in find_paths)`.
   - After `_check_destructive_tokens(exec_args, context_sensitive=targets_sensitive, ...)`:
     if `res.action == GuardrailAction.DENY`:
       only override `res.reason` with `f"destructive 'find {os.path.basename(part)}' on sensitive path blocked."` when `targets_sensitive` and `any(marker in (res.reason or "") for marker in ("'{}'", "'+'"))`;
       otherwise `return res`.

**Step 3 (Verify & Commit):**
- `uv run --locked pytest tests/test_guardrails*.py tests/test_security_sentinel.py tests/test_sentinel_*.py tests/test_triple_gate.py -q`
- `uv run --locked ruff format --check personas/sakthai/agent/guardrails.py tests/test_guardrails*.py`
- `uv run --locked ruff check personas/sakthai/agent/guardrails.py tests/test_guardrails*.py`
- `uv run --locked mypy personas/sakthai/agent/guardrails.py`
- `uv run --locked bandit -c pyproject.toml personas/sakthai/agent/guardrails.py`
- Commit: `refactor(guardrails): hoist constants, fold unicode/heredoc defenses, drop dead cp block, fix find -exec`

---

### Task 3: Delete `guardrails_hardened.py`, Prune 6 Unused Classes from `security_hardening.py`, Update Tests & Docs

**Files:**
- Delete: `personas/sakthai/agent/guardrails_hardened.py`, `tests/test_guardrails_hardened.py`
- Modify: `personas/sakthai/agent/security_hardening.py`, `tests/test_security_hardening.py`, `tests/test_agent_platform_protips.py`, `personas/sakthai/BACKPACK.md`

**Requirements:**
1. Delete `personas/sakthai/agent/guardrails_hardened.py` and `tests/test_guardrails_hardened.py`.
2. In `personas/sakthai/agent/security_hardening.py`:
   - Update module docstring to reflect its focused scope (MCP server validation/sandboxing and security audit logging).
   - KEEP: `SecurityLevel`, `SecurityEvent`, `_SUSPICIOUS_COMMAND_PATTERNS`, `MCPServerValidator`, `AuditLogger`, `_audit_logger`, `get_audit_logger`.
   - REMOVE: `EnvironmentVariablePinning`, `_env_pinner`, `pin_environment`, `verify_environment`, `EnhancedPathValidator`, `SymlinkDetector`, `ConfigFileIntegrity`, `TOCTOUPrevention`, `ShellCommandHardener`, plus unused imports (`hashlib`, `os`, `stat`, `Callable`).
3. In `tests/test_security_hardening.py`:
   - KEEP: `TestMCPServerValidator`, `TestAuditLogger`, `TestSecurityEventStructure`, `TestAuditLoggerWriteFailure`, and from `TestAdditionalCoverage`: `test_mcp_server_without_args`, `test_mcp_server_with_invalid_args`, `test_audit_logger_with_file_path`, `test_audit_logger_honors_sakthai_home`.
   - REMOVE imports and test classes/methods for the 6 deleted classes (`EnvironmentVariablePinning`, `EnhancedPathValidator`, `SymlinkDetector`, `ConfigFileIntegrity`, `TOCTOUPrevention`, `ShellCommandHardener`, `TestIntegrationHardenedGuardrails`).
4. In `tests/test_agent_platform_protips.py`:
   - Remove `from sakthai.agent.guardrails_hardened import ...` and `GuardrailAction` if unused.
   - Rewrite `TestProTip1SafetyInterception` to test `DataLossGuardrail().verify_or_halt(...)` directly (covering safe shell, destructive shell with/without/invalid approval token, all 6 cloud/git/terraform/kubectl commands, destructive SQL, safe SQL) AND live `run_command` tool interception (`BUILTIN_TOOLS` `run_command` handler raising `PermissionError` matching `"DataLossGuardrail"` on destructive command without token, and succeeding / bypassing the `DataLossGuardrail` check with valid `approval_token` + `subprocess.run` mocked).
5. In `personas/sakthai/BACKPACK.md` line 61: update `` (`safety.py` & `guardrails_hardened.py`) `` -> `` (`safety.py` & `tools.py`) ``.
6. Verify:
   - `rg -n "guardrails_hardened|EnvironmentVariablePinning|EnhancedPathValidator|SymlinkDetector|ConfigFileIntegrity|TOCTOUPrevention|ShellCommandHardener" personas/sakthai/ tests/` returns zero matches.
   - `uv run --locked pytest tests/test_security_hardening.py tests/test_mcp_server_validator.py tests/test_mcp_security_level.py tests/test_agent_platform_protips.py tests/test_tools.py -q`
   - `uv run --locked ruff format --check personas/sakthai/agent/security_hardening.py tests/test_security_hardening.py tests/test_agent_platform_protips.py`
   - `uv run --locked ruff check personas/sakthai/agent/security_hardening.py tests/test_security_hardening.py tests/test_agent_platform_protips.py`
   - `uv run --locked mypy personas/sakthai/agent/security_hardening.py`
   - `uv run --locked bandit -c pyproject.toml personas/sakthai/agent/security_hardening.py`
7. Commit: `refactor(security): remove dead guardrails_hardened module and prune unused hardening classes`

---

### Task 4: Wire `prompt_builder.build_system_prompt()` into `loop.py`, Delete `context_manager.py`, Prune Unused Subprocess Runner in `telegram/workflow_executor.py`

**Files:**
- Modify: `personas/sakthai/agent/loop.py`, `personas/sakthai/agent/prompt_builder.py`, `personas/sakthai/telegram/workflow_executor.py`
- Delete: `personas/sakthai/agent/context_manager.py`, `tests/test_context_manager.py`
- Modify: `tests/test_prompt_builder.py`, `tests/test_telegram_workflow_executor.py`

**Requirements:**
1. `personas/sakthai/agent/prompt_builder.py`:
   - Keep all 5 evolvable constants (`DEFAULT_AGENT_IDENTITY`, `MEMORY_GUIDANCE`, `SESSION_SEARCH_GUIDANCE`, `SKILLS_GUIDANCE`, `PLATFORM_HINTS`) and `build_system_prompt(...)`.
   - Remove dead duplicate `render_skills_prompt_block()` and unused imports (`logging`, `Sequence`, `TYPE_CHECKING`, `default_skill_roots`, `find_skill`, `_render_skills`, `SkillInfo`, `logger`).
2. `personas/sakthai/agent/loop.py`:
   - Import `from .prompt_builder import build_system_prompt`.
   - Update `_build_system(...)` to delegate prompt assembly to:
     `build_system_prompt(memory_block=None if stateless else store.render_prompt_block(query=task), skills_block=_build_skills_block(skills, command_system, caveman, persona), prefix=system_prompt_prefix, fast=fast, identity=SYSTEM_BASE)`.
   - Keep `_build_skills_block()` intact so `test_agent_loop.py` monkeypatches on `loop.default_skill_roots` and `loop.find_skill` continue working unchanged.
3. Delete `personas/sakthai/agent/context_manager.py` and `tests/test_context_manager.py`.
4. `personas/sakthai/telegram/workflow_executor.py`:
   - Keep `_skills_dir()` and `get_available_workflows() -> list[str]` (add explicit `-> list[str]` annotation).
   - Remove dead `_workflow_command()`, `run_workflow()`, and unused `asyncio`, `sys` imports.
5. `tests/test_prompt_builder.py`:
   - Remove deleted `render_skills_prompt_block` tests; keep `test_build_system_prompt_basic` and `test_build_system_prompt_all_options`; add tests covering optional guidance sections (`identity`, `memory_guidance`, `session_guidance`, `skills_guidance`, `platform_hints`), whitespace-only inputs omitted, and `loop._build_system` delegating to `prompt_builder.build_system_prompt`.
6. `tests/test_telegram_workflow_executor.py`:
   - Keep the 4 `test_get_available_workflows_*` tests and `test_config_reexports_central_values`; remove `_workflow_command` and `run_workflow` tests + unused `asyncio`, `sys` imports.
7. Verify:
   - `uv run --locked pytest tests/test_agent_loop.py tests/test_agent_loop_failure_seams.py tests/test_prompt_builder.py tests/test_prompt_evolution.py tests/test_telegram_workflow_executor.py tests/test_telegram_bot.py -q`
   - `uv run --locked ruff format --check personas/sakthai/agent/loop.py personas/sakthai/agent/prompt_builder.py personas/sakthai/telegram/workflow_executor.py tests/test_prompt_builder.py tests/test_telegram_workflow_executor.py`
   - `uv run --locked ruff check personas/sakthai/agent/loop.py personas/sakthai/agent/prompt_builder.py personas/sakthai/telegram/workflow_executor.py tests/test_prompt_builder.py tests/test_telegram_workflow_executor.py`
   - `uv run --locked mypy personas/sakthai/agent/loop.py personas/sakthai/agent/prompt_builder.py`
8. Commit: `refactor(agent,telegram): wire prompt_builder into loop, remove context_manager and dead workflow subprocess runner`

---

### Task 5: Sync All 5 Persona Mirrors, Update `PLAN.md` & Metrics Snapshot, Run Full Verification Suite

**Files:**
- Modify: mirrored `.py` files across `personas/{sakking,saksee,saksit,sakjules,saktan}/` (ONLY via `scripts/sync_personas.py`)
- Modify: `PLAN.md` (line 248 `- [/]` -> `- [x] 2026-12-06` via targeted edit; re-read lines 240-255 immediately!)
- Modify: `docs/metrics-snapshot.json` (via `make readme-metrics`)

**Requirements:**
1. Run `uv run --locked python scripts/sync_personas.py` and verify with `uv run --locked python scripts/sync_personas.py --check`.
2. Update `PLAN.md` line 248 using a single targeted chunk edit: mark `- [/] **Decide the tested-but-unused code** ...` as `- [x] 2026-12-06 **Decide the tested-but-unused code** ...` with a concise summary of what landed, then immediately re-read lines 240-255 of `PLAN.md` to confirm surrounding content is intact.
3. Run `make readme-metrics` and `uv run --locked python scripts/gen_readme_metrics.py --check`.
4. Verify full-repo static & test gates:
   - `uv run --locked ruff check personas/sakthai tests scripts/run_mutation.py`
   - `uv run --locked ruff format --check personas/sakthai tests scripts/run_mutation.py`
   - `uv run --locked mypy personas/sakthai`
   - `uv run --locked bandit -c pyproject.toml -r personas/sakthai`
   - `uv run --locked pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-fail-under=96 -q`
5. Verify `guardrails.py` mutant AST size reduction (< 15 MB vs prior 62 MB) by staging `mutants/_stage` via `scripts/run_mutation.py` (`stage_workspace(..., source_overrides=["personas/sakthai/agent/guardrails.py"], clean=True)`), running `mutmut` mutant generation or starting `mutmut` long enough to generate `mutants/_stage/mutants/src/sakthai/agent/guardrails.py` (or running `mutmut.create_mutants`), inspecting file size, and removing `mutants/` immediately (`rm -rf mutants`). Ensure `git status -s` shows no untracked `.coverage` or `mutants/` files.
6. Commit all Task 5 changes (`chore(personas,docs): sync persona mirrors, update PLAN.md §8, and refresh metrics snapshot`), then verify `uv run --locked python scripts/check_persona_mirror_edits.py --base origin/main --head HEAD` passes exit 0.

---

### Task 6: Decompose `_check_destructive_tokens` to Eliminate Mutmut AST Blowup & Refresh Stale Docs

**Files:**
- Modify: `personas/sakthai/agent/guardrails.py`, `CLAUDE.md`, `docs/capabilities.md`
- Synced mirrors: `personas/{sakking,saksee,saksit,sakjules,saktan}/agent/guardrails.py` (ONLY via `uv run --locked python scripts/sync_personas.py`)

**Requirements:**
1. **Pure behavior-preserving decomposition of `_check_destructive_tokens` (`personas/sakthai/agent/guardrails.py:1127-1631`):**
   Split sections 1–7 into focused module-level private helpers (~35–85 lines each), keeping `_check_destructive_tokens` as a short dispatcher (~25–35 lines) running sections 1–7 in the EXACT original order and returning the first `GuardrailAction.DENY`:
   - `_check_make_invocation(parts: list[str], i: int, *, context_sensitive: bool, checked_makefiles: set[str] | None, current_make_dir: str) -> GuardrailResult` (section 1d: `make -C/-f` & Makefile recipe scan)
   - `_check_nested_wrapper_commands(parts: list[str], *, context_sensitive: bool, checked_makefiles: set[str] | None, current_make_dir: str) -> GuardrailResult` (section 1 loop: calls `_check_make_invocation` for 1d, plus 1a `bash -c`, 1b `eval`/`exec`, 1c `python -c`/`node -e`)
   - `_check_binary_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult` (section 2: `_DESTRUCTIVE_BINARIES`, `_EXFILTRATION_BINARIES`, `_INTERPRETER_BINARIES`)
   - `_check_dd_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult` (section 3: `dd` `if=`/`of=`)
   - `_check_redirection_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult` (section 4: shell redirections)
   - `_check_find_command(parts: list[str], *, context_sensitive: bool) -> tuple[int, GuardrailResult]` (section 5: returns `(find_idx, result)` covering 5a `-fprint*`, 5b `-delete`, 5c discovery)
   - `_check_container_mounts(parts: list[str]) -> GuardrailResult` (section 6: `_CONTAINER_BINARIES` `-v`/`--volume`/`--mount`)
   - `_check_transparent_wrapper(parts: list[str], i: int, *, context_sensitive: bool, checked_makefiles: set[str] | None, current_make_dir: str) -> GuardrailResult` (section 7a: `_TRANSPARENT_WRAPPERS`, `_SUBCOMMAND_WRAPPERS`, `_WRAPPER_ARG_FLAGS`, `unshare`, `env`, `timeout`, `chroot`, recursive `_check_destructive_tokens`)
   - `_check_find_exec(parts: list[str], i: int, find_idx: int, *, context_sensitive: bool, checked_makefiles: set[str] | None, current_make_dir: str) -> GuardrailResult` (section 7b: `-exec`/`-execdir`/`-ok`/`-okdir` with `find_paths` extraction and placeholder-marker reason preservation)
   - Keep every error message string, argument signature of `_check_destructive_tokens`, and short-circuit order identical. (Note: inside section 1a/1b/1c, if multiple tokens exist in `parts`, preserve exact check order so the first `DENY` matches identically.)
2. **Refresh stale docs:**
   - `CLAUDE.md`:
     - Lines 320–322: update `agent/prompt_builder.py` / `agent/context_manager.py` note to state `agent/prompt_builder.py` is wired into `loop.py:_build_system()` and `evolution/prompts/prompt_module.py` (`context_manager.py` removed).
     - Lines 353, 362–365: change heading `agent/guardrails*.py` -> `agent/guardrails.py`; update hardening bullet to state `security_hardening.py` holds `MCPServerValidator`, `SecurityLevel`, `SecurityEvent`, and `AuditLogger` (`guardrails_hardened.py` removed; Unicode/heredoc/CRLF defenses live in `guardrails.py`).
     - Line 447: update `workflow_executor.run_workflow() is tested but unused.` -> `workflow_executor.get_available_workflows()` lists installed workflow skills for `/workflows` and `/workflow`.
   - `docs/capabilities.md` line 113: update `` (`safety.py`, `guardrails_hardened.py`) `` -> `` (`safety.py`, `tools.py`) `` and `` (`check_data_loss_guardrail`) `` -> `` (`DataLossGuardrail`) ``.
3. **Sync mirrors & Verify (ALL must pass with 0 errors):**
   - `uv run --locked python scripts/sync_personas.py && uv run --locked python scripts/sync_personas.py --check`
   - Stage `personas/sakthai/agent/guardrails.py` via `scripts/run_mutation.py:stage_workspace(..., source_overrides=["personas/sakthai/agent/guardrails.py"], clean=True)`, run `mutmut.__main__.create_mutants(1)` to normal completion (must finish cleanly without spinning and `mutants/_stage/mutants/src/sakthai/agent/guardrails.py` must be `< 15 MB`), record exact byte size & wall time, then `rm -rf mutants`.
   - `uv run --locked ruff check personas/sakthai tests scripts/run_mutation.py`
   - `uv run --locked ruff format --check personas/sakthai tests scripts/run_mutation.py`
   - `uv run --locked mypy personas/sakthai`
   - `uv run --locked bandit -c pyproject.toml -r personas/sakthai`
   - `uv run --locked python scripts/gen_readme_metrics.py --check`
   - `uv run --locked pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-fail-under=96 -q` (confirm `>= 96.5%` and `0` failures; `rm -f .coverage`).
4. **Commit & Check:**
   - Commit all Task 6 changes with message:
     `refactor(guardrails,docs): split _check_destructive_tokens into section helpers and update stale docs`
   - Verify `uv run --locked python scripts/check_persona_mirror_edits.py --base origin/main --head HEAD` exits 0 and `git status -s` is completely clean.
