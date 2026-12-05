"""Regression tests for the shared Rust/Go worker observability contract."""

import json
from pathlib import Path
import unittest


CONTRACT_PATH = Path(__file__).with_name("worker-observability-contract.json")


class WorkerObservabilityContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))

    def test_contract_version_and_readiness_signals_are_explicit(self):
        self.assertEqual(self.contract["contract_version"], 1)
        signals = {item["name"] for item in self.contract["readiness"]["signals"]}
        self.assertEqual(
            signals,
            {
                "process_liveness",
                "http_readiness",
                "database_readiness",
                "worker_readiness",
            },
        )
        self.assertTrue(self.contract["readiness"]["empty_claim_is_progress"])
        self.assertTrue(
            self.contract["readiness"]["worker_degraded_must_not_disable_http_admission"]
        )
        self.assertTrue(self.contract["readiness"]["unresolved_shutdown_work_is_non_terminal"])

    def test_internal_health_endpoint_is_authenticated_and_bounded(self):
        self.assertEqual(self.contract["health_endpoint"], "GET /internal/worker/health")
        self.assertEqual(self.contract["metrics_endpoint"], "GET /internal/worker/metrics")
        self.assertEqual(self.contract["health_authentication"], "signed worker capability")
        self.assertIn("active_executions", self.contract["health_fields"])
        self.assertIn("shutdown", self.contract["health_fields"])
        self.assertEqual(self.contract["shutdown_fields"], ["drained", "reclaimable", "unresolved"])

    def test_metric_names_are_unique_and_labels_are_allowlisted(self):
        allowed = set(self.contract["allowed_label_dimensions"])
        metrics = self.contract["metrics"]
        names = [metric["name"] for metric in metrics]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(metrics)
        for metric in metrics:
            self.assertTrue(metric["name"].startswith("agent_native_"))
            self.assertIn(metric["type"], {"counter", "gauge", "histogram"})
            self.assertTrue(set(metric["labels"]).issubset(allowed))

    def test_prohibited_high_cardinality_labels_never_appear(self):
        prohibited = set(self.contract["prohibited_label_dimensions"])
        for metric in self.contract["metrics"]:
            self.assertTrue(prohibited.isdisjoint(metric["labels"]), metric["name"])

    def test_each_readiness_signal_has_a_separate_metric(self):
        metric_names = {metric["name"] for metric in self.contract["metrics"]}
        self.assertTrue(
            {
                "agent_native_process_liveness",
                "agent_native_http_readiness",
                "agent_native_database_readiness",
                "agent_native_worker_readiness",
            }.issubset(metric_names)
        )

    def test_lifecycle_fixtures_cover_failure_and_shutdown_boundaries(self):
        fixtures = set(self.contract["fixtures"])
        self.assertEqual(
            fixtures,
            {
                "healthy_idle_vs_stalled_claim_loop",
                "database_unavailable_vs_worker_disabled",
                "claim_empty_error_renew_reclaim_fencing",
                "execution_success_failure_retry_bounded_concurrency",
                "cancellation_requested_confirmed_deferred",
                "shutdown_drained_cancelled_unresolved",
            },
        )


    def test_rust_runtime_exposes_authenticated_worker_observability(self):
        rust_root = Path(__file__).parent / "rust" / "src"
        main_source = (rust_root / "main.rs").read_text(encoding="utf-8")
        storage_source = (rust_root / "storage.rs").read_text(encoding="utf-8")
        observability_source = (rust_root / "worker_observability.rs").read_text(encoding="utf-8")
        self.assertIn('"/internal/worker/health"', main_source)
        self.assertIn('"/internal/worker/metrics"', main_source)
        self.assertIn("get_all(header::AUTHORIZATION)", main_source)
        self.assertIn('"jobs.submit"', main_source)
        self.assertIn('"jobs.stop"', main_source)
        self.assertIn("pub async fn ping(&self)", storage_source)
        self.assertIn("oldest_eligible_job_age_seconds", storage_source)
        for metric in (item["name"] for item in self.contract["metrics"]):
            self.assertIn(metric, observability_source)

    def test_go_and_rust_emit_the_same_canonical_metric_names_and_buckets(self):
        go_source = (
            Path(__file__).parent / "go" / "worker_observability.go"
        ).read_text(encoding="utf-8")
        rust_source = (
            Path(__file__).parent / "rust" / "src" / "worker_observability.rs"
        ).read_text(encoding="utf-8")
        for metric in self.contract["metrics"]:
            self.assertIn(metric["name"], go_source)
            self.assertIn(metric["name"], rust_source)
        self.assertIn("durationBucketSeconds", go_source)
        self.assertIn("[0.1, 0.5, 1.0, 5.0, 30.0]", rust_source)
        self.assertIn('runtime_candidate="go"', go_source)
        self.assertIn('runtime_candidate=\\"rust\\"', rust_source)

    def test_go_and_rust_preserve_database_and_executor_retry_reason_classes(self):
        go_source = (
            Path(__file__).parent / "go" / "worker_observability.go"
        ).read_text(encoding="utf-8")
        rust_source = (
            Path(__file__).parent / "rust" / "src" / "worker_observability.rs"
        ).read_text(encoding="utf-8")
        for reason in ("database", "executor"):
            self.assertIn(f'reason_class=\\"{reason}\\"', go_source)
            self.assertIn(f'reason_class=\\"{reason}\\"', rust_source)
        self.assertIn("retryDatabase", go_source)
        self.assertIn("retry_database", rust_source)
        self.assertIn("retry_executor", rust_source)

    def test_go_and_rust_preserve_deferred_cancellation_reason_classes(self):
        go_source = (
            Path(__file__).parent / "go" / "worker_observability.go"
        ).read_text(encoding="utf-8")
        rust_source = (
            Path(__file__).parent / "rust" / "src" / "worker_observability.rs"
        ).read_text(encoding="utf-8")
        rust_worker = (
            Path(__file__).parent / "rust" / "src" / "worker.rs"
        ).read_text(encoding="utf-8")
        for reason in ("cancelled", "lease_lost", "timeout", "database", "unknown"):
            self.assertIn(f'reason_class=\\"{reason}\\"', go_source)
            self.assertIn(f'reason_class=\\"{reason}\\"', rust_source)
        self.assertIn('case "cancelled":', go_source)
        self.assertIn("cancellationDeferredUnknown", go_source)
        for field in (
            "deferred_cancelled",
            "deferred_lease_lost",
            "deferred_timeout",
            "deferred_database",
        ):
            self.assertIn(field, rust_worker)

    def test_only_claim_iterations_refresh_worker_readiness_in_both_runtimes(self):
        go_source = (
            Path(__file__).parent / "go" / "worker_observability.go"
        ).read_text(encoding="utf-8")
        rust_source = (
            Path(__file__).parent / "rust" / "src" / "worker_observability.rs"
        ).read_text(encoding="utf-8")
        go_claim = go_source.split(
            "func (o *workerObservability) observeClaim", 1
        )[1].split("func (o *workerObservability) observeLeaseRenewal", 1)[0]
        go_lease = go_source.split(
            "func (o *workerObservability) observeLeaseRenewal", 1
        )[1].split("func (o *workerObservability) observeExecution", 1)[0]
        go_execution = go_source.split(
            "func (o *workerObservability) observeExecution", 1
        )[1].split("func (o *workerObservability) beginDrain", 1)[0]
        rust_claim = rust_source.split(
            "pub fn observe_claim", 1
        )[1].split("pub fn observe_lease_renewal", 1)[0]
        rust_lease = rust_source.split(
            "pub fn observe_lease_renewal", 1
        )[1].split("pub fn observe_reclaim", 1)[0]
        rust_execution = rust_source.split(
            "pub fn execution_finished", 1
        )[1].split("pub fn observe_cancellation", 1)[0]
        self.assertIn("markProgress()", go_claim)
        self.assertNotIn("markProgress()", go_lease)
        self.assertNotIn("markProgress()", go_execution)
        self.assertIn("mark_progress()", rust_claim)
        self.assertNotIn("mark_progress()", rust_lease)
        self.assertNotIn("mark_progress()", rust_execution)

    def test_privacy_boundary_excludes_identifiers_and_secrets_from_logs(self):
        excluded = set(self.contract["privacy"]["ordinary_logs_must_exclude"])
        self.assertTrue(
            {
                "tenant_id",
                "job_id",
                "request_id",
                "payload",
                "credentials",
                "raw_error",
            }.issubset(excluded)
        )


if __name__ == "__main__":
    unittest.main()
