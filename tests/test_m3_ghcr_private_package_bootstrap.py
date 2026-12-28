from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "m3-evaluator.yml"


class M3GhcrPrivatePackageBootstrapTests(unittest.TestCase):
    def test_preflight_uses_dedicated_private_package_names(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("agent-native-m3-evaluator-hidden-preflight-v2", workflow)
        self.assertIn("agent-native-m3-evaluator-evidence-hidden-preflight-v2", workflow)
        self.assertNotIn("agent-native-m3-evaluator:preflight-", workflow)

    def test_privacy_is_verified_without_authenticated_visibility_lookup(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Create and anonymously verify private GHCR packages", workflow)
        self.assertIn("M3_EVALUATOR_REGISTRY_TOKEN: ${{ secrets.M3_EVALUATOR_REGISTRY_TOKEN || github.token }}", workflow)
        self.assertIn("packages: write", workflow)
        self.assertIn("docker logout ghcr.io", workflow)
        self.assertIn('docker pull "$tag"', workflow)
        self.assertIn("unauthorized|denied|authentication required", workflow)
        self.assertNotIn("/user/packages/container/", workflow)

    def test_private_package_gate_precedes_encrypted_evidence_publication(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        privacy_gate = workflow.index("Create and anonymously verify private GHCR packages")
        evaluator_publish = workflow.index("Build and publish digest-pinned private evaluator image")
        evidence_copy = workflow.index('install -m 0600 "$RUNNER_TEMP/m3-hidden-private-output/private-evidence.enc"')
        self.assertLess(privacy_gate, evaluator_publish)
        self.assertLess(evaluator_publish, evidence_copy)


if __name__ == "__main__":
    unittest.main()
