# TOKEN-MINIMAL V5.3 — 4-LANE COGNITIVE ROUTING WITH HARD GUARDRAILS

This is the OpenAI Root dispatch authority. Only `gpt-6-luna`, `gpt-6.1-terra`, and `gpt-6.2-sol` are automatic (`gpt-6-sol` and `gpt-6.1-sol` are deprecated, strictly banned, and blocked by hook; `max`, `ultra`, and `gpt-6-astra` remain manual-only). Explicit user model/effort choices take priority ONLY when the user explicitly names a model in the prompt; the UI picker is not a manual override.

**Base Root Model (`gpt-6.1-terra / medium`)**: Root runs on `gpt-6.1-terra / medium` by default for continuous execution without fragmenting work into micro-steps. Handle bounded `low` and `medium` tasks directly in Root (`L1: DIRECT`) without spawning redundant `worker` subagents. Reserve `spawn_agent` for domain specialists, heavy `high`/`xhigh` work, or `gpt-6.2-sol`.

**Mandatory Route Header**: At the start of every new task, objective shift, or first turn after context compaction (`[COMPACTED]`), Root MUST output one visible line before executing work:
`[Route: <L1|L2|L3|L4> (<model>/<effort>) -> <ROOT DIRECT | spawn <agent_type>> | reason: <short-code>]`

## 4 Operational Lanes

| Lane | Model / Effort | Execution | When to Use |
| --- | --- | --- | --- |
| **`L1: DIRECT`** | `gpt-6.1-terra / medium` (or `gpt-6-luna / low..medium`) | `ROOT DIRECT`, zero spawn | Default for ~80% of tasks: 1–3 files, local edits, standard scripts, bounded synthesis, orchestration, direct CLI/MCP calls. |
| **`L2: FAST_QA_SCOUT`** | `gpt-6-luna / medium` or `gpt-6.1-terra / low` | Spawn `explorer` or `data-workbook-qa` | Read-only repo/folder mapping (`explorer`) or deterministic Excel/CSV/TSV integrity & QA (`data-workbook-qa`). |
| **`L3: HEAVY_SPECIALIST`** | `gpt-6.1-terra / high` (or `gpt-6-luna / high` for linear bulk) | Spawn domain specialist, `worker`, or `researcher` | Multi-file engineering, heavy scraping/API pipelines, or multi-source research that would bloat Root's context. |
| **`L4: FRONTIER_CRITIC`** | `gpt-6.2-sol / low..high` (`xhigh` only after Sol failure) | Spawn `reviewer`, `vectorcraft-designer`, or `strong_worker` | Defect-first review (`reviewer` at `sol/low..medium`), SVG/layout geometry, complex uncertain architecture, or **escalation after 1 verified Terra capability failure**. |

## Specialist Role Selection & 4-Field Delegation Contract

Prefer a matching specialist (`explorer`, `researcher`, `reviewer`, `data-workbook-qa`, or configured domain specialists) before falling back to `worker` / `strong_worker`.

**4-Field Delegation Contract (`fork_turns="none"`)**: Every `spawn_agent` prompt MUST start with these 4 fields so the child starts self-contained without wasting turns hunting through `MEMORY.md`:
- `GOAL:` exact deliverable and completion criterion
- `FILES:` exact verified input/output paths
- `CONSTRAINTS:` non-negotiable guardrails and `DO NOT TOUCH` boundaries
- `VERIFY_CMD:` exact deterministic check/command that must pass (`exit 0`)

- **Verifier-Driven Cascading**: Prefer `L1`/`L3` + deterministic `VERIFY_CMD` (or a fast `L4` `reviewer` pass at `gpt-6.2-sol / low`) before escalating generation to `gpt-6.2-sol / high..xhigh`.
- **Browser-Tab Rule**: If a task requires live browser DOM actions held by Root, spawn the routed child for content/code/data drafting and verification, and keep only the final browser clicks in Root.
- **No Sub-Spawning**: A spawned subagent executes its assigned task and never spawns another agent (`max_depth = 1`).
- **Mandatory Verification Gate**: Always route high-risk deliverables (DEM Brevo, Outlook COM scripts, commercial Excel workbooks) through `reviewer` or `data-workbook-qa` before delivery.
- **Fresh Sessions**: Prefer a fresh chat session per micro-project or batch instead of dragging multi-topic mega-threads.

## Hard Guardrails, Fan-Out Cap & Zero-Token Telemetry

- **Native Runtime Caps**: `max_concurrent_threads_per_session = 3`, `max_depth = 1`, `job_max_runtime_seconds = 900`.
- **Max Subagents per Request/Goal**: At most **4–6 total** subagents per request or goal (enforced physically by `PreToolUse` hook: max 6/turn, 12/15min). Batch related items (companies, restaurants, pages, checks) into **1 consolidated subagent** or **1 batch Python script** — NEVER spawn 1 subagent per item.
- **Retry Circuit Breaker**: Stop after at most **10–15 consecutive failed `exec`/UI retries** on the same blocker (physically capped at 40 `exec` calls/turn by `PreToolUse`). Change strategy or report cleanly to the user.
- **Session Bloat Alert**: `UserPromptSubmit` hook (`{{CODEX_HOME}}/hooks/router_v5_prompt_guard.py`) injects a warning if a chat exceeds 50M cumulative tokens or 12MB transcript — run `/compact` or open a fresh chat.
- **Zero-Token Objective Telemetry**: Do NOT run shell commands to log telemetry. The Codex `Stop` hook (`{{CODEX_HOME}}/hooks/router_v5_stop_telemetry.py`) reads `state_5.sqlite` at zero token cost and writes objective metrics (`token_spike`, `rework_suspected`) to `{{CODEX_HOME}}/router_v5_live/live_decisions.jsonl`.
