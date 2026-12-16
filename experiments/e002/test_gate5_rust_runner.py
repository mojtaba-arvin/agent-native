from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

E002 = Path(__file__).resolve().parent
sys.path.insert(0, str(E002 / "t02"))
sys.path.insert(0, str(E002 / "t16"))

import gate5_rust
from tokens import verify_token


class RustGate5RunnerTests(unittest.TestCase):
    def test_registered_schedule_is_exact_and_deterministic(self):
        spec = gate5_rust.load_spec()
        first = gate5_rust.generate_schedule(5000, seed="gate5-rust-test", spec=spec)
        second = gate5_rust.generate_schedule(5000, seed="gate5-rust-test", spec=spec)
        self.assertEqual(first, second)
        self.assertEqual(Counter(item["request_class"] for item in first), {
            "authorized_read": 3000,
            "validate_plan": 1000,
            "durable_job_admission": 500,
            "expected_denial": 500,
        })

    def test_denial_variants_are_balanced(self):
        schedule = gate5_rust.generate_schedule(5000, seed="gate5-rust-denials")
        denials = [item["denial_variant"] for item in schedule if item["request_class"] == "expected_denial"]
        self.assertEqual(denials.count("missing_capability"), 250)
        self.assertEqual(denials.count("tenant_mismatch"), 250)

    def test_worker_and_user_tokens_have_separate_least_privilege_claims(self):
        issued = gate5_rust.tokens()
        worker = verify_token(issued["worker"][0], gate5_rust.KEY_HEX)
        user = verify_token(issued["user"][0], gate5_rust.KEY_HEX)
        worker_grants = {(grant["capability"], grant["resource_prefix"]) for grant in worker["grants"]}
        user_grants = {(grant["capability"], grant["resource_prefix"]) for grant in user["grants"]}
        self.assertEqual(worker["tenant_id"], "tenant-a")
        self.assertEqual(worker_grants, {("jobs.submit", "/jobs"), ("jobs.stop", "/jobs")})
        self.assertIn(("items.read", "/items"), user_grants)
        self.assertNotIn(("jobs.stop", "/jobs"), user_grants)

    def test_item_and_job_identifiers_are_not_conflated(self):
        self.assertEqual(
            gate5_rust.response_ids("/items", {"id": "item-1"}),
            (None, "item-1"),
        )
        self.assertEqual(
            gate5_rust.response_ids("/items/0001", {"id": "item-1"}),
            (None, "item-1"),
        )
        self.assertEqual(
            gate5_rust.response_ids("/items/rebuild", {"id": "job-1"}),
            ("job-1", None),
        )
        self.assertEqual(
            gate5_rust.response_ids("/jobs/job-1", {"id": "job-1"}),
            ("job-1", None),
        )

    def test_registered_gate_envelope_is_not_silently_changed(self):
        self.assertEqual(gate5_rust.REQUEST_COUNT, 5000)
        self.assertEqual(gate5_rust.CONCURRENCY, 32)
        self.assertEqual(gate5_rust.SEED, "gate5-rust-attempt1-20261203")

    def test_schema_name_is_safe_for_identifier_quoting(self):
        self.assertTrue(gate5_rust.SCHEMA_RE.fullmatch("e002_gate5_rust"))
        self.assertFalse(gate5_rust.SCHEMA_RE.fullmatch("e002-gate5-rust"))
        self.assertFalse(gate5_rust.SCHEMA_RE.fullmatch("public;drop_schema"))
