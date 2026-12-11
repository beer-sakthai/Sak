# Production Plan: External Repo Ideas

> **Status (2026-12-11):** Approved by owner ("process all"). Branch `feat/eval-tool-metrics`, commit `30bc03b`, not pushed.
>
> | Phase | Result |
> |---|---|
> | 0. Baseline | Full suite **did not finish** on the laptop (killed at 25 min, 14%). Targeted suite run instead: eval, agent loop, CLI eval, web API, persona parity: **all pass**. Full suite left for CI. |
> | 1. Tool metrics | **Done.** `EvalRecord` gained `tool_error_count` and `tool_names`. Unknown-tool calls now count as errors. Targeted tests pass. Persona copies synced. |
> | 2. MCP tool-use tasks | **Written and graded.** 12 cases, grader tests pass (7/7). Local-model smoke run **not done**: `llama3.2:1b` did not finish loading on this laptop (900 s and 950 s timeouts). Run on Colab or Kaggle instead. |
> | 3. Stitch check | **Not connected.** No Stitch entry in `~/.claude.json` or any `.mcp.json`. Needs your Stitch API key. |
>
> Still pending: Phase 2 GPU run (needs your Colab or Kaggle account), Stitch key, GPU budget cap.

**Goal:** Ship the two worthwhile ideas (library-usage metrics and MCP tool-use eval tasks), with the rest deferred, at $0 cash cost on this machine.

## 1. What we ship and what we don't

| Item | Ship? | Reason |
|---|---|---|
| Idea 1: library-usage and error metrics in `sakthai eval` | **Yes, first** | Extends existing code. No new dependency. |
| Idea 2: MCP tool-use eval tasks in `evaluation_tasks/` | **Yes, second** | Tasks are plain files. Running them on a GPU is a separate, later decision. |
| Idea 4: verify the Stitch MCP connection | **Check only** | Nine Stitch skills already exist locally. |
| Idea 3, 5 | No | Covered by existing code, or only for a CI need that doesn't exist yet. |
| Idea 6: desktop GUI sandbox | No, for now | Needs Docker, not installed. Browser checks cover most cases. |

## 2. How we do it

**Approach:** Build in-house on existing code. Use the external repos as reference designs, not as dependencies.

Reason: `mcp-bench` has **no license**, so its code cannot be copied or vendored. `is-it-agentic-enough` and `stitch-skills` are Apache-2.0, so we could reuse them, but Sak only needs a small part of each.

### Phase 0: Preconditions (1 to 2 hours)
- [ ] Confirm the owner's decisions (Idea 1 first; Stitch key use yes/no).
- [ ] Record a baseline: run `sakthai eval` on the current code and save the output.
- [ ] Confirm the test suite is green: `uv run pytest tests/ -m "not integration"`.

### Phase 1: Library-usage metrics (2 to 4 days of work)
1. Read `personas/sakthai/agent/eval.py` and `EvalRecord`. List which fields already exist.
2. Add the missing fields only: tool-call count, tool-error count, CLI-versus-code split, tokens per task. Write a failing test for each first (TDD).
3. Extend `summarize_evals` to report them. Keep old records readable (additive change only, per `CLAUDE.md`).
4. Run `make sync-personas`, because `agent/` is mirrored into the five persona copies.
5. Verify: rerun the Phase 0 baseline and compare. Existing numbers must not change.

**Expected result:** `sakthai eval` shows the new fields, and every old test passes.

