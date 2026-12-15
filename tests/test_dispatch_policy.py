import unittest
from pathlib import Path


class DispatchPolicyTests(unittest.TestCase):
    def test_v53_four_lane_matrix_and_terra_base(self):
        policy = (Path(__file__).parents[1] / "config" / "openai-delegation-v5.md").read_text(encoding="utf-8")
        self.assertIn("TOKEN-MINIMAL V5.3", policy)
        self.assertIn("Base Root Model (`gpt-6.1-terra / medium`)", policy)
        for lane in ("L1: DIRECT", "L2: FAST_QA_SCOUT", "L3: HEAVY_SPECIALIST", "L4: FRONTIER_CRITIC"):
            self.assertIn(lane, policy)
        self.assertIn("`gpt-6-sol` and `gpt-6.1-sol` are deprecated, strictly banned", policy)
        self.assertIn("max`, `ultra`, and `gpt-6-astra` remain manual-only", policy)

    def test_four_field_delegation_contract_and_hard_guardrails(self):
        policy = (Path(__file__).parents[1] / "config" / "openai-delegation-v5.md").read_text(encoding="utf-8")
        for field in ("GOAL:", "FILES:", "CONSTRAINTS:", "VERIFY_CMD:"):
            self.assertIn(field, policy)
        self.assertIn("max_concurrent_threads_per_session = 3", policy)
        self.assertIn("max_depth = 1", policy)
        self.assertIn("job_max_runtime_seconds = 900", policy)
        self.assertIn("router_v5_prompt_guard.py", policy)
        self.assertIn("router_v5_stop_telemetry.py", policy)
        self.assertNotIn("For `phase`, choose only", policy)


if __name__ == "__main__":
    unittest.main()
