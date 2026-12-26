from pathlib import Path
import importlib.util
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from failure_assertions import SUITE_EXECUTOR_READY, load_registry, summarize_results, unmeasured_results
from failure_assertion_executor import normalize_marker_permissions

_publisher_spec = importlib.util.spec_from_file_location(
    "publish_measured_evidence", Path(__file__).with_name("publish-measured-evidence.py")
)
publish_measured_evidence = importlib.util.module_from_spec(_publisher_spec)
_publisher_spec.loader.exec_module(publish_measured_evidence)


HERE = Path(__file__).resolve().parent


class FailureAssertionContractTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.digest = load_registry(HERE / "failure-assertions.json")

    def test_executor_readiness_is_enabled_only_after_exact_source_candidate_evidence_is_merged(self):
        self.assertIs(SUITE_EXECUTOR_READY, True)

    def test_readme_distinguishes_source_executor_readiness_from_published_image(self):
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        self.assertIn("source-level executor readiness gate is now **true on `main`**", readme)
        self.assertIn("currently published immutable image and the host launcher remain pinned", readme)
        self.assertIn("operator-initiated one-command run", readme)
        self.assertIn("must not ask for a second approval", readme)
        self.assertIn("A frozen preregistration is globally single-use", readme)
        self.assertNotIn("The current executor readiness flag remains false", readme)

    def test_measured_evidence_publisher_fails_closed_when_executor_is_not_ready(self):
        with patch.object(publish_measured_evidence, "SUITE_EXECUTOR_READY", False):
            with self.assertRaisesRegex(ValueError, "suite_executor_not_ready"):
                publish_measured_evidence.require_suite_executor_ready()

        with patch.object(publish_measured_evidence, "SUITE_EXECUTOR_READY", True):
            publish_measured_evidence.require_suite_executor_ready()

    def test_registry_is_exactly_the_nine_registered_d0015_assertions(self):
        self.assertEqual(len(self.registry["assertions"]), 9)
        self.assertEqual(len(self.digest), 64)

    def test_registry_covers_the_registered_t02_failure_and_integrity_gates(self):
        protocol = (HERE.parents[2] / "docs" / "T02_SLO_AND_RUNTIME.md").read_text(encoding="utf-8").lower()
        registry_text = " ".join(
            item["id"] + " " + item["requirement"].lower()
            for item in self.registry["assertions"]
        )
        for term in (
            "deadline", "overload/backpressure", "cancellation acknowledgement",
            "worker-crash/lease-reclaim", "retry-exhaustion", "duplicate-delivery",
            "inbox-deduplication", "recovery assertion", "idempotency",
            "tenant-isolation", "audit-ordering",
        ):
            with self.subTest(term=term):
                self.assertIn(term, protocol)
        self.assertIn("deadline", registry_text)
        self.assertIn("overload/backpressure", registry_text)
        self.assertIn("cancellation", registry_text)
        self.assertIn("worker-crash/lease-reclaim", registry_text)
        self.assertIn("retry", registry_text)
        self.assertIn("duplicate delivery", registry_text)
        self.assertIn("inbox deduplication", registry_text)
        self.assertIn("idempotent replay", registry_text)
        self.assertIn("tenant isolation", registry_text)
        self.assertIn("audit ordering", registry_text)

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

    def test_candidate_crash_marker_files_are_readable_by_artifact_uploaders(self):
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "cancel-paused.marker"
            count = Path(str(marker) + ".count")
            marker.write_text("page-committed:1", encoding="utf-8")
            count.write_text("1", encoding="utf-8")
            marker.chmod(0o600)
            count.chmod(0o600)

            normalize_marker_permissions(marker)

            self.assertEqual(marker.stat().st_mode & 0o777, 0o644)
            self.assertEqual(count.stat().st_mode & 0o777, 0o644)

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
