# Ideas from External Repos: Brainstorm Plan

> **Status:** Brainstorm only. No tasks are started. Revised 2026-12-11 after checking what Sak already has. Each idea needs an owner decision before it becomes an implementation plan.

**Goal:** Map six public repos to what Sak already has, and list only the real gaps with a recommendation for each.

**Sources reviewed (READMEs and repo metadata, 2026-12-11):**
- `google-labs-code/stitch-sdk`: TypeScript SDK that generates UI screens from text prompts and extracts HTML and screenshots.
- `google-labs-code/stitch-skills`: Agent Skills for the Stitch MCP server (`https://stitch.googleapis.com/mcp`, key via `X-Goog-Api-Key`).
- `google-labs-code/stax`: Evaluation platform. Spring Boot, Pub/Sub, MySQL, Terraform on GCP.
- `huggingface/mcp-bench`: Benchmark for tool-using LLM agents over MCP servers. Needs vLLM.
- `huggingface/is-it-agentic-enough` (`agent-eval`): Measures how a coding agent uses a library (tokens, seconds, errors, CLI versus hand-written code). Runs as Hugging Face Jobs.
- `huggingface/screenenv`: Docker-based Ubuntu XFCE desktop sandbox with an MCP server for GUI automation.

**Constraints (from the gateway plan and this machine):**
- $0.00 cost for gateway work. No paid GCP infrastructure by default.
- No access to `~/.sakthai/memory.db` without an approved adapter.
- No secrets in code, manifests or repos.
- This WSL machine is CPU-only, about 5 GB RAM, no Docker installed.

---

## What Sak already has (checked 2026-12-11)

| Area | Existing piece | Where |
|---|---|---|
| Agent evals | `EvalRecord` written to `~/.sakthai/eval.jsonl`, `summarize_evals`, `sakthai eval` CLI | `personas/sakthai/agent/eval.py`, `CLAUDE.md` |
| Eval tasks | lm-eval style tasks (JSON validity, key checks, numeric range) with datasets | `evaluation_tasks/` |
| Eval dashboard | Dashboard with interactive runner and memory curation | `apps/sak_agent_dashboard/` (plan 26) |
| Evals for models | Sakthai 0.5B eval and improvement plan | `PLAN.md` sub-plans |
| MCP server + client | Inbound MCP server, outbound MCP client, registry check | `personas/sakthai/mcp/` |
| MCP gateway | Read-only FastAPI gateway, 27 tests passing | `services/sak-mcp-gateway/` |
| Browser automation | Playwright with `browser_reaper.py` for launch flags and sandbox isolation | `personas/saksit/agent/browser_reaper.py` |
| Container sandbox | `sakthai run --sandbox` re-runs inside `Dockerfile.sandbox` | `CLAUDE.md`, `Dockerfile.sandbox` |
| Stitch design skills | Nine SakSee skills: `stitch-react-components`, `stitch-loop`, `stitch-code-to-design`, `stitch-manage-design-system`, `stitch-react-native`, `stitch-upload-to-stitch` and others | `personas/saksee/skills/SakSee-stitch-*` |
| Syncfusion skills | `agent-onboarding` skill | `.claude/skills/agent-onboarding` |

---

## Ideas (revised)

### Idea 1: Library-usage metrics for agent evals (from `is-it-agentic-enough`)
- **Already have:** `EvalRecord` and `summarize_evals` record per-run results.
- **Gap:** Sak does not record how an agent uses a library: CLI versus hand-written code, tool-call error rate, and tokens per task. Check the fields in `EvalRecord` before assuming which metrics are missing.
- **Where:** Extend `personas/sakthai/agent/eval.py` and the existing `sakthai eval` command. Do not build a second harness.
- **Effort:** Small to medium.
- **Risk:** Its `transformers` profile runs agents with bypassed permissions. Copy the metrics, not the runner.
- **Recommendation:** Do first. It extends existing code and needs no new infrastructure.

