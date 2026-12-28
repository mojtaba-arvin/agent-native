from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "m3-evaluator.yml"
DOCKERFILE = ROOT / "experiments" / "e007" / "evaluator" / "Dockerfile"


class M3GhcrPublicPackageBootstrapTests(unittest.TestCase):
    def test_preflight_uses_a_dedicated_public_evaluator_package_only(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("agent-native-m3-evaluator-hidden-preflight-v2", workflow)
        self.assertNotIn("agent-native-m3-evaluator-evidence-hidden-preflight-v2", workflow)
        self.assertIn("public_image_package", workflow)
        self.assertNotIn("agent-native-m3-evaluator:preflight-", workflow)

    def test_public_image_is_anonymously_pull_verified(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Build and publish the public digest-pinned evaluator image", workflow)
        self.assertIn("M3_EVALUATOR_REGISTRY_TOKEN: ${{ secrets.M3_EVALUATOR_REGISTRY_TOKEN || github.token }}", workflow)
        self.assertIn("packages: write", workflow)
        self.assertIn("docker logout ghcr.io", workflow)
        self.assertIn('docker pull "$image_digest"', workflow)
        self.assertNotIn("unauthorized|denied|authentication required", workflow)
        self.assertNotIn("gh api --method PATCH", workflow)
        self.assertIn("/users/mojtaba-arvin/packages/container/$package", workflow)
        self.assertIn('[[ "$package_visibility" != "public" ]]', workflow)
        self.assertIn("Change visibility to Public in package settings", workflow)

    def test_public_image_contains_no_build_time_evidence_key(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        self.assertNotIn(".private-evidence.key", dockerfile)
        self.assertNotIn("M3_PRIVATE_EVIDENCE_KEY_PATH", dockerfile)
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("private-evidence.enc", workflow)
        self.assertNotIn("private_evidence_encrypted", workflow)


if __name__ == "__main__":
    unittest.main()