### Phase 2: MCP tool-use eval tasks (3 to 5 days of work)
1. Write 10 to 20 tasks in `evaluation_tasks/` that need MCP tools (for example, the gateway's `sak_health_status`). Each task has a clear pass check.
2. Write a grader in `graders.py` that checks the right tool was called and its result used.
3. Run the tasks with a **small local model** only as a smoke test. The local model here is slow (see the runbook: cold start about 5 min).
4. Run the full set later on a GPU host (see cost below).

### Phase 3: Stitch MCP check (30 minutes)
- [ ] Run `claude mcp list` and confirm whether `stitch` is connected.
- [ ] If not connected, add it with the key in an environment variable. Never in `.mcp.json` or git.

## 3. How much it costs

| Item | Cost | Basis |
|---|---|---|
| Code work (Phases 0 to 3) | **$0 cash** | Local machine and tools. |
| Local model runs | **$0 cash** | Ollama on this machine. Costs time, not money. |
| Full MCP eval on a GPU host | **Not verified** | Depends on the provider and hours. Get a quote before running. |
| Hugging Face Jobs (agent-eval runner) | **Not verified** | Paid compute. Check the HF pricing page before using. |
| Stitch API usage | **Not verified** | Check Stitch pricing before any call. Phase 3 only checks the connection. |
| Docker (for Idea 6, later) | $0 | Free for this use. Installing it takes time. |

**Budget cap:** $0 until the owner approves a GPU or HF Jobs run. Any paid run needs a written estimate first.

## 4. How long

These are **my estimates**, not measured. Actual times depend on test failures and how much existing code I find.

| Phase | Estimate | Confidence |
|---|---|---|
| 0. Preconditions | 1 to 2 hours | High |
| 1. Library-usage metrics | 2 to 4 days | Medium |
| 2. MCP tool-use tasks | 3 to 5 days | Low (task design takes judgment) |
| 3. Stitch check | 30 minutes | High |
| **Total (local work)** | **about 1.5 to 2 weeks part-time** | Medium |

Full MCP eval run on a GPU host: unknown until quoted.

## 5. If something goes wrong

| What goes wrong | Signal | Fix |
|---|---|---|
| Phase 1 changes old `sakthai eval` numbers | Phase 0 baseline differs | Revert the commit. Add the new fields behind a flag, default off. |
| New fields break old records | Old `eval.jsonl` lines fail to parse | Make every new field optional. Add a test with an old-format record. |
| Persona copies drift | `python3 scripts/sync_personas.py --check` reports drift | Run `make sync-personas`. Never edit copies by hand. |
| MCP tasks are flaky | Same task passes and fails across runs | Fix the grader first. Drop any task that can't be made deterministic. |
| Local model too slow to test Phase 2 | Timeouts (see runbook) | Keep `keep_alive` warm. Or test the grader with recorded outputs instead of a live model. |
| A GPU run costs more than expected | Provider bill | Stop the job. Set a spend limit before starting. Cap tasks per run. |
| Stitch key leaks | Key in a file or log | Revoke the key in Stitch settings, rotate it, and remove the file from git history. |
| CI fails after the change | `ci.yml` red | Revert the PR (never merge a failing one; `CLAUDE.md` says never merge). |

**Rollback for each phase:** each phase is its own commit (or PR). Revert that commit. Phase 2 tasks are separate files, so deleting them is a clean rollback. No data is migrated, so nothing needs restoring.

## 6. Is there a better idea?

**Yes, for Idea 1: use in-house metrics, not `is-it-agentic-enough`.** Its Apache-2.0 license allows reuse, but it runs agents with bypassed permissions and expects its own profile setup. Adding metrics to `sakthai eval` gets most of the value with no new runner and no new risk.

**For Idea 2: write our own tasks, and skip `mcp-bench` code.** It has no license, so we can't reuse it. Its *task design* is still a useful reference.

**For Idea 4: keep the existing SakSee Stitch skills.** They cover the same workflow. The `stitch-skills` repo is active (last push 2026-12-10, 17,798 stars, Apache-2.0). Compare our copies with the upstream repo to see whether they are behind.

**Not a better idea, just a different one:** `stax` is a full evaluation platform. For Sak it would add cloud cost and a second stack. Not recommended.

## 7. Support

| Repo | License | Activity | Support channel | Notes |
|---|---|---|---|---|
| `google-labs-code/stitch-skills` | Apache-2.0 | Pushed 2026-12-10; 11 open issues | GitHub issues | Most active. Official Google Labs org. |
| `google-labs-code/stitch-sdk` | Apache-2.0 | Pushed 2026-11-05; 12 open issues | GitHub issues; npm | Official. Last push about five weeks ago. |
| `google-labs-code/stax` | Apache-2.0 | Pushed 2026-11-13; 0 open issues | GitHub issues | Official. Not needed. |
| `huggingface/is-it-agentic-enough` | Apache-2.0 | Pushed 2026-08-27; 0 open issues | GitHub issues; `SECURITY.md` | Has a security policy. |
| `huggingface/screenenv` | MIT | Pushed 2026-09-24; 4 open issues | GitHub issues; PyPI | Permissive. |
| `huggingface/mcp-bench` | **None (no license)** | Pushed 2025-09-12; 6 stars | GitHub issues | **Stale and unlicensed.** Reference only. |

**Support for Sak itself:** Sak's own support is GitHub issues in this repo and the `CLAUDE.md` and `PLAN.md` process. No vendor SLA applies to any of these repos. Official orgs (Google Labs, Hugging Face) give no response-time commitment. Treat them as community support.

## 8. Decisions needed from the owner
1. Approve Phase 1 (Idea 1) as the first build?
2. Approve Phase 2 task design, with runs limited to the local model until a GPU budget is approved?
3. Is the Stitch MCP connection wanted? If yes, may I check it and connect it with a key kept in the environment?
4. Approve a GPU or HF Jobs budget, and what cap?

## Ledger
- Ruling: Built in-house instead of depending on the external repos. Cost if wrong: more code to maintain ourselves.
- Ruling: Did not copy `mcp-bench` code because it has no license. Cost if wrong: its task design gets reimplemented from scratch.
- Ruling: Time and cost figures are estimates, except $0 cash for local work. Cost if wrong: schedule slips; GPU and HF costs stay unknown until quoted.
- Ruling: Left Docker/GUI sandbox (Idea 6) out of this plan. Cost if wrong: a desktop-level test need arrives later and must wait for Docker.
