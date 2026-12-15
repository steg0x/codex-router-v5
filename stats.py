"""Diagnostic CLI for Codex Router V5.3 usage, costs, bloated sessions, and rework anomalies.

Reads <CODEX_HOME>/state_5.sqlite (read-only) and <CODEX_HOME>/router_v5_live/live_decisions.jsonl.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

BLOATED_TOKENS_THRESHOLD = 50_000_000


def _resolve_codex_home(codex_home: str | None = None) -> Path:
    if codex_home:
        return Path(codex_home).expanduser()
    env_home = os.environ.get("CODEX_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".codex"


def _project_label(cwd: str | None) -> str:
    if not cwd:
        return "unknown"
    cleaned = cwd[4:] if cwd.startswith("\\\\?\\") else cwd
    cleaned = cleaned.rstrip("\\/")
    return os.path.basename(cleaned) or cleaned or "unknown"


def collect_stats(codex_home: Path, days: int = 7) -> dict[str, Any]:
    cutoff_epoch = int(time.time()) - max(1, days) * 86400
    db_path = codex_home / "state_5.sqlite"
    decisions_path = codex_home / "router_v5_live" / "live_decisions.jsonl"

    summary = {
        "days": days,
        "threads": 0,
        "roots": 0,
        "subagents": 0,
        "total_tokens": 0,
        "avg_tokens_per_root": 0.0,
    }
    by_route: list[dict[str, Any]] = []
    top_threads: list[dict[str, Any]] = []

    if db_path.is_file():
        conn = None
        try:
            db_uri = f"{db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True, timeout=2.0)
            cur = conn.cursor()

            row = cur.execute(
                """
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN agent_role IS NULL OR agent_role = '' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN agent_role IS NOT NULL AND agent_role != '' THEN 1 ELSE 0 END),
                    SUM(COALESCE(tokens_used, 0))
                FROM threads
                WHERE updated_at >= ?
                """,
                (cutoff_epoch,),
            ).fetchone()
            if row and row[0]:
                threads, roots, subs, total_tok = int(row[0]), int(row[1] or 0), int(row[2] or 0), int(row[3] or 0)
                root_tok_row = cur.execute(
                    """
                    SELECT AVG(COALESCE(tokens_used, 0))
                    FROM threads
                    WHERE updated_at >= ? AND (agent_role IS NULL OR agent_role = '')
                    """,
                    (cutoff_epoch,),
                ).fetchone()
                avg_root = float(root_tok_row[0] or 0.0) if root_tok_row else 0.0
                summary.update(
                    {
                        "threads": threads,
                        "roots": roots,
                        "subagents": subs,
                        "total_tokens": total_tok,
                        "avg_tokens_per_root": round(avg_root, 1),
                    }
                )

            for r in cur.execute(
                """
                SELECT
                    COALESCE(model, 'unknown'),
                    COALESCE(reasoning_effort, 'unknown'),
                    COALESCE(NULLIF(agent_role, ''), '<ROOT>'),
                    COUNT(*),
                    SUM(COALESCE(tokens_used, 0))
                FROM threads
                WHERE updated_at >= ?
                GROUP BY 1, 2, 3
                ORDER BY 5 DESC
                LIMIT 20
                """,
                (cutoff_epoch,),
            ):
                by_route.append(
                    {
                        "model": r[0],
                        "effort": r[1],
                        "role": r[2],
                        "count": int(r[3]),
                        "tokens": int(r[4] or 0),
                    }
                )

            for r in cur.execute(
                """
                SELECT
                    id,
                    COALESCE(model, 'unknown'),
                    COALESCE(reasoning_effort, 'unknown'),
                    COALESCE(NULLIF(agent_role, ''), '<ROOT>'),
                    COALESCE(tokens_used, 0),
                    cwd,
                    COALESCE(title, '')
                FROM threads
                WHERE updated_at >= ?
                ORDER BY COALESCE(tokens_used, 0) DESC
                LIMIT 10
                """,
                (cutoff_epoch,),
            ):
                tok = int(r[4] or 0)
                top_threads.append(
                    {
                        "id": str(r[0])[:12],
                        "model": r[1],
                        "effort": r[2],
                        "role": r[3],
                        "tokens": tok,
                        "bloated": tok >= BLOATED_TOKENS_THRESHOLD,
                        "project": _project_label(r[5]),
                        "title": str(r[6]).replace("\n", " ")[:60],
                    }
                )
        finally:
            if conn is not None:
                conn.close()

    anomalies = {
        "telemetry_records": 0,
        "token_spikes": 0,
        "rework_suspected": 0,
        "recent_examples": [],
    }
    if decisions_path.is_file():
        recent_examples: list[dict[str, Any]] = []
        for line in decisions_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            anomalies["telemetry_records"] += 1
            is_spike = bool(rec.get("token_spike"))
            is_rework = bool(rec.get("rework_suspected"))
            if is_spike:
                anomalies["token_spikes"] += 1
            if is_rework:
                anomalies["rework_suspected"] += 1
            if is_spike or is_rework:
                recent_examples.append(
                    {
                        "task_id": rec.get("task_id"),
                        "project": rec.get("project"),
                        "role": rec.get("agent_role") or rec.get("execution_mode"),
                        "tokens_used": rec.get("tokens_used"),
                        "token_spike": is_spike,
                        "rework_suspected": is_rework,
                        "decision_at": rec.get("decision_at"),
                    }
                )
        anomalies["recent_examples"] = recent_examples[-10:]

    return {
        "codex_home": str(codex_home),
        "summary": summary,
        "by_route": by_route,
        "top_threads": top_threads,
        "anomalies": anomalies,
    }


def format_report(data: dict[str, Any]) -> str:
    s = data["summary"]
    lines = [
        f"=== Codex Router V5.3 Stats (last {s['days']} days | {data['codex_home']}) ===",
        (
            f"Threads: {s['threads']} (roots={s['roots']}, subagents={s['subagents']}) | "
            f"Total tokens: {s['total_tokens']:,} | Avg/root: {s['avg_tokens_per_root']:,.1f}"
        ),
        "",
        "--- Usage by Model / Effort / Role ---",
    ]
    if not data["by_route"]:
        lines.append("  (no data)")
    else:
        for row in data["by_route"]:
            lines.append(
                f"  {row['model']} / {row['effort']} | {row['role']} | n={row['count']} | tok={row['tokens']:,}"
            )

    lines.extend(["", "--- Top 10 Highest-Token Threads ---"])
    if not data["top_threads"]:
        lines.append("  (no data)")
    else:
        for t in data["top_threads"]:
            flag = " [BLOATED >=50M]" if t["bloated"] else ""
            lines.append(
                f"  {t['id']} | {t['model']}/{t['effort']} | {t['role']} | tok={t['tokens']:,}{flag} | {t['project']} | {t['title']}"
            )

    a = data["anomalies"]
    lines.extend(
        [
            "",
            "--- Stop Telemetry Anomalies ---",
            (
                f"Records: {a['telemetry_records']} | "
                f"token_spike (>=10M): {a['token_spikes']} | "
                f"rework_suspected: {a['rework_suspected']}"
            ),
        ]
    )
    for ex in a["recent_examples"]:
        lines.append(
            f"  {ex.get('decision_at')} | {ex.get('project')} | {ex.get('role')} | "
            f"tok={ex.get('tokens_used')} | spike={ex.get('token_spike')} rework={ex.get('rework_suspected')}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Codex Router V5.3 token & rework diagnostics.")
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7)")
    parser.add_argument("--codex-home", default=None, help="Override CODEX_HOME directory")
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    args = parser.parse_args(argv)

    home = _resolve_codex_home(args.codex_home)
    data = collect_stats(home, days=args.days)
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(format_report(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
