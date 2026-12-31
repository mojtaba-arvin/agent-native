from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class EvaluatorDockerContextTests(unittest.TestCase):
    def test_dockerfile_specific_ignore_allowlists_only_required_sources(self):
        ignore = (
            ROOT / "experiments/e007/evaluator/Dockerfile.dockerignore"
        ).read_text(encoding="utf-8").splitlines()
        required = {
            "!experiments/",
            "!experiments/__init__.py",
            "!experiments/e007/",
            "!experiments/e007/__init__.py",
            "!experiments/e007/evaluator/",
            "!experiments/e007/evaluator/**",
            "!scripts/",
            "!scripts/__init__.py",
            "!scripts/m3_evaluator_container_wrapper.py",
            "!scripts/m3_evaluator_container_entrypoint.py",
            "!scripts/m3_evaluator_container_probe.py",
            "!scripts/m3_hidden_oracle.py",
            "!scripts/m3_private_evidence.py",
            "!scripts/m3_schema_validation.py",
            "!scripts/run_m3_evaluator_cell.py",
            "!scripts/validate_m3_real_cohort_contract.py",
            "!scripts/setup_m3_ephemeral_postgres.py",
            "!scripts/m3_postgres_role_reset.py",
        }
        self.assertIn("*", ignore)
        self.assertTrue(required.issubset(set(ignore)))
        root_ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("experiments", root_ignore)
        self.assertNotIn("scripts", root_ignore)
        self.assertNotIn("!experiments/", root_ignore)
        self.assertNotIn("!scripts/", root_ignore)

    def test_dockerfile_fails_build_when_runtime_import_closure_is_missing(self):
        dockerfile = (ROOT / "experiments/e007/evaluator/Dockerfile").read_text(encoding="utf-8")
        dockerignore = (ROOT / "experiments/e007/evaluator/Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("!experiments/e007/m3-cohort-draft-postgres.json", dockerignore)
        self.assertIn(
            "RUN test -s /opt/m3-evaluator/experiments/e007/m3-cohort-draft-postgres.json",
            dockerfile,
        )
        self.assertIn(
            '&& python -c "import scripts.m3_evaluator_container_wrapper; '
            'import scripts.m3_evaluator_container_entrypoint"',
            dockerfile,
        )
        agent_runner = (ROOT / "scripts/run_m3_evaluator_cell.py").read_text(encoding="utf-8")
        self.assertIn(
            "from scripts.validate_m3_real_cohort_contract import validate_contract",
            agent_runner,
        )

    def test_evaluator_workflow_rebuilds_for_context_and_wrapper_changes(self):
        workflow = (ROOT / ".github/workflows/m3-evaluator.yml").read_text(encoding="utf-8")
        for path in (
            '"experiments/e007/evaluator/Dockerfile.dockerignore"',
            '"experiments/e007/evaluator/Dockerfile"',
            '"scripts/m3_evaluator_container_wrapper.py"',
            '"tests/test_m3_evaluator_container_wrapper.py"',
        ):
            self.assertIn(path, workflow)


if __name__ == "__main__":
    unittest.main()
