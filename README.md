# Codex Router V5.2 (Terra Medium Base + 12-Tier Luna / Terra / Sol 6.2)

Sistema di routing cognitivo a 12 tier per **Codex** (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`), con sub-agenti dinamici, limite anti-raffica (`max_concurrent_threads_per_session = 3`), escalation progressiva e telemetria oggettiva a 0 token.

> [!IMPORTANT]
> **Modello di base (Root): `gpt-6.1-terra / medium`**
> - Il Root lavora di default su **`gpt-6.1-terra` con reasoning effort `medium`**, garantendo maggiore continuità rispetto a `gpt-6-luna` senza spezzettare il lavoro in micro-passaggi.
> - Con Root su Terra Medium, i task `low` e `medium` (sia Luna sia Terra) possono essere eseguiti **direttamente dal Root (`ROOT DIRECT`)** senza spawnare `worker` ridondanti.
> - `spawn_agent` resta riservato agli **specialisti di dominio** (`explorer`, `researcher`, `reviewer` o specialisti locali), ai task pesanti **`high` / `xhigh`** e all'escalation verso **`gpt-6.2-sol`**, con un tetto massimo di **3 subagenti paralleli** e **4–6 totali** per richiesta/obiettivo.

## Matrice di routing a 12 tier

| Famiglia | Tier (`effort`) | Esecuzione | Ruolo |
| --- | --- | --- | --- |
| **`gpt-6-luna`** | `low`, `medium` | `ROOT DIRECT` | Letture rapide, comandi immediati, fix locali su 1–2 file |
| **`gpt-6-luna`** | `high`, `xhigh` | `spawn worker` | Implementazioni multi-file, test, automazioni e debug lineare |
| **`gpt-6.1-terra`** | `low`, `medium` | `ROOT DIRECT` (con Root su Terra Medium) o `spawn specialist/worker` | Sintesi multi-step, coordinamento multi-modulo, refactoring |
| **`gpt-6.1-terra`** | `high`, `xhigh` | `spawn strong_worker` | Ingegneria multi-componente complessa e vincoli incrociati |
| **`gpt-6.2-sol`** | `low`, `medium`, `high`, `xhigh` | `spawn strong_worker` | Design/architettura, grafica vettoriale, audit critici e task ad alta incertezza |

*(Nota: `max`, `ultra` e `gpt-6-astra` restano solo manuali).*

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

> [!TIP]
> **Telemetria automatica a ZERO token (Codex `Stop` hook)**:
> Il Root **non** esegue mai comandi shell per loggare la telemetria (risparmiando 1 turno completo di inferenza Root per ogni sub-agente). Al termine del turno, l'hook `Stop` (`~/.codex/hooks/router_v5_stop_telemetry.py`) legge automaticamente `state_5.sqlite` in sola lettura e registra modello reale, effort, `tokens_used` e durata in `router_v5_live/`.
> Se su un PC non hai Python o non vuoi nemmeno la telemetria via hook, aggiungi `-NoTelemetry` (Windows) o `--no-telemetry` (macOS/Linux).

### Altri flag disponibili
* `-PolicyOnly` / `--policy-only`: aggiorna `AGENTS.md`, i sub-agenti in `agents/` e il `Stop` hook senza modificare `config.toml`.
* `-CodexHome <percorso>` / `--codex-home <percorso>`: specifica una cartella `.codex` personalizzata.

---

## Cosa fa l'installer (in modo idempotente)

1. Copia gli agenti generici (`worker.toml`, `strong-worker.toml`, `reviewer.toml`, `explorer.toml`, `researcher.toml`), più eventuali altri agenti `*.toml` locali presenti in `config/agents/`, in `~/.codex/agents/` (rimuovendo eventuale `router.toml` legacy).
2. Installa `~/.codex/hooks/router_v5_stop_telemetry.py` e registra l'hook `Stop` dentro `~/.codex/hooks.json` **preservando intatti eventuali altri hook esistenti** (es. `PreToolUse`). La telemetria è solo oggettiva (`live_decisions.jsonl`), senza fabbricare esiti non verificati.
3. Inserisce o aggiorna il blocco `<!-- CODEX-TOKEN-MINIMAL START --> ... <!-- CODEX-TOKEN-MINIMAL END -->` dentro `~/.codex/AGENTS.md` **senza cancellare** altre tue istruzioni personali presenti nel file, includendo **Subagent Fan-Out Cap & Anti-Loop Guard** (massimo **3** subagenti concorrenti, **4–6** totali per richiesta/obiettivo, divieto di modelli deprecati `gpt-6-sol`/`gpt-6.1-sol` e circuit breaker dopo 10–15 tentativi falliti consecutivi).
4. Crea un backup `config.toml.bak` e imposta in `~/.codex/config.toml`:
   * `model_provider = "openai"`, `model = "gpt-6.1-terra"`, `model_reasoning_effort = "medium"`
   * `[features] multi_agent = true`
   * `[agents] max_concurrent_threads_per_session = 3`, `default_subagent_model = "gpt-6-luna"` e `default_subagent_reasoning_effort = "medium"`
   *(preservando tutte le altre sezioni esistenti come `mcp_servers`, `projects`, `plugins`, ecc.)*.

---

## Impostazioni consigliate in Codex Desktop

1. **Riavvia Codex** e apri sempre una **nuova chat** dopo l'installazione o un aggiornamento.
2. Imposta i permessi della chat su **`Accesso completo`**, così il Root può spawnare i sub-agenti (`worker`, `strong_worker`) e scrivere la telemetria senza blocchi sandbox.

---

## Aggiornare il router su tutti i PC

Quando vengono aggiornati i modelli o le regole nella repo:

```bash
git pull
# su Windows:
powershell -ExecutionPolicy Bypass -File .\install.ps1
# su macOS/Linux:
bash ./install.sh
```

---

## Eseguire la test suite

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```
