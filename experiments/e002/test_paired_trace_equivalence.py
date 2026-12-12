from __future__ import annotations
import hashlib, json, re, tempfile, unittest, sys
from unittest.mock import patch
from pathlib import Path
from paired_trace_equivalence import compare_pair, main

SOURCE = "a" * 40
SEED = "paired-seed-v1"


def write_candidate(root: Path, runtime: str, *, execution: str = "completed",
                    error_code: str | None = None, reason: str = "ALLOW",
                    seed: str = SEED) -> None:
    root.mkdir(parents=True, exist_ok=True)
    schedule = {"spec_id": "e002-v0.1", "seed": seed, "schedule": [
        {"sequence": 0, "cycle": 0, "request_class": "authorized_read"}
    ]}
    schedule_bytes = json.dumps(schedule, sort_keys=True, separators=(",", ":")).encode()
    (root / "request_schedule.json").write_bytes(schedule_bytes + b"\n")
    row = {
        "sequence": 0, "request_class": "authorized_read", "method": "GET",
        "path": "/items/item-1", "expected_http_status": 200, "http_status": 200,
        "error_code": error_code, "denial_variant": None, "plan_valid": None,
        "passed": True, "audit_commit_acknowledged": True, "audit_row_count": 1,
        "resource_id": "item-1", "principal_id": "gate5-user", "tenant_id": "tenant-a",
        "violations": [], "job_id": None, "request_id": runtime + "-request",
        "trace_id": runtime + "-trace", "latency_ms": 10.0,
        "response_sha256": runtime + "-response",
        "audit_record": {
            "schema_version": 1, "principal_id": "gate5-user", "tenant_id": "tenant-a",
            "route": "/items/{id}", "method": "GET", "authz_decision": "allow",
            "authz_reason_code": reason, "validation_result": "pass",
            "validation_error_code": None, "admission_outcome": "admitted",
            "execution_outcome": execution, "execution_error_code": None,
            "http_status": 200, "committed": True,
            "request_id": runtime + "-request", "sequence": 1,
            "audit_written_at": "2026-12-06T00:00:00Z",
        },
    }
    trace_bytes = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
    (root / "raw_trace.jsonl").write_bytes(trace_bytes)
    manifest = {
        "runtime": runtime, "source_sha": SOURCE, "seed": seed,
        "request_count": 1, "raw_trace_count": 1, "status": "pass",
        "failure_count": 0, "measurement_class": "functional_conformance_only",
        "capacity_score": None, "controlled_benchmark_host": False,
        "fixture_sha256": "f" * 64, "workload_spec_sha256": "w" * 64,
        "schedule_sha256": hashlib.sha256(schedule_bytes).hexdigest(),
        "raw_trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
        "binary_sha256": runtime + "-binary", "github_run_id": 1,
        "github_run_attempt": 1,
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    (root / "run_manifest.json").write_bytes(manifest_bytes)
    (root / "run_manifest.sha256").write_text(
        hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n",
        encoding="ascii",
    )


def rewrite_trace(root: Path, **changes: object) -> None:
    trace_path = root / "raw_trace.jsonl"
    row = json.loads(trace_path.read_text())
    row.update(changes)
    trace_bytes = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
    trace_path.write_bytes(trace_bytes)
    manifest_path = root / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["raw_trace_sha256"] = hashlib.sha256(trace_bytes).hexdigest()
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    manifest_path.write_bytes(manifest_bytes)
    (root / "run_manifest.sha256").write_text(
        hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n",
        encoding="ascii",
    )


class PairedTraceEquivalenceTests(unittest.TestCase):
    def make_pair(self, root: Path, **go_kwargs):
        rust, go = root / "rust", root / "go"
        write_candidate(rust, "rust")
        write_candidate(go, "go", **go_kwargs)
        return rust, go

    def test_ignores_per_run_ids_timestamps_latency_and_response_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertTrue(report["semantic_equivalence"])
            self.assertEqual(report["blocking_mismatch_count"], 0)

    def test_reports_authz_reason_code_as_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp), reason="AUTHORIZED")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertTrue(report["semantic_equivalence"])
            self.assertEqual(report["diagnostic_differences_by_field"]["audit.authz_reason_code"], 1)

    def test_rejects_job_admission_that_did_not_complete_handler(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp), execution="not_executed")
            # Exercise the durable-job contract explicitly.
            for root in (rust, go):
                row = json.loads((root / "raw_trace.jsonl").read_text())
                row["request_class"] = "durable_job_admission"
                row["job_id"] = "job-1"
                row["audit_record"]["admission_outcome"] = "admitted"
                (root / "raw_trace.jsonl").write_text(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
                manifest = json.loads((root / "run_manifest.json").read_text())
                raw = (root / "raw_trace.jsonl").read_bytes()
                manifest["raw_trace_sha256"] = hashlib.sha256(raw).hexdigest()
                manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
                (root / "run_manifest.json").write_bytes(manifest_bytes)
                (root / "run_manifest.sha256").write_text(hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("audit.execution_outcome", report["blocking_mismatches_by_field"])

    def test_job_id_values_are_ignored_but_presence_is_compared(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            for root, job_id in ((rust, "rust-job"), (go, "go-job")):
                row = json.loads((root / "raw_trace.jsonl").read_text())
                row["request_class"] = "durable_job_admission"
                row["job_id"] = job_id
                row["audit_record"]["execution_outcome"] = "completed"
                (root / "raw_trace.jsonl").write_text(
                    json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
                )
                manifest = json.loads((root / "run_manifest.json").read_text())
                manifest["raw_trace_sha256"] = hashlib.sha256(
                    (root / "raw_trace.jsonl").read_bytes()
                ).hexdigest()
                manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
                (root / "run_manifest.json").write_bytes(manifest_bytes)
                (root / "run_manifest.sha256").write_text(
                    hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n"
                )
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertTrue(report["semantic_equivalence"])

            row = json.loads((go / "raw_trace.jsonl").read_text())
            row["job_id"] = None
            (go / "raw_trace.jsonl").write_text(
                json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
            )
            manifest = json.loads((go / "run_manifest.json").read_text())
            manifest["raw_trace_sha256"] = hashlib.sha256(
                (go / "raw_trace.jsonl").read_bytes()
            ).hexdigest()
            manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
            (go / "run_manifest.json").write_bytes(manifest_bytes)
            (go / "run_manifest.sha256").write_text(
                hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n"
            )
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("trace.job_id_presence", report["blocking_mismatches_by_field"])

    def test_resource_ids_are_opaque_only_for_item_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            create_context = {
                "request_class": "out_of_mix_probe", "method": "POST", "path": "/items",
                "expected_http_status": 201, "http_status": 201,
            }
            rewrite_trace(rust, **create_context, resource_id="rust-generated-item")
            rewrite_trace(go, **create_context, resource_id="go-generated-item")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertTrue(report["semantic_equivalence"])
            self.assertEqual(report["blocking_mismatch_count"], 0)

            rewrite_trace(go, resource_id=None)
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("trace.resource_id_presence", report["blocking_mismatches_by_field"])

            read_context = {
                "request_class": "authorized_read", "method": "GET", "path": "/items/item-1",
                "expected_http_status": 200, "http_status": 200,
            }
            rewrite_trace(rust, **read_context, resource_id="rust-item")
            rewrite_trace(go, **read_context, resource_id="go-item")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("trace.resource_id", report["blocking_mismatches_by_field"])

    def test_uncommitted_audit_failure_has_no_request_id_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            for root in (rust, go):
                rewrite_trace(root, audit_row_count=0, audit_commit_acknowledged=False,
                              audit_record={})
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertTrue(report["semantic_equivalence"])
            self.assertEqual(report["blocking_mismatch_count"], 0)

            rewrite_trace(go, audit_row_count=1, audit_commit_acknowledged=True,
                          audit_record={})
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("go.audit_record_missing_for_commit",
                          report["blocking_mismatches_by_field"])

    def test_committed_audit_must_bind_to_its_request_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            go_row = json.loads((go / "raw_trace.jsonl").read_text())
            go_audit = dict(go_row["audit_record"])
            go_audit["request_id"] = "different-request"
            rewrite_trace(go, audit_record=go_audit)
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("go.audit_request_id_binding",
                          report["blocking_mismatches_by_field"])

    def test_paired_workflow_defers_until_candidate_gate7_pins_match(self):
        repo_root = Path(__file__).resolve().parents[2]
        workflow = (repo_root / ".github/workflows/e002-paired-equivalence.yml").read_text()
        self.assertIn("on:\n  push:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("gateway_request_id:", workflow)
        self.assertIn("required: false", workflow)
        self.assertIn("run-name: E-002 paired equivalence / ${{ inputs.gateway_request_id || github.workflow }}", workflow)
        self.assertIn("if: github.ref == 'refs/heads/research/reboot-core'", workflow)
        self.assertIn("id: verify", workflow)
        self.assertIn('echo "ready=false" >> "$GITHUB_OUTPUT"', workflow)
        self.assertIn("if: steps.verify.outputs.ready == 'true'", workflow)
        self.assertIn("if: always() && steps.verify.outputs.ready == 'true'", workflow)

    def test_schedule_content_mismatch_is_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            schedule = json.loads((go / "request_schedule.json").read_text())
            schedule["schedule"][0]["request_class"] = "different_class"
            schedule_bytes = json.dumps(schedule, sort_keys=True, separators=(",", ":")).encode()
            (go / "request_schedule.json").write_bytes(schedule_bytes + b"\n")
            manifest = json.loads((go / "run_manifest.json").read_text())
            manifest["schedule_sha256"] = hashlib.sha256(schedule_bytes).hexdigest()
            manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
            (go / "run_manifest.json").write_bytes(manifest_bytes)
            (go / "run_manifest.sha256").write_text(
                hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n"
            )
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("request_schedule.content", report["blocking_mismatches_by_field"])

    def test_rejects_source_or_seed_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp), seed="different-seed")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertEqual(report["status"], "invalid")
            self.assertTrue(report["metadata_errors"])

    def test_rejects_idempotency_conflict_error_code_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            for root, code in ((rust, "CONFLICT"), (go, "IDEMPOTENCY_PAYLOAD_CONFLICT")):
                row = json.loads((root / "raw_trace.jsonl").read_text())
                row["request_class"] = "out_of_mix_probe"
                row["error_code"] = code
                row["audit_record"]["admission_outcome"] = "rejected_idempotency_conflict"
                row["audit_record"]["execution_outcome"] = "not_executed"
                (root / "raw_trace.jsonl").write_text(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
                manifest = json.loads((root / "run_manifest.json").read_text())
                manifest["raw_trace_sha256"] = hashlib.sha256((root / "raw_trace.jsonl").read_bytes()).hexdigest()
                manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n"
                (root / "run_manifest.json").write_bytes(manifest_bytes)
                (root / "run_manifest.sha256").write_text(hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n")
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertFalse(report["semantic_equivalence"])
            self.assertIn("trace.error_code", report["blocking_mismatches_by_field"])


    def test_rejects_manifest_checksum_that_omits_trailing_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            rust, go = self.make_pair(Path(tmp))
            manifest_bytes = (rust / "run_manifest.json").read_bytes()
            self.assertTrue(manifest_bytes.endswith(b"\n"))
            (rust / "run_manifest.sha256").write_text(
                hashlib.sha256(manifest_bytes.rstrip(b"\n")).hexdigest() + "  run_manifest.json\n",
                encoding="ascii",
            )
            report = compare_pair(rust, go, source_sha=SOURCE, seed=SEED,
                                  request_count=1, trace_count=1)
            self.assertEqual(report["status"], "invalid")
            self.assertIn(
                "rust: run_manifest.sha256 does not match run_manifest.json",
                report["metadata_errors"],
            )


class AcceptedSourcePinTests(unittest.TestCase):
    def test_paired_workflow_defers_until_candidate_gate7_pins_match(self):
        repo_root = Path(__file__).resolve().parents[2]
        workflow = (repo_root / ".github/workflows/e002-paired-equivalence.yml").read_text()
        self.assertIn("on:\n  push:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("gateway_request_id:", workflow)
        self.assertIn("required: false", workflow)
        self.assertIn("run-name: E-002 paired equivalence / ${{ inputs.gateway_request_id || github.workflow }}", workflow)
        self.assertIn("if: github.ref == 'refs/heads/research/reboot-core'", workflow)
        self.assertIn("id: verify", workflow)
        self.assertIn('echo "ready=false" >> "$GITHUB_OUTPUT"', workflow)
        self.assertIn("if: steps.verify.outputs.ready == 'true'", workflow)
        self.assertIn("if: always() && steps.verify.outputs.ready == 'true'", workflow)
        self.assertIn("experiments/e002/rust", workflow)
        self.assertIn("experiments/e002/go", workflow)

        evidence = (repo_root / "research/e002-paired-equivalence-acceptance.md").read_text()
        rust_pin = re.search(r"^\s*RUST_ACCEPTED_SHA:\s*([0-9a-f]{40})\s*$", workflow, re.MULTILINE)
        go_pin = re.search(r"^\s*GO_ACCEPTED_SHA:\s*([0-9a-f]{40})\s*$", workflow, re.MULTILINE)
        rust_evidence = re.search(r"^Rust accepted source SHA: `([0-9a-f]{40})`$", evidence, re.MULTILINE)
        go_evidence = re.search(r"^Go accepted source SHA: `([0-9a-f]{40})`$", evidence, re.MULTILINE)
        self.assertIsNotNone(rust_pin, "paired workflow must pin a full Rust Gate 7 source SHA")
        self.assertIsNotNone(go_pin, "paired workflow must pin a full Go Gate 7 source SHA")
        self.assertIsNotNone(rust_evidence, "evidence must identify the reviewed Rust Gate 7 source SHA")
        self.assertIsNotNone(go_evidence, "evidence must identify the reviewed Go Gate 7 source SHA")
        self.assertEqual(rust_pin.group(1), rust_evidence.group(1))
        self.assertEqual(go_pin.group(1), go_evidence.group(1))

    def test_paired_report_sidecar_hash_matches_exact_report_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rust, go = root / "rust", root / "go"
            rust.mkdir()
            go.mkdir()
            output = root / "paired-report.json"
            argv = [
                "paired_trace_equivalence.py",
                "--rust-dir", str(rust),
                "--go-dir", str(go),
                "--source-sha", SOURCE,
                "--seed", SEED,
                "--output", str(output),
            ]
            report = {
                "status": "equivalent",
                "semantic_equivalence": True,
                "blocking_mismatch_count": 0,
                "blocking_mismatches_by_field": {},
                "diagnostic_differences_by_field": {},
                "metadata_errors": [],
            }
            with patch.object(sys, "argv", argv), patch(
                "paired_trace_equivalence.compare_pair", return_value=report
            ):
                self.assertEqual(main(), 0)
            actual = hashlib.sha256(output.read_bytes()).hexdigest()
            recorded = Path(str(output) + ".sha256").read_text(encoding="ascii").split()[0]
            self.assertEqual(recorded, actual)


if __name__ == "__main__":
    unittest.main()
