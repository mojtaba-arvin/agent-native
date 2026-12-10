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
        self.assertEqual(component["version"], "0.1.0-dev.9")
        self.assertEqual(component["commit"], "bf0f9a8904b66ce827e7790f3b22be2c32b8b141")
        self.assertEqual(
            component["contracts"]["task_workflow_normalized_sha1"],
            "923d97778c367fa514d8127c8cf072e924ae3b8c",
        )
        blob = TASK_WORKFLOW.read_bytes()
        git_blob_sha = hashlib.sha1(f"blob {len(blob)}\0".encode("ascii") + blob).hexdigest()
        self.assertEqual(git_blob_sha, "c102b6f835ce15d8747ec642ebe453bcc27436b8")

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
