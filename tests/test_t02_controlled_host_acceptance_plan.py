from pathlib import Path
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

    def test_controlled_host_workflow_uses_only_the_dedicated_self_hosted_runner(self):
        workflow = (ROOT / ".github/workflows/t02-controlled-host.yml").read_text(encoding="utf-8")
        for expected in (
            "workflow_dispatch:",
            "run-name: ${{ inputs.gateway_request_id }}",
            "gateway_request_id:",
            '[[ "$GITHUB_ACTOR" == "mojtaba-repository-automation[bot]" ]] ',
            "runs-on: [self-hosted, linux, x64, t02-controlled-host]",
            "if: inputs.mode == 'preflight'",
            "if: inputs.mode == 'cohort'",
            "probe-t02-host.sh",
            "prepare-preregistration",
            "run-t02-external.sh",
            "preregistration_sha256",
            "source_sha:",
            "t02-image-lock.json",
            "release.json",
            "SOURCE_SHA_INPUT",
            "image_ref:",
            "GH_TOKEN: ${{ github.token }}",
            "cancel-in-progress: false",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, workflow)
        self.assertNotIn("ubuntu-latest", workflow)
        preflight_upload = workflow.split("Upload safe host evidence and preregistration", 1)[1].split("\n  cohort:", 1)[0]
        self.assertNotIn("pg-credentials.env", preflight_upload)
        self.assertNotIn("ubuntu-24.04", workflow)
        self.assertNotIn("c8d64f4e5af54aa4be36df0007b17430d1f3b38d0cb3a69a5566a861993b8a7b", workflow)
        self.assertIn("cleanup_failed_preflight", workflow)
        self.assertIn("An active T02 preflight already exists", workflow)
        self.assertIn("Clean up dedicated host PostgreSQL state after a cohort attempt", workflow)
        self.assertIn("steps.cohort.outcome != 'skipped'", workflow)
        self.assertIn("docker rm -f", workflow)
        self.assertIn("docker volume inspect", workflow)
        self.assertIn("postgres-containers.env", workflow)
        self.assertIn("umask 077", workflow)
        probe_script = (ROOT / "experiments/e002/t02/probe-t02-host.sh").read_text(encoding="utf-8")
        self.assertIn("postgres-containers.env", probe_script)
        preflight_block = workflow.split("Probe the dedicated host and freeze a preregistration draft", 1)[1].split("Upload safe host evidence", 1)[0]
        self.assertLess(preflight_block.index("t02-image-lock.json"), preflight_block.index("probe-t02-host.sh"))
        self.assertIn("Authorization: Bearer $GH_TOKEN", preflight_block)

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
