from pathlib import Path
import ast
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXTERNAL = ROOT / "experiments/e002/t02/run-t02-external.sh"
PUBLISHER = ROOT / "experiments/e002/t02/publish-measured-evidence.py"
PREFLIGHT = ROOT / "experiments/e002/t02/run-t02-local-preflight.sh"


class T02ProtectedPostgresLifecycleTests(unittest.TestCase):
    def test_measured_launcher_restarts_only_verified_owned_postgres_containers(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn('source "$T02_RUNTIME_STATE_DIR/postgres-containers.env"', measured)
        self.assertIn('docker inspect --format \'{{.Config.Image}}\' "$pg_container"', measured)
        self.assertIn('actual_volume="$(docker inspect --format', measured)
        self.assertIn('docker start "$pg_container"', measured)
        self.assertIn('pg_isready -h 127.0.0.1 -p "$pg_port"', measured)

    def test_postgres_volume_inspection_uses_valid_go_template_quoting(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn(
            """actual_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$pg_container")" """.rstrip(),
            measured,
        )
        self.assertNotIn(r'\"/var/lib/postgresql/data\"', measured)

    def test_cleanup_allow_list_matches_every_preflight_installed_file(self):
        publisher = PUBLISHER.read_text(encoding="utf-8")
        preflight = PREFLIGHT.read_text(encoding="utf-8")
        module = ast.parse(publisher)
        allow_list = next(
            ast.literal_eval(node.value)
            for node in module.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "HOST_STATE_FILES" for target in node.targets)
        )
        loop = re.search(r"for file in ([^;]+); do", preflight)
        self.assertIsNotNone(loop)
        installed = set(loop.group(1).split())
        installed.update(
            re.findall(r'(?:install -m 600|mv) [^\n]*?"\$RUNTIME_STATE_DIR/([^"$]+)"', preflight)
        )
        self.assertEqual(allow_list, installed)
        self.assertIn("preflight-publication-receipt.json", allow_list)
        self.assertIn("image-lock.json", allow_list)


if __name__ == "__main__":
    unittest.main()
