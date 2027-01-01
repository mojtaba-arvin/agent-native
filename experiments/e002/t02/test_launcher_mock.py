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
TOKEN_KEY_HEX = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
TOKEN_KEY_SHA256 = hashlib.sha256(bytes.fromhex(TOKEN_KEY_HEX)).hexdigest()
ACCEPTED_SHA = "1c6d3734eebed800ce95b023a512923ba6281e2e"
RUST_SHA = "d84302138b1ac4fce2d971d2ea8a673d2432605e"
GO_SHA = "1a9a41af5e55ba960329ed9cd5635024bf1f23b7"
NL = chr(10)


class LauncherMockTest(unittest.TestCase):
    def test_digest_pinned_ten_pairs_and_candidate_postgres_cgroups(self) -> None:
        self._run_full_harness()

    def test_measured_run_failure_cleans_candidate_container(self) -> None:
        self._run_full_harness(fail_on_measured=True)

    def test_same_preregistration_cannot_be_measured_twice(self) -> None:
        self._run_full_harness(retry_same_prereg=True)

    def test_failed_attempt_consumes_preregistration(self) -> None:
        self._run_full_harness(fail_on_measured=True, retry_same_prereg=True)

    def test_readiness_timeout_fails_without_emitting_a_measured_manifest(self) -> None:
        self._run_full_harness(fail_on_health=True)

    def _run_full_harness(
        self,
        fail_on_measured: bool = False,
        fail_on_health: bool = False,
        retry_same_prereg: bool = False,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="t02-launcher-mock-") as temp:
            root = Path(temp)
            fakebin = root / "bin"
            fakebin.mkdir()
            docker_log = root / "docker.log"
            runtime_state_dir = root / "20261208T000000Z-012345abcdef"
            runtime_state_dir.mkdir(mode=0o700)
            evidence = root / "evidence"
            host_probe_dir = runtime_state_dir / "host-probe-evidence"
            host_probe_dir.mkdir()
            host_probe = host_probe_dir / "host-probe"
            host_probe.mkdir()
            fingerprint = host_probe_dir / "host-fingerprint.txt"
            fingerprint.write_text(
                "mock controlled host fingerprint" + NL
                + "postgres_rust_container=t02-pg-rust" + NL
                + "postgres_go_container=t02-pg-go" + NL,
                encoding="utf-8",
            )
            fingerprint_sha = hashlib.sha256(fingerprint.read_bytes()).hexdigest()
            (host_probe_dir / "host-fingerprint.sha256").write_text(
                fingerprint_sha + "  host-fingerprint.txt" + NL, encoding="ascii"
            )
            (host_probe_dir / "image-source.json").write_text("{}" + NL, encoding="utf-8")
            for name in (
                "cgroup-candidate-rust.txt", "cgroup-candidate-go.txt",
                "cgroup-postgres-rust.txt", "cgroup-postgres-go.txt",
            ):
                (host_probe_dir / name).write_text("mock cgroup evidence" + NL, encoding="utf-8")
            (host_probe_dir / "postgres-storage-profile.txt").write_text("mockfs rw" + NL, encoding="utf-8")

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
                "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": TOKEN_KEY_SHA256, "candidate_benchmark_dispatched": False,
                "preregistration_frozen": False, "postgres": postgres, "load_generator": {"status": "pass"},
                "load_generator_cgroup": loadgen_cgroup, "load_generator_capacity": capacity,
            }
            host_json = host_probe / "host-probe.json"
            host_json.write_text(json.dumps(host_report, sort_keys=True) + NL, encoding="utf-8")
            host_sha = hashlib.sha256(host_json.read_bytes()).hexdigest()
            pairs = []
            for index in range(1, 11):
                order = ["rust", "go"] if index % 2 else ["go", "rust"]
                pairs.append({
                    "pair_id": f"pair-{index:02d}", "seed": f"t02-pair-{index:02d}-seed",
                    "candidate_order": order, "schedule_sha256": f"{index:064x}",
                    "fixture_sha256": f"{index + 10:064x}",
                })
            failure_registry = json.loads((HERE / "failure-assertions.json").read_text(encoding="utf-8"))
            failure_registry_sha = hashlib.sha256((HERE / "failure-assertions.json").read_bytes()).hexdigest()
            failure_results_json = json.dumps([{"id": item["id"], "status": "unmeasured", "reason": "Mock suite not executed."} for item in failure_registry["assertions"]])
            prereg = runtime_state_dir / "preregistration.json"
            claim_dir = runtime_state_dir / "cohort-claim"
            prereg.write_text(json.dumps({
                "schema_version": 2, "status": "frozen", "frozen_at": "2026-12-08T00:00:00Z",
                "randomization_seed": "00000000000000000000000000000001", "bootstrap_seed": 42, "bootstrap_resamples": 10000,
                "failure_assertion_set_sha256": failure_registry_sha,
                "failure_assertion_executor_ready": True,
                "image_ref": IMAGE_REF, "source_sha": SOURCE_SHA, "accepted_integration_sha": ACCEPTED_SHA,
                "candidate_source_shas": {"rust": RUST_SHA, "go": GO_SHA},
                "host_probe_sha256": host_sha, "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": TOKEN_KEY_SHA256,
                "load_generator_cgroup": loadgen_cgroup, "load_generator_capacity": capacity,
                "postgres_by_candidate": {"rust": postgres["rust"], "go": postgres["go"]},
                "request_count": 5000, "warmup_requests": 250, "target_rps": 100, "concurrency": 32,
                "late_threshold_ms": 10, "max_lateness_ms": 250, "pairs": pairs,
            }), encoding="utf-8")

            proc_root = root / "proc"
            cgroup_root = root / "cgroup"

            def create_cgroup(pid: str, rel: str, cpu_max: str, memory_max: int, memory_peak: int) -> Path:
                proc_cgroup = proc_root / pid
                proc_cgroup.mkdir(parents=True)
                (proc_cgroup / "cgroup").write_text("0::" + rel + NL, encoding="utf-8")
                directory = cgroup_root / rel.lstrip("/")
                directory.mkdir(parents=True)
                (directory / "cgroup.controllers").write_text("cpu memory io" + NL, encoding="utf-8")
                (directory / "cpu.max").write_text(cpu_max + NL, encoding="utf-8")
                (directory / "memory.max").write_text(str(memory_max) + NL, encoding="utf-8")
                (directory / "memory.swap.max").write_text("0" + NL, encoding="utf-8")
                (directory / "memory.peak").write_text(str(memory_peak) + NL, encoding="utf-8")
                (directory / "memory.events").write_text(
                    "low 0" + NL + "high 0" + NL + "max 0" + NL + "oom 0" + NL + "oom_kill 0" + NL,
                    encoding="utf-8",
                )
                (directory / "cpu.stat").write_text(
                    "usage_usec 1000000" + NL + "user_usec 500000" + NL + "system_usec 500000" + NL
                    + "nr_periods 1" + NL + "nr_throttled 0" + NL + "throttled_usec 0" + NL,
                    encoding="utf-8",
                )
                (directory / "io.stat").write_text(
                    "259:0 rbytes=1000 wbytes=2000 rios=10 wios=20" + NL, encoding="utf-8"
                )
                return directory

            candidate_cgroup = create_cgroup("12345", "/candidate", "100000 100000", 1073741824, 2000000)
            pg_rust_cgroup = create_cgroup("12346", "/pg-rust", "200000 100000", 4294967296, 10000000)
            pg_go_cgroup = create_cgroup("12347", "/pg-go", "200000 100000", 4294967296, 10000000)

            docker = fakebin / "docker"
            docker.write_text("""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$MOCK_DOCKER_LOG"
case "$1" in
  info|pull|login|logout|logs|stop|rm) exit 0 ;;
  image)
    if [[ "$*" == *".Os"* ]]; then echo "linux/amd64"; exit 0; fi
    if [[ "$*" == *"org.opencontainers.image.revision"* ]]; then echo "$MOCK_SOURCE_SHA"; exit 0; fi
    exit 0
    ;;
  inspect)
    if [[ "$*" == *".Config.Image"* ]]; then echo "$MOCK_IMAGE_REF"
    elif [[ "$*" == *".State.Pid"* ]]; then
      case "${@: -1}" in t02-pg-rust) echo "12346" ;; t02-pg-go) echo "12347" ;; *) echo "12345" ;; esac
    else echo "true"; fi
    exit 0
    ;;
  run)
    if [[ "$*" == *"--network none"* && "$*" == *"worker_token.py"* ]]; then echo "AN-CAP-V1|mock-worker-token"; exit 0; fi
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
    if [[ "${MOCK_FAIL_MEASURED:-0}" == "1" && "$phase" == "measured" ]]; then exit 42; fi
    if [[ "$phase" == "warmup" ]]; then
      printf '{"phase":"warmup","status":"pass","candidate":"%s","pair_id":"%s","source_sha":"%s","seed":"%s","database":{},"warmup_requests":250,"target_rps":100,"concurrency":32,"summary":{},"generator_cgroup":{}}\\n' \
        "$candidate" "$pair_id" "$source_sha" "$seed" > "$destination/phase_manifest.json"
      printf 'usage_usec 2000000\\nuser_usec 1000000\\nsystem_usec 1000000\\nnr_periods 2\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$MOCK_CANDIDATE_CGROUP_DIR/cpu.stat"
      for pg in "$MOCK_PG_RUST_CGROUP_DIR" "$MOCK_PG_GO_CGROUP_DIR"; do
        printf 'usage_usec 2000000\\nuser_usec 1000000\\nsystem_usec 1000000\\nnr_periods 2\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$pg/cpu.stat"
        printf '259:0 rbytes=1000 wbytes=2000 rios=10 wios=20\\n' > "$pg/io.stat"
      done
    elif [[ "$phase" == "measured" ]]; then
      printf '{"status":"pass","candidate":"%s","pair_id":"%s","controlled_host":false,"capacity_evidence_authorized":false,"latency_ms":{"p99":50.0},"raw_trace_sha256":"%064d","measured_summary":{"counters":{"dropped":0,"dropped_late":0,"dropped_concurrency":0}},"failure_assertions_passed":0,"failure_assertions_failed":0,"failure_assertions_unmeasured":9,"failure_assertions_total":9,"failure_assertion_set_sha256":"%s","failure_assertion_status":"unmeasured","failure_assertion_results":%s}\\n' \
        "$candidate" "$pair_id" 1 "$MOCK_FAILURE_ASSERTION_SET_SHA256" "$MOCK_FAILURE_ASSERTION_RESULTS_JSON" > "$destination/run_manifest.json"
      printf 'usage_usec 7000000\\nuser_usec 3500000\\nsystem_usec 3500000\\nnr_periods 7\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$MOCK_CANDIDATE_CGROUP_DIR/cpu.stat"
      for pg in "$MOCK_PG_RUST_CGROUP_DIR" "$MOCK_PG_GO_CGROUP_DIR"; do
        printf 'usage_usec 7000000\\nuser_usec 3500000\\nsystem_usec 3500000\\nnr_periods 7\\nnr_throttled 0\\nthrottled_usec 0\\n' > "$pg/cpu.stat"
        printf '259:0 rbytes=3000 wbytes=5000 rios=30 wios=50\\n' > "$pg/io.stat"
      done
    fi
    exit 0
    ;;
  *) exit 0 ;;
esac
""", encoding="utf-8")
            docker.chmod(0o755)
            curl_script = fakebin / "curl"
            curl_script.write_text(
                "#!/usr/bin/env bash" + NL
                + 'if [[ "$*" == *"/internal/worker/health"* ]]; then printf \'{"http_readiness":true,"database_readiness":true,"worker_readiness":true}\\n\'; exit 0; fi' + NL
                + 'if [[ "$MOCK_FAIL_HEALTH" == "1" && "$*" == *"127.0.0.1:8080/health"* ]]; then exit 22; fi' + NL
                + "exit 0" + NL,
                encoding="utf-8",
            )
            curl_script.chmod(0o755)
            for name in ("ss", "sleep"):
                script = fakebin / name
                script.write_text("#!/usr/bin/env bash" + NL + "exit 0" + NL, encoding="utf-8")
                script.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "PATH": f"{fakebin}:{env['PATH']}", "MOCK_DOCKER_LOG": str(docker_log),
                "MOCK_SOURCE_SHA": SOURCE_SHA, "MOCK_IMAGE_REF": IMAGE_REF,
                "MOCK_FAILURE_ASSERTION_SET_SHA256": failure_registry_sha,
                "MOCK_FAILURE_ASSERTION_RESULTS_JSON": failure_results_json,
                "MOCK_CANDIDATE_CGROUP_DIR": str(candidate_cgroup),
                "MOCK_PG_RUST_CGROUP_DIR": str(pg_rust_cgroup), "MOCK_PG_GO_CGROUP_DIR": str(pg_go_cgroup),
                "T02_RUST_DSN": "postgresql://rust:test@127.0.0.1:5433/agent_native",
                "T02_GO_DSN": "postgresql://go:test@127.0.0.1:5434/agent_native",
                "T02_RUNTIME_STATE_DIR": str(runtime_state_dir),
                "T02_PREREGISTRATION": str(prereg), "T02_HOST_PROBE_DIR": str(host_probe_dir),
                "T02_EVIDENCE_DIR": str(evidence), "T02_TEST_MODE": "1", "T02_TEST_BIN": str(fakebin),
                "MOCK_FAIL_MEASURED": "1" if fail_on_measured else "0",
                "MOCK_FAIL_HEALTH": "1" if fail_on_health else "0",
                "T02_PROC_ROOT": str(proc_root), "T02_CGROUP_ROOT": str(cgroup_root),
            })
            result = subprocess.run(
                ["bash", str(LAUNCHER), IMAGE_REF], env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=90,
            )
            calls = docker_log.read_text(encoding="utf-8")

            def assert_retry_rejected(expected_status: str) -> None:
                claim_file = claim_dir / "claim.json"
                self.assertTrue(claim_file.is_file())
                claim = json.loads(claim_file.read_text(encoding="utf-8"))
                self.assertEqual(claim["status"], expected_status)
                before = docker_log.read_text(encoding="utf-8")
                retry_env = env.copy()
                retry_env["T02_EVIDENCE_DIR"] = str(root / "evidence-retry")
                retry = subprocess.run(
                    ["bash", str(LAUNCHER), IMAGE_REF], env=retry_env, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=90,
                )
                self.assertNotEqual(retry.returncode, 0, retry.stdout)
                self.assertIn("already been consumed", retry.stdout)
                after = docker_log.read_text(encoding="utf-8")
                self.assertEqual(
                    after.count("run --detach --name"),
                    before.count("run --detach --name"),
                    "retry must be rejected before another candidate container is dispatched",
                )

            if fail_on_health:
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("did not become healthy", result.stdout)
                self.assertIn("stop --time 10 t02-pair-01-rust", calls)
                self.assertIn("rm t02-pair-01-rust", calls)
                self.assertFalse((evidence / "pair-01" / "rust" / "run_manifest.json").exists())
                if retry_same_prereg:
                    assert_retry_rejected("failed")
                else:
                    self.assertEqual(json.loads((claim_dir / "claim.json").read_text())["status"], "failed")
                return
            if fail_on_measured:
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("logs t02-pair-01-rust", calls)
                self.assertIn("stop --time 10 t02-pair-01-rust", calls)
                self.assertIn("rm t02-pair-01-rust", calls)
                self.assertNotIn("t02-pair-10-go", calls)
                if retry_same_prereg:
                    assert_retry_rejected("failed")
                else:
                    self.assertEqual(json.loads((claim_dir / "claim.json").read_text())["status"], "failed")
                return
            self.assertEqual(result.returncode, 0, result.stdout)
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
                    run_dir = evidence / f"pair-{index:02d}" / candidate
                    cgroup_report = json.loads((run_dir / "candidate_cgroup.json").read_text())
                    self.assertEqual(cgroup_report["cpu_seconds_per_5000"], 5.0)
                    self.assertEqual(cgroup_report["memory_peak_bytes"], 2000000)
                    pg_report = json.loads((run_dir / "postgres_cgroup.json").read_text())
                    self.assertEqual(pg_report["cpu_seconds"], 5.0)
                    self.assertGreater(pg_report["io_stat_delta"]["259:0"]["rbytes"], 0)
                    manifest = json.loads((run_dir / "run_manifest.json").read_text())
                    self.assertFalse(manifest["controlled_host"])
                    self.assertFalse(manifest["capacity_evidence_authorized"])
                    self.assertFalse(manifest["selection_authorized"])
                    self.assertFalse(manifest["runtime_selection_authorized"])
                    self.assertEqual(manifest["failure_assertions_passed"], 0)
                    self.assertEqual(manifest["failure_assertions_total"], 9)
                    self.assertEqual(manifest["failure_assertions_unmeasured"], 9)
                    self.assertEqual(manifest["failure_assertion_status"], "unmeasured")
                    self.assertEqual(manifest["failure_assertion_set_sha256"], failure_registry_sha)
                    self.assertEqual(len(manifest["failure_assertion_results"]), 9)
                    self.assertGreater(manifest["startup_ms"], 0)
                    startup = manifest["startup_measurement"]
                    self.assertEqual(startup["clock"], "CLOCK_MONOTONIC")
                    self.assertGreater(startup["ready_monotonic_ns"], startup["start_monotonic_ns"])
                    self.assertEqual(startup["ready_probe"], "GET /health returned a successful response")
                    self.assertAlmostEqual(
                        manifest["startup_ms"],
                        (startup["ready_monotonic_ns"] - startup["start_monotonic_ns"]) / 1_000_000,
                    )
            cohort = json.loads((evidence / "cohort_manifest.json").read_text())
            self.assertEqual(cohort["pair_count"], 10)
            self.assertEqual(cohort["candidate_run_count"], 20)
            self.assertFalse(cohort["controlled_host"])
            self.assertFalse(cohort["selection_authorized"])
            self.assertEqual(cohort["pairs"][0]["runs"]["rust"]["failure_assertions_total"], 9)
            self.assertTrue((evidence / "cohort_manifest.sha256").is_file())
            if retry_same_prereg:
                assert_retry_rejected("completed")
            else:
                self.assertEqual(json.loads((claim_dir / "claim.json").read_text())["status"], "completed")


    @unittest.skipUnless(
        os.name == "posix" and os.uname().sysname == "Linux"
        and os.uname().machine == "x86_64"
        and Path("/sys/fs/cgroup/cgroup.controllers").is_file(),
        "launcher preflight integration requires Linux amd64 with cgroup v2",
    )
    def _run_preflight_case(
        self, root: Path, docker_case: str, *, username: str | None = None, token: str | None = None
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        fakebin = root / "bin"
        fakebin.mkdir()
        log = root / "docker.log"
        docker = fakebin / "docker"
        docker.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            'printf "%s\\n" "$*" >> "$MOCK_DOCKER_LOG"\n'
            + docker_case + "\n",
            encoding="utf-8",
        )
        docker.chmod(0o755)
        for name in ("curl", "ss"):
            command = fakebin / name
            command.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            command.chmod(0o755)
        runtime_state_dir = root / "20261208T000000Z-012345abcdef"
        runtime_state_dir.mkdir(mode=0o700)
        prereg = runtime_state_dir / "preregistration.json"
        prereg.write_text("{}\\n", encoding="utf-8")
        host_dir = runtime_state_dir
        (host_dir / "host-probe").mkdir(mode=0o700)
        (host_dir / "host-probe" / "host-probe.json").write_text("{}\\n", encoding="utf-8")
        (runtime_state_dir / "pg-credentials.env").write_text("T02_RUST_DSN=private\\n", encoding="utf-8")
        (runtime_state_dir / "postgres-containers.env").write_text("PG_RUST=t02-rust\\n", encoding="utf-8")
        env = os.environ.copy()
        for key in ("GHCR_USER", "GHCR_TOKEN", "GH_TOKEN", "T02_TEST_MODE", "T02_TEST_BIN"):
            env.pop(key, None)
        env.update({
            "PATH": f"{fakebin}:{env['PATH']}",
            "MOCK_DOCKER_LOG": str(log),
            "T02_RUST_DSN": "postgresql://rust:password@127.0.0.1:5433/agent_native",
            "T02_GO_DSN": "postgresql://go:password@127.0.0.1:5434/agent_native",
            "T02_RUNTIME_STATE_DIR": str(runtime_state_dir),
            "T02_PREREGISTRATION": str(prereg),
            "T02_HOST_PROBE_DIR": str(host_dir),
            "T02_EVIDENCE_DIR": str(root / "evidence"),
        })
        if username is not None:
            env["GHCR_USER"] = username
        if token is not None:
            env["GHCR_TOKEN"] = token
        result = subprocess.run(
            ["bash", str(LAUNCHER), IMAGE_REF], env=env, text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, check=False, timeout=20,
        )
        return result, log

    def test_mutable_digest_is_rejected_before_any_docker_side_effect(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t02-mutable-digest-") as temp:
            root = Path(temp)
            fakebin = root / "bin"
            fakebin.mkdir()
            log = root / "docker.log"
            docker = fakebin / "docker"
            docker.write_text(
                '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$MOCK_DOCKER_LOG"\n',
                encoding="utf-8",
            )
            docker.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{fakebin}:{env['PATH']}"
            env["MOCK_DOCKER_LOG"] = str(log)
            result = subprocess.run(
                ["bash", str(LAUNCHER), "ghcr.io/mojtaba-arvin/agent-native-t02:latest"],
                env=env, text=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mutable tags are rejected", result.stdout)
            self.assertFalse(log.exists(), "mutable digest rejection must precede every Docker call")

    def test_no_tty_without_credentials_fails_closed_before_login(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t02-no-tty-") as temp:
            result, log = self._run_preflight_case(
                Path(temp),
                'case "$1" in info) exit 0 ;; image|pull) exit 1 ;; login|logout) exit 99 ;; *) exit 0 ;; esac',
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("GHCR username input unavailable", result.stdout)
            calls = log.read_text(encoding="utf-8")
            self.assertNotIn("login", calls)

    def test_registry_login_failure_does_not_leak_token(self) -> None:
        secret = "t02-registry-secret-must-not-appear"
        with tempfile.TemporaryDirectory(prefix="t02-login-failure-") as temp:
            result, log = self._run_preflight_case(
                Path(temp),
                'case "$1" in info) exit 0 ;; image|pull) exit 1 ;; login) cat >/dev/null; exit 42 ;; logout) exit 0 ;; *) exit 0 ;; esac',
                username="registry-user", token=secret,
            )
            self.assertNotEqual(result.returncode, 0)
            calls = log.read_text(encoding="utf-8")
            self.assertIn("login ghcr.io --username registry-user --password-stdin", calls)
            self.assertNotIn(secret, calls)
            self.assertNotIn(secret, result.stdout)
            self.assertNotIn("logout", calls, "failed login must not trigger logout with an unestablished session")

    def test_pull_failure_after_successful_login_logs_out(self) -> None:
        secret = "t02-registry-secret-must-not-appear"
        with tempfile.TemporaryDirectory(prefix="t02-pull-failure-") as temp:
            result, log = self._run_preflight_case(
                Path(temp),
                'case "$1" in info) exit 0 ;; image|pull) exit 1 ;; login) cat >/dev/null; exit 0 ;; logout) exit 0 ;; *) exit 0 ;; esac',
                username="registry-user", token=secret,
            )
            self.assertNotEqual(result.returncode, 0)
            calls = log.read_text(encoding="utf-8")
            self.assertIn("login ghcr.io --username registry-user --password-stdin", calls)
            self.assertIn("logout ghcr.io", calls)
            self.assertNotIn(secret, calls)
            self.assertNotIn(secret, result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
