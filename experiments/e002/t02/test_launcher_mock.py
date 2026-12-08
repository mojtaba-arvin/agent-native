#!/usr/bin/env python3
"""Exercise the external launcher with a simulated Docker CLI and HTTP health endpoint."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCHER = HERE / "run-t02-external.sh"
SOURCE_SHA = "a" * 40
IMAGE_REF = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "b" * 64
ACCEPTED_SHA = "1c6d3734eebed800ce95b023a512923ba6281e2e"


class LauncherMockTest(unittest.TestCase):
    def test_digest_pinned_pair_uses_isolated_candidate_cgroups_and_preregistration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t02-launcher-mock-") as temp:
            root = Path(temp)
            fakebin = root / "bin"
            fakebin.mkdir()
            docker_log = root / "docker.log"
            prereg = root / "preregistration.json"
            evidence = root / "evidence"
            prereg.write_text(json.dumps({
                "status": "frozen",
                "frozen_at": "2026-12-08T00:00:00Z",
                "image_ref": IMAGE_REF,
                "source_sha": SOURCE_SHA,
                "accepted_integration_sha": ACCEPTED_SHA,
                "candidate_order": ["rust", "go"],
                "seed": "t02-pair-01-seed",
                "request_count": 5000,
                "warmup_requests": 250,
                "target_rps": 100,
                "concurrency": 32,\n                "late_threshold_ms": 10,\n                "max_lateness_ms": 250,
            }), encoding="utf-8")
            docker = fakebin / "docker"
            docker.write_text("""#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$MOCK_DOCKER_LOG"
case "$1" in
  info|pull|login|logout|logs|stop|rm) exit 0 ;;
  image)
    if [[ "$*" == *".Os"* ]]; then echo "linux/amd64"; exit 0; fi
    if [[ "$*" == *"org.opencontainers.image.revision"* ]]; then echo "$MOCK_SOURCE_SHA"; exit 0; fi
    exit 0
    ;;
  inspect) echo "true"; exit 0 ;;
  run)
    if [[ "$*" == *"--detach"* ]]; then echo "mock-container-id"; fi
    exit 0
    ;;
  *) exit 0 ;;
esac
""", encoding="utf-8")
            docker.chmod(0o755)
            curl = fakebin / "curl"
            curl.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            curl.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "PATH": f"{fakebin}:{env['PATH']}",
                "MOCK_DOCKER_LOG": str(docker_log),
                "MOCK_SOURCE_SHA": SOURCE_SHA,
                "T02_RUST_DSN": "postgresql://rust:test@127.0.0.1:5433/agent_native",
                "T02_GO_DSN": "postgresql://go:test@127.0.0.1:5434/agent_native",
                "T02_PREREGISTRATION": str(prereg),
                "T02_EVIDENCE_DIR": str(evidence),
            })
            result = subprocess.run(
                ["bash", str(LAUNCHER), IMAGE_REF],
                env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                check=False, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout)
            calls = docker_log.read_text(encoding="utf-8")
            self.assertIn("--cpus=1 --memory=1g --memory-swap=1g", calls)
            self.assertIn("--preregistration /preregistration.json", calls)
            self.assertIn("--image-ref " + IMAGE_REF, calls)
            self.assertIn("/opt/t02/bin/agent-native-e002-rust", calls)
            self.assertIn("/opt/t02/bin/agent-native-e002-go", calls)
            self.assertEqual(calls.count("--cpus=1 --memory=1g --memory-swap=1g"), 2)
            self.assertNotIn("postgresql://", calls)
            self.assertTrue((evidence / "SHA256SUMS").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
