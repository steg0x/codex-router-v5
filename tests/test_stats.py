import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import stats


class StatsCliTests(unittest.TestCase):
    def test_collect_stats_and_json_output(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            db = home / "state_5.sqlite"
            now = int(time.time())
            conn = sqlite3.connect(db)
            conn.execute(
                """
                CREATE TABLE threads (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER,
                    updated_at INTEGER,
                    model TEXT,
                    reasoning_effort TEXT,
                    agent_role TEXT,
                    tokens_used INTEGER,
                    cwd TEXT,
                    title TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("root-1", now - 100, now - 50, "gpt-6.1-terra", "medium", None, 60_000_000, r"C:\work\proj_a", "Big root"),
            )
            conn.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("sub-1", now - 80, now - 60, "gpt-6.1-terra", "high", "worker", 12_000_000, r"C:\work\proj_a", ""),
            )
            conn.commit()
            conn.close()

            live_dir = home / "router_v5_live"
            live_dir.mkdir(parents=True, exist_ok=True)
            (live_dir / "live_decisions.jsonl").write_text(
                json.dumps(
                    {
                        "task_id": "hook-sub-1",
                        "project": "proj_a",
                        "agent_role": "worker",
                        "tokens_used": 12_000_000,
                        "token_spike": True,
                        "rework_suspected": True,
                        "decision_at": "2026-12-15T10:00:00+00:00",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            data = stats.collect_stats(home, days=7)
            self.assertEqual(data["summary"]["threads"], 2)
            self.assertEqual(data["summary"]["roots"], 1)
            self.assertEqual(data["summary"]["subagents"], 1)
            self.assertEqual(data["summary"]["total_tokens"], 72_000_000)
            self.assertTrue(data["top_threads"][0]["bloated"])
            self.assertEqual(data["anomalies"]["token_spikes"], 1)
            self.assertEqual(data["anomalies"]["rework_suspected"], 1)

            report = stats.format_report(data)
            self.assertIn("[BLOATED >=50M]", report)
            self.assertIn("token_spike (>=10M): 1", report)


if __name__ == "__main__":
    unittest.main()
