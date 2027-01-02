# 🏠 House of Sak — Sak Family Agent

<p align="center">
  <img src="docs/images/house-of-sak-hero.jpg" alt="House of Sak — Sak Family Agent Command Center: Six companion robots collaborating in a high-tech minimalist environment" width="100%">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
    <img alt="House of Sak — Sak Family Agent Banner" src="docs/images/banner-light.svg" width="100%">
  </picture>
</p>

---

## ⚡ System Status Bar

<p align="center">
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/ci.yml?query=branch%3Amain"><img alt="CI" src="https://github.com/beer-sakthai/Sak/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/dependency-audit.yml?query=branch%3Amain"><img alt="Dependency audit" src="https://github.com/beer-sakthai/Sak/actions/workflows/dependency-audit.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/subprojects.yml?query=branch%3Amain"><img alt="Sub-project tests" src="https://github.com/beer-sakthai/Sak/actions/workflows/subprojects.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/pylint.yml?query=branch%3Amain"><img alt="Pylint" src="https://github.com/beer-sakthai/Sak/actions/workflows/pylint.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/multi-lint-action.yml?query=branch%3Amain"><img alt="Multi-Linter" src="https://github.com/beer-sakthai/Sak/actions/workflows/multi-lint-action.yml/badge.svg?branch=main"></a>
  <a href=".github/workflows/ci.yml"><img alt="Coverage: at least 99.8%, enforced in CI" src="https://img.shields.io/badge/coverage-%E2%89%A599.8%25%20enforced-16A34A"></a>
  <br>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/bandit.yml?query=branch%3Amain"><img alt="Bandit" src="https://github.com/beer-sakthai/Sak/actions/workflows/bandit.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/codeql.yml?query=branch%3Amain"><img alt="CodeQL" src="https://github.com/beer-sakthai/Sak/actions/workflows/codeql.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/beer-sakthai/Sak/actions/workflows/secret-scan.yml?query=branch%3Amain"><img alt="Secret Scan" src="https://github.com/beer-sakthai/Sak/actions/workflows/secret-scan.yml/badge.svg?branch=main"></a>
  <a href="https://securityscorecards.dev/viewer/?uri=github.com/beer-sakthai/Sak"><img alt="OpenSSF Scorecard" src="https://api.securityscorecards.dev/projects/github.com/beer-sakthai/Sak/badge"></a>
  <br>
  <a href="pyproject.toml"><img alt="Package version 2.8.0" src="https://img.shields.io/badge/package_version-2.8.0-2563EB"></a>
  <img alt="Python 3.11 | 3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&amp;logoColor=white">
  <a href="#-the-six-personas"><img alt="6 personas" src="https://img.shields.io/badge/personas-6%20online-7C3AED"></a>
  <a href="#-the-six-personas"><img alt="485 skills" src="https://img.shields.io/badge/skills-485%20on--disk-10B981"></a>
  <a href="#-development--verification"><img alt="360 pytest test files + 30 dashboard suites" src="https://img.shields.io/badge/tests-360%20pytest%20files%20%2B%2030%20dashboard%20suites-brightgreen"></a>
  <a href=".github/workflows/"><img alt="139 GitHub Actions workflows" src="https://img.shields.io/badge/workflows-139%20SHA--pinned-0EA5E9"></a>
  <a href="LICENSE"><img alt="License: custom IP license" src="https://img.shields.io/badge/license-custom%20IP%20license-4B5563"></a>
</p>

> **Metrics in this README are generated.** The persona, skill, test-file, and workflow
> counts below come from [`docs/metrics-snapshot.json`](docs/metrics-snapshot.json),
> produced by `scripts/gen_readme_metrics.py`. Refresh them with
> `uv run python scripts/gen_readme_metrics.py`; CI fails when the snapshot is stale.

| Subsystem | Scope / Target | Live Status | Architectural Invariant |
| :--- | :--- | :---: | :--- |
| 🔁 **Core Loop** | Local-first tool loop (`agent/loop.py`) | `🟢 ACTIVE` | Provider-agnostic retries, preflight & streaming |
| 👥 **Personas** | 6 Family Agents (`personas/<name>/`) | `🟢 6/6 ONLINE` | `SakThai` · `SakSee` · `SakJules` · `SakKing` · `SakSit` · `SakTan` |
| 🧩 **Skills Catalog** | 485 On-Disk Skills (461 persona overlays + 24 shared) | `🟢 STANDARDIZED` | Structured `Sak<Agent>-<domain>-<topic>` taxonomy |
| 🧠 **Memory Store** | SQLite per Persona (`~/.sakthai/`) | `🟢 PERSISTENT` | Sharded persistence, Memory Studio & `sakthai memory family` |
| 🖥️ **Interactive TUI** | Live Textual terminal (`sak chat --ui tui`) | `🟢 LIVE TUI` | Two-phase tool timers & `ConfirmModalScreen` risk gate |
| ⏱️ **Quota Sentinel** | Free-tier rate limiter (`sakthai.agent.quota`) | `🟢 QUOTA SENTINEL` | Sliding window + SQLite PT reset & 3-tier cascade |
| 🌈 **CLI Output Contract** | Standard envelope, JSON schema & Rainbow UI | `🟢 CONTRACT ENFORCED` | `sak.cli/v1` envelope, exit codes (0/1/2/3/130), `--json`, `-q`, `--no-color` |
| 🧪 **Test Quality** | 360 pytest files (`tests/`, 8,236 tests collected) + 30 dashboard suites | `🟢 PASS (≥99.8%)` | Enforced strict coverage floor (`--cov-fail-under=99.8`) |
| 🛡️ **Security Gates** | Concentric Guardrails, DLP, Secret Scan, CodeQL & Bandit | `🛡️ ENFORCED` | Safe execution, credential isolation & automated scanning |
| 🏋️ **Model Training & Serving** | LoRA SFT recipes & Ollama export (`training/`, `sakthai train`) | `🟢 OPERATIONAL` | Offline-first fine-tuning & Ollama local deployment |
| 🚪 **Runtime Gateway** | OpenAI-compatible & REST API (`sakthai.gateway`) | `🟢 RUNTIME READY` | SSE streaming, Team Visualizer, Memory Studio & DLP |
| 🧭 **Evaluation Framework** | 5-Pillar Persona Readiness & Fleet Audit (`sakthai eval`) | `🟢 5-PILLAR PARITY` | Soul, Skills, Memory, Safety & Audit composite scoring |
| 🎯 **Optimizer & Graders** | Evaluator-Optimizer Engine & Unified Graders (`sakthai run --optimize`, `eval bench`) | `🟢 INTEGRATED` | Iterative refinement rubrics, CodeGrader & ModelGrader |
| ⚙️ **CI/CD Automation** | 139 SHA-Pinned Workflows, AutoHeal-CI, Daily Dependabot & PR Automations | `⚙️ HARDENED` | Zero-secret native scanners, daily dependency updates (`interval: "daily"`) & manual user review |

---

## 🚀 SakThai Model Family — Training, Benchmarks & Live Status

