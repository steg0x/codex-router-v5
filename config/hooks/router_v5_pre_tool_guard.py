"""Zero-token Codex PreToolUse circuit breaker for Router V5.3.

Enforces three physical guardrails before tool execution:
1. Blocks deprecated models (gpt-6-sol / gpt-6.1-sol) in spawn_agent calls.
2. Caps subagent fan-out (max 6 per turn, max 12 in a rolling 15-minute window).
3. Caps runaway exec retries (max 40 exec calls per turn).

Exits 0 with empty stdout when allowing; prints a PreToolUse block JSON when blocking.
Never raises an uncaught exception so Codex turns are never crashed by hook errors.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

MAX_TURN_SPAWNS = 6
MAX_WINDOW_SPAWNS = 12
WINDOW_SECONDS = 900
MAX_TURN_EXECS = 40
SESSION_TTL_SECONDS = 86400

DEPRECATED_MODEL_RE = re.compile(r"\bgpt-6(?:\.1)?-sol\b", re.IGNORECASE)
JS_SPAWN_RE = re.compile(r"\btools\.spawn_agent\s*\(")
EXEC_TOOLS = {"exec", "exec_command", "shell", "bash", "powershell"}


def _resolve_codex_home(codex_home: Path | None = None) -> Path:
    if codex_home is not None:
        return Path(codex_home)
    env_home = os.environ.get("CODEX_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".codex"


def _load_state(path: Path, now: float) -> dict:
    if not path.is_file():
        return {"sessions": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        sessions = data.get("sessions") if isinstance(data, dict) else {}
        if not isinstance(sessions, dict):
            return {"sessions": {}}
        cutoff = now - SESSION_TTL_SECONDS
        pruned = {
            sid: sdata
            for sid, sdata in sessions.items()
            if isinstance(sdata, dict) and float(sdata.get("updated_at", 0)) >= cutoff
        }
        return {"sessions": pruned}
    except Exception:
        return {"sessions": {}}


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, separators=(",", ":")) + "\n"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=".guard-",
            suffix=".tmp",
            delete=False,
        ) as out:
            temp_path = Path(out.name)
            out.write(payload)
            out.flush()
        os.replace(temp_path, path)
    finally:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _extract_text_blob(tool_input: object) -> str:
    if isinstance(tool_input, str):
        return tool_input
    if isinstance(tool_input, dict):
        return json.dumps(tool_input, ensure_ascii=False)
    return ""


def _check_deprecated_model(tool_name: str, tool_input: object, blob: str) -> str | None:
    if tool_name == "spawn_agent":
        if isinstance(tool_input, dict):
            model_val = str(tool_input.get("model") or "")
            if DEPRECATED_MODEL_RE.search(model_val):
                return model_val
        m = DEPRECATED_MODEL_RE.search(blob)
        if m:
            return m.group(0)
    elif tool_name in EXEC_TOOLS and JS_SPAWN_RE.search(blob):
        m = DEPRECATED_MODEL_RE.search(blob)
        if m:
            return m.group(0)
    return None


def evaluate_pre_tool(
    payload: dict | None,
    *,
    codex_home: Path | None = None,
    now: float | None = None,
) -> dict | None:
    """Evaluate a PreToolUse event. Returns block decision dict or None to allow."""
    if not isinstance(payload, dict):
        return None
    if payload.get("hook_event_name") != "PreToolUse":
        return None

    tool_name = str(payload.get("tool_name") or payload.get("name") or "").strip()
    if not tool_name:
        return None

    tool_input = payload.get("tool_input")
    blob = _extract_text_blob(tool_input)

    # 1. Deprecated model guard
    bad_model = _check_deprecated_model(tool_name, tool_input, blob)
    if bad_model:
        return {
            "decision": "block",
            "reason": (
                f"Router V5.3 Guard: deprecated model '{bad_model}' (gpt-6-sol / gpt-6.1-sol) "
                "is banned. Use gpt-6-luna, gpt-6.1-terra, or gpt-6.2-sol."
            ),
        }

    spawn_count = 0
    is_exec = False
    if tool_name == "spawn_agent":
        spawn_count = 1
    elif tool_name in EXEC_TOOLS:
        js_spawns = len(JS_SPAWN_RE.findall(blob))
        if js_spawns > 0:
            spawn_count = js_spawns
        else:
            is_exec = True

    if spawn_count == 0 and not is_exec:
        return None

    ts = float(now if now is not None else time.time())
    session_id = str(payload.get("session_id") or "default_session")
    turn_id = str(payload.get("turn_id") or "default_turn")

    home = _resolve_codex_home(codex_home)
    state_path = home / "router_v5_live" / "guard_state.json"
    state = _load_state(state_path, ts)
    sessions = state.setdefault("sessions", {})
    sess = sessions.get(session_id)
    if not isinstance(sess, dict):
        sess = {"updated_at": ts, "spawn_timestamps": [], "turns": {}}
        sessions[session_id] = sess

    sess["updated_at"] = ts
    turns = sess.setdefault("turns", {})
    turn_data = turns.get(turn_id)
    if not isinstance(turn_data, dict):
        turn_data = {"spawns": 0, "execs": 0}
        # Keep only the latest 10 turns per session to keep state compact
        if len(turns) >= 10:
            for old_key in list(turns.keys())[:-9]:
                del turns[old_key]
        turns[turn_id] = turn_data

    # 2. Subagent fan-out cap (per-turn and 15-minute rolling window)
    if spawn_count > 0:
        cutoff = ts - WINDOW_SECONDS
        recent_spawns = [
            float(t) for t in sess.get("spawn_timestamps", []) if float(t) >= cutoff
        ]
        cur_turn_spawns = int(turn_data.get("spawns", 0))
        if cur_turn_spawns + spawn_count > MAX_TURN_SPAWNS or len(recent_spawns) + spawn_count > MAX_WINDOW_SPAWNS:
            return {
                "decision": "block",
                "reason": (
                    "Router V5.3 Fan-Out Cap: subagent budget exceeded "
                    f"(max {MAX_TURN_SPAWNS}/turn, {MAX_WINDOW_SPAWNS}/15min). "
                    "Consolidate remaining items into 1 batch Python script or ask the user."
                ),
            }
        turn_data["spawns"] = cur_turn_spawns + spawn_count
        recent_spawns.extend([ts] * spawn_count)
        sess["spawn_timestamps"] = recent_spawns
        _save_state(state_path, state)
        return None

    # 3. Runaway exec loop breaker
    if is_exec:
        cur_turn_execs = int(turn_data.get("execs", 0))
        if cur_turn_execs + 1 > MAX_TURN_EXECS:
            return {
                "decision": "block",
                "reason": (
                    f"Router V5.3 Circuit Breaker: >{MAX_TURN_EXECS} exec calls in one turn. "
                    "Stop retrying in a loop, summarize current blocker/progress, and switch strategy or ask the user."
                ),
            }
        turn_data["execs"] = cur_turn_execs + 1
        _save_state(state_path, state)
        return None

    return None


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        decision = evaluate_pre_tool(payload)
        if decision is not None:
            sys.stdout.write(json.dumps(decision, ensure_ascii=False) + "\n")
    except Exception:
        # Never block or crash Codex on hook error.
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
