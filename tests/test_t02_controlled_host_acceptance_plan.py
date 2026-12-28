from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "experiments/e002/t02/CONTROLLED_HOST_ACCEPTANCE_PLAN.md"


class T02ControlledHostAcceptancePlanTests(unittest.TestCase):
    def setUp(self):
        self.text = PLAN.read_text(encoding="utf-8")

    def test_plan_records_completed_execution_and_prohibits_a_rerun(self):
        self.assertIn("HOST ACCEPTANCE AND MEASURED COHORT COMPLETE", self.text)
        self.assertIn("D-0016 NO SELECTION", self.text)
        self.assertIn("Do not rerun the installer, measured launcher, or benchmark", self.text)
        self.assertIn("D-0016 remains **No Selection**", self.text)

    def test_plan_requires_controlled_host_and_separate_database_accounting(self):
        for expected in (
            "linux/amd64",
            "cgroup v2",
            "cpu.max=100000 100000",
            "memory.max=1073741824",
            "separately measured PostgreSQL instances",
            "outside the candidate service cgroup",
            "generator calibration",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_plan_preserves_t02_workload_and_excludes_t16_substitutions(self):
        for expected in (
            "60% authorized reads",
            "20% validate/plan",
            "10% durable job admission",
            "10% expected denial",
            "100 completed requests/s",
            "Concurrency: 32",
            "250 requests per repetition",
            "5,000 requests per repetition",
            "10 per candidate",
            "T16",
            "constant-concurrency",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_published_image_and_measured_evidence_are_separately_recorded(self):
        for expected in (
            "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45",
            "Release lock asset SHA-256",
            "SBOM asset SHA-256",
            "External-host execution and durable evidence",
            "ten matched pairs / twenty measured runs",
            "not capacity evidence",
            "Additional-dispatch prohibition",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_preregistration_manifest_root_matches_the_container_layout(self):
        preregistration = ROOT / "experiments/e002/t02/prepare-preregistration.py"
        dockerfile = ROOT / "experiments/e002/t02/Dockerfile"
        image_workflow = ROOT / ".github/workflows/t02-image.yml"
        self.assertIn("ROOT = HERE.parents[2]", preregistration.read_text(encoding="utf-8"))
        self.assertIn("> /opt/t02/source.json", dockerfile.read_text(encoding="utf-8"))
        self.assertIn('root == Path("/opt/t02")', image_workflow.read_text(encoding="utf-8"))

    def test_local_preflight_launcher_is_digest_pinned_and_runner_free(self):
        launcher_path = ROOT / "experiments/e002/t02/run-t02-local-preflight.sh"
        launcher = launcher_path.read_text(encoding="utf-8")
        syntax = subprocess.run(
            ["bash", "-n", str(launcher_path)],
            capture_output=True, text=True, check=False, timeout=10,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        invalid = subprocess.run(
            ["bash", str(launcher_path), "ghcr.io/mojtaba-arvin/agent-native-t02:latest"],
            capture_output=True, text=True, check=False, timeout=10,
        )
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("immutable GHCR image digest required", invalid.stdout + invalid.stderr)
        for expected in (
            "export DOCKER_CONFIG",
            "chmod 700",
            "t02-image-lock.json",
            "t02-sbom.spdx.json",
            "sha256sum -c -",
            "probe-t02-host.sh",
            'bash "$SCRIPT_DIR/probe-t02-host.sh" "$IMAGE_REF"',
            "prepare-preregistration",
            "preregistration.sha256",
            "No measured cohort was dispatched",
            "pg-credentials.env",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, launcher)
        self.assertIn("run-t02-local-preflight.sh", self.text)
        installer = (ROOT / "experiments/e002/t02/install-t02-host.sh").read_text(encoding="utf-8")
        self.assertIn('bash "$WORK_DIR/payload/run-t02-complete.sh" "$@"', installer)
        self.assertNotIn("Settings → Actions → Runners", self.text)
        self.assertFalse((ROOT / ".github/workflows/t02-controlled-host.yml").exists())


    def test_launcher_and_plan_pin_the_same_immutable_release(self):
        launcher = (ROOT / "experiments/e002/t02/run-t02-local-preflight.sh").read_text(encoding="utf-8")
        for expected in (
            'SOURCE_SHA=""',
            'LOCK_SHA256=""',
            'releases?per_page=100',
            't02-image-([0-9a-f]{40})',
            't02-image-lock.json.sha256',
            'LOCK_SHA_URL=',
            'required={"t02-image-lock.json","t02-image-lock.json.sha256","t02-sbom.spdx.json"}',
            'get("sbom_sha256"',
            'IMAGE_REF="' + "$" + '{1:-}"',
            'assert lock["image_ref"]==sys.argv[2]',
            'assert lock["source_sha"]==sys.argv[3]',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, launcher)
        self.assertNotIn('SOURCE_SHA="cb899f3e1ceb6371141cedfa6b5848c1af62fb04"', launcher)
        self.assertNotIn('LOCK_SHA256="14fe76130b6e8fb06f36756ce1927bec743f7c97290e5c6c84501c6e4e5de648"', launcher)
        for expected in (
            "Source commit: `c29572fc6e9588feed6fb6085d39a548a88e5938`",
            "Launcher bundle workflow: `.github/workflows/t02-host-launcher.yml`",
            "Bundle tag: `t02-host-launcher-<reviewed-merge-commit-sha>`",
            "Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`",
            "Release lock asset SHA-256: `8209df2a5a5e997e53f50253d87d23fc35d6a31b798570718b847c11dde6c3aa`",
            "SBOM asset SHA-256: `646ca41fcca791dc3bc789c81634d95ba40bb5cdc735c3fe287fe133ec6e994d`",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)
        self.assertIn(".github/workflows/t02-host-launcher.yml", self.text)
        self.assertIn("checksum-verified bundle", self.text)
        self.assertNotIn("raw.githubusercontent.com", self.text)
    def test_t02_image_workflow_rebuilds_for_source_matched_host_delivery_inputs(self):
        workflow = (ROOT / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")
        for required in (
            '      - "experiments/e002/t02/Dockerfile"',
            '      - "experiments/e002/t02/Dockerfile.dockerignore"',
            '      - "experiments/e002/t02/runner.py"',
            '      - "experiments/e002/t02/gate5_go.py"',
            '      - "experiments/e002/t02/calibrate-loadgen.py"',
            '      - "experiments/e002/t02/host-probe.py"',
            '      - "experiments/e002/t02/prepare-preregistration.py"',
            '      - "experiments/e002/t02/preregistration.py"',
            '      - "experiments/e002/t02/failure_assertions.py"',
            '      - "experiments/e002/t02/failure-assertions.json"',
            '      - "experiments/e002/t02/test_preregistration.py"',
            '      - "experiments/e002/t02/test_failure_assertions.py"',
            '      - "experiments/e002/t02/test_launcher_mock.py"',
            '      - "experiments/e002/t02/install-t02-host.sh"',
            '      - "experiments/e002/t02/run-t02-local-preflight.sh"',
            '      - "experiments/e002/t02/run-t02-external.sh"',
            '      - "experiments/e002/t02/run-t02-measured.sh"',
            '      - "experiments/e002/t02/run-t02-complete.sh"',
            '      - "experiments/e002/t02/publish-preflight-evidence.py"',
            '      - "experiments/e002/t02/publish-measured-evidence.py"',
            '      - "tests/test_t02_installer_release_order.py"',
            '      - ".github/workflows/t02-host-launcher.yml"',
            '      - ".github/workflows/t02-end-to-end-ci-rehearsal.yml"',
            '      - "experiments/e002/t02/openloop/**"',
            '      - "experiments/e002/t02/t02-entrypoint.sh"',
            '      - "experiments/e002/t16/tokens.py"',
            '      - "experiments/e002/v01_conformance.py"',
            '      - "experiments/e002/v01_workload.py"',
            '      - "experiments/e002/v01-rust-go-control-plane.json"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, workflow)
        self.assertEqual(workflow.count('      - ".github/workflows/t02-image.yml"'), 1)
        self.assertNotIn('"experiments/e002/t02/**"', workflow)
        for unrelated in (
            '"experiments/e002/t02/CONTROLLED_HOST_ACCEPTANCE_PLAN.md"',
            '"experiments/e002/t02/PREREGISTRATION_TEMPLATE.md"',
        ):
            with self.subTest(unrelated=unrelated):
                self.assertNotIn(unrelated, workflow)

    def test_t02_image_publication_requires_explicit_dispatch_intent(self):
        workflow = (ROOT / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")
        publish_job = workflow.split("  publish-image:", 1)[1]
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("publish_image:", workflow)
        self.assertIn("default: false", workflow)
        self.assertIn("type: boolean", workflow)
        self.assertIn(
            "if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main' && inputs.publish_image == true",
            publish_job,
        )
        self.assertNotIn("if: github.event_name == 'push'", publish_job)
        self.assertNotIn("if: github.event_name == 'pull_request'", publish_job)
        self.assertIn("uses: actions/upload-artifact@v4", workflow)

    def test_t02_analysis_workflow_tracks_failure_registry_and_is_backward_compatible(self):
        workflow = (ROOT / ".github/workflows/t02-cohort-analysis.yml").read_text(encoding="utf-8")
        for required in (
            '      - "experiments/e002/t02/failure_assertions.py"',
            '      - "experiments/e002/t02/failure-assertions.json"',
            '      - "experiments/e002/t02/test_failure_assertions.py"',
            "registry_args=()",
            "--failure-assertion-registry",
            "test_failure_assertions.py -v",
        ):
            with self.subTest(required=required):
                self.assertIn(required, workflow)

    def test_plan_records_completed_host_cohort_and_missing_decision_evidence(self):
        for expected in (
            "HOST ACCEPTANCE AND MEASURED COHORT COMPLETE",
            "Two equivalent separately measured PostgreSQL instances were verified",
            "External-host execution and durable evidence",
            "startup_ms",
            "failure_assertions_passed/total",
            "bootstrap_seed",
            "D-0016 runtime decision",
            "No Selection",
            "Do not rerun",
            "no paid cloud instance",
            "not capacity evidence",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)


    def test_published_launcher_instructions_are_historical_not_a_rerun_request(self):
        readme = (ROOT / "experiments/e002/t02/README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.count("raw.githubusercontent.com"), 1)
        self.assertIn(
            "https://raw.githubusercontent.com/mojtaba-arvin/agent-native/621c22a1a552203d4505f57dbb7269aec975ee82/experiments/e002/t02/install-t02-host.sh",
            readme,
        )
        self.assertNotIn("raw.githubusercontent.com/mojtaba-arvin/agent-native/621c22a1a552203d4505f57dbb7269aec975ee82/experiments/e002/t02/run-t02-complete.sh", readme)
        for expected in (
            "t02-preflight-20261219T184602Z-d13a328da517",
            "t02-measured-20261219T190520Z-f1be6c850209",
            "20261219T190520Z-f1be6c850209",
            "Do not rerun the installer or measured launcher for this cohort",
            "authenticated, read-back-verified evidence",
            "D-0016 remains **No Selection**",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, readme)
        self.assertNotIn("curl -fsSL", readme)
        self.assertNotIn("install-t02-host.sh | bash", readme)
        self.assertIn("run-t02-complete.sh", readme)
        self.assertIn("Historical source references, not execution instructions", readme)



if __name__ == "__main__":
    unittest.main()