<p align="center">
  <a href="https://huggingface.co/Nanthasit/sakthai-context-4b-tools-sft-v9"><img alt="Flagship: SakThai-4B-V9" src="https://img.shields.io/badge/flagship-SakThai--4B--V9-FFD700"></a>
  <a href="https://huggingface.co/spaces/Nanthasit/sakthai-leaderboard"><img alt="Leaderboard" src="https://img.shields.io/badge/leaderboard-live-16A34A"></a>
  <a href="https://huggingface.co/collections/Nanthasit/sakthai-model-family-6a64745450b12d421c1f9f02"><img alt="Family collection" src="https://img.shields.io/badge/family-collection-2563EB"></a>
  <a href="https://huggingface.co/datasets/Nanthasit/sakthai-cycle-suite-v1"><img alt="Canonical dataset: cycle-suite-v1 v2.0.5" src="https://img.shields.io/badge/dataset-cycle--suite--v1%20v2.0.5-7C3AED"></a>
</p>

> **Cost Policy**: $0.00 USD (Local CPU/GPU, free-tier Colab/Kaggle T4 & Hugging Face / ZeroGPU)
>
> **Cycle Framework**: Sak 6-Stage Growth Cycle (`💭 Dream ➔ 🌟 Hope ➔ ❤️ Care ➔ 🎉 Joy ➔ 🛡️ Trust ➔ 🚀 Growth`)
>
> **Licences**: the 4B, 1.5B and 0.5B models in the table are Apache-2.0. **The 3B models are non-commercial** (Qwen Research License).

### 🏆 Results (checked against Hugging Face on 2027-01-02)

