import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

PRE_GUARD_PATH = Path(__file__).parents[1] / "config" / "hooks" / "router_v5_pre_tool_guard.py"
PROMPT_GUARD_PATH = Path(__file__).parents[1] / "config" / "hooks" / "router_v5_prompt_guard.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class GuardHooksTests(unittest.TestCase):
    def setUp(self):
        self.pre_guard = _load_module("router_v5_pre_tool_guard", PRE_GUARD_PATH)
        self.prompt_guard = _load_module("router_v5_prompt_guard", PROMPT_GUARD_PATH)

    def test_pre_tool_guard_allows_normal_and_blocks_deprecated_models(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            ok = self.pre_guard.evaluate_pre_tool(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "s1",
                    "turn_id": "t1",
                    "tool_name": "spawn_agent",
                    "tool_input": {"agent_type": "worker", "model": "gpt-6.1-terra"},
                },
                codex_home=home,
                now=1000.0,
            )
            self.assertIsNone(ok)

            # Deprecated gpt-6-sol and gpt-6.1-sol must be blocked
            for bad_model in ("gpt-6-sol", "gpt-6.1-sol"):
                blocked = self.pre_guard.evaluate_pre_tool(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": "s1",
                        "turn_id": "t1",
                        "tool_name": "spawn_agent",
                        "tool_input": {"agent_type": "strong_worker", "model": bad_model},
                    },
                    codex_home=home,
                    now=1001.0,
                )
                self.assertIsNotNone(blocked)
                self.assertEqual(blocked["decision"], "block")
                self.assertIn("deprecated", blocked["reason"].lower())

            # Normal exec mentioning gpt-6-sol in a grep command (no tools.spawn_agent) must NOT block
            grep_ok = self.pre_guard.evaluate_pre_tool(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "s1",
                    "turn_id": "t1",
                    "tool_name": "exec",
                    "tool_input": {"cmd": "rg 'gpt-6-sol' logs/"},
                },
                codex_home=home,
                now=1002.0,
            )
            self.assertIsNone(grep_ok)

    def test_pre_tool_guard_blocks_subagent_fanout_and_runaway_exec_loop(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            # 6 spawns in same turn allowed; 7th blocked
            for i in range(6):
                res = self.pre_guard.evaluate_pre_tool(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": "sess-cap",
                        "turn_id": "turn-1",
                        "tool_name": "spawn_agent",
                        "tool_input": {"agent_type": "researcher", "model": "gpt-6.1-terra"},
                    },
                    codex_home=home,
                    now=2000.0 + i,
                )
                self.assertIsNone(res)

            blocked_spawn = self.pre_guard.evaluate_pre_tool(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "sess-cap",
                    "turn_id": "turn-1",
                    "tool_name": "spawn_agent",
                    "tool_input": {"agent_type": "researcher", "model": "gpt-6.1-terra"},
                },
                codex_home=home,
                now=2010.0,
            )
            self.assertIsNotNone(blocked_spawn)
            self.assertEqual(blocked_spawn["decision"], "block")
            self.assertIn("Fan-Out Cap", blocked_spawn["reason"])

            # 40 execs in a turn allowed; 41st blocked
            for i in range(40):
                res = self.pre_guard.evaluate_pre_tool(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": "sess-exec",
                        "turn_id": "turn-exec",
                        "tool_name": "exec",
                        "tool_input": {"cmd": f"echo {i}"},
                    },
                    codex_home=home,
                    now=3000.0 + i,
                )
                self.assertIsNone(res)

            blocked_exec = self.pre_guard.evaluate_pre_tool(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "sess-exec",
                    "turn_id": "turn-exec",
                    "tool_name": "exec",
                    "tool_input": {"cmd": "echo 41"},
                },
                codex_home=home,
                now=3050.0,
            )
            self.assertIsNotNone(blocked_exec)
            self.assertEqual(blocked_exec["decision"], "block")
            self.assertIn("Circuit Breaker", blocked_exec["reason"])

    def test_prompt_guard_warns_only_when_bloated_with_cooldown(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            small_transcript = home / "small.jsonl"
            small_transcript.write_text("hello\n", encoding="utf-8")

            db = home / "state_5.sqlite"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, tokens_used INTEGER)")
            conn.execute("INSERT INTO threads VALUES ('small-sess', 100000)")
            conn.execute("INSERT INTO threads VALUES ('big-sess', 55000000)")
            conn.commit()
            conn.close()

            # Small session -> silent (None)
            res_small = self.prompt_guard.evaluate_prompt_submit(
                {
                    "hook_event_name": "UserPromptSubmit",
                    "session_id": "small-sess",
                    "transcript_path": str(small_transcript),
                },
                codex_home=home,
                now=1000.0,
            )
            self.assertIsNone(res_small)

            # Big session -> warns on 1st, silent on 2..5, warns on 6th
            outputs = []
            for i in range(6):
                outputs.append(
                    self.prompt_guard.evaluate_prompt_submit(
                        {
                            "hook_event_name": "UserPromptSubmit",
                            "session_id": "big-sess",
                            "transcript_path": str(small_transcript),
                        },
                        codex_home=home,
                        now=1100.0 + i,
                    )
                )
            self.assertIsNotNone(outputs[0])
            self.assertEqual(outputs[0]["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
            self.assertIn("Context Budget Alert", outputs[0]["hookSpecificOutput"]["additionalContext"])
            for mid in outputs[1:5]:
                self.assertIsNone(mid)
            self.assertIsNotNone(outputs[5])

    def test_main_handles_bad_stdin_safely(self):
        for mod in (self.pre_guard, self.prompt_guard):
            for raw in ("{bad json", ""):
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(raw)), redirect_stdout(buf):
                    code = mod.main()
                self.assertEqual(code, 0)
                self.assertEqual(buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
