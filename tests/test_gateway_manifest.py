import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "bootstrap-manifest.json"
TASK_WORKFLOW = ROOT / ".github/workflows/agent-task.yml"
POLICY = ROOT / ".github/agent-policy.json"


class GatewayManifestContractTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_gateway_component_pin_matches_current_bootstrap_contract(self):
        component = self.manifest["desired_state"]["components"]["github-agent-gateway"]
        self.assertEqual(component["version"], "0.1.0-dev.19")
        self.assertEqual(component["commit"], "4e860a14efc0376661e05930d1394481d61162fd")
        normalized = TASK_WORKFLOW.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(
            component["contracts"]["task_workflow_normalized_sha1"],
            hashlib.sha1(normalized).hexdigest(),
        )
        blob = TASK_WORKFLOW.read_bytes()
        git_blob_sha = hashlib.sha1(f"blob {len(blob)}\0".encode("ascii") + blob).hexdigest()
        self.assertEqual(git_blob_sha, "379c92fc76d35261ec4fdf95c246174a332e384d")
        workflow_text = blob.decode("utf-8")
        self.assertIn("workflow_dispatch:", workflow_text)
        self.assertIn("Verify central Gateway dispatch provenance", workflow_text)
        self.assertIn("run-name: Agent task / ${{ inputs.gateway_request_id }}", workflow_text)

    def test_installed_gateway_child_files_match_manifest_digests(self):
        child = self.manifest["gateway"]["child_bundle"]
        self.assertEqual(child["status"], "INSTALLED_UNVERIFIED")
        self.assertEqual(child["source_commit"], self.manifest["gateway"]["commit"])
        self.assertEqual(child["skill_version"], self.manifest["gateway"]["skill_version"])
        for path, expected in child["files"].items():
            actual = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            with self.subTest(path=path):
                self.assertEqual(actual, expected)

    def test_operational_verification_remains_unverified_with_explicit_actor_trust(self):
        self.assertEqual(self.manifest["verification"]["state"], "NOT_VERIFIED")
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        self.assertEqual(policy["trusted_actor_ids"], [6056661])
        self.assertEqual(policy["enabled_task_types"], ["inspect", "test", "build"])


if __name__ == "__main__":
    unittest.main()
