from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "experiments/e002/t02/CONTROLLED_HOST_ACCEPTANCE_PLAN.md"


class T02ControlledHostAcceptancePlanTests(unittest.TestCase):
    def setUp(self):
        self.text = PLAN.read_text(encoding="utf-8")

    def test_plan_is_preparation_only_and_blocks_early_dispatch(self):
        self.assertIn("PREPARATION ONLY", self.text)
        self.assertIn("NOT A FROZEN PREREGISTRATION", self.text)
        self.assertIn("NOT AUTHORIZATION TO DISPATCH THE COHORT", self.text)
        self.assertIn("Do not dispatch the ten-run cohort", self.text)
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

    def test_published_image_is_pinned_but_not_capacity_evidence(self):
        for expected in (
            "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:c8d64f4e5af54aa4be36df0007b17430d1f3b38d0cb3a69a5566a861993b8a7b",
            "Release lock asset SHA-256",
            "SBOM asset SHA-256",
            "external-host launch not run",
            "External-host execution and durable evidence",
            "T02 cohort dispatch",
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
            'bash "$TMP_DIR/probe-t02-host.sh" "$IMAGE_REF"',
            "prepare-preregistration",
            "preregistration.sha256",
            "No measured cohort was dispatched",
            "pg-credentials.env",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, launcher)
        self.assertIn("run-t02-local-preflight.sh", self.text)
        self.assertIn('bash "$launcher" "$IMAGE_REF"', self.text)
        self.assertNotIn("Settings → Actions → Runners", self.text)
        self.assertFalse((ROOT / ".github/workflows/t02-controlled-host.yml").exists())

    def test_plan_keeps_unknown_external_facts_unclaimed(self):
        for expected in (
            "not yet independently provisioned or verified",
            "no paid cloud instance",
            "not capacity evidence",
            "T02 cohort dispatch",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)


if __name__ == "__main__":
    unittest.main()
