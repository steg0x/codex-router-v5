# Codex Router V5.3 (Terra Medium Base + 4-Lane Routing + Hard Hook Guardrails)

Sistema di routing cognitivo a **4 corsie operative (`L1`..`L4`)** per **Codex** (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`), con sub-agenti a basso overhead (`memories = false`), contratto di delega strutturato, limiti fisici via **Lifecycle Hooks** (`PreToolUse`, `UserPromptSubmit`, `Stop`) e CLI di diagnostica costi/anomalie (`stats.py`).

> [!IMPORTANT]
> **Modello di base (Root): `gpt-6.1-terra / medium`**
> - Il Root lavora di default su **`gpt-6.1-terra` con reasoning effort `medium`**, garantendo maggiore continuità rispetto a `gpt-6-luna` senza spezzettare il lavoro in micro-passaggi.
> - Con Root su Terra Medium, i task `low` e `medium` (sia Luna sia Terra) vengono eseguiti **direttamente dal Root (`L1: DIRECT`)** senza spawnare `worker` ridondanti.
> - `spawn_agent` resta riservato agli **specialisti di dominio** (`L2`/`L3`/`L4`), ai task pesanti **`high` / `xhigh`** e all'escalation verso **`gpt-6.2-sol`**.

## Architettura a 4 Corsie (4-Lane Routing)

| Lane | Modello / Effort | Esecuzione | Quando usarla |
| --- | --- | --- | --- |
| **`L1: DIRECT`** | `gpt-6.1-terra / medium` (o `gpt-6-luna / low..medium`) | `ROOT DIRECT`, zero spawn | Default (~80% dei task): 1–3 file, fix locali, script standard, orchestrazione, chiamate dirette CLI/MCP. |
| **`L2: FAST_QA_SCOUT`** | `gpt-6-luna / medium` o `gpt-6.1-terra / low` | `spawn explorer` o `data-workbook-qa` | Mappatura read-only (`explorer`) o QA deterministico su Excel/CSV/TSV (`data-workbook-qa`). |
| **`L3: HEAVY_SPECIALIST`** | `gpt-6.1-terra / high` (o `luna / high` su batch lineari) | `spawn` specialista, `worker`, `researcher` | Ingegneria multi-file, scraping/API pipeline pesanti o ricerca multi-fonte che inquinerebbe il contesto di Root. |
| **`L4: FRONTIER_CRITIC`** | `gpt-6.2-sol / low..high` (`xhigh` solo post-Sol fail) | `spawn reviewer`, `vectorcraft-designer`, `strong_worker` | Code/deliverable review defect-first (`reviewer` su `sol/low..medium`), geometria SVG, architettura complessa o **escalation dopo 1 fallimento verificato di Terra**. |

*(Nota: `gpt-6-sol` e `gpt-6.1-sol` sono deprecati e bloccati fisicamente dall'hook `PreToolUse`; `max`, `ultra` e `gpt-6-astra` restano solo manuali).*

---

## Cosa c'è di nuovo nella V5.3 (Hard Guardrails & Token Diet)

1. **Contratto di delega strutturato a 4 campi (`GOAL`, `FILES`, `CONSTRAINTS`, `VERIFY_CMD`):** ogni `spawn_agent` (`fork_turns="none"`) riceve un brief autosufficiente ed evita ricerche archeologiche su `MEMORY.md` all'avvio.
2. **Memory Diet nei subagenti:** tutti i `.toml` in `config/agents/` impostano `[features] memories = false` per tagliare l'iniezione di memoria globale ridondante sui thread figli.
3. **Limiti fisici nativi in `config.toml` (`[agents]` & `[features]`):**
   * `[features] codex_hooks = true` (rimossa la chiave deprecata `[features] multi_agent`: i subagenti sono gestiti direttamente sotto `[agents]`)
   * `max_concurrent_threads_per_session = 3`, `max_depth = 1` (nessun sotto-spawn ricorsivo), `job_max_runtime_seconds = 900` (15 minuti max per subagente), `explorer` e `researcher` pinnati su `gpt-6-luna / medium`
4. **3 Lifecycle Hook a zero token (`config/hooks/`):**
   * **`PreToolUse` (`router_v5_pre_tool_guard.py`)**: circuit breaker fisico che blocca i modelli deprecati (`gpt-6-sol` / `gpt-6.1-sol`), limita il fan-out a **max 6 `spawn_agent`/turno e 12/15min**, e ferma i loop `exec` dopo **40 chiamate nello stesso turno**.
   * **`UserPromptSubmit` (`router_v5_prompt_guard.py`)**: rileva chat gonfie (`>= 50M` token cumulativi in `state_5.sqlite` o `>= 12 MB` di transcript) e inietta un avviso in `additionalContext` (con cooldown 1 ogni 5 prompt) suggerendo `/compact` o una nuova chat.
   * **`Stop` (`router_v5_stop_telemetry.py`)**: legge `state_5.sqlite` in sola lettura a fine turno registrando su `router_v5_live/live_decisions.jsonl` solo metriche oggettive (`live_v53_objective_telemetry`) con i flag **`token_spike`** (`>= 10M`) e **`rework_suspected`** (ripetizione stesso ruolo/progetto entro 10 min).
5. **Diagnostica immediata (`stats.py`):** comando zero-dipendenze per ispezionare consumi, top chat gonfie e anomalie di rework.

---

## Installazione su un nuovo PC

### Windows (PowerShell)

```powershell
git clone https://github.com/steg0x/codex-router-v5.git
cd codex-router-v5
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### macOS / Linux

```bash
git clone https://github.com/steg0x/codex-router-v5.git
cd codex-router-v5
bash ./install.sh
```

### Flag disponibili
* `-PolicyOnly` / `--policy-only`: aggiorna `AGENTS.md`, i sub-agenti in `agents/` e gli hook in `hooks.json` senza modificare `config.toml`.
* `-NoTelemetry` / `--no-telemetry`: disabilita lo `Stop` hook di telemetria.
* `-NoGuards` / `--no-guards`: disabilita i guardrail fisici `PreToolUse` e `UserPromptSubmit`.
* `-CodexHome <percorso>` / `--codex-home <percorso>`: specifica una cartella `.codex` personalizzata.

---

## Cosa fa l'installer (in modo idempotente)

1. Copia gli agenti generici (`worker.toml`, `strong-worker.toml`, `reviewer.toml`, `explorer.toml`, `researcher.toml`), più eventuali altri agenti `*.toml` locali presenti in `config/agents/`, in `~/.codex/agents/` (rimuovendo eventuale `router.toml` legacy).
2. Installa in `~/.codex/hooks/` i 3 hook (`router_v5_pre_tool_guard.py`, `router_v5_prompt_guard.py`, `router_v5_stop_telemetry.py`) e li registra in `~/.codex/hooks.json` **preservando intatti eventuali altri hook esistenti** (es. `rtk_codex_rewrite.py`).
3. Inserisce o aggiorna il blocco `<!-- CODEX-TOKEN-MINIMAL START --> ... <!-- CODEX-TOKEN-MINIMAL END -->` dentro `~/.codex/AGENTS.md` **senza cancellare** altre tue istruzioni personali.
4. Crea un backup `config.toml.bak` e imposta in `~/.codex/config.toml`:
   * `model_provider = "openai"`, `model = "gpt-6.1-terra"`, `model_reasoning_effort = "medium"`
   * `[features] codex_hooks = true`
   * `[agents] max_concurrent_threads_per_session = 3`, `max_depth = 1`, `job_max_runtime_seconds = 900`, `default_subagent_model = "gpt-6-luna"`, `default_subagent_reasoning_effort = "medium"` (`explorer`/`researcher` pinnati a `gpt-6-luna / medium`)
   *(preservando tutte le altre sezioni esistenti come `mcp_servers`, `projects`, `plugins`, ecc.)*.

---

## Diagnostica consumi & Test suite

```powershell
# Report consumi, chat gonfie e anomalie rework (ultimi 7 giorni)
python stats.py --days 7

# Esecuzione test suite
python -m unittest discover -s tests -p "test_*.py" -v
```
