from pathlib import Path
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

    def test_cleanup_allow_list_contains_every_installed_protected_file(self):
        publisher = PUBLISHER.read_text(encoding="utf-8")
        preflight = PREFLIGHT.read_text(encoding="utf-8")
        self.assertIn('"image-lock.json"', publisher)
        self.assertIn('install -m 600 "$TMP_DIR/t02-image-lock.json" "$RUNTIME_STATE_DIR/image-lock.json"', preflight)


if __name__ == "__main__":
    unittest.main()
