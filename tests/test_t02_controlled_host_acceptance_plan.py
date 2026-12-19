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
            "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45",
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
            'SOURCE_SHA="c29572fc6e9588feed6fb6085d39a548a88e5938"',
            'SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"',
            'LOCK_SHA256="8209df2a5a5e997e53f50253d87d23fc35d6a31b798570718b847c11dde6c3aa"',
            'SBOM_SHA256="646ca41fcca791dc3bc789c81634d95ba40bb5cdc735c3fe287fe133ec6e994d"',
            'IMAGE_REF="' + "$" + '{1:-}"',
            'assert lock["image_ref"]==sys.argv[2]',
            'assert lock["source_sha"]==sys.argv[3]',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, launcher)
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
    def test_t02_image_workflow_only_rebuilds_for_image_inputs(self):
        workflow = (ROOT / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")
        for required in (
            '      - "experiments/e002/t02/Dockerfile"',
            '      - "experiments/e002/t02/Dockerfile.dockerignore"',
            '      - "experiments/e002/t02/runner.py"',
            '      - "experiments/e002/t02/gate5_go.py"',
            '      - "experiments/e002/t02/calibrate-loadgen.py"',
            '      - "experiments/e002/t02/host-probe.py"',
            '      - "experiments/e002/t02/prepare-preregistration.py"',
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
        for non_image_input in (
            '"experiments/e002/t02/CONTROLLED_HOST_ACCEPTANCE_PLAN.md"',
            '"experiments/e002/t02/run-t02-local-preflight.sh"',
            '"experiments/e002/t02/probe-t02-host.sh"',
            '"experiments/e002/t02/PREREGISTRATION_TEMPLATE.md"',
        ):
            with self.subTest(non_image_input=non_image_input):
                self.assertNotIn(non_image_input, workflow)

    def test_plan_keeps_unknown_external_facts_unclaimed(self):
        for expected in (
            "not yet independently provisioned or verified",
            "no paid cloud instance",
            "not capacity evidence",
            "T02 cohort dispatch",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)


    def test_published_single_command_launcher_instructions_match_verified_release(self):
        readme = (ROOT / "experiments/e002/t02/README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.count("raw.githubusercontent.com"), 1)
        for expected in (
            "curl -fsSL https://raw.githubusercontent.com/mojtaba-arvin/agent-native/621c22a1a552203d4505f57dbb7269aec975ee82/experiments/e002/t02/install-t02-host.sh | bash",
            "latest complete published, non-draft, non-prerelease full-SHA launcher Release",
            "checks every required payload file",
            "run-t02-complete.sh",
            "run-t02-external.sh",
            "publish-measured-evidence.py",
            "same command invocation",
            "No second confirmation phrase or interactive approval prompt is required",
            "The measured cohort does not require a second interactive approval",
            "The frozen preregistration SHA is still verified",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, readme)
        self.assertNotIn("t02-host-preflight-$LAUNCHER_SHA.tar.gz", readme)
        self.assertNotIn("install-host-preflight.sh", readme)
        self.assertNotIn("preparation-only command", readme)
        self.assertNotIn("Do not run the measured command until #894 is merged", readme)



if __name__ == "__main__":
    unittest.main()
