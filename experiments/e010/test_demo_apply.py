from __future__ import annotations

import copy
import os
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
from demo_apply import APPLY_CAPABILITY, NEW_OPERATION, SandboxApplyCoordinator
from security_model import Grant, RequestContext
from interface import digest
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

    def _authorized_context(self, proposal, request_id):
        return {
            "request_id": request_id,
            "sandbox_apply_authorization": {
                "authority": "agent-native.e005.interface",
                "decision": "allow",
                "change_set_id": digest(proposal),
                "service_id": proposal["service_id"],
                "base_revision": proposal["base_revision"],
                "candidate_revision": digest(proposal["ir"]),
                "validated": True,
                "planned": True,
                "will_mutate": True,
                "will_deploy": False,
                "human_approval_required": False,
                "effects": sorted({
                    effect
                    for operation in proposal["ir"]["operations"]
                    for effect in operation["effects"]
                }),
            },
        }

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
            events = coordinator.audit_sink.list_events()
            self.assertTrue(any(event["operation"] == "service.apply" for event in events))
            self.assertTrue(any(
                event["operation"] == "get_item_by_normalized_name" and event["decision"] == "allow"
                for event in events
            ))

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

    def test_direct_apply_without_gateway_authorization_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            proposal = self._proposal(coordinator)
            with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_required"):
                coordinator.apply(proposal, {"request_id": "unauthorized-direct"})
            self.assertIsNone(coordinator.applied_revision)
            self.assertFalse(any(
                event["operation"] == "service.apply"
                for event in coordinator.audit_sink.list_events()
            ))

    def test_apply_rejects_mismatched_authorization_binding(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            proposal = self._proposal(coordinator)
            for field in ("change_set_id", "base_revision", "candidate_revision"):
                with self.subTest(field=field):
                    context = self._authorized_context(
                        proposal, f"mismatched-authorization-{field}"
                    )
                    context["sandbox_apply_authorization"][field] = "0" * 64
                    with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_required"):
                        coordinator.apply(proposal, context)
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_apply_requires_explicit_sandbox_capability_grant(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            proposal = self._proposal(coordinator)
            coordinator.identity = RequestContext(
                principal_id="demo-agent",
                tenant_id="demo-tenant",
                now=coordinator.now,
                grants=(Grant(
                    principal_id="demo-agent",
                    tenant_id="demo-tenant",
                    capability="items.read",
                ),),
            )
            with self.assertRaisesRegex(ValueError, "sandbox_apply_authorization_denied"):
                coordinator.apply(proposal, self._authorized_context(proposal, "missing-grant"))
            self.assertEqual(coordinator.audit_sink.list_events(), [])

    def test_restart_recovers_audited_revision_without_duplicate_apply(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            first = SandboxApplyCoordinator(root)
            proposal = self._proposal(first)
            first_result = first.apply(proposal, self._authorized_context(proposal, "restart-recovery"))
            self.assertTrue(first_result["applied"])
            self.assertEqual(len([
                event for event in first.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]), 1)

            recovered = SandboxApplyCoordinator(root)
            self.assertEqual(recovered.applied_revision, digest(proposal["ir"]))
            self.assertTrue(recovered._applied_result["recovered"])
            runtime_result = recovered.runtime.dispatch(
                "GET",
                "/items/by-normalized-name/BLUE-LAMP",
                {},
                recovered.identity,
                request_id="recovered-runtime-smoke",
            )
            self.assertEqual(runtime_result.status_code, 200)
            gateway = AgentNativeGateway("upfront", apply_callback=recovered.apply)
            inspected = self._call(
                gateway, "service.inspect", {"service_id": "catalog"}, "recovery-inspect"
            )
            for operation in inspected["result"]["operations"]:
                self._call(
                    gateway, "service.inspect",
                    {"service_id": "catalog", "operation": operation["name"]},
                    f"recovery-inspect-{operation['name']}",
                )
            proposal_response = self._call(gateway, "service.propose", {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": proposal["ir"],
            }, "recovery-propose")
            change_set_id = proposal_response["result"]["change_set_id"]
            self._call(
                gateway, "service.validate", {"change_set_id": change_set_id},
                "recovery-validate",
            )
            self._call(
                gateway, "service.plan", {"change_set_id": change_set_id},
                "recovery-plan",
            )
            replay = self._call(
                gateway, "service.apply", {"change_set_id": change_set_id},
                "recovery-replay",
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
            proposal = self._proposal(first)
            first.apply(proposal, self._authorized_context(proposal, "recovery-smoke-failure"))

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

            self.assertEqual(len([
                event for event in first.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]), 1)

    def test_restart_rejects_ambiguous_legacy_apply_audit(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            root = Path(temporary) / "sandbox"
            coordinator = SandboxApplyCoordinator(root)
            coordinator.audit_sink({
                "principal_id": "demo-agent",
                "tenant_id": "demo-tenant",
                "operation": "service.apply",
                "resource": "catalog",
                "requested_effects": [APPLY_CAPABILITY],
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
            os.chmod(root, 0o755)
            with self.assertRaisesRegex(ValueError, "sandbox_root_permissions_must_be_private"):
                SandboxApplyCoordinator(root)

    def test_concurrent_same_revision_publishes_once(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
            proposal = self._proposal(coordinator)
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(
                    lambda index: coordinator.apply(
                        proposal, self._authorized_context(proposal, f"parallel-{index}")
                    ),
                    range(8),
                ))
            self.assertEqual(sum(not result.get("replayed", False) for result in results), 1)
            self.assertEqual(sum(result.get("replayed", False) for result in results), 7)
            apply_events = [
                event for event in coordinator.audit_sink.list_events()
                if event["operation"] == "service.apply"
            ]
            self.assertEqual(len(apply_events), 1)
            self.assertEqual(coordinator.applied_revision, digest(proposal["ir"]))

    def test_failed_candidate_smoke_keeps_previous_runtime_and_revision(self):
        with tempfile.TemporaryDirectory(prefix="agent-native-e010-") as temporary:
            coordinator = SandboxApplyCoordinator(Path(temporary) / "sandbox")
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
            proposal = self._proposal(coordinator)
            with self.assertRaisesRegex(ValueError, "sandbox_runtime_smoke_test_failed"):
                coordinator.apply(proposal, self._authorized_context(proposal, "failed-candidate"))
            self.assertIs(coordinator.runtime, previous_runtime)
            self.assertIsNone(coordinator.applied_revision)
            self.assertFalse(any(
                event["operation"] == "service.apply"
                for event in coordinator.audit_sink.list_events()
            ))


if __name__ == "__main__":
    unittest.main()
