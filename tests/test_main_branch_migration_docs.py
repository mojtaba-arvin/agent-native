from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MIGRATION_DOC = ROOT / "docs" / "governance" / "main-default-branch-migration.md"


class MainBranchMigrationDocumentationTests(unittest.TestCase):
    def test_history_binding_is_explicit_and_lossless(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        for value in (
            "f0ca627fef4392ebe538caaec6e66b50b76c3c98",
            "6dbd86b691fa0f915fbd28033770d6978bd8cfee",
            "6807eef334efe08457ddaeabdeec97bd480e26fa",
            "No existing commit or protected ref is rewritten.",
        ):
            with self.subTest(value=value):
                self.assertIn(value, document)

    def test_rollout_preserves_required_governance(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        for value in (
            "required_status_checks",
            "gate",
            "acceptance",
            "resolved review threads",
            "No force-push",
            "Gateway operation",
        ):
            with self.subTest(value=value):
                self.assertIn(value, document)


if __name__ == "__main__":
    unittest.main()
