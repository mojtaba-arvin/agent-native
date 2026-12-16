from __future__ import annotations

import copy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments" / "e009"))
sys.path.insert(0, str(ROOT / "experiments" / "e005"))
sys.path.insert(0, str(ROOT / "experiments" / "e004"))
sys.path.insert(0, str(ROOT / "experiments" / "e010"))

from agent_gateway import AgentNativeGateway
from demo_apply import NEW_OPERATION, SandboxApplyCoordinator
from interface import ApplyAuthorization, digest
from local_agent import AgentRunError, verify_candidate


class SandboxApplyEndToEndTests(unittest.TestCase):
    def _call(self, gateway, tool, arguments, request_id):
        return gateway.handle_message({
            "type": "tool_call",
            "request_id": request_id,
            "tool": tool,
            "arguments": arguments,
        })["response"]

    def _proposal(self, coordinator):
        ir = copy.deepcopy(coordinator.initial_ir)
        ir["operations"].append(copy.deepcopy(NEW_OPERATION))
        return {
            "service_id": "catalog",
            "base_revision": digest(coordinator.initial_ir),
            "ir": ir,
        }

    def _ready_gateway(self, coordinator):
        gateway = AgentNativeGateway("upfront", apply_callback=coordinator.apply)
        inspected = self._call(gateway, "service.inspect", {"service_id": "catalog"}, "ready-inspect")
        for operation in inspected["result"]["operations"]:
            self._call(
                gateway, "service.inspect",
                {"service_id": "catalog", "operation": operation["name"]},
                f"ready-inspect-{operation['name']}",
            )
        proposal = self._proposal(coordinator)
        proposed = self._call(gateway, "service.propose", proposal, "ready-propose")
        self.assertTrue(proposed["ok"])
        change_set_id = proposed["result"]["change_set_id"]
        validation = self._call(
            gateway, "service.validate", {"change_set_id": change_set_id}, "ready-validate"
        )
        self.assertTrue(validation["ok"])
        plan = self._call(gateway, "service.plan", {"change_set_id": change_set_id}, "ready-plan")
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["result"]["will_mutate"])
        return gateway, change_set_id

    def test_inspect_propose_validate_plan_apply_publishes_runtime_and_audit(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway = AgentNativeGateway("upfront", apply_callback=coordinator.apply)
            self.assertTrue(any(
                item.get("name") == "service.apply" and item.get("mode") == "sandbox_only"
                for item in gateway.surface["tools"]
            ))

            inspected = self._call(gateway, "service.inspect", {"service_id": "catalog"}, "inspect-service")
            self.assertTrue(inspected["ok"])
            for operation in inspected["result"]["operations"]:
                result = self._call(
                    gateway, "service.inspect",
                    {"service_id": "catalog", "operation": operation["name"]},
                    f"inspect-{operation['name']}",
                )
                self.assertTrue(result["ok"])

            proposal_ir = copy.deepcopy(coordinator.initial_ir)
            proposal_ir["operations"].append(copy.deepcopy(NEW_OPERATION))
            proposal = self._call(gateway, "service.propose", {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": proposal_ir,
            }, "propose-new-operation")
            self.assertTrue(proposal["ok"])
            change_set_id = proposal["result"]["change_set_id"]

            validation = self._call(gateway, "service.validate", {"change_set_id": change_set_id}, "validate-change")
            self.assertTrue(validation["ok"])
            self.assertTrue(validation["result"]["valid"])

            plan = self._call(gateway, "service.plan", {"change_set_id": change_set_id}, "plan-change")
            self.assertTrue(plan["ok"])
            self.assertTrue(plan["result"]["valid"])
            self.assertTrue(plan["result"]["will_mutate"])
            self.assertFalse(plan["result"]["will_deploy"])
            self.assertTrue(plan["result"]["sandbox_only"])

            applied = self._call(gateway, "service.apply", {"change_set_id": change_set_id}, "apply-change")
            self.assertTrue(applied["ok"])
            self.assertTrue(applied["result"]["applied"])
            self.assertTrue(applied["result"]["sandbox_only"])
            self.assertEqual(applied["result"]["runtime_smoke_test"]["status_code"], 200)
            self.assertEqual(applied["result"]["runtime_smoke_test"]["body"]["data"]["name"], "blue-lamp")
            self.assertEqual(coordinator.applied_revision, gateway.interface.revision("catalog"))
            inspected_result = inspected["result"]
            inspected_operations = {
                item["name"]: copy.deepcopy(item)
                for item in coordinator.initial_ir["operations"]
            }
            candidate = {
                "schema_version": 1,
                "task_id": "e010-sandbox-apply-lifecycle",
                "service_id": "catalog",
                "base_revision": inspected_result["revision"],
                "change_set_id": change_set_id,
                "ir": proposal_ir,
            }
            verification = verify_candidate(
                candidate,
                inspected=inspected_result,
                inspected_operations=inspected_operations,
                successful_proposal={
                    "arguments": {"base_revision": inspected_result["revision"], "ir": proposal_ir},
                    "result": proposal["result"],
                },
                validation_result=validation,
                plan_result=plan,
                tool_sequence=(
                    ["service.inspect"]
                    + ["service.inspect"] * len(inspected_result["operations"])
                    + ["service.propose", "service.validate", "service.plan", "service.apply"]
                ),
                validation_change_set_id=change_set_id,
                plan_change_set_id=change_set_id,
                expected_task_id="e010-sandbox-apply-lifecycle",
                allow_sandbox_apply=True,
                apply_result=applied,
            )
            self.assertEqual(verification["plan"], "valid_sandbox_apply_no_deployment")
            self.assertTrue(verification["applied"])

            mismatched_apply = copy.deepcopy(applied)
            mismatched_apply["result"]["change_set_id"] = "f" * 64
            with self.assertRaisesRegex(AgentRunError, "sandbox_apply_change_set_mismatch"):
                verify_candidate(
                    candidate,
                    inspected=inspected_result,
                    inspected_operations=inspected_operations,
                    successful_proposal={
                        "arguments": {"base_revision": inspected_result["revision"], "ir": proposal_ir},
                        "result": proposal["result"],
                    },
                    validation_result=validation,
                    plan_result=plan,
                    tool_sequence=(
                        ["service.inspect"]
                        + ["service.inspect"] * len(inspected_result["operations"])
                        + ["service.propose", "service.validate", "service.plan", "service.apply"]
                    ),
                    validation_change_set_id=change_set_id,
                    plan_change_set_id=change_set_id,
                    expected_task_id="e010-sandbox-apply-lifecycle",
                    allow_sandbox_apply=True,
                    apply_result=mismatched_apply,
                )
            route_smoke = coordinator.runtime.dispatch(
                "GET",
                "/items/by-normalized-name/BLUE-LAMP",
                {},
                coordinator.identity,
                request_id="post-apply-route-smoke",
            )
            self.assertEqual(route_smoke.status_code, 200)
            events = coordinator.audit_sink.list_events()
            apply_index = next(i for i, event in enumerate(events) if event["operation"] == "service.apply")
            route_index = next(i for i, event in enumerate(events) if event["operation"] == "get_item_by_normalized_name")
            # Candidate smoke uses audit_sink=False; no durable runtime event precedes apply.
            self.assertEqual(apply_index, 0, "service.apply must be the first durable runtime event")
            self.assertLess(apply_index, route_index)
            self.assertEqual(events[apply_index]["decision"], "allow")

            replay = self._call(gateway, "service.apply", {"change_set_id": change_set_id}, "apply-replay")
            self.assertTrue(replay["ok"])
            self.assertTrue(replay["result"]["replayed"])
            self.assertEqual(len([event for event in coordinator.audit_sink.list_events()
                                  if event["operation"] == "service.apply"]), 1)

    def test_sandbox_apply_rejects_modified_baseline_contract(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            mutations = {
                "service": lambda ir: ir["service"].update({"name": "Tampered"}),
                "types": lambda ir: ir["types"].append({"name": "Unexpected", "fields": []}),
                "existing_operation": lambda ir: ir["operations"][0].update({"path": "/tampered"}),
            }
            for label, mutate in mutations.items():
                with self.subTest(contract_component=label):
                    ir = copy.deepcopy(coordinator.initial_ir)
                    ir["operations"].append(copy.deepcopy(NEW_OPERATION))
                    mutate(ir)
                    proposal = {
                        "service_id": "catalog",
                        "base_revision": digest(coordinator.initial_ir),
                        "ir": ir,
                    }
                    with self.assertRaisesRegex(ValueError, "sandbox_apply_contract_not_preserved"):
                        coordinator.apply(proposal, {"request_id": f"tampered-{label}"})
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_apply_without_validation_and_plan_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway = AgentNativeGateway("upfront", apply_callback=coordinator.apply)
            inspected = self._call(gateway, "service.inspect", {"service_id": "catalog"}, "inspect-service")
            for operation in inspected["result"]["operations"]:
                self._call(gateway, "service.inspect",
                    {"service_id": "catalog", "operation": operation["name"]},
                    f"inspect-{operation['name']}")
            proposal = self._call(gateway, "service.propose", {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": self._proposal(coordinator)["ir"],
            }, "propose-change")
            result = self._call(gateway, "service.apply", {
                "change_set_id": proposal["result"]["change_set_id"],
            }, "apply-too-early")
            self.assertFalse(result["ok"])
            self.assertEqual(result["diagnostics"][0]["code"], "APPLY_REQUIRES_VALIDATED_PLAN")
            self.assertIsNone(coordinator.applied_revision)

    def test_concurrent_same_revision_publishes_once(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway, change_set_id = self._ready_gateway(coordinator)
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(
                    lambda index: self._call(
                        gateway, "service.apply",
                        {"change_set_id": change_set_id},
                        f"parallel-{index}",
                    ),
                    range(8),
                ))
            self.assertTrue(all(result["ok"] for result in results))
            apply_events = [
                event for event in coordinator.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]
            self.assertEqual(len(apply_events), 1)
            self.assertEqual(coordinator.applied_revision, digest(self._proposal(coordinator)["ir"]))

    def test_coordinator_rejects_apply_without_trusted_authorization(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_required"):
                coordinator.apply(self._proposal(coordinator), {"request_id": "forged-direct-call"})
            with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_required"):
                coordinator.apply(
                    self._proposal(coordinator),
                    {"request_id": "forged-context", "_apply_authorization": {"decision": "allow"}},
                )
            self.assertIsNone(coordinator.applied_revision)
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_coordinator_rejects_authorization_for_another_change_set(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            proposal = self._proposal(coordinator)
            authorization = ApplyAuthorization(
                service_id="catalog",
                change_set_id="0" * 64,
                base_revision=digest(coordinator.initial_ir),
                proposal_digest=digest(proposal),
                validation_evidence_digest="a" * 64,
                plan_evidence_digest="b" * 64,
            )
            with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_mismatch"):
                coordinator.apply(
                    proposal,
                    {
                        "request_id": "wrong-change-set",
                        "_apply_authorization": authorization,
                        "principal_id": "forged-admin",
                        "tenant_id": "forged-tenant",
                        "grants": ["service.apply"],
                    },
                )
            self.assertIsNone(coordinator.applied_revision)
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_stale_proposal_evidence_is_rejected_at_apply(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway, change_set_id = self._ready_gateway(coordinator)
            gateway.interface.proposals[change_set_id]["ir"]["service"]["name"] = "Tampered"
            response = self._call(
                gateway, "service.apply",
                {"change_set_id": change_set_id},
                "apply-stale-evidence",
            )
            self.assertFalse(response["ok"])
            self.assertEqual(response["diagnostics"][0]["code"], "CHANGE_SET_ID_MISMATCH")
            self.assertIsNone(coordinator.applied_revision)
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_apply_audit_failure_keeps_previous_runtime_and_revision(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway, change_set_id = self._ready_gateway(coordinator)
            previous_runtime = coordinator.runtime

            audit_sink = coordinator.audit_sink

            def fail_audit(_event):
                raise OSError("injected audit failure")

            coordinator.audit_sink = fail_audit
            response = self._call(
                gateway, "service.apply",
                {"change_set_id": change_set_id},
                "apply-audit-failure",
            )
            self.assertFalse(response["ok"])
            self.assertEqual(response["diagnostics"][0]["code"], "APPLY_FAILED")
            self.assertIs(coordinator.runtime, previous_runtime)
            self.assertIsNone(coordinator.applied_revision)
            self.assertEqual(audit_sink.list_events(), [])

    def test_failed_candidate_smoke_keeps_previous_runtime_and_revision(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            gateway, change_set_id = self._ready_gateway(coordinator)
            previous_runtime = coordinator.runtime

            class FailedRuntime:
                def dispatch(self, *args, **kwargs):
                    return type("Response", (), {"status_code": 503, "body": {}})()

            original_build = coordinator._build_runtime

            def injected_build(ir, *, audit_sink=None):
                if audit_sink is False:
                    return FailedRuntime()
                return original_build(ir, audit_sink=audit_sink)

            coordinator._build_runtime = injected_build
            response = self._call(
                gateway, "service.apply",
                {"change_set_id": change_set_id},
                "failed-candidate",
            )
            self.assertFalse(response["ok"])
            self.assertEqual(response["diagnostics"][0]["code"], "APPLY_FAILED")
            self.assertIs(coordinator.runtime, previous_runtime)
            self.assertIsNone(coordinator.applied_revision)
            self.assertFalse(any(
                event["operation"] == "service.apply"
                for event in coordinator.audit_sink.list_events()
            ))


    def test_restart_recovers_only_allowlisted_revision_without_duplicate_audit(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            first = SandboxApplyCoordinator(root)
            gateway, change_set_id = self._ready_gateway(first)
            applied = self._call(
                gateway, "service.apply", {"change_set_id": change_set_id}, "apply-before-restart"
            )
            self.assertTrue(applied["ok"])
            revision = first.applied_revision
            self.assertEqual(len([
                event for event in first.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]), 1)

            recovered = SandboxApplyCoordinator(root)
            self.assertEqual(recovered.applied_revision, revision)
            self.assertTrue(recovered._applied_result["recovered"])
            runtime_result = recovered.runtime.dispatch(
                "GET",
                "/items/by-normalized-name/BLUE-LAMP",
                {},
                recovered.identity,
                request_id="recovered-runtime-smoke",
            )
            self.assertEqual(runtime_result.status_code, 200)

            replay_gateway, replay_change_set_id = self._ready_gateway(recovered)
            self.assertEqual(replay_change_set_id, change_set_id)
            # The E-005 Gateway has no persisted applied-change-set state; only the
            # separate E-010 coordinator can recover this one allowlisted revision.
            self.assertEqual(replay_gateway.interface.applied_change_sets, {})
            replay = self._call(
                replay_gateway, "service.apply",
                {"change_set_id": replay_change_set_id}, "recovered-replay",
            )
            self.assertTrue(replay["ok"])
            self.assertTrue(replay["result"]["replayed"])
            self.assertTrue(replay["result"]["recovered"])
            self.assertEqual(len([
                event for event in recovered.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]), 1)

    def test_restart_recovery_smoke_failure_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            first = SandboxApplyCoordinator(root)
            gateway, change_set_id = self._ready_gateway(first)
            applied = self._call(
                gateway, "service.apply", {"change_set_id": change_set_id}, "recovery-smoke-failure"
            )
            self.assertTrue(applied["ok"])

            class FailedRuntime:
                def dispatch(self, *args, **kwargs):
                    return type("Response", (), {"status_code": 503, "body": {}})()

            original_build = SandboxApplyCoordinator._build_runtime

            def failed_recovery_build(instance, ir, *, audit_sink=None):
                if audit_sink is False:
                    return FailedRuntime()
                return original_build(instance, ir, audit_sink=audit_sink)

            SandboxApplyCoordinator._build_runtime = failed_recovery_build
            try:
                with self.assertRaisesRegex(ValueError, "sandbox_apply_recovery_smoke_failed"):
                    SandboxApplyCoordinator(root)
            finally:
                SandboxApplyCoordinator._build_runtime = original_build

    def test_restart_rejects_legacy_or_unbound_apply_audit(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            coordinator = SandboxApplyCoordinator(root)
            coordinator.audit_sink({
                "principal_id": "demo-agent",
                "tenant_id": "demo-tenant",
                "operation": "service.apply",
                "resource": "catalog",
                "requested_effects": ["service.apply"],
                "decision": "allow",
                "reason_code": "ISOLATED_SANDBOX_APPLY",
                "request_id": "legacy-unbound-apply",
                "timestamp": coordinator.now,
            })
            with self.assertRaisesRegex(ValueError, "sandbox_apply_recovery_ambiguous"):
                SandboxApplyCoordinator(root)

    def test_rejects_symlink_sandbox_root(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            target = Path(temporary) / "target"
            target.mkdir(mode=0o700)
            link = Path(temporary) / "sandbox-link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "sandbox_root_must_not_be_symlink"):
                SandboxApplyCoordinator(link)

    def test_rejects_group_or_world_accessible_sandbox_root(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "permissive"
            root.mkdir(mode=0o700)
            import os
            os.chmod(root, 0o755)
            with self.assertRaisesRegex(ValueError, "sandbox_root_permissions_must_be_private"):
                SandboxApplyCoordinator(root)



    def test_lost_apply_ack_keeps_gateway_state_in_memory_only(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            coordinator = SandboxApplyCoordinator(root)
            gateway, change_set_id = self._ready_gateway(coordinator)
            original_apply = coordinator.apply

            def commit_then_lose_ack(proposal, context):
                original_apply(proposal, context)
                raise RuntimeError("simulated_lost_apply_ack")

            gateway.interface.apply_callback = commit_then_lose_ack
            lost_ack = self._call(
                gateway, "service.apply",
                {"change_set_id": change_set_id}, "apply-lost-ack",
            )
            self.assertFalse(lost_ack["ok"])
            self.assertEqual(gateway.interface.applied_change_sets, {})
            self.assertEqual(gateway.interface.services["catalog"], coordinator.initial_ir)

            revision = coordinator.applied_revision
            self.assertIsNotNone(revision)
            self.assertEqual(len([
                event for event in coordinator.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]), 1)

            recovered = SandboxApplyCoordinator(root)
            self.assertEqual(recovered.applied_revision, revision)
            replay_gateway, replay_change_set_id = self._ready_gateway(recovered)
            self.assertEqual(replay_change_set_id, change_set_id)
            # E-005's in-memory adapter does not persist its own apply receipt.
            # Only the separate E-010 coordinator recovers the allowlisted revision.
            self.assertEqual(replay_gateway.interface.applied_change_sets, {})


if __name__ == "__main__":
    unittest.main()
