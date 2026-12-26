from pathlib import Path
import ast
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXTERNAL = ROOT / "experiments/e002/t02/run-t02-external.sh"
PUBLISHER = ROOT / "experiments/e002/t02/publish-measured-evidence.py"
PREFLIGHT = ROOT / "experiments/e002/t02/run-t02-local-preflight.sh"


class T02ProtectedPostgresLifecycleTests(unittest.TestCase):
    def test_warmup_and_measured_runner_containers_receive_candidate_postgres_dsn(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertEqual(measured.count("--env AGENT_NATIVE_E002_POSTGRES_DSN"), 3)
        runner_invocations = re.findall(
            r'(?m)^  AGENT_NATIVE_E002_POSTGRES_DSN="\$dsn" docker run --rm.*?^    --entrypoint python3 "\$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py',
            measured,
            re.DOTALL,
        )
        self.assertEqual(len(runner_invocations), 2)
        for docker_command in runner_invocations:
            self.assertIn("--env AGENT_NATIVE_E002_POSTGRES_DSN", docker_command)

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
        # The global claim is created by the measured attempt, not by preflight.
        self.assertTrue(installed.issubset(allow_list))
        self.assertEqual(allow_list - installed, {"cohort-claim/claim.json"})
        self.assertIn("cohort-claim", publisher)
        self.assertIn("preflight-publication-receipt.json", allow_list)
        self.assertIn("image-lock.json", allow_list)


    def test_cleanup_validates_image_digest_through_lock_not_embedded_source_manifest(self):
        publisher = PUBLISHER.read_text(encoding="utf-8")
        self.assertIn('if image_source.get("source_sha") != prereg.get("source_sha"):', publisher)
        self.assertNotIn('image_source.get("image_ref")', publisher)
        self.assertIn('image_lock.get("source_sha") != prereg.get("source_sha") or image_lock.get("image_ref") != image_ref', publisher)
        self.assertIn('image_lock_identity_mismatch', publisher)
        self.assertIn('image_lock_provenance_mismatch', publisher)

    def test_postgres_restart_failure_emits_bounded_container_diagnostics(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn("docker logs --tail 100 \"$pg_container\"", measured)
        self.assertIn("protected state was retained", measured)


    def test_new_postgres_instances_use_isolated_network_and_loopback_publication(self):
        probe = (ROOT / "experiments/e002/t02/probe-t02-host.sh").read_text(encoding="utf-8")
        self.assertIn('--network bridge --publish "127.0.0.1::$port"', probe)
        self.assertIn('-c listen_addresses=0.0.0.0', probe)
        self.assertIn("verify_postgres_identity", probe)
        self.assertIn("pg_control_system()", probe)

    def test_legacy_host_network_restart_fails_closed_on_occupied_host_port(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn("{{.HostConfig.NetworkMode}}", measured)
        self.assertIn('ss -H -ltnp "sport = :$pg_port"', measured)
        self.assertIn("no container or volume was changed", measured)
        self.assertIn("pg_control_system()", measured)

    def test_ci_postgres_instances_use_same_isolated_network_topology(self):
        workflow = (ROOT / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")
        block = workflow.split("Start two equivalent PostgreSQL instances from the exact image", 1)[1].split(
            "Verify paired PostgreSQL equivalence", 1
        )[0]
        self.assertIn('--network bridge --publish "127.0.0.1:$port:$port"', block)
        self.assertIn('-c listen_addresses=0.0.0.0', block)


    def test_measured_launcher_binds_live_volume_to_frozen_probe_identity_before_dispatch(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn('prereg["postgres_by_candidate"][sys.argv[2]]["system_identifier"]', measured)
        self.assertIn("frozen_system_id", measured)
        self.assertIn("preregistration is stale for the protected PostgreSQL volume", measured)
        self.assertLess(measured.index("frozen_system_id"), measured.index("run_candidate() {"))


    def test_failed_or_interrupted_attempt_retains_protected_postgres_state(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        cleanup = measured.split("cleanup() {", 1)[1].split("trap cleanup EXIT", 1)[0]
        self.assertIn('if [[ "$status" -eq 0 && "$ATTEMPT_STATUS" == "completed" ]]; then', cleanup)
        self.assertIn("--cleanup-host-state", cleanup)
        self.assertIn("protected PostgreSQL containers, volumes, preregistration, runtime state, and recovery evidence retained", cleanup)
        self.assertIn('cohort["pair_count"]!=10 or cohort["candidate_run_count"]!=20', measured)
        self.assertLess(measured.index('cohort["pair_count"]!=10'), measured.index('ATTEMPT_STATUS="completed"'))

    def test_new_postgres_host_ports_are_ephemeral_and_loopback_only(self):
        probe = (ROOT / "experiments/e002/t02/probe-t02-host.sh").read_text(encoding="utf-8")
        preflight = PREFLIGHT.read_text(encoding="utf-8")
        self.assertIn('--publish "127.0.0.1::$port"', probe)
        self.assertIn('docker port "$name" "$container_port/tcp"', probe)
        self.assertIn('RUST_HOST_PORT', probe)
        self.assertIn('GO_HOST_PORT', probe)
        self.assertIn("127.0.0.1:$RUST_HOST_PORT", probe)
        self.assertIn("127.0.0.1:$GO_HOST_PORT", probe)
        self.assertNotIn(":(5433|5434|18080|18081)", preflight)
        self.assertIn("sport = :18080", preflight)
        self.assertIn("sport = :18081", preflight)

    def test_measured_launcher_validates_allocated_runtime_port_against_protected_dsn(self):
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn('{{.HostConfig.NetworkMode}}', measured)
        self.assertIn('{{json .NetworkSettings.Ports}}', measured)
        self.assertNotIn('{{json .HostConfig.PortBindings}}', measured)
        self.assertIn('binding.get("HostIp")!="127.0.0.1"', measured)
        self.assertIn('binding.get("HostPort")!=sys.argv[3]', measured)
        self.assertIn('re.fullmatch(r"[1-9][0-9]{0,4}",binding.get("HostPort",""))', measured)
        self.assertIn("protected PostgreSQL DSN must target a numeric loopback host port", measured)
        self.assertIn("runtime-published binding is not the exact loopback DSN endpoint", measured)

    def test_complete_launcher_does_not_reuse_legacy_host_network_state(self):
        complete = (ROOT / "experiments/e002/t02/run-t02-complete.sh").read_text(encoding="utf-8")
        self.assertIn('inspect_value(container, "{{.HostConfig.NetworkMode}}") != "bridge"', complete)
        self.assertIn("legacy or non-bridge PostgreSQL state is not automatically reusable", complete)
        self.assertIn("state_is_reusable(candidate, prereg, expected_source_sha, expected_lock_sha)", complete)
        self.assertIn("No compatible protected bridge-network T02 state exists", complete)

    def test_complete_inline_runtime_state_selector_is_valid_python(self):
        complete = (ROOT / "experiments/e002/t02/run-t02-complete.sh").read_text(encoding="utf-8")
        start = 'EXISTING_STATE="$(python3 - "$STATE_ROOT" "$REQUESTED_STATE" "$LATEST_SOURCE_SHA" "$LATEST_LOCK_SHA256" <<\'PY\'\n'
        self.assertIn(start, complete)
        selector = complete.split(start, 1)[1].split("\nPY\n)", 1)[0]
        ast.parse(selector)

    def test_host_cleanup_helper_requires_verified_complete_cohort_evidence(self):
        publisher = PUBLISHER.read_text(encoding="utf-8")
        measured = EXTERNAL.read_text(encoding="utf-8")
        self.assertIn("def validate_completed_cohort", publisher)
        self.assertIn('cohort.get("pair_count") != 10 or cohort.get("candidate_run_count") != 20', publisher)
        self.assertIn("--cohort-evidence-dir", publisher)
        self.assertIn('--cohort-evidence-dir "$EVIDENCE_DIR"', measured)
        self.assertIn("complete ten-pair evidence independently verified", measured)


if __name__ == "__main__":
    unittest.main()
