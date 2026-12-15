import unittest
from pathlib import Path


class DispatchPolicyTests(unittest.TestCase):
    def test_v51_matrix_allows_direct_work_and_all_twelve_tiers(self):
        policy = (Path(__file__).parents[1] / "config" / "openai-delegation-v5.md").read_text(encoding="utf-8")
        self.assertIn("zero pre-task bureaucracy", policy)
        self.assertIn("Do not create temporary JSON files", policy)
        self.assertIn("Clarity of the prompt ≠ simplicity", policy)
        for model in ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"):
            for effort in ("low", "medium", "high", "xhigh"):
                self.assertIn(f"`{model} / {effort}`", policy)
        self.assertIn("ROOT DIRECT, zero spawn", policy)
        self.assertIn("max`, `ultra`, and GPT-6 Astra remain manual-only", policy)

    def test_policy_includes_verification_gate_and_objective_telemetry(self):
        policy = (Path(__file__).parents[1] / "config" / "openai-delegation-v5.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Mandatory Verification Gate", policy)
        self.assertIn("Fresh Sessions", policy)
        self.assertIn("Subagent Fan-Out Cap & Anti-Loop Guard", policy)
        self.assertIn("max_concurrent_threads_per_session = 3", policy)
        self.assertIn("NEVER spawn `gpt-6-sol` or `gpt-6.1-sol`", policy)
        self.assertIn("router_v5_stop_telemetry.py", policy)
        self.assertNotIn("For `phase`, choose only", policy)


if __name__ == "__main__":
    unittest.main()
