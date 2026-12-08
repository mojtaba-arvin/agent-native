#!/usr/bin/env python3
"""Exercise the external launcher with simulated Docker, HTTP and cgroup-v2 files."""
from __future__ import annotations

import hashlib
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
RUST_SHA = "d84302138b1ac4fce2d971d2ea8a673d2432605e"
GO_SHA = "1a9a41af5e55ba960329ed9cd5635024bf1f23b7"


class LauncherMockTest(unittest.TestCase):
    def test_digest_pinned_ten_pairs_and_candidate_cgroup_accounting(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t02-launcher-mock-") as temp:
            root = Path(temp)
            fakebin = root / "bin"
            fakebin.mkdir()
            docker_log = root / "docker.log"
            evidence = root / "evidence"
            host_probe_dir = root / "host-probe-evidence"
            host_probe = host_probe_dir / "host-probe"
            host_probe.mkdir(parents=True)
            fingerprint = host_probe_dir / "host-fingerprint.txt"
            fingerprint.write_text("mock controlled host fingerprint\n", encoding="utf-8")
            fingerprint_sha = hashlib.sha256(fingerprint.read_bytes()).hexdigest()
            (host_probe_dir / "host-fingerprint.sha256").write_text(
                f"{fingerprint_sha}  host-fingerprint.txt\n", encoding="ascii"
            )
            (host_probe_dir / "image-source.json").write_text("{}", encoding="utf-8")
            for name in (
                "cgroup-candidate-rust.txt", "cgroup-candidate-go.txt",
                "cgroup-postgres-rust.txt", "cgroup-postgres-go.txt",
            ):
                (host_probe_dir / name).write_text("mock cgroup evidence\n", encoding="utf-8")
            (host_probe_dir / "postgres-storage-profile.txt").write_text("mockfs rw\n", encoding="utf-8")

            postgres = {
                "rust": {"system_identifier": "1001", "version": "PostgreSQL 16.4", "settings": {"fsync": "on"}},
                "go": {"system_identifier": "1002", "version": "PostgreSQL 16.4", "settings": {"fsync": "on"}},
                "distinct_clusters": True,
                "equivalent_build_and_settings": True,
            }
            capacity = {
                "quota_cores": 2.0, "duration_seconds": 25.0, "cpu_seconds": 1.0,
                "cpu_utilization_ratio": 0.02, "throttled_period_ratio": 0.0, "memory_peak_ratio": 0.01,
            }
            loadgen_cgroup = {"cpu_max": "200000 100000", "memory_max": 2147483648, "memory_swap_max": 0}
            host_report = {
                "schema_version": 1, "status": "pass", "image_ref": IMAGE_REF, "source_sha": SOURCE_SHA,
                "accepted_integration_sha": ACCEPTED_SHA, "candidate_source_shas": {"rust": RUST_SHA, "go": GO_SHA},
                "host_fingerprint_sha256": fingerprint_sha, "candidate_benchmark_dispatched": False,
                "preregistration_frozen": False, "postgres": postgres, "load_generator": {"status": "pass"},
                "load_generator_cgroup": loadgen_cgroup, "load_generator_capacity": capacity,
            }
            host_json = host_probe / "host-probe.json"
            host_json.write_text(json.dumps(host_report, sort_keys=True) + "\n", encoding="utf-8")
            host_sha = hashlib.sha256(host_json.read_bytes()).hexdigest()
            pairs = []
            for index in range(1, 11):
                order = ["rust", "go"] if index % 2 else ["go", "rust"]
                pairs.append({
                    "pair_id": f"pair-{index:02d}", "seed": f"t02-pair-{index:02d}-seed",
                    "candidate_order": order, "schedule_sha256": f"{index:064x}",
                    "fixture_sha256": f"{index + 10:064x}",
                })
            prereg = root / "preregistration.json"
            prereg.write_text(json.dumps({
                "status": "frozen", "frozen_at": "2026-12-08T00:00:00Z",
                "image_ref": IMAGE_REF, "source_sha": SOURCE_SHA, "accepted_integration_sha": ACCEPTED_SHA,
                "candidate_source_shas": {"rust": RUST_SHA, "go": GO_SHA},
                "host_probe_sha256": host_sha, "host_fingerprint_sha256": fingerprint_sha,
                "load_generator_cgroup": loadgen_cgroup, "load_generator_capacity": capacity,
                "postgres_by_candidate": {"rust": postgres["rust"], "go": postgres["go"]},
                "request_count": 5000, "warmup_requests": 250, "target_rps": 100, "concurrency": 32,
                "late_threshold_ms": 10, "max_lateness_ms": 250, "pairs": pairs,
            }), encoding="utf-8")

            proc_root = root / "proc"
            proc_cgroup = proc_root / "12345"
            proc_cgroup.mkdir(parents=True)
            (proc_cgroup / "cgroup").write_text("0::/mock\n", encoding="utf-8")
            cgroup_root = root / "cgroup"
            cgroup = cgroup_root / "mock"
            cgroup.mkdir(parents=True)
            (cgroup / "cgroup.controllers").write_text("cpu memory\n", encoding="utf-8")
            (cgroup / "cpu.max").write_text("100000 100000\n", encoding="utf-8")
            (cgroup / "memory.max").write_text("1073741824\n", encoding="utf-8")
            (cgroup / "memory.swap.max").write_text("0\n", encoding="utf-8")
            (cgroup / "memory.peak").write_text("2000000\n", encoding="utf-8")
            (cgroup / "memory.events").write_text(
                "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n", encoding="utf-8"
            )
            (cgroup / "cpu.stat").write_text(
                "usage_usec 1000000\nuser_usec 500000\nsystem_usec 500000\nnr_periods 1\nnr_throttled 0\nthrottled_usec 0\n",
                encoding="utf-8",
            )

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
  inspect)
    if [[ "$*" == *".State.Pid"* ]]; then echo "12345"; else echo "true"; fi
    exit 0
    ;;
  run)
    if [[ "$*" == *"--detach"* ]]; then echo "mock-container-id"; exit 0; fi
    phase=""; candidate=""; pair_id=""; source_sha=""; seed=""; output_dir=""
    while (($#)); do
      case "$1" in
        --phase) phase="$2"; shift 2 ;;
        --candidate) candidate="$2"; shift 2 ;;
        --pair-id) pair_id="$2"; shift 2 ;;
        --source-sha) source_sha="$2"; shift 2 ;;
        --seed) seed="$2"; shift 2 ;;
        --output-dir) output_dir="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    relative="${output_dir#/evidence/}"
    destination="$T02_EVIDENCE_DIR/$relative"
    mkdir -p "$destination"
    if [[ "$phase" == "warmup" ]]; then
      printf '{"phase":"warmup","status":"pass","candidate":"%s","pair_id":"%s","source_sha":"%s","seed":"%s","database":{},"warmup_requests":250,"target_rps":100,"concurrency":32,"summary":{},"generator_cgroup":{}}\\n' \
        "$candidate" "$pair_id" "$source_sha" "$seed" > "$destination/phase_manifest.json"
      printf 'usage_usec 2000000\\nuser_usec 1000000\\nsystem_usec 1000000\\nnr_periods 2\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$MOCK_CGROUP_DIR/mock/cpu.stat"
    elif [[ "$phase" == "measured" ]]; then
      printf '{"status":"pass","candidate":"%s","pair_id":"%s","controlled_host":false,"capacity_evidence_authorized":false,"latency_ms":{"p99":50.0},"raw_trace_sha256":"%064d"}\\n' \
        "$candidate" "$pair_id" 1 > "$destination/run_manifest.json"
      printf 'usage_usec 7000000\\nuser_usec 3500000\\nsystem_usec 3500000\\nnr_periods 7\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$MOCK_CGROUP_DIR/mock/cpu.stat"
    fi
    exit 0
    ;;
  *) exit 0 ;;