### Idea 2: MCP tool-use tasks in `evaluation_tasks/` (from `mcp-bench`)
- **Already have:** `evaluation_tasks/` with lm-eval tasks, but none that call MCP tools.
- **Gap:** Multi-step tasks that need MCP tool calls, scored on whether the right tool was called and the result used.
- **Effort:** Medium for the tasks. Large if run with vLLM.
- **Risk:** Hardware. The README's default model is too heavy for this CPU-only machine.
- **Recommendation:** Write the task files now, run them later on a GPU host.

### Idea 3: Eval pipeline (from `stax`)
- **Already have:** `sakthai eval`, `evaluation_tasks/`, and the dashboard runner (plan 26). These already cover the pattern: jobs, results and a view.
- **Gap:** Little. Stax's extra parts (Pub/Sub, MySQL, Cloud Run) are the costly, cloud-only part.
- **Recommendation:** Drop as a separate idea. Use the existing pipeline.

### Idea 4: Stitch skills and MCP (from `stitch-skills`)
- **Already have:** Nine SakSee Stitch skills, which overlap almost fully with this repo.
- **Gap:** Whether the Stitch MCP server (`https://stitch.googleapis.com/mcp`) is connected in this environment. Not verified. Check `claude mcp list` before assuming it is.
- **Effort:** Small: connect the MCP server if it is missing, with the key kept in the environment.
- **Risk:** Prompts and designs go to Google's service. Do not send private product or family content.
- **Recommendation:** Check the current MCP connection first. Do not install the skills again.

### Idea 5: Programmatic screen generation (from `stitch-sdk`)
- **Already have:** `SakSee-stitch-code-to-design` and `SakSee-stitch-react-components` cover the generate-and-extract workflow through MCP.
- **Gap:** A script-level SDK for CI, which is new only if the MCP path is not enough.
- **Recommendation:** Drop unless a CI need appears. Same data concern as Idea 4.

### Idea 6: Desktop GUI sandbox (from `screenenv`)
- **Already have:** Playwright with `browser_reaper.py`, and `sakthai run --sandbox` on `Dockerfile.sandbox`.
- **Gap:** Full XFCE desktop control, which goes beyond the browser. Only needed if browser checks are not enough.
- **Risk:** Its MCP mode gives an agent full desktop control. Keep it inside the container, off the host network.
- **Effort:** Medium. Needs Docker, which is not installed here.
- **Recommendation:** Defer. Browser checks cover most cases.

---

## Summary

| # | Idea | Already in Sak | Gap | Recommendation |
|---|------|----------------|-----|----------------|
| 1 | Library-usage metrics | `sakthai eval`, `EvalRecord` | Library-usage and error metrics | Do first, extend existing code |
| 2 | MCP tool-use eval tasks | `evaluation_tasks/` | No MCP tool tasks | Write tasks now, run on GPU later |
| 3 | Eval pipeline | eval CLI, dashboard runner | Little | Drop |
| 4 | Stitch skills and MCP | 9 SakSee Stitch skills | MCP connection unverified | Check the connection only |
| 5 | Screen generation SDK | Stitch skills via MCP | Only for CI | Drop unless CI needs it |
| 6 | Desktop GUI sandbox | Playwright, `--sandbox` | Full desktop control | Defer: needs Docker |

## Decisions needed from the owner
1. Start with Idea 1 (recommended), or another?
2. Is the Stitch MCP server already connected in your Claude Code setup? If not, may I connect it with a key in the environment (Idea 4)?
3. When will Docker be enabled here? It blocks Idea 6 and the gateway's container deploy.

## Ledger
- Ruling: Revised the ideas after checking the repo. The first version missed existing eval code, the eval tasks, the browser sandbox and nine Stitch skills. Cost if wrong: some overlap claims could still be inaccurate, because I searched by name and did not read every module.
- Ruling: Treated this as a brainstorm document, not an implementation plan. Cost if wrong: a task plan would need to be written next.
- Ruling: Did not commit this file. Cost if wrong: it stays uncommitted until the owner decides.
- Ruling: Reviewed the external repos through their READMEs and metadata only. Cost if wrong: a detail that only lives in the source could be missed.
