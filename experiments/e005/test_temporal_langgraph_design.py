from __future__ import annotations

import unittest
from pathlib import Path

DESIGN = Path(__file__).with_name("temporal-langgraph-adapter-design.md").read_text(encoding="utf-8")


class OrchestrationAdapterDesignTests(unittest.TestCase):
    def test_both_frameworks_are_clients_of_one_trusted_control_plane(self):
        self.assertIn("same authenticated Agent Native HTTP control plane", DESIGN)
        self.assertIn("principal resolution", DESIGN)
        self.assertIn("default-deny capabilities", DESIGN)
        self.assertIn("single final request audit record", DESIGN)

    def test_temporal_side_effects_are_activities_and_retries_are_idempotent(self):
        self.assertIn("Activities are the only boundary for network effects", DESIGN)
        self.assertIn("same idempotency key", DESIGN)
        self.assertIn("Workflow code is deterministic orchestration only", DESIGN)
        self.assertIn("durable cancellation endpoint", DESIGN)

    def test_langgraph_state_and_checkpoints_do_not_grant_authority(self):
        self.assertIn("Graph state is orchestration data, not authority", DESIGN)
        self.assertIn("a checkpoint cannot prove that a capability remains valid", DESIGN)
        self.assertIn("graph checkpoint persistence is not the final audit store", DESIGN)
        self.assertIn("Human approval is represented as an explicit graph interrupt/resume boundary", DESIGN)

    def test_no_direct_database_or_policy_bypass_is_allowed(self):
        self.assertIn("must not", DESIGN)
        self.assertIn("No node accesses the database, queue, audit table, or internal runtime objects directly", DESIGN)
        self.assertIn("AUDIT_UNAVAILABLE", DESIGN)
        self.assertIn("tenant isolation is enforced by the control plane", DESIGN)

    def test_design_does_not_claim_a_framework_winner_or_runtime_selection(self):
        self.assertIn("does not select Temporal or LangGraph", DESIGN)
        self.assertIn("does not select", DESIGN)
        self.assertIn("not a v0.1 runtime acceptance gate", DESIGN)


if __name__ == "__main__":
    unittest.main()