Pick one model per size: the rows in bold. The [live leaderboard](https://huggingface.co/spaces/Nanthasit/sakthai-leaderboard) is the source for these scores and may be newer.

| Model | Status | Base | bench-v2 (500): selection / strict / held-out | BFCL v3: correct call (AST) | BFCL v3: no needless call |
| :--- | :--- | :--- | :---: | :---: | :---: |
| [`sakthai-context-4b-tools-sft-v9`](https://huggingface.co/Nanthasit/sakthai-context-4b-tools-sft-v9) ([GGUF](https://huggingface.co/Nanthasit/SakThai-4B-V9-GGUF)) | **🏆 Flagship · SakThai-4B-V9** | Qwen3-4B | — | **91.1%** | 88.8% |
| [`sakthai-context-3b-merged-v8.1`](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v8.1) ([GGUF](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v8.1-GGUF)) | **🥇 Best 3B** | Qwen2.5-3B | 86.0% / 30.3% / 82.9% | **86.5%** | 78.8% |
| [`sakthai-context-3b-merged-v8`](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v8) | Superseded by v8.1 | Qwen2.5-3B | — | 83.6% | 80.4% |
| [`sakthai-context-3b-tools-sft-v6`](https://huggingface.co/Nanthasit/sakthai-context-3b-tools-sft-v6) ([merged](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v6)) | Superseded | Qwen2.5-3B | 89.4% / 34.0% / 90.2% | 77.3% | 75.4% |
| [`sakthai-context-3b-tools-sft-v5`](https://huggingface.co/Nanthasit/sakthai-context-3b-tools-sft-v5) | Superseded | Qwen2.5-3B | 90.0% / 33.7% / 85.4% | 71.3% | 69.6% |
| [`sakthai-context-3b-tools-sft-v4`](https://huggingface.co/Nanthasit/sakthai-context-3b-tools-sft-v4) ([merged](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v4)) | Superseded | Qwen2.5-3B | 90.6% / 34.3% / 92.7% | 73.8% | 73.3% |
| [`sakthai-context-3b-tools-sft-v3`](https://huggingface.co/Nanthasit/sakthai-context-3b-tools-sft-v3) ([merged](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v3)) | Superseded | Qwen2.5-3B | 88.6% / 34.7% / 78.0% | 74.3% | 60.0% |
| [`sakthai-context-3b-tools-sft-v2`](https://huggingface.co/Nanthasit/sakthai-context-3b-tools-sft-v2) ([merged](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v2)) | Superseded | Qwen2.5-3B | 88.4% / 33.0% / 85.4% | 70.4% | 60.4% |
| [`sakthai-context-3b-merged-v1`](https://huggingface.co/Nanthasit/sakthai-context-3b-merged-v1) | Superseded | Qwen2.5-3B | 89.0% / 36.7% / 85.4% | 68.8% | 59.6% |
| [`sakthai-context-1.5b-tools-sft-v7`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v7) | **⚖️ Best 1.5B** | Qwen2.5-1.5B | 90.6% / 32.3% / 90.2% | **65.6%** | 72.5% |
| [`sakthai-context-1.5b-tools-sft-v8`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v8) | Experiment, below v7 | Qwen2.5-1.5B | 90.4% / 31.0% / 90.2% | 55.3% | 70.0% |
| [`sakthai-context-1.5b-tools-sft-v6`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v6) | Experiment, below v7 | Qwen2.5-1.5B | 88.8% / 31.0% / 82.9% | 57.8% | 70.4% |
| [`sakthai-context-1.5b-tools-sft-v5`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v5) | Experiment, below v7 | Qwen2.5-1.5B | 88.4% / 31.3% / 78.0% | 59.6% | 59.6% |
| [`sakthai-context-1.5b-tools-sft-v4`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v4) | Superseded | Qwen2.5-1.5B | 90.0% / 31.3% / 87.8% | 61.3% | 60.0% |
| [`sakthai-context-1.5b-tools-sft-v3`](https://huggingface.co/Nanthasit/sakthai-context-1.5b-tools-sft-v3) | Superseded | Qwen2.5-1.5B | 90.2% / 31.7% / 85.4% | 61.4% | 55.8% |
| [`sakthai-context-0.5b-tools-sft-v8`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v8) ([merged](https://huggingface.co/Nanthasit/sakthai-context-0.5b-merged-v8)) | **⚡ Best 0.5B** | Qwen2.5-0.5B | 84.4% / 32.0% / 78.0% | **47.6%** | 50.8% |
| [`sakthai-context-0.5b-tools-sft-v10`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v10) | Experiment, below v8 | Qwen2.5-0.5B | 83.6% / 31.0% / 73.2% | 44.4% | 65.8% |
| [`sakthai-context-0.5b-tools-sft-v9`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v9) ([merged](https://huggingface.co/Nanthasit/sakthai-context-0.5b-merged-v9)) | Newer, but below v8 | Qwen2.5-0.5B | 83.8% / 30.7% / 85.4% | 44.3% | 67.1% |
| [`sakthai-context-0.5b-tools-sft-v7`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v7) | Experiment | Qwen2.5-0.5B | 84.2% / 30.7% / 82.9% | — | — |
| [`sakthai-context-0.5b-tools-sft-v6`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v6) | Experiment | Qwen2.5-0.5B | 83.6% / 34.7% / 87.8% | 43.4% | 47.9% |
| [`sakthai-context-0.5b-tools-sft-v5`](https://huggingface.co/Nanthasit/sakthai-context-0.5b-tools-sft-v5) | Superseded | Qwen2.5-0.5B | 86.0% / 35.7% / 85.4% | 46.3% | 46.3% |

- **BFCL v3** is Berkeley's public test: 1,240 non-live Python questions, scored here with our own copy of the scorer. The official scorer gives SakThai-4B-V9 91.9%. Nothing has been submitted to the official leaderboard.
- **Against plain Qwen:** SakThai-4B-V9 is about equal to plain Qwen3-4B at calling tools (91.1% against 91.4%). `3b-merged-v8.1` scores 86.5% against 84.1% for plain Qwen2.5-3B, a lead that may be chance, but is clearly better at not calling a tool when none fits (78.8% against 64.6%).
- **Give SakThai-4B-V9 an "ask first" rule** before connecting tools that send, spend, publish, change or delete. Without a system message, its Q4 file acted without asking on 20 of 22 risky requests; with the rule, 0 of 22. The rule is on the [model card](https://huggingface.co/Nanthasit/sakthai-context-4b-tools-sft-v9).
- **Some "no needless call" scores are probably too high.** Dataset v1.6.0 to v1.8.0 used tool names from that test. This affects `3b-v4` to `v6`, `1.5b-v6` to `v8`, and `0.5b-v9` and `v10`.
- **Do not use `3b-tools-sft-v7`.** Its training was stopped because the data was faulty.

Full history: [`sakthai-bench-v2` results](https://huggingface.co/datasets/Nanthasit/sakthai-bench-v2/tree/main/results) · [`eval_results`](https://huggingface.co/datasets/Nanthasit/eval_results) · [SakThai 4B World Showdown](https://huggingface.co/spaces/Nanthasit/sakthai-4b-showdown)

### 🛠️ Training & Eval Pipeline

- **Data**: [`sakthai-cycle-suite-v1`](https://huggingface.co/datasets/Nanthasit/sakthai-cycle-suite-v1) **v2.0.5**: 18,714 rows in 14 tracks. The models above were trained on v2.0.1 or earlier. Do not train on v1.9.0, whose `tool_schema_variety` track has wrong labels. The dataset card has the full version history.
- **Recipe**: LoRA / QLoRA, rank 16, mostly on free Colab/Kaggle T4. Settings differ per model and are on each model card; scripts are in `training/` and `training/hf-jobs/`.
- **Eval**: `sakthai-bench-v2` (500 tool-calling samples, multiset-selection-v2 scorer) and **BFCL v3** (non-live AST + irrelevance, n=1240). SakThai-4B-V9 has not taken bench-v2 yet.

### 🧪 Evaluation Harness (`evaluation_tasks/sakthai_eval/`)

- **Tool-Call Benchmark**: Validates JSON tool argument extraction and exact-match dispatch.
- **Context Benchmark**: Tests long-context retrieval and summarization cohesion.
- **Math Reasoning Dataset**: Prompts require a `<scratchpad>` trace and an exact final numeric answer (for example, the muffin arithmetic check).

### 🔄 25-Round Generative AI Self-Improving Loop (planned)

The repository currently ships the evaluation harness and benchmark datasets only.
The loop below is planned work, not implemented behaviour.

1. **Synthetic Generation**: Model produces challenging reasoning and tool-use queries.
2. **Teacher Verification**: Programmatic Python assertions and calculator checks verify intermediate steps.
3. **ORPO / DPO Alignment**: Iterative preference optimization for 25 rounds.
4. **Hub Publication**: Verified weights and evaluation reports pushed to Hugging Face Hub (`hf upload`).

> **Six personas, one shared runtime.**
> House of Sak is a local-first, provider-agnostic AI agent workspace combining a durable SQLite memory store, an extensible tool loop, Model Context Protocol (MCP) support, persona-specific skills, multi-agent coordination, and an interactive Next.js dashboard.
> The ecosystem revolves around the six-stage growth cycle: **Dream → Hope → Care → Joy → Trust → Growth**.
> Read [Beer's Story (`STORY.md`)](./STORY.md) to discover the foundational personal journey, values, and healing behind the House of Sak, then dive into [`HOUSE_OF_SAK.md`](./HOUSE_OF_SAK.md), [`docs/capabilities.md`](docs/capabilities.md), or [`docs/architecture.md`](docs/architecture.md).

---

## 📦 What is included

- **SakThai core agent** — Python 3.11+ package with a provider-agnostic tool loop, retries, streaming, usage tracking, dry-run preflight, modern CLI ergonomics (`sak` / `sakthai` entrypoints, slash commands), `sak.cli/v1` envelope output contract with Full Vibrant Spectrum Rainbow UI, and iterative Evaluator-Optimizer engine (`sakthai run --optimize`).
- **Runtime Gateway (OpenAI-Compatible & REST API)** — Built-in multi-threaded HTTP gateway (`sakthai.gateway`, `sakthai gateway`, `scripts/serve_gateway.py`) exposing `/v1/chat/completions` (streaming SSE and non-streaming), `/v1/models`, `/v1/personas`, `/v1/tools/execute`, distributed multi-agent pipeline streaming (`/v1/team/pipelines/stream`), and Memory Shard Studio endpoints (`/v1/memory/shards`, `/v1/memory/facts`, `/v1/memory/preview`) with DataLossGuardrail security, constant-time bearer authentication, and seamless compatibility with Cursor, Claude Code, Aider, and standard OpenAI SDKs.
- **Persistent memory & Memory Shard Studio** — SQLite-backed facts and observations stored under `~/.sakthai`, with semantic search, tagging, consolidation, versioned JSON snapshots ([format](data/README.md)), sharded per-persona databases, and Next.js Memory Shard Studio with prompt injection simulator.
- **Free-Tier Quota Sentinel & Adaptive Rate Limiter** — Sliding window in-memory rate limiter + Pacific Time midnight SQLite persistence (`~/.sakthai/quota_sentinel.db`), adaptive model cascading (`gemini-4-hydrogen` → `gemini-3.5-flash-lite` → `gemini-decision-1`), and `sakthai quota status` CLI.
- **Interactive TUI & Live Tool Execution Terminal (`sak chat --ui tui`)** — Full-screen Textual interface featuring two-phase tool logging (`tool_call_start` and `tool_call` with elapsed duration), live running timers, and `ConfirmModalScreen` risk permission gates (`[y]es / [n]o / [a]lways` session caching) for safe operations.
- **Multiple providers** — Anthropic, Google Gemini (**Gemini 4 Neon** flagship default; **Gemini 4 Hydrogen** free-tier fallback via `GEMINI_FREE_ONLY=true`), OpenAI-compatible endpoints, Ollama, gateways, and Hugging Face inference providers.
- **MCP & Remote Servers** — dependency-light stdio server, remote HTTP/SSE client support with Streamable HTTP (`RemoteMCPClient`), resource and prompt exposing, plus discovery, tool allowlisting, and namespaced connections to external MCP servers (including Microsoft 365, Microsoft Learn, and Gemini API Docs).
- **Six personas & resilience architecture** — SakThai, SakSee, SakJules, SakKing, SakSit, and SakTan, each with its own identity, curated skills (485 on-disk skills under the searchable `Sak<Agent>-<domain>-<topic>` taxonomy), default model, memory shard, and multi-tier resilience:
  - *Governance & Routing*: Break-glass Hugging Face Hub protocol (`assert_hf_write_allowed`) and 3-second intent preflight classification.
  - *Performance & Scalability*: 3-tier web scraping escalation (HTTP $\rightarrow$ Headless $\rightarrow$ Stealth) and progressive domain manifest hydration.
  - *Automation & Reliability*: Autonomous CI auto-heal utility (`scripts/ci_auto_heal.py`), guarded algorithmic cloud fallback, and event-driven PR cache lifecycle management (`cache-cleanup.yml`).
- **Team and client workflows** — declarative multi-persona pipelines, Live Multi-Agent Pipeline Visualizer with SVG DAG canvas and SSE token streaming terminal, and ServiceQuoteBot client workspace provisioning.
- **Unified Agent Platform** — core integration subsystems (`sakthai.agent_platform`) for accidental data loss prevention (`DataLossGuardrail`), reactive python dependency manager detection & isolated execution runners (`wrap_with_isolated_runner`), progressive disclosure skills rendering (`render_skills_progressive_summary`), Jules remote task delegation, dual Antigravity/ADK execution engine with model selection presets (`ModelTier`), and Harness AI agent pipeline spec generation.
- **Model Training & Offline Serving (`training/`, `sakthai train`)** — fine-tuning recipes (LoRA/QLoRA for SakThai 7B and coder models), synthetic tool-calling dataset generators (`build_toolcalling_dataset.py`), adapter fidelity evaluation probes (`eval_toolcalling.py`), and Ollama GGUF export generating production `Modelfile`s for 100% offline execution.
- **5-Pillar Persona Evaluation Framework (`sakthai eval`)** — comprehensive evaluation across Soul Alignment, Skill Ecosystem Health, Memory Store Integrity, Concentric Safety Compliance, and Composite Fleet Audit (`audit`, `soul`, `skills`, `safety`, `tasks`, `bench`) enforcing parity across all six personas.
- **Repository Task Registry (`sakthai repo`)** — unified declarative task map (`sakthai repo map`) and CLI execution runner (`sakthai repo run <task>`) indexing **10 repository areas** — `scripts`, `eval`, `training`, `dashboard`, `telegram`, `hf`, `infra`, `evolution`, `ci`, and `gateway` — across **52 registered tasks** (registry: `personas/sakthai/cli/repo_registry.py`).
- **Dashboard** — Next.js 16 frontend backed by the SakThai HTTP and Gateway APIs featuring live KPI telemetry, Pipelines tab (SVG DAG visualizer with SSE token terminal), Memory Shard Studio (6-persona SQLite inspector and injection simulator), and Gateway chat playground.
- **Security and quality gates** — concentric guardrails for tools and file access, strict typing, linting, secret scanning, CodeQL, Bandit, Zizmor, and automated tests (360 pytest files, 8,236 tests collected + 30 dashboard suites, coverage floor ≥ 99.8%).

---

## 👥 The Six Personas

<table>
  <tr>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/sakthai.svg" width="112" alt="SakThai, the lead: a cyan robot wearing a headset, with a family-hub badge of six linked nodes"><br><b>SakThai</b><br><sub>lead</sub></td>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/saksee.svg" width="112" alt="SakSee, the web and browser specialist: an amber robot with one wide scanning eye, with a globe badge"><br><b>SakSee</b><br><sub>web &amp; browser</sub></td>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/sakjules.svg" width="112" alt="SakJules, the GitHub, CI/CD and automation master: a violet robot with a gear antenna, with a branch-and-check badge"><br><b>SakJules</b><br><sub>GitHub &amp; CI/CD</sub></td>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/sakking.svg" width="112" alt="SakKing, the general assistant and runner: a blue robot wearing a crown, with a lightning-bolt badge"><br><b>SakKing</b><br><sub>assistant &amp; runner</sub></td>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/saksit.svg" width="112" alt="SakSit, the social and content specialist: a pink robot with a wide smile, with a speech-bubble badge"><br><b>SakSit</b><br><sub>social &amp; content</sub></td>
    <td align="center" valign="top" width="16%"><img src="docs/images/personas/saktan.svg" width="112" alt="SakTan, daily ops and rhythm: a calm emerald robot with a sun antenna, with a clock badge"><br><b>SakTan</b><br><sub>daily ops &amp; rhythm</sub></td>
  </tr>
</table>

| Persona | Role & Domain Specialty | Skills | Default Model |
| :--- | :--- | :---: | :--- |
| **SakThai** (lead) | Main Lead & Hugging Face Master (MLOps, hub, spaces) | **175** skills | `deepseek-ai/DeepSeek-V4.1-Flash` |
| **SakSee** | Web & Browser Specialist (Playwright, scraping, web UI) | **98** skills | `deepseek-ai/DeepSeek-V4.1-Flash` |
| **SakJules** | Master of Automation, GitHub & CI/CD Pipelines | **48** skills | `deepseek-ai/DeepSeek-V4.1-Flash` |
| **SakKing** | General Assistant, Runner & Primary Coder (TDD) | **64** skills | `Qwen/Qwen3-Coder-30B-A3B-Instruct` |
| **SakSit** | Social, Brand & Content Specialist | **50** skills | `deepseek-ai/DeepSeek-V4.1-Flash` |
| **SakTan** | Daily Ops, Daemon Watchdog & System Rhythm | **26** skills | `sakthai` on local Ollama |

> The six personas collectively host **485 on-disk skills** (461 persona overlays + 24 universal shared skills in `personas/shared/skills/`) adhering to a standardized frontmatter schema and the searchable `Sak<Agent>-<domain>-<topic>` taxonomy.

Every persona directory (`personas/<name>/`) carries the **6 core working files** — `SOUL.md` (identity, charge system v6, and self-evaluation v9 rubric), `PLAN.md` (v7 task decomposition and routing), `CYCLE.md` (v8 6-stage execution and v9 `CYCLE EVAL: <name>` rubric), `MEMORY.md` (active memory and lessons), `HANDOFF.md` (cross-persona handoff contract), and `BACKPACK.md` (domain toolbelt and skills inventory) — along with `config/config.yaml`, `config/workspace.yaml`, `config/mcp.json`, and its own DSPy/GEPA self-evolution engine (`personas/<name>/evolution/`).

`sakthai run --persona <name>` loads that persona's `SOUL.md`, skills, MCP servers, and memory shard (`~/.sakthai/<name>/memory.db`), and runs on its default model unless you pass `--provider` or `--model`. The first five run through the Hugging Face router and require `HF_TOKEN`. SakTan requires no external API key: it operates locally via Ollama at `127.0.0.1:11434` (configurable via `OLLAMA_HOST`).

### 🤝 Multi-Agent Coordination & Deputy Chain

Each persona maintains its own isolated memory shard, and `sakthai memory family` reads across all six concurrently. Sibling agents coordinate work through durable handoffs: when SakThai exhausts charge, **SakKing** steps in as first deputy, followed by **SakTan**, then **SakSee**.

---

## 📊 Dashboard Overview

The Next.js dashboard in [`apps/sak_agent_dashboard`](apps/sak_agent_dashboard) provides visual telemetry and system management:

**System** — real data about this repository, read from the code by `make system-snapshot`:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-system-dark.webp">
  <img alt="Dashboard System view: 6 personas, 485 skills, 35 built-in tools, 144 CLI commands and 139 CI workflows, above the layered architecture and the persona cards" src="docs/images/dashboard-system-light.webp" width="100%">
</picture>

The other screenshots show the dashboard's built-in **sample data**, not real usage.

**Overview** — run totals, system pulse, and persona cards:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-overview-dark.webp">
  <img alt="Dashboard Overview with sample data: run totals, system pulse cards, and persona cards for SakKing, SakThai and SakSee" src="docs/images/dashboard-overview-light.webp" width="100%">
</picture>

**Pipelines** — the stages of a multi-persona pipeline, and the prompt that starts it:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-pipelines-dark.webp">
  <img alt="Dashboard Pipelines view: the code-review pipeline as three linked steps for SakThai, SakJules and SakSee, with a task prompt below" src="docs/images/dashboard-pipelines-light.webp" width="100%">
</picture>

**Analytics** — success rate, token use, latency and stop reasons per persona:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-analytics-dark.webp">
  <img alt="Dashboard Analytics view with sample data: bar charts of success rate and token usage by persona, runs over time, and a stop-reason breakdown" src="docs/images/dashboard-analytics-light.webp" width="100%">
</picture>

---

## 🧱 Architecture

Every entry point shares one unified tool registry, concentric guardrails, and persistent memory store. Detailed architecture documentation is available in [`docs/architecture.md`](docs/architecture.md).

```mermaid
flowchart TD
    subgraph Presentation ["Presentation & UI"]
        DASH["Dashboard<br/>apps/sak_agent_dashboard (Next.js 16)"]
        ENG["Embedded Workflow Engine<br/>workflow_engine/"]
        DASH --- ENG
    end

    subgraph Entrypoints ["Entry Points & APIs"]
        GATEWAY["Runtime Gateway<br/>gateway/server.py (OpenAI /v1)"]
        WEB["Web API<br/>web/server.py (Bearer token)"]
        CLI["CLI Commands<br/>sakthai run · chat · memory · mcp · gateway · repo · train · eval · platform"]
    end

    subgraph Execution ["Execution & Orchestration"]
        LOOP["Agent Loop<br/>agent/loop.py"]
        TEAM["Team Engine & Pipelines<br/>team/engine.py · orchestrator.py"]
        MCP["MCP Server & Client<br/>mcp/server.py (stdio) · mcp/client.py (SSE/HTTP)"]
    end

    subgraph Safety ["Concentric Guardrails"]
        GUARD["Tool Guardrails<br/>agent/guardrails.py (path jailing, shell gate)"]
        SAFE["Data Loss Guardrail<br/>agent_platform/safety.py (HMAC token)"]
    end

    subgraph Capabilities ["Capabilities, Training & Eval"]
        TOOLS["Shared Tool Registry<br/>agent/tools.py"]
        SKILLS["Skills Architecture (485)<br/>personas/*/skills/ · personas/shared/skills/"]
        TRAIN["Model Training & Serving<br/>training/ (LoRA · Ollama GGUF · Datasets)"]
        EVAL["5-Pillar Evaluation<br/>evaluation_tasks/ · personas/*/eval.py"]
        EXT["External MCP Servers<br/>remote tools & resources"]
    end

    subgraph Storage ["Persistence (~/.sakthai)"]
        STORE["MemoryStore<br/>memory/store.py (SQLite)"]
        SEARCH["Session Search<br/>memory/session_search.py"]
        FAMILY["Family Merged View<br/>memory/merged.py"]
        HOME[("~/.sakthai/<persona>/memory.db<br/>sessions · audit.log · eval.jsonl")]
    end

    subgraph Providers ["Model Providers"]
        PROV["Anthropic · Google Gemini · Hugging Face Router · OpenAI · Ollama"]
    end

    DASH -- HTTP --> WEB
    DASH -. direct reads .-> HOME
    GATEWAY --> LOOP
    GATEWAY --> GUARD
    WEB --> STORE
    CLI --> LOOP
    CLI --> TEAM
    CLI --> MCP
    CLI --> TRAIN
    CLI --> EVAL
    LOOP <--> PROV
    LOOP --> GUARD --> SAFE --> TOOLS
    TEAM --> LOOP
    MCP --> TOOLS
    TRAIN <--> PROV
    TOOLS <--> EXT
    TOOLS <--> SKILLS
    TOOLS --> STORE
    STORE --> FAMILY --> HOME
    STORE --> SEARCH --> HOME
```

<p align="center">
  <img src="docs/images/training-eval-lab.jpg" alt="House of Sak — AI Model Training, Offline Serving & 5-Pillar Evaluation Laboratory" width="100%">
</p>

---

## 🚪 Runtime Gateway (OpenAI-Compatible & REST API)

House of Sak features a unified, multi-threaded **Runtime Gateway** (`sakthai.gateway`) that exposes an OpenAI-compatible API and comprehensive REST endpoints across all six family personas (`sakthai`, `sakking`, `saksee`, `sakjules`, `saksit`, `saktan`), model tiers, and built-in agent tools.

### 🏗️ Architecture & How It Works

- **Concurrency Without Overhead**: Built directly upon Python's standard library `socketserver.ThreadingHTTPServer` (`RuntimeGatewayServer`). It requires zero external web framework dependencies (no FastAPI or Uvicorn overhead) and delivers immediate, multi-threaded request processing.
- **Dynamic Persona & Model Routing**: The `/v1/chat/completions` endpoint dynamically routes requests to the requested persona's specialized toolset, memory shard, and model preset (e.g. `model: "sakjules"`, `model: "sakthai"`, or tier presets like `model: "gemini-4-neon"`).
- **Streaming Server-Sent Events (SSE)**: Full support for real-time SSE streaming (`stream: true`) returning chunked `chat.completion.chunk` events and concluding with `data: [DONE]`.
- **Tool Execution Interception**: Exposes all registered `BUILTIN_TOOLS` (`learn`, `recall`, `search`, `read_file`, `run_command`, etc.) over `/v1/tools` with structured schemas, allowing external AI systems to invoke local runtime tools safely.

### 🛡️ Security Architecture

The Runtime Gateway enforces rigorous multi-layered defense-in-depth:

1. **Constant-Time Bearer Authentication**: Configured via `--token`, `SAKTHAI_GATEWAY_BEARER_TOKEN`, or persistent memory (`web_auth/bearer_token`). All authentication checks utilize `secrets.compare_digest` to prevent timing attacks. Unauthenticated paths are strictly limited to `/health` and `/v1/health`. With no token configured the gateway fails closed: every other request gets `401`. It also refuses to bind a non-loopback host unless `SAKTHAI_GATEWAY_ALLOW_PUBLIC=1` is set.
2. **Guardrail Enforcement**: Every tool execution via `/v1/tools/execute` passes through the same pre- and post-execution `GuardrailPolicy` as the agent loop and MCP server, plus `DataLossGuardrail.verify_or_halt()` on string inputs and output. Destructive commands (e.g., `rm -rf /`, `DROP TABLE`, `git reset --hard`) are halted with `status: "blocked"`. A block is final: the gateway issues no approval token, so a caller cannot approve its own blocked request.
3. **Filesystem Sandboxing**: File operations (`read_file`) are restricted to allowable roots (`Path.cwd()`, `~/.sakthai`, and `SAKTHAI_READ_ALLOW`). Sensitive system credentials (such as `/etc/shadow` or sensitive keys) are categorically barred.
4. **Shell Execution Opt-In Gate**: Command execution via `run_command` is disabled by default, requiring explicit operator enablement via `SAKTHAI_SHELL_ALLOW=1`.
5. **CORS Enforcement**: Cross-Origin Resource Sharing is controlled via `--cors` / `SAKTHAI_GATEWAY_CORS_ORIGIN` with automatic preflight `OPTIONS` handling.

### 📡 Endpoints Reference

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` · `/v1/health` | Open | Health check, active personas, uptime, and tool counts |
| `GET` | `/v1/models` | Bearer | OpenAI-compatible list of available personas and model tiers |
| `POST` | `/v1/chat/completions` | Bearer | OpenAI chat completions, streaming SSE & non-streaming. Answers `501` until a `chat_executor` is configured; the bundled server sets none |
| `GET` | `/v1/personas` | Bearer | Full persona catalog (handles, roles, default models, skills) |
| `GET` | `/v1/personas/<name>` | Bearer | Granular metadata for a specific persona |
| `GET` | `/v1/tools` | Bearer | Registered tools in OpenAI function calling schema format |
| `POST` | `/v1/tools/execute` | Bearer | Execute runtime tools guarded by `DataLossGuardrail` |
| `POST` | `/v1/team/pipelines/stream` | Bearer | SSE streaming pipeline execution with live stage tokens |
| `GET` | `/v1/memory/shards` | Bearer | 6-persona SQLite shard metadata (fact/obs counts, size) |
| `GET` | `/v1/memory/facts` | Bearer | Query persistent facts filtered by persona, kind, or tag |
| `POST` | `/v1/memory/preview` | Bearer | Dry-run prompt injection simulator with system context |
| `GET` | `/api/status` | Bearer | System status and memory health diagnostic |
| `GET` | `/api/saksee/status` | Bearer | SakSee dashboard status. `telegram` is always `unknown`: the bot is a separate process |

### 🔌 Connecting External Clients

Target the gateway from any OpenAI-compatible client, IDE, or tool:

```bash
# Export standard OpenAI environment variables
export OPENAI_BASE_URL="http://localhost:8080/v1"
export OPENAI_API_KEY="$TOKEN"

# Query served models/personas via curl
curl http://localhost:8080/v1/models -H "Authorization: Bearer $OPENAI_API_KEY"

# Stream chat completions from SakJules
curl http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $OPENAI_API_KEY" \
  -d '{
    "model": "sakjules",
    "messages": [{"role": "user", "content": "Verify CI status"}],
    "stream": true
  }'
```

Compatible with **Cursor**, **Claude Code**, **Aider**, **OpenCode**, and official **OpenAI SDKs** (Python, TypeScript, Go).

### 💻 Gateway CLI Commands

```bash
sakthai gateway serve --port 8080 --token "$TOKEN"          # start the HTTP gateway server
sakthai gateway status --url http://127.0.0.1:8080          # verify health, uptime & personas
sakthai gateway models --url http://127.0.0.1:8080          # list available models and roles
sakthai gateway chat "Audit PR" --model sakjules --stream  # interactive completion via Gateway
```

---

## 🏁 Quick Start

### 📋 Prerequisites

- Python **3.11 or 3.12** (`requires-python = ">=3.11,<3.13"`)
- [`uv`](https://docs.astral.sh/uv/)
- Node.js **22 or newer** (for the Next.js 16 dashboard)

### ⚡ Quick install (new machine)

```bash
curl -fsSL https://raw.githubusercontent.com/beer-sakthai/Sak/main/install.sh | bash
```

`install.sh` installs [`uv`](https://docs.astral.sh/uv/) if it is missing, clones
this repository to `~/Sak` (or reuses the checkout you run it from), runs
`uv tool install --editable` so `sak` and `sakthai` work from any directory,
then opens **`sak setup`**: pick a provider, paste its key, accept or change the
suggested model, and the wizard checks them with one real call. Your choice is
saved to `~/.sakthai/config.toml` and the key to `~/.sakthai/.env` (readable
only by you), which every `sak` run loads; variables already exported in your
shell win. Then type `sak` to chat. Re-run `sak setup` any time to switch.

Options: `install.sh --skip-setup`; `SAK_INSTALL_DIR`, `SAK_BRANCH` and
`SAK_REPO_URL` change where and what it clones.

### 🛠️ Setup & Installation (development)

```bash
# Sync the environment. The root pyproject.toml maps the installable package
# directory to personas/sakthai/ ([tool.setuptools] package-dir), so this one
# command provides both the `sakthai` and `sak` console scripts:
uv sync --all-extras --group dev

# Choose a provider, key and model (saved under ~/.sakthai/):
uv run sak setup
```

> **Note:** `personas/sakthai/pyproject.toml` is a *different* project — `sak-agent-self-evolution`, the DSPy/GEPA self-evolution engine (`packages.find` includes only `evolution*`). Running `pip install -e personas/sakthai` therefore does **not** install the `sak` / `sakthai` CLI. Install from the repository root instead: `uv sync --all-extras --group dev` (recommended) or `pip install -e .`.

### ✨ Modern Agent CLI Experience (AGY, Claude Code & Gemini CLI Parity)

The repository provides both `sakthai` and the fast alias `sak` as modern agent CLI entrypoints:

- **Interactive Multi-Turn REPL**: Launch the interactive terminal session by simply typing `sak` or `sakthai`:

  ```bash
  sak
  # Displays rich welcome panel, persistent history (~/.sakthai/cli_history), and tab completion
  ```

- **Direct Prompt / Zero-Prefix Execution**: Run tasks immediately without needing the `run` subcommand:

  ```bash
  sak explain the repo architecture
  sak "review latest memory notes" --persona sakking
  sak check ci status --persona sakjules
  ```

- **In-Session Slash Commands & Shell Escapes**:
  - `/persona <name>`: Switch active persona on the fly (`sakthai`, `sakjules`, `sakking`, `saksee`, `saksit`, `saktan`)
  - `/status`: Live model, provider, charge, and memory diagnostics panel
  - `/model <name>` & `/provider <name>`: Switch LLM backend dynamically during conversation
  - `/learn <fact>`: Record persistent memory fact directly into SQLite store
  - `/doctor`: Run instant environment and auth health checks
  - `/tools` & `/skills`: View registered tools and persona skills
  - `/clear` & `/reset`: Clear screen or reset conversation history
  - `!<cmd>`: Execute local shell commands directly from REPL (e.g. `!git status`, `!ls -la`)

### 🌈 CLI Output Contract & Vibrant Rainbow UI (`sak.cli/v1`)

The `sak` / `sakthai` CLI adheres to a deterministic output contract across JSON-capable commands and passthrough/server subcommands ([`docs/cli-output-contract.md`](docs/cli-output-contract.md)):

- **JSON Output Envelope (`--json`)**: Emits a `sak.cli/v1` envelope validated against `schemas/cli-envelope.schema.json` (including root Click usage/runtime errors when `--json` appears before `--`), with `--legacy-json` or `SAK_JSON_LEGACY=1` available to unwrap raw `data`:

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

- **Quiet Mode (`-q` / `--quiet`)**: Suppresses decorative UI banners, progress noise, and plain-text warnings on structured, passthrough, and server commands while keeping `--json` envelopes intact.
- **Color Control (`--no-color`)**: Respects `--no-color` or `NO_COLOR=1` environment variables to strip Rich/ANSI escapes and propagate `NO_COLOR=1` to child subprocesses.
- **Vibrant Rainbow Spectrum UI**: In interactive TTY mode, headers and banners illuminate with full 6-stop smooth chromatic rainbow gradients (`#FF5E7E` → `#FFAA40` → `#FFE600` → `#38EF7D` → `#00D2FF` → `#9D50BB`).
- **Standard Exit Codes**:
  - `0`: Success (`EXIT_OK`)
  - `1`: Unhandled failure or fatal runtime error (`EXIT_ERROR`)
  - `2`: Bad invocation or usage syntax (`EXIT_USAGE`)
  - `3`: Subsystem unready or dependency missing (`EXIT_NOT_READY`)
  - `130`: Command interrupted via SIGINT/Ctrl+C (`EXIT_INTERRUPTED`)

### ⌨️ Essential Commands

```bash
sak                                                        # launch modern interactive agent REPL
sak explain docs/architecture.md                           # run instruction directly (zero-prefix)
sakthai status                                             # check environment and runtime health
sakthai doctor --json                                      # comprehensive system diagnostics
sakthai run "summarize docs/architecture.md"               # run default agent instruction
sakthai run "review latest memory" --persona sakking       # run instruction as SakKing
sakthai chat --persona sakthai                             # start interactive chat session (terminal or TUI)
sak chat --ui tui --persona sakthai                        # start full-screen Textual TUI with live tool timers & risk modal
sakthai quota status                                       # inspect Free-Tier Quota Sentinel limits & Pacific Time resets
sakthai quota status --json                                # dump quota telemetry and remaining model tokens in JSON
sakthai repo map                                           # repository coverage map across all 10 areas
sakthai repo list --area eval                              # list registered tasks for scripts/training/eval
sakthai repo run diagnose-personas --dry-run               # run safe registered script or task
sakthai dashboard dev                                      # start Next.js agent dashboard dev server
sakthai telegram verify                                    # check background VM Telegram agents
sakthai train list                                         # list fine-tuning runs and dataset recipes
sakthai train dataset --synthetic-tools                    # generate synthetic tool-calling dataset
sakthai train sft --recipe toolcalling                     # launch LoRA SFT training job
sakthai train eval                                         # evaluate adapter tool-calling fidelity
sakthai train export                                       # merge LoRA weights & generate Ollama Modelfile
sakthai train deploy                                       # dry-run or deploy Hugging Face endpoint
sakthai eval tasks                                         # inspect lm-eval task datasets and rows
sakthai eval personas                                      # verify all 6 personas contracts & rubrics
sakthai eval audit                                         # 5-pillar composite fleet audit (grades S/A/B/C/F)
sakthai eval soul                                          # verify identity & soul adherence across fleet
sakthai eval skills                                        # audit skill frontmatter schema & tags
sakthai eval safety                                        # check concentric guardrails & path jailing
sakthai eval tools --bench                                 # dynamic tool evaluation & telemetry benchmarks
sakthai eval bench                                         # run batch evaluation tasks with Code/ModelGraders
sakthai eval summary --all-personas                        # aggregate runtime evals across all shards
sakthai run "implement feature" --optimize                 # run bounded Evaluator-Optimizer refinement loop
sakthai lead stats                                         # display service quoting & MRR metrics
sakthai memory family --tag deputy-chain                   # search family-wide memory notes
sakthai mcp                                                # launch stdio MCP server (default serve)
sakthai mcp list                                           # list configured external MCP servers
sakthai mcp ping [name]                                    # ping configured MCP servers
sakthai mcp tools                                          # list tools exposed by external MCP servers
sakthai gateway serve --port 8080                          # start OpenAI-compatible Runtime Gateway
sakthai gateway status                                     # check Gateway liveness and active personas
sakthai gateway models                                     # list 6 personas & model presets served by Gateway
sakthai gateway chat "Hello" --model sakjules --stream     # stream chat completion via Gateway
agent-workflow list                                        # list registered durable agent workflows
```

### 🖥️ Run the Dashboard

The dashboard API refuses every request until you set a token:

```bash
export SAKTHAI_DASHBOARD_TOKEN="$(openssl rand -hex 32)"
echo "$SAKTHAI_DASHBOARD_TOKEN"                # you need it in the browser, below

# Start Next.js dashboard and Python API concurrently:
make dashboard-dev

# Run standalone dashboard:
cd apps/sak_agent_dashboard && npm ci && npm run dev
```

Open <http://localhost:3000>, run this once in the browser console with your
token, then reload:

```js
document.cookie = "sakthai_dashboard_token=<token>; path=/; SameSite=Strict";
```

### 🐳 Run the Container Image

Every merge to `main` that passes CI publishes a smoke-tested image to GitHub's
registry, and `:stable` points at the newest one:

```bash
docker pull ghcr.io/beer-sakthai/sak:stable
docker run --rm ghcr.io/beer-sakthai/sak:stable --help
```

To go back to an earlier version, run the
[`image-rollback.yml`](.github/workflows/image-rollback.yml) workflow with its
7-character commit SHA.

---

## Repository Layout

```text
personas/sakthai/              Canonical installable Python package (agent, cli, cycle, memory, mcp, team, web)
personas/<name>/               Persona overlays, skills (461 on-disk overlays), evolution, and configurations
personas/shared/               Shared skills (24), shared config, and the canonical model roster
apps/sak_agent_dashboard/      Next.js 16 dashboard with embedded workflow engine (workflow_engine/)
training/                      LoRA fine-tuning recipes, synthetic dataset generators, and Ollama serving
evaluation_tasks/              Evaluation benchmarks, soul-following datasets, and scoring harnesses
services/servicequotebot/      Production quote generation, price book, and lead tracking service
services/teams-copilot-mcp/    Microsoft Teams Copilot MCP server
services/inference-endpoint/   Standalone inference endpoint deployment assets
infra/                         Infrastructure definitions, Docker sandboxes, and cloud configs
automation/n8n/                n8n workflow exports for event-driven automation
dataset-cards/                 Hugging Face dataset cards (sakthai-combined-v7 and friends)
data/                          Sample memory and coverage data ([format](data/README.md))
scripts/                       Repository maintenance, portfolio health, wiki sync, and diagnosis tooling
product/                       Product plans, decisions, and session notes
references/                    Reference contracts (A2UI security, anti-gaming safeguards, tool-RAG boundary)
schemas/                       Machine-readable schemas (inter-agent handoff)
security/                      Security hardening implementation plans
assets/                        Dataset templates
bin/                           Small operator binaries
.specify/                      Spec-Kit constitution, architectural memory, and multi-agent presets
tests/                         Pytest suite (360 files, 8,236 tests collected; coverage floor ≥ 99.8% across Python 3.11 & 3.12)
docs/                          Architecture, capabilities, operations, marketplace catalog, wiki, ADR, plans, and guides
.github/workflows/             139 GitHub Actions workflow definitions (includes compiled gh-aw agentic workflows)
```

> Shared skills live in `personas/shared/skills/`; the old `library/` skill directory has been removed.

---

## 🔬 Development & Verification

Install dependencies and run validation checks:

```bash
uv sync --all-extras --group dev
make test                                      # run full pytest suite (CI also enforces >=99.8% coverage)
cd apps/sak_agent_dashboard && npm test        # run dashboard Vitest suite (30 suites, Vitest 5)
make lint                                      # run Ruff linter & formatter checks
uv run mypy personas/sakthai                   # run strict type checker
uv run bandit -c pyproject.toml -r personas/sakthai  # run security vulnerability scanner
uv run pytest tests/test_persona_structure_parity.py tests/test_repo_hygiene.py
uv run python scripts/gen_readme_metrics.py            # refresh docs/metrics-snapshot.json
uv run python scripts/gen_readme_metrics.py --check    # fail if the snapshot is stale
```

Additional repository tooling:

```bash
make compose-personas                          # build composed skill trees
make sync-personas                             # mirror the canonical package into the five persona copies
make export-agent-repos                         # export standalone persona repository snapshots
make contract-types                             # regenerate dashboard API TypeScript types
make system-snapshot                            # regenerate the dashboard System view repo snapshot
uv run python scripts/diagnose_personas.py     # offline validation of all six personas
```

---

## 🤝 Contributing: The Canonical Package & Persona Duplication

**Read this before editing Python under `personas/`.**

Only `personas/sakthai/` is installed and executed. The root `pyproject.toml`
maps it explicitly:

```toml
[tool.setuptools]
package-dir = {"sakthai" = "personas/sakthai"}
```

The other five persona directories (`sakking`, `saksee`, `sakjules`, `saksit`,
`saktan`) each carry a **full copy of the same package tree** — matching
Python modules under `agent/`, `cli/`, `memory/`, `mcp/`, `gateway/`,
`agent_platform/`, and so on. CI compares every shared `.py` file byte for byte
(`tests/test_persona_package_parity.py`), so a change to `personas/sakthai/`
**fails CI** until you run `make sync-personas`.

| Task | Command |
| :--- | :--- |
| Check whether the five copies have drifted | `python scripts/sync_personas.py --check` |
| Mirror canonical → the five copies | `make sync-personas` |
| See the decision and options | [`docs/adr/ADR-0001-persona-package-duplication.md`](docs/adr/ADR-0001-persona-package-duplication.md) |

Per-persona content — `SOUL.md`, `skills/`, `config/`, `evolution/` — is
genuinely unique and is *not* duplication; do not sync it. The durable fix is
to move the package code onto the same generate-don't-duplicate model already
used for skills (`scripts/compose_persona.py` + `make compose-personas`); that
migration is tracked in ADR-0001 and the improvement plan under
[`docs/superpowers/plans/`](docs/superpowers/plans/).

---

## 📈 Recent Activity & Governance

<!--START_SECTION:activity-->
| Where to look | What it holds |
| :--- | :--- |
| [`CHANGELOG.md`](CHANGELOG.md) | Keep-a-Changelog history for the v2 rewrite. **Note:** it self-declares as lagging the repository — the six-persona layout, memory sharding, guardrail hardening, and the dashboard API are tracked in `PLAN.md` and the dated audits under `docs/` instead. |
| [`docs/superpowers/plans/`](docs/superpowers/plans/) | 41 dated implementation plans (whole-repo refactor, README synchronization, workflow and cache optimisation, agent resilience, unified agent integration). |
| [`docs/superpowers/specs/`](docs/superpowers/specs/) | 22 design specifications that the plans above implement. |
| [`docs/adr/`](docs/adr/) | Architecture decision records — ADR-0001 (six-persona package duplication) and ADR-0002 (cross-agent skills, MCP and instructions). |
| [`PLAN.md`](PLAN.md) | The repository-wide status table and milestone tracker. |
| [`docs/audits/test-coverage-audit-2026-12-07.md`](docs/audits/test-coverage-audit-2026-12-07.md) | Latest coverage audit: re-measured branch coverage and remaining coverage work at the audited commit. |
<!--END_SECTION:activity-->

> **GitHub Releases exist from `v2.5.11` onward.** The 66 older tags (`v2.0.0`-`v2.5.10`) stay bare by the issue #70 policy. The package version is `2.8.0` (root `pyproject.toml`); release notes are tracked in [`CHANGELOG.md`](CHANGELOG.md).

---

## 🔒 Security and Privacy

Do not commit API keys, refresh tokens, memory databases, or client data. Use `.env` for local credentials.

- **Guardrail Execution**: `run_command` requires `SAKTHAI_SHELL_ALLOW`. Child processes do not inherit credentials. `read_file` is strictly jailed to allowable paths.
- **Local Web API**: Binds exclusively to loopback by default; all endpoints require bearer tokens.
- **Continuous Secret Scanning**: `gitleaks`, `Bandit`, `CodeQL`, and OpenSSF Scorecard enforce zero credential leakage on every commit and PR.

Vulnerabilities should be reported according to [`SECURITY.md`](SECURITY.md).

---

## 🔀 Pull Request & Governance Protocol

To maintain rock-solid reliability, security, and human-in-the-loop oversight across the House of Sak:

1. **Maintainer Review & Manual Merge Only**: Automated agent merges via `gh pr merge`, auto-merge bots, or fast-forward triggers are strictly prohibited. Every Pull Request must be left open for maintainer review and manual merge by Beer (`beer-sakthai`).
2. **Quality Gates & Preflight Checklist**:
   - Pytest test suite with strict coverage floor ($\ge 99.8\%$).
   - Ruff linting, formatting, and import sorting (`make lint`).
   - Mypy static type verification on core (`uv run mypy personas/sakthai`).
   - Bandit security vulnerability scanning (`uv run bandit -c pyproject.toml -r personas/sakthai`).
   - GitHub Actions workflow static analysis (`zizmor`).
3. **Hardened Supply Chain**: All GitHub Actions are pinned to full immutable 40-character commit SHAs, scoped to least-privilege job permissions, audited with `zizmor`, and gated by 7 required status checks in ruleset `Heart`.

---

## 📜 License

This repository is **not open-source software**. It is distributed under the [House of Sak Intellectual Property License](LICENSE), copyright © 2026 Beer (`beer-sakthai`). Viewing and personal, non-commercial study are permitted; commercial use, redistribution, modification, deployment, and machine-learning training require explicit written permission.
