from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "issue-title-convention.md"
AGENTS = ROOT / "AGENTS.md"
V1_PLAN = ROOT / "docs" / "V1_PLAN.md"

ALLOWED_TYPES = {
    "feat", "fix", "docs", "refactor", "test",
    "build", "ci", "chore", "perf", "revert",
}
TITLE_RE = re.compile(
    r"(?P<type>[a-z]+)\((?P<scope>[a-z0-9]+(?:-[a-z0-9]+)*)\): "
    r"(?P<description>\S(?:.*\S)?)"
)
TYPE_LINE_RE = re.compile(r"^- \x60([a-z]+)\x60 — ", re.MULTILINE)


def is_valid_issue_title(title):
    """Return whether a title follows the documented, machine-checkable grammar."""
    match = TITLE_RE.fullmatch(title)
    return bool(
        match
        and match.group("type") in ALLOWED_TYPES
        and not match.group("description").endswith(".")
    )


class IssueTitleConventionTests(unittest.TestCase):
    def test_public_guide_defines_exact_format_and_allowed_types(self):
        guide = GUIDE.read_text(encoding="utf-8")
        self.assertIn("<type>(<scope>): <short, clear description>", guide)
        self.assertEqual(set(TYPE_LINE_RE.findall(guide)), ALLOWED_TYPES)

    def test_title_validator_accepts_canonical_examples(self):
        guide = GUIDE.read_text(encoding="utf-8")
        examples = (
            "docs(governance): define issue title convention",
            "feat(gateway): expose bounded proposal inspection",
            "fix(runtime): reject expired capability grants",
            "test(e007): preserve proposal lifecycle evidence",
        )
        for title in examples:
            with self.subTest(title=title):
                self.assertIn(title, guide)
                self.assertTrue(is_valid_issue_title(title))

    def test_title_validator_rejects_malformed_and_legacy_prefixes(self):
        invalid_titles = (
            "Docs(governance): uppercase type",
            "unknown(governance): unsupported type",
            "docs(Governance): uppercase scope",
            "docs(governance area): invalid scope",
            "docs(governance):",
            "docs(governance): description.",
            "[T43] docs(governance): task prefix",
            "P1 T43 docs(governance): priority prefix",
            "Recover: docs(governance): identity prefix",
            "docs(governance):description",
            " docs(governance): leading whitespace",
        )
        for title in invalid_titles:
            with self.subTest(title=title):
                self.assertFalse(is_valid_issue_title(title))

    def test_scope_and_metadata_placement_are_explicit(self):
        guide = GUIDE.read_text(encoding="utf-8")
        self.assertIn("lowercase kebab-case scope", guide)
        for metadata in ("priority", "milestone", "task/feature/command IDs",
                         "agent identity", "run metadata"):
            with self.subTest(metadata=metadata):
                self.assertIn(metadata, guide)
        self.assertIn("Task: Txx", guide)
        self.assertIn("Existing Issues and migration", guide)
        self.assertIn("does not bulk-rename existing Issues", guide)

    def test_agent_instructions_link_to_repository_owned_guidance(self):
        agents = AGENTS.read_text(encoding="utf-8")
        self.assertIn("docs/issue-title-convention.md", agents)
        self.assertIn("<type>(<scope>): <short, clear description>", agents)

    def test_v1_task_metadata_and_branch_contract_are_preserved(self):
        plan = V1_PLAN.read_text(encoding="utf-8")
        self.assertIn("Txx identifier in the Issue body", plan)
        self.assertIn("Task: Txx", plan)
        self.assertIn("origin/research/reboot-core", plan)
        self.assertNotIn("title [Txx] ...", plan)


if __name__ == "__main__":
    unittest.main()
