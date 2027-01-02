# Sak CLI Uniform Output Contract (`sak.cli/v1`)

The `sak` / `sakthai` CLI enforces a uniform machine-readable and terminal output contract across all 97 JSON-capable commands as well as subprocess passthrough and server commands.

---

## 1. JSON Envelope (`sak.cli/v1`)

Every command decorated with `@output_options` supports `--json` and emits a deterministic JSON envelope on **`stdout`** validated against `schemas/cli-envelope.schema.json`:

```json
{
  "$schema": "https://schemas.sakthai.family/v1/cli-envelope.json",
  "schema": "sak.cli/v1",
  "ok": true,
  "data": { "status": "ok" },
  "error": null,
  "warnings": []
}
```

### Top-Level Fields

| Field | Type | Description |
| :--- | :--- | :--- |
| `$schema` | `string` | Canonical schema URI (`https://schemas.sakthai.family/v1/cli-envelope.json`). Optional on external consumers, emitted by default. |
| `schema` | `"sak.cli/v1"` | Required contract discriminator string. |
| `ok` | `boolean` | `true` when the command succeeded (`exit_code == 0`), `false` on errors or failed checks. |
| `data` | `any` | Command payload (`object`, `array`, `string`, `number`, `boolean`, or `null`). |
| `error` | `object \| null` | Structured error object `{"code", "message", "type?", "hint?", "details?"}` when `out.error(...)` or root error boundary handles an error; `null` on structured check reports (`ok: false` with `data`). |
| `warnings` | `string[]` | Non-fatal warning messages collected during execution (suppressed from plain text in `-q` mode, preserved in envelope `warnings`). |

---

## 2. Output & Control Flags

### `@output_options` (all `--json` commands — 97 total)

| Flag / Env Var | Behavior |
| :--- | :--- |
| `--json` | Emit `sak.cli/v1` JSON envelope on `stdout` instead of human-formatted Rich/Click output. |
| `-q`, `--quiet` | Suppress human-mode banners, progress text, and plain-text warnings. Combined with `--json`, still emits the valid JSON envelope on `stdout`. |
| `--no-color` | Disable Rich ANSI color sequences and click styling. Also sets `NO_COLOR=1` in child subprocess environments. |
| `--legacy-json` | Used with `--json` to unwrap the envelope and emit the raw `data` payload only (escape hatch for pre-`sak.cli/v1` callers). |

These flags may come before or after the command: `sak --json cycle status`, `sak cycle --json status` and `sak cycle status --json` are the same call. A command that does not support a flag still rejects it, with exit code 2.

### Environment Variables

- `NO_COLOR=1` — Forces color-free output on `OutputContext.console` and child subprocesses spawned via `_runner.run_repo_argv`.
- `SAK_JSON_LEGACY=1` — Global equivalent of `--legacy-json`; causes `sak ... --json` to emit raw unwrapped JSON payloads instead of the `sak.cli/v1` envelope.

### `@passthrough_options` (subprocess & server commands)

Long-running server and repository runner commands (`repo run`, `dashboard *`, `train sft/dataset/eval/export/deploy`, `train openenv verify/test/baselines/grpo/a2a`, `telegram serve/send/verify/setup-vm`, `chat`, `web serve`, `gateway serve`, `mcp serve`) use `@passthrough_options` to expose `-q/--quiet` and `--no-color`, forwarding them to `_runner.run_repo_argv` (`NO_COLOR=1` in child env) and local Rich consoles/banners.

> Note: `sakthai lead capture` retains `-q` as shorthand for `--query` and is excluded from `-q/--quiet`.

---

## 3. Standard Exit Codes

| Constant | Exit Code | Meaning |
| :--- | :---: | :--- |
| `EXIT_OK` | `0` | Command succeeded (`ok: true`). |
| `EXIT_ERROR` | `1` | Runtime error, verification failure, or command-level failure (`ok: false`). |
| `EXIT_USAGE` | `2` | Invalid arguments, Click `UsageError` / `NoSuchCommand`, or `--json` confirmation missing (`CONFIRMATION_REQUIRED`). |
| `EXIT_NOT_READY` | `3` | Subsystem preflight / readiness check failed (`sak doctor`, `sak status`, and `sak run --dry-run --json`, which exits 1 without `--json`). |
| `EXIT_INTERRUPTED` | `130` | Interrupted by `SIGINT` / `Ctrl+C`, end of input at a prompt, or a confirmation whose refusal aborts the command, with or without `--json`. A command that handles a refusal itself keeps its own code: `sak doctor --fix` exits 1 when the provider check failed and nothing was saved. |