esac
""", encoding="utf-8")
            docker.chmod(0o755)
            for name, body in (("curl", "#!/usr/bin/env bash\nexit 0\n"), ("ss", "#!/usr/bin/env bash\nexit 0\n")):
                script = fakebin / name
                script.write_text(body, encoding="utf-8")
                script.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "PATH": f"{fakebin}:{env['PATH']}", "MOCK_DOCKER_LOG": str(docker_log),
                "MOCK_SOURCE_SHA": SOURCE_SHA, "MOCK_CGROUP_DIR": str(cgroup_root),
                "T02_RUST_DSN": "postgresql://rust:test@127.0.0.1:5433/agent_native",
                "T02_GO_DSN": "postgresql://go:test@127.0.0.1:5434/agent_native",
                "T02_PREREGISTRATION": str(prereg), "T02_HOST_PROBE_DIR": str(host_probe_dir),
                "T02_EVIDENCE_DIR": str(evidence), "T02_TEST_MODE": "1",
                "T02_PROC_ROOT": str(proc_root), "T02_CGROUP_ROOT": str(cgroup_root),
            })
            result = subprocess.run(
                ["bash", str(LAUNCHER), IMAGE_REF], env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stdout)
            calls = docker_log.read_text(encoding="utf-8")
            self.assertIn("--cpus=1 --memory=1g --memory-swap=1g", calls)
            self.assertIn("--cpus=2 --memory=2g --memory-swap=2g", calls)
            self.assertIn("--preregistration /preregistration.json", calls)
            self.assertIn("--host-probe /host-probe.json", calls)
            self.assertIn("--image-ref " + IMAGE_REF, calls)
            self.assertIn("--phase warmup", calls)
            self.assertIn("--phase measured", calls)
            self.assertIn("--pair-id pair-10", calls)
            self.assertIn("/opt/t02/bin/agent-native-e002-rust", calls)
            self.assertIn("/opt/t02/bin/agent-native-e002-go", calls)
            self.assertNotIn("postgresql://", calls)
            for index in range(1, 11):
                for candidate in ("rust", "go"):
                    cgroup_report = json.loads((evidence / f"pair-{index:02d}" / candidate / "candidate_cgroup.json").read_text())
                    self.assertEqual(cgroup_report["cpu_seconds_per_5000"], 5.0)
                    self.assertEqual(cgroup_report["memory_peak_bytes"], 2000000)
                    manifest = json.loads((evidence / f"pair-{index:02d}" / candidate / "run_manifest.json").read_text())
                    self.assertFalse(manifest["controlled_host"])
                    self.assertFalse(manifest["capacity_evidence_authorized"])
            cohort = json.loads((evidence / "cohort_manifest.json").read_text())
            self.assertEqual(cohort["pair_count"], 10)
            self.assertEqual(cohort["candidate_run_count"], 20)
            self.assertFalse(cohort["controlled_host"])
            self.assertFalse(cohort["selection_authorized"])
            self.assertTrue((evidence / "SHA256SUMS").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
