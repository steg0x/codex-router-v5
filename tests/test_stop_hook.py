import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

HOOK_PATH = Path(__file__).parents[1] / "config" / "hooks" / "router_v5_stop_telemetry.py"


def _load_hook_module():
    spec = importlib.util.spec_from_file_location("router_v5_stop_telemetry", HOOK_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _create_mock_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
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
            source TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE thread_spawn_edges (
            parent_thread_id TEXT,
            child_thread_id TEXT,
            status TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def _insert_thread(
    db_path: Path,
    *,
    tid: str,
    created_at: int,
    updated_at: int,
    model: str,
    effort: str,
    role: str | None,
    tokens: int,
    cwd: str,
    parent_id: str | None = None,
    agent_path: str | None = None,
    edge_status: str = "closed",
) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    source = (
        json.dumps(
            {
                "subagent": {
                    "thread_spawn": {
                        "parent_thread_id": parent_id,
                        "depth": 1,
                        "agent_path": agent_path or "/root/task_alpha",
                        "agent_role": role,
                    }
                }
            }
        )
        if parent_id
        else "vscode"
    )
    cur.execute(
        "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (tid, created_at, updated_at, model, effort, role, tokens, cwd, source),
    )
    if parent_id:
        cur.execute(
            "INSERT INTO thread_spawn_edges VALUES (?, ?, ?)",
            (parent_id, tid, edge_status),
        )
    conn.commit()
    conn.close()


class StopHookTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.hook = _load_hook_module()

    def test_records_v53_objective_telemetry_with_spike_and_rework_detection(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            db = home / "state_5.sqlite"
            _create_mock_db(db)

            _insert_thread(
                db,
                tid="root-0001",
                created_at=1795600000,
                updated_at=1795600200,
                model="gpt-6.1-terra",
                effort="medium",
                role=None,
                tokens=5000,
                cwd=r"C:\work\my_project",
            )
            _insert_thread(
                db,
                tid="child-terra-0001",
                created_at=1795600010,
                updated_at=1795600055,
                model="gpt-6.1-terra",
                effort="high",
                role="strong_worker",
                tokens=420000,
                cwd=r"C:\work\my_project",
                parent_id="root-0001",
                agent_path="/root/refactor_pipeline",
            )
            # Second strong_worker on same project/parent within 600s + >=10M tokens -> rework_suspected & token_spike
            _insert_thread(
                db,
                tid="child-sol62-0002",
                created_at=1795600060,
                updated_at=1795600110,
                model="gpt-6.2-sol",
                effort="medium",
                role="strong_worker",
                tokens=12500000,
                cwd=r"\\?\C:\work\my_project",
                parent_id="root-0001",
                agent_path="/root/design_svg",
            )
            # Still-running open child thread must NOT be captured prematurely
            _insert_thread(
                db,
                tid="child-open-0004",
                created_at=1795600112,
                updated_at=1795600112,
                model="gpt-6.1-terra",
                effort="medium",
                role="worker",
                tokens=0,
                cwd=r"C:\work\my_project",
                parent_id="root-0001",
                agent_path="/root/still_running",
                edge_status="open",
            )
            # Manual Astra must be skipped without breaking watermark
            _insert_thread(
                db,
                tid="child-astra-0003",
                created_at=1795600115,
                updated_at=1795600119,
                model="gpt-6-astra",
                effort="high",
                role="strong_worker",
                tokens=100000,
                cwd=r"C:\work\my_project",
                parent_id="root-0001",
                agent_path="/root/manual_astra",
            )

            payload = {
                "session_id": "root-0001",
                "hook_event_name": "Stop",
                "model": "gpt-6.1-terra",
                "last_assistant_message": "[Route: L4 (gpt-6.2-sol/medium) -> spawn strong_worker | reason: svg_layout]\nDone.",
            }
            first = self.hook.process_stop_event(payload, codex_home=home)
            self.assertEqual(first["recorded"], 2)
            self.assertEqual(first["skipped_non_auto"], 1)

            # Re-running on same parent OR child session_id must NOT duplicate
            second = self.hook.process_stop_event(payload, codex_home=home)
            self.assertEqual(second["recorded"], 0)
            third = self.hook.process_stop_event(
                {"session_id": "child-terra-0001", "hook_event_name": "Stop"},
                codex_home=home,
            )
            self.assertEqual(third["recorded"], 0)

            state_dir = home / "router_v5_live"
            decisions = [
                json.loads(line)
                for line in (state_dir / "live_decisions.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(decisions), 2)
            self.assertEqual(decisions[0]["schema_version"], "live_v53_objective_telemetry")
            self.assertEqual(decisions[0]["parent_session_id"], "root-0001")
            self.assertFalse(decisions[0]["token_spike"])
            self.assertFalse(decisions[0]["rework_suspected"])

            self.assertEqual(decisions[1]["model"], "gpt-6.2-sol")
            self.assertEqual(decisions[1]["reasoning_effort"], "medium")
            self.assertEqual(decisions[1]["agent_role"], "strong_worker")
            self.assertEqual(decisions[1]["reason_code"], "svg_layout")
            self.assertEqual(decisions[1]["project"], "my_project")
            self.assertTrue(decisions[1]["token_spike"])
            self.assertTrue(decisions[1]["rework_suspected"])

            # Must NOT pollute outcome_registry.jsonl with fabricated verified_success outcomes
            self.assertFalse((state_dir / "outcome_registry.jsonl").exists())

    def test_cold_start_without_session_id_initializes_watermark_without_backfill(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            db = home / "state_5.sqlite"
            _create_mock_db(db)
            _insert_thread(
                db,
                tid="old-child-0001",
                created_at=1795500000,
                updated_at=1795500030,
                model="gpt-6.1-terra",
                effort="medium",
                role="worker",
                tokens=12345,
                cwd=r"C:\work\old",
                parent_id="old-root",
            )
            init_res = self.hook.process_stop_event({}, codex_home=home)
            self.assertEqual(init_res["recorded"], 0)
            self.assertEqual(init_res["initialized_watermark"], 1795500000)
            self.assertFalse((home / "router_v5_live" / "live_decisions.jsonl").exists())

            _insert_thread(
                db,
                tid="new-child-0002",
                created_at=1795500100,
                updated_at=1795500120,
                model="gpt-6-luna",
                effort="high",
                role="worker",
                tokens=22222,
                cwd=r"C:\work\new",
                parent_id="new-root",
            )
            next_res = self.hook.process_stop_event({"hook_event_name": "Stop"}, codex_home=home)
            self.assertEqual(next_res["recorded"], 1)

    def test_main_never_prints_stdout_or_fails_on_bad_stdin(self):
        for raw_stdin in ("{bad json", "", json.dumps({"hook_event_name": "PreToolUse"})):
            with self.subTest(raw_stdin=raw_stdin):
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(raw_stdin)), redirect_stdout(buf):
                    code = self.hook.main()
                self.assertEqual(code, 0)
                self.assertEqual(buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
