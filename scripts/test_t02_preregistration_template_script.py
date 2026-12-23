from pathlib import Path
import unittest


class T02PreregistrationTemplateTests(unittest.TestCase):
    def test_environment_and_generator_placeholders_are_well_formed(self):
        template = (
            Path(__file__).resolve().parents[1]
            / "experiments"
            / "e002"
            / "t02"
            / "PREREGISTRATION_TEMPLATE.md"
        ).read_text(encoding="utf-8")

        self.assertIn("| cgroup mode | `v2` (attach evidence) |", template)
        self.assertIn(
            "| Open-loop mode | `rate-controlled` (no closed-loop substitution) |",
            template,
        )
        self.assertNotIn("| cgroup mode | `v2; attach evidence>` |", template)
        self.assertNotIn(
            "| Open-loop mode | `rate-controlled; no closed-loop substitution>` |",
            template,
        )
        self.assertIn("| Bootstrap seed |", template)
        self.assertIn("distinct from the 128-bit hexadecimal `randomization_seed`", template)
        self.assertIn("10,000-resample paired bootstrap", template)


if __name__ == "__main__":
    unittest.main()
