"""Zero-token Codex UserPromptSubmit context bloat guard for Router V5.3.

Checks transcript size and state_5.sqlite cumulative tokens for the active
session_id before a turn runs. If bloated (>=50M tokens or >=12MB transcript),
injects a concise additionalContext reminder with a 1-in-5 prompt cooldown.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

TRANSCRIPT_BYTES_THRESHOLD = 12 * 1024 * 1024
TOKENS_THRESHOLD = 50_000_000
COOLDOWN_INTERVAL = 5
SESSION_TTL_SECONDS = 86400 * 7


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
            prefix=".prompt-guard-",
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


def _get_session_tokens(db_path: Path, session_id: str) -> int:
    if not session_id or not db_path.is_file():
        return 0
    conn = None
    try:
        db_uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True, timeout=1.0)
        cur = conn.cursor()
        cur.execute("SELECT COALESCE(tokens_used, 0) FROM threads WHERE id = ?", (session_id,))
        row = cur.fetchone()
        return int(row[0]) if row and row[0] is not None else 0
    except Exception:
        return 0
    finally:
        if conn is not None:
            conn.close()


def evaluate_prompt_submit(
    payload: dict | None,
    *,
    codex_home: Path | None = None,
    now: float | None = None,
) -> dict | None:
    """Inspect session size and emit additionalContext alert when bloated."""
    if not isinstance(payload, dict):
        return None
    if payload.get("hook_event_name") != "UserPromptSubmit":
        return None

    home = _resolve_codex_home(codex_home)
    session_id = str(payload.get("session_id") or "")
    transcript_raw = payload.get("transcript_path")

    transcript_bytes = 0
    if isinstance(transcript_raw, str) and transcript_raw.strip():
        tpath = Path(transcript_raw)
        try:
            if tpath.is_file():
                transcript_bytes = tpath.stat().st_size
        except OSError:
            transcript_bytes = 0

    tokens_used = _get_session_tokens(home / "state_5.sqlite", session_id)
    if transcript_bytes < TRANSCRIPT_BYTES_THRESHOLD and tokens_used < TOKENS_THRESHOLD:
        return None

    ts = float(now if now is not None else time.time())
    state_key = session_id or str(transcript_raw or "default")
    state_path = home / "router_v5_live" / "prompt_guard_state.json"
    state = _load_state(state_path, ts)
    sessions = state.setdefault("sessions", {})
    sess = sessions.get(state_key)
    if not isinstance(sess, dict):
        sess = {"bloated_prompts": 0, "updated_at": ts}
        sessions[state_key] = sess

    count = int(sess.get("bloated_prompts", 0)) + 1
    sess["bloated_prompts"] = count
    sess["updated_at"] = ts
    _save_state(state_path, state)

    # Warn on 1st bloated prompt, then every 5th prompt (1, 6, 11, ...)
    if (count - 1) % COOLDOWN_INTERVAL != 0:
        return None

    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": (
                "[Router V5.3 Context Budget Alert] Session context is bloated "
                "(>50M cumulative tokens or >12MB transcript). Avoid multi-agent fan-out here; "
                "execute compactly or advise the user to run /compact or open a fresh chat for new topics."
            ),
        }
    }


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        output = evaluate_prompt_submit(payload)
        if output is not None:
            sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
