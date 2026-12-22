import unittest
from pathlib import Path


EVIDENCE = Path(__file__).with_name("framework-baseline-evidence.md")


class FrameworkBaselineEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = EVIDENCE.read_text(encoding="utf-8")

    def test_snapshot_and_external_baseline_boundary_are_explicit(self):
        self.assertIn("**Snapshot:** 2026-12-22", self.text)
        self.assertIn("These candidates are external baselines.", self.text)
        self.assertIn("not a framework ranking or technology decision", self.text)

    def test_django_6_tasks_are_not_misrepresented_as_a_worker(self):
        self.assertIn("Django 6.0 Tasks", self.text)
        self.assertIn("does not provide worker execution", self.text)
        self.assertIn("https://docs.djangoproject.com/en/6.0/topics/tasks/", self.text)

    def test_fastapi_background_tasks_are_distinguished_from_durable_queues(self):
        self.assertIn("`BackgroundTasks`", self.text)
        self.assertIn("same process", self.text)
        self.assertIn("Do not score this as equivalent to a durable distributed queue", self.text)
        self.assertIn("https://fastapi.tiangolo.com/tutorial/background-tasks/", self.text)

    def test_go_standard_library_boundary_is_explicit(self):
        self.assertIn("`net/http.ServeMux`", self.text)
        self.assertIn("`database/sql`", self.text)
        self.assertIn("requires a separately supplied driver", self.text)
        self.assertIn("https://pkg.go.dev/net/http", self.text)
        self.assertIn("https://pkg.go.dev/database/sql", self.text)

    def test_agent_measurements_remain_unclaimed(self):
        self.assertIn("experimental agent comparison **not yet run**", self.text)
        self.assertIn("No agent-generated application has yet been run", self.text)
        self.assertIn("No candidate is ranked or selected", self.text)


if __name__ == "__main__":
    unittest.main()
