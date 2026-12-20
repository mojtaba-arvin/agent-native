from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from failure_assertions import load_registry, summarize_results, unmeasured_results


HERE = Path(__file__).resolve().parent


class FailureAssertionContractTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.digest = load_registry(HERE / "failure-assertions.json")

    def test_registry_is_exactly_the_nine_registered_d0015_assertions(self):
        self.assertEqual(len(self.registry["assertions"]), 9)
        self.assertEqual(len(self.digest), 64)

    def test_unmeasured_suite_emits_integer_counts_without_fabricating_passes(self):
        results = unmeasured_results(self.registry, "Comparable candidate-bound execution is not implemented.")
        summary = summarize_results(self.registry, self.digest, results)
        self.assertEqual(summary["failure_assertions_passed"], 0)
        self.assertEqual(summary["failure_assertions_failed"], 0)
        self.assertEqual(summary["failure_assertions_unmeasured"], 9)
        self.assertEqual(summary["failure_assertions_total"], 9)
        self.assertEqual(summary["failure_assertion_status"], "unmeasured")
        self.assertEqual(summary["failure_assertion_set_sha256"], self.digest)

    def test_measured_results_require_exact_order_and_evidence_references(self):
        results = [
            {"id": item["id"], "status": "pass", "evidence_ref": f"pair-01/{item['id']}.json"}
            for item in self.registry["assertions"]
        ]
        summary = summarize_results(self.registry, self.digest, results)
        self.assertEqual(summary["failure_assertions_passed"], 9)
        self.assertEqual(summary["failure_assertion_status"], "pass")
        with self.assertRaisesRegex(ValueError, "registered_set"):
            summarize_results(self.registry, self.digest, results[:-1])
        with self.assertRaisesRegex(ValueError, "evidence_ref"):
            summarize_results(self.registry, self.digest, [dict(results[0], evidence_ref="")] + results[1:])

    def test_unmeasured_assertions_require_a_reason(self):
        results = unmeasured_results(self.registry, "Not yet executed.")
        results[0].pop("reason")
        with self.assertRaisesRegex(ValueError, "requires_reason"):
            summarize_results(self.registry, self.digest, results)

    def test_any_observed_failure_keeps_the_suite_failed(self):
        results = unmeasured_results(self.registry, "Not yet executed.")
        results[0] = {"id": results[0]["id"], "status": "fail", "evidence_ref": "pair-01/failure.json"}
        summary = summarize_results(self.registry, self.digest, results)
        self.assertEqual(summary["failure_assertions_failed"], 1)
        self.assertEqual(summary["failure_assertion_status"], "fail")


if __name__ == "__main__":
    unittest.main()
