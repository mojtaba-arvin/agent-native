from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
T02 = ROOT / "experiments/e002/t02"
WORKFLOW = ROOT / ".github/workflows/t02-end-to-end-ci-rehearsal.yml"


class CIRehearsalContractTests(unittest.TestCase):
    def test_workflow_runs_the_pinned_curl_installer_on_linux_runner(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("runs-on: ubuntu-24.04", workflow)
        self.assertIn('"https://raw.githubusercontent.com/mojtaba-arvin/agent-native/$SOURCE_SHA/experiments/e002/t02/install-t02-host.sh"', workflow)
        self.assertIn('| bash 2>&1 | tee "$RUNNER_TEMP/t02-full-rehearsal.log"', workflow)
        self.assertNotIn("bash experiments/e002/t02/run-t02-complete.sh", workflow)
        self.assertIn("workflow_run:", workflow)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", workflow)
        self.assertIn("github.event.workflow_run.path == '.github/workflows/t02-image.yml'", workflow)
        self.assertIn("github.event.workflow_run.event == 'workflow_dispatch'", workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("refusing to skip the full rehearsal", workflow)
        self.assertIn("for attempt in $(seq 1 30)", workflow)
        self.assertIn("sleep 10", workflow)
        self.assertIn("after the bounded wait", workflow)
        self.assertIn("T02_EXPECTED_SOURCE_SHA: ${{ github.event.workflow_run.head_sha || inputs.source_sha || github.sha }}", workflow)
        self.assertIn("source_sha:", workflow)
        self.assertIn("inputs.source_sha", workflow)
        self.assertIn('git merge-base --is-ancestor "$SOURCE_SHA" "$GITHUB_SHA"', workflow)
        self.assertIn("ref: ${{ github.sha }}", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("  full-host-path:\n    permissions:\n      contents: write\n      packages: read", workflow)
        self.assertIn('T02_CI_REHEARSAL: "1"', workflow)
        self.assertNotIn('T02_TEST_MODE: "1"', workflow)
        self.assertIn("t02-ci-${{ github.run_id }}-${{ github.run_attempt }}-preflight", workflow)
        self.assertIn("t02-ci-${{ github.run_id }}-${{ github.run_attempt }}-measured", workflow)

    def test_failed_noncapacity_run_must_still_publish_and_cleanup(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        publisher = (T02 / "publish-measured-evidence.py").read_text(encoding="utf-8")
        self.assertIn("continue-on-error: true", workflow)
        self.assertIn('if candidate_outcome != "success":', workflow)
        self.assertIn('candidate_outcome: (if $candidate_outcome == "success" then "passed" else "failed_non_capacity" end)', workflow)
        self.assertIn("Clean disposable T02 resources after rehearsal attempt", workflow)
        cleanup = workflow.split("      - name: Clean disposable T02 resources after rehearsal attempt", 1)[1].split("      - name:", 1)[0]
        self.assertIn("if: always()", cleanup)
        self.assertIn("gh release list --limit 100 --json tagName", workflow)
        self.assertNotIn("--json tagName,url,name", workflow)
        self.assertIn("gh release download", workflow)
        self.assertIn("verify_release_readback", workflow)
        self.assertIn('.status == "verified"', workflow)
        self.assertIn("FAILURE_ASSERTION_FILES", publisher)
        self.assertIn('for suffix in FAILURE_ASSERTION_FILES:', publisher)


    def test_release_publishers_have_isolated_overridable_prefixes(self):
        preflight = (T02 / "publish-preflight-evidence.py").read_text(encoding="utf-8")
        measured = (T02 / "publish-measured-evidence.py").read_text(encoding="utf-8")
        self.assertIn('T02_PREFLIGHT_RELEASE_TAG_PREFIX', preflight)
        self.assertIn('T02_MEASURED_RELEASE_TAG_PREFIX', measured)
        self.assertIn("Release tag prefix", preflight)
        self.assertIn("Release tag prefix", measured)

    def test_ci_rehearsal_is_never_marked_as_controlled_capacity_evidence(self):
        runner = (T02 / "run-t02-external.sh").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("T02_CI_REHEARSAL") == "1"', runner)
        self.assertIn('"ci_rehearsal_non_capacity"', runner)
        self.assertIn('manifest["capacity_evidence_authorized"]=False', runner)
        self.assertIn('manifest["selection_authorized"]=False', runner)
        self.assertIn('manifest["runtime_selection_authorized"]=False', runner)
        self.assertIn('"measurement_class":("ci_rehearsal_non_capacity" if ci_rehearsal', runner)
        self.assertIn('"runtime_selection_authorized":False', runner)

    def test_full_ci_rehearsal_records_p99_without_applying_controlled_host_gate(self):
        external = (T02 / "run-t02-external.sh").read_text(encoding="utf-8")
        runner = (T02 / "runner.py").read_text(encoding="utf-8")
        self.assertIn('if not ci_rehearsal and manifest.get("latency_ms",{}).get("p99",1e9)>100:', external)
        evidence_block = external[external.index('python3 - "$EVIDENCE_DIR"'):]
        self.assertLess(evidence_block.index('ci_rehearsal=os.environ.get("T02_CI_REHEARSAL")=="1"'), evidence_block.index('if not ci_rehearsal and manifest.get("latency_ms",{}).get("p99",1e9)>100:'))
        self.assertIn('--env T02_CI_REHEARSAL', external)
        self.assertIn('--env GITHUB_ACTIONS', external)
        self.assertIn('--env GITHUB_WORKFLOW', external)
        self.assertIn('CI_REHEARSAL_FLAG="--ci-rehearsal"', external)
        self.assertIn('${CI_REHEARSAL_FLAG:+$CI_REHEARSAL_FLAG}', external)
        self.assertIn('ci_rehearsal_non_capacity', runner)
        self.assertIn('p99_gate_failures(latency_ms, non_capacity_rehearsal=non_capacity_rehearsal)', runner)

    def test_host_preflight_pins_the_current_image_and_verifies_lock_and_sbom(self):
        preflight = (T02 / "run-t02-local-preflight.sh").read_text(encoding="utf-8")
        self.assertIn('SOURCE_SHA=""', preflight)
        self.assertIn('LOCK_SHA256=""', preflight)
        self.assertIn('releases?per_page=100', preflight)
        self.assertIn('t02-image-lock.json.sha256', preflight)
        self.assertIn('LOCK_SHA_URL=', preflight)
        self.assertIn('required={"t02-image-lock.json","t02-image-lock.json.sha256","t02-sbom.spdx.json"}', preflight)
        self.assertIn('no published immutable T02 image Release is available for source SHA', preflight)
        self.assertIn('T02_EXPECTED_SOURCE_SHA is required', preflight)
        self.assertIn('target_commitish', preflight)
        self.assertNotIn('SOURCE_SHA="cb899f3e1ceb6371141cedfa6b5848c1af62fb04"', preflight)
        self.assertNotIn('LOCK_SHA256="14fe76130b6e8fb06f36756ce1927bec743f7c97290e5c6c84501c6e4e5de648"', preflight)
        self.assertIn('get("sbom_sha256"', preflight)
        self.assertIn('github_curl -fsSL', preflight)
        self.assertIn('chmod 600 "$GITHUB_CURL_CONFIG"', preflight)
        self.assertIn('sha256sum -c', preflight)
        self.assertIn('MIN_HOST_CPUS=8', preflight)
        self.assertIn('MIN_HOST_CPUS=4', preflight)
        self.assertIn('T02_CI_REHEARSAL', preflight)

    def test_host_probe_keeps_dedicated_host_floor_outside_ci_rehearsal(self):
        probe = (T02 / "probe-t02-host.sh").read_text(encoding="utf-8")
        self.assertIn('MIN_HOST_CPUS=8', probe)
        self.assertIn('MIN_HOST_CPUS=4', probe)
        self.assertIn('T02_CI_REHEARSAL', probe)


    def test_gateway_precreated_release_tags_are_supported_and_bound_to_source(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        preflight = (T02 / "publish-preflight-evidence.py").read_text(encoding="utf-8")
        measured = (T02 / "publish-measured-evidence.py").read_text(encoding="utf-8")
        self.assertIn("preflight_release_tag:", workflow)
        self.assertIn("measured_release_tag:", workflow)
        self.assertIn("T02_PREFLIGHT_RELEASE_TAG:", workflow)
        self.assertIn("T02_MEASURED_RELEASE_TAG:", workflow)
        self.assertIn("Verify Gateway-precreated evidence tags before host execution", workflow)
        self.assertIn("Verify Gateway-precreated evidence Releases", workflow)
        self.assertIn('T02_REQUIRE_GATEWAY_PRECREATED: "1"', workflow)
        self.assertIn("t02-gateway-precreated:v1", workflow)
        self.assertIn("T02_REQUIRE_GATEWAY_PRECREATED", preflight)
        self.assertIn("T02_REQUIRE_GATEWAY_PRECREATED", measured)
        self.assertIn("Gateway-precreated T02 preflight Release", preflight)
        self.assertIn("Gateway-precreated T02 measured Release", measured)
        self.assertIn("GATEWAY_CLAIM_REQUIRED:v1", measured)
        self.assertIn("github.event.workflow_run.id", workflow)
        self.assertIn("github.event.workflow_run.run_attempt", workflow)
        self.assertIn("env.T02_PREFLIGHT_RELEASE_TAG", workflow)
        self.assertIn('resolve_release_tag(\n        "T02_PREFLIGHT_RELEASE_TAG"', preflight)
        self.assertIn('resolve_release_tag(\n        "T02_MEASURED_RELEASE_TAG"', measured)


    def test_host_launcher_release_requires_gateway_dispatch_and_exact_main_actor(self):
        workflow = (ROOT / ".github/workflows/t02-host-launcher.yml").read_text(encoding="utf-8")
        self.assertIn("run-name: T02 standalone controlled-host launcher ${{ inputs.gateway_request_id || github.run_id }} ${{ inputs.source_sha || github.sha }}", workflow)
        self.assertIn("source_sha:", workflow)
        self.assertIn("image_run_id:", workflow)
        self.assertIn("image_run_attempt:", workflow)
        self.assertIn("inputs.source_sha || github.sha", workflow)
        self.assertIn("Verify exact successful image workflow run", workflow)
        self.assertIn("actions/workflows/t02-image.yml", workflow)
        self.assertIn('".github/workflows/t02-image.yml"', workflow)
        self.assertIn("actions: read", workflow)
        self.assertIn("git merge-base --is-ancestor", workflow)
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn(".workflow_id == $workflow_id", workflow)
        self.assertIn(".path == \".github/workflows/t02-image.yml\"", workflow)
        self.assertIn(".head_sha == $sha", workflow)
        self.assertIn(".run_attempt == $attempt", workflow)
        self.assertIn(".status == \"completed\"", workflow)
        self.assertIn(".conclusion == \"success\"", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        for field in ("gateway_request_id:", "gateway_source_issue_number:", "gateway_actor_id:", "gateway_actor_login:"):
            self.assertIn(field, workflow)
        self.assertIn("github.event_name == 'push'", workflow)
        self.assertIn("github.event_name == 'workflow_dispatch'", workflow)
        self.assertIn("github.actor == 'mojtaba-repository-automation[bot]'", workflow)
        self.assertIn("inputs.gateway_source_issue_number > 0", workflow)
        self.assertIn("inputs.gateway_actor_id == '6056661'", workflow)
        self.assertIn("inputs.gateway_actor_login == 'mojtaba-arvin'", workflow)
        self.assertIn("ref: ${{ inputs.source_sha || github.sha }}", workflow)
        self.assertIn("SOURCE_SHA: ${{ inputs.source_sha || github.sha }}", workflow)
        self.assertIn("inputs.image_run_id > 0", workflow)
        self.assertIn("inputs.image_run_attempt > 0", workflow)
        self.assertIn('tag="t02-host-launcher-$SOURCE_SHA"', workflow)
        self.assertIn('archive="$RUNNER_TEMP/t02-host-launcher-$SOURCE_SHA.tar.gz"', workflow)


if __name__ == "__main__":
    unittest.main(verbosity=2)
