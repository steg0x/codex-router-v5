#!/usr/bin/env bash
set -euo pipefail

CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"
POLICY_ONLY=0
NO_TELEMETRY=0
NO_GUARDS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --codex-home)
      CODEX_HOME_DIR="${2:-}"
      shift 2
      ;;
    --policy-only)
      POLICY_ONLY=1
      shift
      ;;
    --no-telemetry)
      NO_TELEMETRY=1
      shift
      ;;
    --no-guards)
      NO_GUARDS=1
      shift
      ;;
    -h|--help)
      echo "Usage: ./install.sh [--codex-home PATH] [--policy-only] [--no-telemetry] [--no-guards]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_DIR="$CODEX_HOME_DIR/agents"
HOOKS_DIR="$CODEX_HOME_DIR/hooks"
mkdir -p "$CODEX_HOME_DIR" "$AGENTS_DIR" "$HOOKS_DIR"

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python)"
fi

if [[ -z "$PYTHON_BIN" ]]; then
  echo "Error: python3 (or python) is required to run install.sh" >&2
  exit 1
fi

# 1. Sync subagent definitions
COPIED_AGENTS=()
for f in "$SCRIPT_DIR"/config/agents/*.toml; do
  [[ -e "$f" ]] || continue
  cp -f "$f" "$AGENTS_DIR/$(basename "$f")"
  COPIED_AGENTS+=("$(basename "$f")")
done
rm -f "$AGENTS_DIR/router.toml"

# 2. Copy hooks
STOP_TARGET="$HOOKS_DIR/router_v5_stop_telemetry.py"
PRE_TARGET="$HOOKS_DIR/router_v5_pre_tool_guard.py"
PROMPT_TARGET="$HOOKS_DIR/router_v5_prompt_guard.py"

if [[ "$NO_TELEMETRY" -eq 0 ]]; then
  cp -f "$SCRIPT_DIR/config/hooks/router_v5_stop_telemetry.py" "$STOP_TARGET"
else
  rm -f "$STOP_TARGET"
fi

if [[ "$NO_GUARDS" -eq 0 ]]; then
  cp -f "$SCRIPT_DIR/config/hooks/router_v5_pre_tool_guard.py" "$PRE_TARGET"
  cp -f "$SCRIPT_DIR/config/hooks/router_v5_prompt_guard.py" "$PROMPT_TARGET"
else
  rm -f "$PRE_TARGET" "$PROMPT_TARGET"
fi

# 3. Update hooks.json, AGENTS.md, and config.toml cleanly via Python
export ROUTER_REPO_DIR="$SCRIPT_DIR"
export ROUTER_CODEX_HOME="$CODEX_HOME_DIR"
export ROUTER_PYTHON_BIN="$PYTHON_BIN"
export ROUTER_POLICY_ONLY="$POLICY_ONLY"
export ROUTER_NO_TELEMETRY="$NO_TELEMETRY"
export ROUTER_NO_GUARDS="$NO_GUARDS"

"$PYTHON_BIN" - <<'PYEOF'
import json, os, re, shutil
from pathlib import Path

repo = Path(os.environ["ROUTER_REPO_DIR"])
home = Path(os.environ["ROUTER_CODEX_HOME"])
py_bin = os.environ["ROUTER_PYTHON_BIN"]
policy_only = os.environ["ROUTER_POLICY_ONLY"] == "1"
no_tel = os.environ["ROUTER_NO_TELEMETRY"] == "1"
no_guards = os.environ["ROUTER_NO_GUARDS"] == "1"

# --- Update hooks.json ---
hooks_json = home / "hooks.json"
data = json.loads(hooks_json.read_text(encoding="utf-8")) if hooks_json.is_file() and hooks_json.read_text(encoding="utf-8").strip() else {}
if not isinstance(data, dict):
    data = {}
hooks = data.setdefault("hooks", {})
if not isinstance(hooks, dict):
    hooks = {}
    data["hooks"] = hooks

def clean_event(event_name: str, marker: str) -> list:
    entries = hooks.get(event_name)
    if not isinstance(entries, list):
        return []
    out = []
    for group in entries:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if isinstance(inner, list):
            kept = [h for h in inner if not (isinstance(h, dict) and marker in str(h.get("command", "")))]
            if kept:
                ng = dict(group)
                ng["hooks"] = kept
                out.append(ng)
        else:
            out.append(group)
    return out

stop_entries = clean_event("Stop", "router_v5_stop_telemetry.py")
if not no_tel:
    stop_entries.append({"hooks": [{"type": "command", "command": f'{py_bin} "{home / "hooks" / "router_v5_stop_telemetry.py"}"', "timeout": 10}]})
if stop_entries:
    hooks["Stop"] = stop_entries
else:
    hooks.pop("Stop", None)

pre_entries = clean_event("PreToolUse", "router_v5_pre_tool_guard.py")
if not no_guards:
    pre_entries.append({"hooks": [{"type": "command", "command": f'{py_bin} "{home / "hooks" / "router_v5_pre_tool_guard.py"}"', "timeout": 10}], "matcher": "*"})
if pre_entries:
    hooks["PreToolUse"] = pre_entries
else:
    hooks.pop("PreToolUse", None)

prompt_entries = clean_event("UserPromptSubmit", "router_v5_prompt_guard.py")
if not no_guards:
    prompt_entries.append({"hooks": [{"type": "command", "command": f'{py_bin} "{home / "hooks" / "router_v5_prompt_guard.py"}"', "timeout": 10}]})
if prompt_entries:
    hooks["UserPromptSubmit"] = prompt_entries
else:
    hooks.pop("UserPromptSubmit", None)

hooks_json.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

# --- Render AGENTS.md ---
policy = (repo / "config" / "openai-delegation-v5.md").read_text(encoding="utf-8")
policy = (
    policy.replace("{{ROUTER_DIR}}", str(repo))
    .replace("{{CODEX_HOME}}/router_v5_live/", str(home / "router_v5_live") + "/")
    .replace("{{CODEX_HOME}}/hooks/", str(home / "hooks") + "/")
    .replace("{{CODEX_HOME}}", str(home))
)
if no_tel:
    policy = re.sub(r"(?m)^- \*\*Zero-Token Objective Telemetry\*\*:.*(?:\r?\n)?", "", policy).rstrip()
    policy += "\n- **Do NOT run shell commands to log routing telemetry.**\n"
if no_guards:
    policy = re.sub(r"(?m)^- \*\*Session Bloat Alert\*\*:.*(?:\r?\n)?", "", policy)

block = f"<!-- CODEX-TOKEN-MINIMAL START -->\n{policy.strip()}\n<!-- CODEX-TOKEN-MINIMAL END -->"
agents_md = home / "AGENTS.md"
existing = agents_md.read_text(encoding="utf-8") if agents_md.is_file() else ""
marker_re = re.compile(r"(?ms)<!-- CODEX-TOKEN-MINIMAL START -->.*?<!-- CODEX-TOKEN-MINIMAL END -->")
if marker_re.search(existing):
    updated_md = marker_re.sub(lambda _: block, existing)
elif not existing.strip():
    updated_md = block
else:
    updated_md = existing.rstrip() + "\n\n" + block
agents_md.write_text(updated_md.rstrip() + "\n", encoding="utf-8")

# --- Patch config.toml ---
if not policy_only:
    cfg = home / "config.toml"
    raw_cfg = ""
    if cfg.is_file():
        shutil.copy2(cfg, str(cfg) + ".bak")
        raw_cfg = cfg.read_text(encoding="utf-8")

    m = re.search(r"(?m)^\[", raw_cfg)
    preamble = raw_cfg[:m.start()] if m else raw_cfg
    rest = raw_cfg[m.start():] if m else ""

    def set_key(block_txt: str, key: str, line: str) -> str:
        pat = re.compile(r"(?m)^\s*" + re.escape(key) + r"\s*=.*$")
        if pat.search(block_txt):
            return pat.sub(line, block_txt)
        t = block_txt.rstrip()
        return (t + "\n" + line + "\n") if t else (line + "\n")

    def set_section(toml_txt: str, sec: str, kv: dict) -> str:
        pat = re.compile(r"(?ms)^(\[" + re.escape(sec) + r"\]\s*\r?\n)(.*?)(?=^\[|\Z)")
        sm = pat.search(toml_txt)
        if sm:
            hdr, body = sm.group(1), sm.group(2)
            for k, ln in kv.items():
                body = set_key(body, k, ln)
            rep = hdr + body.rstrip() + "\n\n"
            return toml_txt[:sm.start()] + rep + toml_txt[sm.end():]
        add = f"\n[{sec}]\n" + "".join(f"{ln}\n" for ln in kv.values())
        return toml_txt.rstrip() + "\n" + add

    def remove_section_key(toml_txt: str, sec: str, key: str) -> str:
        pat = re.compile(r"(?ms)^(\[" + re.escape(sec) + r"\]\s*\r?\n)(.*?)(?=^\[|\Z)")
        sm = pat.search(toml_txt)
        if not sm:
            return toml_txt
        hdr, body = sm.group(1), sm.group(2)
        body = re.sub(r"(?m)^\s*" + re.escape(key) + r"\s*=.*(?:\r?\n|$)", "", body)
        rep = (hdr + body.rstrip() + "\n\n") if body.strip() else (hdr + "\n")
        return toml_txt[:sm.start()] + rep + toml_txt[sm.end():]

    preamble = set_key(preamble, "model_provider", 'model_provider = "openai"')
    preamble = set_key(preamble, "model", 'model = "gpt-6.1-terra"')
    preamble = set_key(preamble, "model_reasoning_effort", 'model_reasoning_effort = "medium"')
    combined = (preamble.rstrip() + "\n\n" + rest.lstrip()) if rest.strip() else (preamble.rstrip() + "\n")
    combined = remove_section_key(combined, "features", "multi_agent")
    combined = set_section(combined, "features", {
        "codex_hooks": "codex_hooks = true",
    })
    combined = set_section(combined, "agents", {
        "max_concurrent_threads_per_session": "max_concurrent_threads_per_session = 3",
        "max_depth": "max_depth = 1",
        "job_max_runtime_seconds": "job_max_runtime_seconds = 900",
        "default_subagent_model": 'default_subagent_model = "gpt-6-luna"',
        "default_subagent_reasoning_effort": 'default_subagent_reasoning_effort = "medium"',
    })
    cfg.write_text(combined.strip() + "\n", encoding="utf-8")
PYEOF

echo "Codex Router V5.3 installato con successo in: $CODEX_HOME_DIR"
echo "  Sub-agenti: ${COPIED_AGENTS[*]:-none}"
echo "  Prossimo passo: riavvia Codex e apri una NUOVA chat."