---

## 4. Root JSON Error Boundary

`SakThaiGroup.main()` detects `--json` **before** `--` (the POSIX end-of-options separator) lazily — without importing `sakthai.cli._output` or command submodules during normal `--version` / `--help` invocations — so that even Click-level parse errors (`NoSuchCommand`, `UsageError`, `MissingParameter`), `click.Abort`, and uncaught exceptions emit a valid `sak.cli/v1` error envelope on `stdout` with the matching standard exit code (`2`, `130`, or `1`).

Arguments appearing after `--` (for example `sak repo run my-task -- --json`) belong to the target child script and do not trigger the root Click JSON error wrapper.

### Error hints

`error.hint` names the next step for these codes. Plain-text mode prints it under the error.

| `error.code` | Hint |
| :--- | :--- |
| `AGENT_ERROR` | `sak run --dry-run` |
| `AUTH_ERROR` | `sak auth login`, then `sak auth status` |
| `NOT_READY` | `sak doctor --fix` |
| `GATEWAY_UNREACHABLE` | `sak gateway serve`, or `--url` |

Secrets are removed from `error.message` and `error.details` before they are written.

### File and database errors

Without `--json`, an unreadable file or a damaged `memory.db` prints a one-line error and exits 1. Set `SAK_DEBUG=1` to see the traceback.

---

## 5. Piped input

`sak run`, `sak "<task>"` and bare `sak` accept piped text, for example `git diff | sak "review this"`. The text reaches the model as quoted data, separate from the task. Input over 256 KiB is cut with a warning, and binary input (any NUL byte, or more than 30% undecodable or control characters) is a usage error.

---

## 6. `sak run --json`

`sak run --json "<task>"`, `sak --json "<task>"` and `git diff | sak --json` are the same command. `data` holds:

| Field | Type | Description |
| :--- | :--- | :--- |
| `dry_run` | `boolean` | `false` for a run, `true` for `--dry-run`. |
| `answer` | `string` | The final reply. |
| `persona` | `string \| null` | The `--persona` value. |
| `provider`, `model` | `string` | What the run resolved to. Ollama is reported as `openai`, the API it is called through. |
| `session_id` | `string \| null` | The saved log, for `sak sessions show` and `sak chat --resume`. `null` if it could not be saved. |
| `stop_reason`, `iterations` | `string`, `number` | How the run ended and how many model calls it took. |
| `tool_calls` | `object[]` | `name`, `input`, `is_error` and `elapsed` (seconds) of each call. |
| `usage` | `object` | `input_tokens`, `output_tokens` and `total_tokens`. |

- Secrets are removed from the payload, `answer` included.
- With `--optimize`, `stop_reason` is the final status, `usage` and `session_id` are `null`, and `optimizer` holds every round.
- With `--dry-run`, `data` is the preflight report instead: `dry_run`, `persona`, `provider`, `model`, `credential_source`, `credentials_ok`, `runnable`, `tool_count`, `tools`, `stdin_chars`, `skills` (`resolved`, `missing`) and `problems`. Any problem makes `ok` false, with exit code 3.
- `--verbose` writes to `stderr`. `--stream` and `--sandbox` cannot be used with `--json` (exit code 2).
- A failed run has `error.code` `AGENT_ERROR`. Ctrl-C has `INTERRUPTED`, with exit code 130.
- Without `--json`, `-q` prints the answer alone.

`sak mcp ping --json` reports each server's `status` as `pong`, `no_pong`, `misconfigured` or `error`. As in text mode it exits 0 when a server does not answer, so compare `reachable` with `count`.

---

## 7. Migrating Scripts from Pre-`sak.cli/v1`

Replace direct indexing of the top-level JSON output:

```python
# Before
payload = json.loads(stdout)
```

with unwrapping `envelope["data"]`:

```python
# After (recommended)
envelope = json.loads(stdout)
assert envelope["schema"] == "sak.cli/v1"
payload = envelope["data"]
```

Or pass `--legacy-json` / set `SAK_JSON_LEGACY=1` during transitional periods.
