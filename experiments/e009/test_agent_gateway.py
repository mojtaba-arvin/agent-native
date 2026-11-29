from __future__ import annotations

import json
import copy
import subprocess
import sys
import unittest
from pathlib import Path

from unittest.mock import patch

from agent_gateway import AgentGatewayError, AgentNativeGateway
from local_agent import prevalidate_catalog_operation
from kernel import load_service_ir
from surface import assert_fair_pair, build_surface


PILOT_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SOURCE = (Path(__file__).parent / "catalog.an").read_text(encoding="utf-8")


class AgentGatewayTests(unittest.TestCase):
    def setUp(self):
        self.progressive = AgentNativeGateway("progressive")
        self.upfront = AgentNativeGateway("upfront")

    def call(self, gateway, request_id, tool, arguments):
        result = gateway.handle_message({
            "type": "tool_call",
            "request_id": request_id,
            "tool": tool,
            "arguments": arguments,
        })
        self.assertEqual(result["type"], "tool_result")
        self.assertEqual(result["request_id"], request_id)
        return result["response"]

    def test_both_agent_arms_use_same_dispatch_and_tool_identity(self):
        assert_fair_pair(
            build_surface("progressive"),
            build_surface("upfront"),
        )
        progressive = self.progressive.session_message()["surface"]
        upfront = self.upfront.session_message()["surface"]
        self.assertEqual(progressive["dispatch"], upfront["dispatch"])
        self.assertEqual(
            [(item["name"], item["summary"], item["mode"]) for item in progressive["tools"]],
            [(item["name"], item["summary"], item["mode"]) for item in upfront["tools"]],
        )

    def test_progressive_discovery_returns_named_operation_schema(self):
        progressive_names = {
            item["name"]: item for item in self.progressive.session_message()["surface"]["tools"]
        }
        upfront_names = {
            item["name"]: item for item in self.upfront.session_message()["surface"]["tools"]
        }
        self.assertNotIn("input_schema", progressive_names["service.propose"])
        self.assertIn("input_schema", upfront_names["service.propose"])

        described = self.call(
            self.progressive,
            "describe-propose-001",
            "interface.describe",
            {"name": "service.propose"},
        )
        self.assertTrue(described["ok"])
        self.assertIn("input_schema", described["result"])

    def test_agent_can_inspect_propose_validate_and_plan_live_service(self):
        inspected = self.call(
            self.progressive,
            "inspect-001",
            "service.inspect",
            {"service_id": "catalog"},
        )
        self.assertTrue(inspected["ok"])
        self.assertEqual(inspected["result"]["service"]["name"], "Catalog")
        base_revision = inspected["result"]["revision"]

        candidate_ir = load_service_ir(SOURCE)
        blocked = self.call(
            self.progressive,
            "propose-before-full-inspection",
            "service.propose",
            {
                "service_id": "catalog",
                "base_revision": base_revision,
                "ir": candidate_ir,
            },
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["diagnostics"][0]["code"], "INSPECTION_INCOMPLETE")
        self.assertEqual(
            blocked["next_actions"],
            [
                f"service.inspect with operation={name}"
                for name in sorted(item["name"] for item in candidate_ir["operations"])
            ],
        )
        for operation in candidate_ir["operations"]:
            inspected_operation = self.call(
                self.progressive,
                f"inspect-{operation['name']}",
                "service.inspect",
                {"service_id": "catalog", "operation": operation["name"]},
            )
            self.assertTrue(inspected_operation["ok"])

        candidate_ir["operations"].append({
            "name": "get_item_by_status",
            "method": "GET",
            "path": "/items/by-status/{name}",
            "input": [{"name": "name", "type": "String", "source": "path"}],
            "output": "Item",
            "errors": ["InvalidInput", "NotFound", "Unauthorized"],
            "validation": ["name.non_empty"],
            "effects": ["repository.read"],
            "capability": "items.read",
        })

        proposed = self.call(
            self.progressive,
            "propose-001",
            "service.propose",
            {
                "service_id": "catalog",
                "base_revision": base_revision,
                "ir": candidate_ir,
            },
        )
        self.assertTrue(proposed["ok"])
        change_set_id = proposed["result"]["change_set_id"]
        validated = self.call(
            self.progressive,
            "validate-001",
            "service.validate",
            {"change_set_id": change_set_id},
        )
        self.assertTrue(validated["ok"])
        self.assertTrue(validated["result"]["valid"])
        planned = self.call(
            self.progressive,
            "plan-001",
            "service.plan",
            {"change_set_id": change_set_id},
        )
        self.assertTrue(planned["ok"])
        self.assertTrue(planned["result"]["valid"])
        self.assertFalse(planned["result"]["will_mutate"])
        self.assertFalse(planned["result"]["will_deploy"])

        applied = self.call(
            self.progressive,
            "apply-001",
            "service.apply",
            {"change_set_id": change_set_id},
        )
        self.assertFalse(applied["ok"])
        self.assertEqual(applied["diagnostics"][0]["code"], "APPLY_DISABLED")

        current = self.call(
            self.progressive,
            "inspect-after-proposal",
            "service.inspect",
            {"service_id": "catalog"},
        )
        self.assertEqual(
            len(current["result"]["operations"]),
            len(load_service_ir(SOURCE)["operations"]),
        )

    def test_repeated_service_inspection_redirects_to_uninspected_operation_without_resetting_progress(self):
        first = self.call(
            self.upfront, "inspect-service", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(first["ok"])
        operation_names = [item["name"] for item in first["result"]["operations"]]
        expected_actions = [
            f"service.inspect with operation={name}" for name in operation_names
        ]
        self.assertEqual(first["next_actions"], expected_actions)

        repeated = self.call(
            self.upfront, "repeat-service-inspect", "service.inspect", {"service_id": "catalog"}
        )
        self.assertFalse(repeated["ok"])
        self.assertEqual(repeated["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")
        self.assertEqual(repeated["next_actions"], expected_actions)

        first_operation = self.call(
            self.upfront,
            "inspect-first-operation",
            "service.inspect",
            {"service_id": "catalog", "operation": operation_names[0]},
        )
        self.assertTrue(first_operation["ok"])
        repeated_again = self.call(
            self.upfront, "repeat-after-one-operation", "service.inspect", {"service_id": "catalog"}
        )
        self.assertFalse(repeated_again["ok"])
        self.assertEqual(
            repeated_again["next_actions"],
            [f"service.inspect with operation={name}" for name in operation_names[1:]],
        )
        repeated_without_progress = self.call(
            self.upfront, "repeat-without-progress", "service.inspect", {"service_id": "catalog"}
        )
        self.assertFalse(repeated_without_progress["ok"])
        self.assertEqual(
            repeated_without_progress["diagnostics"][0]["code"],
            "INSPECTION_PROGRESS_REPAIR_EXHAUSTED",
        )

        for name in operation_names[1:]:
            result = self.call(
                self.upfront,
                f"inspect-{name}",
                "service.inspect",
                {"service_id": "catalog", "operation": name},
            )
            self.assertTrue(result["ok"])

        complete = self.call(
            self.upfront, "repeat-after-complete-inspection", "service.inspect",
            {"service_id": "catalog"},
        )
        self.assertTrue(complete["ok"])
        self.assertEqual(
            complete["next_actions"],
            ["service.propose with the inspected base_revision and complete canonical IR snapshot"],
        )
        self.assertEqual(
            self.upfront._inspected_operations,
            set(operation_names),
        )

    def test_stale_revision_and_unknown_tools_are_rejected(self):
        inspected = self.call(
            self.progressive, "inspect-002", "service.inspect", {"service_id": "catalog"}
        )
        ir = load_service_ir(SOURCE)
        stale = self.call(
            self.progressive,
            "stale-proposal",
            "service.propose",
            {
                "service_id": "catalog",
                "base_revision": "0" * 64,
                "ir": ir,
            },
        )
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["diagnostics"][0]["code"], "STALE_BASE_REVISION")
        self.assertEqual(inspected["result"]["revision"], self.progressive.interface.revision("catalog"))

        unknown = self.call(
            self.progressive, "unknown-001", "shell.execute", {"command": "whoami"}
        )
        self.assertFalse(unknown["ok"])
        self.assertEqual(unknown["diagnostics"][0]["code"], "UNKNOWN_TOOL")

    def test_duplicate_keys_and_non_finite_json_are_rejected_at_process_boundary(self):
        duplicate = self.progressive.handle_line(
            b'{"type":"tool_call","request_id":"x","tool":"service.inspect","tool":"shell.execute","arguments":{}}\n'
        )
        duplicate_result = json.loads(duplicate)
        self.assertFalse(duplicate_result["response"]["ok"])
        self.assertEqual(duplicate_result["response"]["diagnostics"][0]["code"], "DUPLICATE_JSON_KEY")

        non_finite = self.progressive.handle_line(
            b'{"type":"tool_call","request_id":"x","tool":"service.inspect","arguments":{"service_id":NaN}}\n'
        )
        non_finite_result = json.loads(non_finite)
        self.assertFalse(non_finite_result["response"]["ok"])
        self.assertEqual(non_finite_result["response"]["diagnostics"][0]["code"], "NON_FINITE_JSON_NUMBER")

    def test_delta_mode_materializes_trusted_base_and_completes_safe_lifecycle(self):
        gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        surface_tools = {item["name"]: item for item in gateway.session_message()["surface"]["tools"]}
        self.assertIn("service.propose_delta", surface_tools)
        self.assertNotIn("service.propose", surface_tools)
        self.assertEqual(gateway.session_message()["surface"]["proposal_mode"], "delta")

        inspected = self.call(
            gateway, "delta-inspect", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(inspected["ok"])
        base_revision = inspected["result"]["revision"]
        self.assertIn("service.propose_delta", inspected["next_actions"][0])
        delta = {
            "service_id": "catalog",
            "base_revision": base_revision,
            "changes": [{
                "kind": "add_operation",
                "operation": {
                    "name": "get_item_by_normalized_name",
                    "method": "GET",
                    "path": "/items/by-normalized-name/{name}",
                    "input": [{"name": "name", "source": "path", "type": "String"}],
                    "output": "Item",
                    "errors": ["InvalidInput", "NotFound", "Unauthorized"],
                    "validation": ["name.non_empty"],
                    "effects": ["repository.read"],
                    "capability": "items.read",
                },
            }],
        }
        proposed = self.call(gateway, "delta-propose", "service.propose_delta", delta)
        self.assertTrue(proposed["ok"], proposed)
        change_set_id = proposed["result"]["change_set_id"]
        self.assertEqual(proposed["result"]["proposal_mode"], "delta")
        self.assertEqual(len(proposed["result"]["intent_digest"]), 64)
        stored = gateway.interface.proposals[change_set_id]
        self.assertEqual(stored["ir"]["operations"][:-1], load_service_ir(SOURCE)["operations"])
        self.assertEqual(stored["normalized_intent"]["service_id"], "catalog")
        self.assertEqual(stored["normalized_intent"]["base_revision"], base_revision)
        self.assertEqual(stored["normalized_intent"]["changes"][0]["kind"], "add_operation")
        self.assertEqual(stored["normalized_intent"]["changes"][0]["operation"], delta["changes"][0]["operation"])

        validated = self.call(
            gateway, "delta-validate", "service.validate", {"change_set_id": change_set_id}
        )
        self.assertTrue(validated["ok"])
        self.assertTrue(validated["result"]["valid"])
        planned = self.call(
            gateway, "delta-plan", "service.plan", {"change_set_id": change_set_id}
        )
        self.assertTrue(planned["ok"])
        self.assertTrue(planned["result"]["valid"])
        self.assertFalse(planned["result"]["will_mutate"])
        self.assertFalse(planned["result"]["will_deploy"])

    def test_progressive_delta_mode_discloses_schema_only_on_request(self):
        gateway = AgentNativeGateway("progressive", proposal_mode="delta")
        tools = {item["name"]: item for item in gateway.session_message()["surface"]["tools"]}
        self.assertNotIn("input_schema", tools["service.propose_delta"])
        described = self.call(
            gateway, "describe-delta", "interface.describe", {"name": "service.propose_delta"}
        )
        self.assertTrue(described["ok"])
        self.assertIn("input_schema", described["result"])
        self.assertEqual(described["result"]["input_schema"]["properties"]["changes"]["maxItems"], 1)

    def test_delta_mode_cannot_enable_even_sandbox_apply(self):
        with self.assertRaisesRegex(ValueError, "delta_mode_apply_disabled"):
            AgentNativeGateway("upfront", proposal_mode="delta", apply_callback=lambda *_: {})

    def test_delta_mode_rejects_snapshot_tool_and_default_mode_rejects_delta_tool(self):
        delta_gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        snapshot_gateway = AgentNativeGateway("upfront")
        self.assertEqual(
            self.call(delta_gateway, "no-snapshot", "service.propose", {})["diagnostics"][0]["code"],
            "UNKNOWN_TOOL",
        )
        self.assertEqual(
            self.call(snapshot_gateway, "no-delta", "service.propose_delta", {})["diagnostics"][0]["code"],
            "UNKNOWN_TOOL",
        )

    def test_delta_mode_rejects_stale_base_before_materialization(self):
        gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        inspected = self.call(gateway, "stale-inspect", "service.inspect", {"service_id": "catalog"})
        delta = {
            "service_id": "catalog",
            "base_revision": "0" * 64,
            "changes": [{"kind": "add_operation", "operation": {
                "name": "new_read", "method": "GET", "path": "/experimental/new-read/{id}",
                "input": [{"name": "id", "source": "path", "type": "String"}], "output": "Item", "errors": ["NotFound"],
                "validation": [], "effects": ["repository.read"], "capability": "items.read",
            }}],
        }
        response = self.call(gateway, "stale-delta", "service.propose_delta", delta)
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "STALE_BASE_REVISION")

    def test_delta_proposal_becomes_unusable_if_base_changes_before_validate(self):
        gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        inspected = self.call(gateway, "race-inspect", "service.inspect", {"service_id": "catalog"})
        delta = {
            "service_id": "catalog",
            "base_revision": inspected["result"]["revision"],
            "changes": [{
                "kind": "add_operation",
                "operation": {
                    "name": "get_item_by_normalized_name",
                    "method": "GET",
                    "path": "/items/by-normalized-name/{name}",
                    "input": [{"name": "name", "source": "path", "type": "String"}],
                    "output": "Item",
                    "errors": ["InvalidInput", "NotFound", "Unauthorized"],
                    "validation": ["name.non_empty"],
                    "effects": ["repository.read"],
                    "capability": "items.read",
                },
            }],
        }
        proposed = self.call(gateway, "race-propose", "service.propose_delta", delta)
        self.assertTrue(proposed["ok"], proposed)
        change_set_id = proposed["result"]["change_set_id"]
        gateway.interface.services["catalog"]["service"]["version"] = "2"
        stale = self.call(gateway, "race-validate", "service.validate", {"change_set_id": change_set_id})
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["diagnostics"][0]["code"], "STALE_BASE_REVISION")
        self.assertNotIn(change_set_id, gateway.interface.validated_change_sets)

    def test_delta_mode_rejects_untrusted_effects_and_capabilities(self):
        gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        inspected = self.call(gateway, "policy-inspect", "service.inspect", {"service_id": "catalog"})
        for field, value, expected in (
            ("effects", ["production.deploy"], "DELTA_UNTRUSTED_EFFECT"),
            ("capability", "admin.root", "DELTA_UNTRUSTED_CAPABILITY"),
        ):
            operation = {
                "name": "new_read", "method": "GET", "path": "/items/new",
                "input": [], "output": "Item", "errors": ["NotFound"],
                "validation": [], "effects": ["repository.read"], "capability": "items.read",
            }
            operation[field] = value
            delta = {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "changes": [{"kind": "add_operation", "operation": operation}],
            }
            response = self.call(gateway, "policy-" + field, "service.propose_delta", delta)
            self.assertFalse(response["ok"])
            self.assertEqual(response["diagnostics"][0]["code"], expected)

    def test_delta_mode_rejects_capability_resource_scope_escalation(self):
        gateway = AgentNativeGateway("upfront", proposal_mode="delta")
        inspected = self.call(
            gateway, "delta-scope-inspect", "service.inspect", {"service_id": "catalog"}
        )
        delta = self._readonly_delta(inspected["result"]["revision"])
        delta["changes"][0]["operation"]["path"] = "/admin/secrets/{name}"
        response = self.call(gateway, "delta-scope-escalation", "service.propose_delta", delta)
        self.assertFalse(response["ok"])
        self.assertEqual(
            response["diagnostics"][0]["code"], "DELTA_CAPABILITY_SCOPE_MISMATCH"
        )
        self.assertFalse(gateway.interface.proposals)

    def test_cli_process_emits_session_and_dispatches_live_tool_call(self):
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("agent_gateway.py")),
                "--arm",
                "progressive",
            ],
            cwd=REPOSITORY_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            session = json.loads(process.stdout.readline())
            self.assertEqual(session["type"], "session")
            self.assertEqual(session["surface"]["dispatch"]["name"], "agent.invoke")
            request = {
                "type": "tool_call",
                "request_id": "process-inspect-001",
                "tool": "service.inspect",
                "arguments": {"service_id": "catalog"},
            }
            process.stdin.write(json.dumps(request).encode("utf-8") + b"\n")
            process.stdin.flush()
            response = json.loads(process.stdout.readline())
            self.assertEqual(response["type"], "tool_result")
            self.assertTrue(response["response"]["ok"])
            self.assertEqual(response["response"]["result"]["service"]["name"], "Catalog")
        finally:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            process.wait(timeout=10)
            stderr = process.stderr.read().decode("utf-8", errors="replace")
            self.assertEqual(process.returncode, 0, stderr)
            for stream in (process.stdout, process.stderr):
                if stream and not stream.closed:
                    stream.close()



    def _inspect_complete_catalog(self, gateway, prefix="preserve"):
        inspected = self.call(
            gateway, f"{prefix}-service", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(inspected["ok"])
        for item in inspected["result"]["operations"]:
            response = self.call(
                gateway,
                f"{prefix}-{item['name']}",
                "service.inspect",
                {"service_id": "catalog", "operation": item["name"]},
            )
            self.assertTrue(response["ok"])
        return inspected["result"]

    def test_gateway_rejects_proposal_that_rewrites_an_existing_operation(self):
        inspected = self._inspect_complete_catalog(self.progressive, "rewrite")
        ir = load_service_ir(SOURCE)
        ir["operations"].append({
            "name": "get_item_by_status",
            "method": "GET",
            "path": "/items/by-status/{name}",
            "input": [{"name": "name", "type": "String", "source": "path"}],
            "output": "Item",
            "errors": ["InvalidInput", "NotFound", "Unauthorized"],
            "validation": ["name.non_empty"],
            "effects": ["repository.read"],
            "capability": "items.read",
        })
        existing = next(item for item in ir["operations"] if item["name"] == "cancel_job")
        existing["capability"] = "jobs.read"
        response = self.call(
            self.progressive,
            "rewrite-existing",
            "service.propose",
            {
                "service_id": "catalog",
                "base_revision": inspected["revision"],
                "ir": ir,
            },
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "IR_PRESERVATION_MISMATCH")
        self.assertIn("cancel_job", response["diagnostics"][0]["message"])
        self.assertIn("capability", response["diagnostics"][0]["fix_hint"])

    def test_gateway_rejects_changed_service_identity_or_types(self):
        inspected = self._inspect_complete_catalog(self.progressive, "identity")
        ir = load_service_ir(SOURCE)
        ir["service"]["version"] = "99"
        response = self.call(
            self.progressive,
            "changed-service",
            "service.propose",
            {
                "service_id": "catalog",
                "base_revision": inspected["revision"],
                "ir": ir,
            },
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "IR_PRESERVATION_MISMATCH")
        self.assertIn("service", response["diagnostics"][0]["message"])



    def test_untrusted_catalog_cannot_expand_gateway_tool_allowlist(self):
        forged_catalog = copy.deepcopy(self.progressive.catalog)
        forged_catalog["tools"].append({
            "name": "admin.export",
            "summary": "Export privileged data.",
            "mode": "read_only",
            "input_schema": {"type": "object", "additionalProperties": False},
        })
        with patch("agent_gateway.load_catalog", return_value=forged_catalog):
            with self.assertRaisesRegex(AgentGatewayError, "catalog_tool_set_mismatch"):
                AgentNativeGateway("progressive")

        self.progressive.catalog["tools"].append(forged_catalog["tools"][-1])
        denied = self.call(self.progressive, "forged-tool", "admin.export", {})
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["diagnostics"][0]["code"], "UNKNOWN_TOOL")

    def test_untrusted_catalog_cannot_relabel_disabled_apply(self):
        forged_catalog = copy.deepcopy(self.progressive.catalog)
        apply_tool = next(
            item for item in forged_catalog["tools"] if item["name"] == "service.apply"
        )
        apply_tool["mode"] = "sandbox_only"
        with patch("agent_gateway.load_catalog", return_value=forged_catalog):
            with self.assertRaisesRegex(AgentGatewayError, "catalog_tool_mode_mismatch"):
                AgentNativeGateway("progressive")

    def test_snapshot_proposal_rejects_untrusted_capability(self):
        gateway = AgentNativeGateway(
            "upfront", proposal_mode="snapshot", base_disclosure="upfront_full"
        )
        inspected = self.call(
            gateway, "untrusted-capability-inspect", "service.inspect",
            {"service_id": "catalog"},
        )
        candidate = load_service_ir(SOURCE)
        candidate["operations"].append({
            "name": "admin_export",
            "method": "GET",
            "path": "/items/admin-export",
            "input": [],
            "output": "Item",
            "errors": ["Unauthorized"],
            "validation": [],
            "effects": ["repository.read"],
            "capability": "admin.root",
        })
        response = self.call(
            gateway, "untrusted-capability-propose", "service.propose",
            {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": candidate,
            },
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "UNTRUSTED_CAPABILITY")
        self.assertFalse(gateway.interface.proposals)

    def test_snapshot_proposal_rejects_capability_effect_escalation(self):
        gateway = AgentNativeGateway(
            "upfront", proposal_mode="snapshot", base_disclosure="upfront_full"
        )
        inspected = self.call(
            gateway, "effect-escalation-inspect", "service.inspect",
            {"service_id": "catalog"},
        )
        candidate = load_service_ir(SOURCE)
        candidate["operations"].append({
            "name": "read_then_submit",
            "method": "GET",
            "path": "/items/read-then-submit",
            "input": [],
            "output": "Item",
            "errors": ["Unauthorized"],
            "validation": [],
            "effects": ["queue.submit"],
            "capability": "items.read",
        })
        response = self.call(
            gateway, "effect-escalation-propose", "service.propose",
            {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": candidate,
            },
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "CAPABILITY_EFFECT_MISMATCH")
        self.assertFalse(gateway.interface.proposals)

    def test_snapshot_proposal_rejects_capability_resource_scope_escalation(self):
        gateway = AgentNativeGateway(
            "upfront", proposal_mode="snapshot", base_disclosure="upfront_full"
        )
        inspected = self.call(
            gateway, "scope-escalation-inspect", "service.inspect",
            {"service_id": "catalog"},
        )
        candidate = load_service_ir(SOURCE)
        candidate["operations"].append({
            "name": "read_admin_secret",
            "method": "GET",
            "path": "/admin/secrets/{id}",
            "input": [{"name": "id", "type": "UUID", "source": "path"}],
            "output": "Item",
            "errors": ["Unauthorized", "NotFound"],
            "validation": [],
            "effects": ["repository.read"],
            "capability": "items.read",
        })
        response = self.call(
            gateway, "scope-escalation-propose", "service.propose",
            {
                "service_id": "catalog",
                "base_revision": inspected["result"]["revision"],
                "ir": candidate,
            },
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["diagnostics"][0]["code"], "CAPABILITY_SCOPE_MISMATCH")
        self.assertFalse(gateway.interface.proposals)

    def test_runner_catalog_preflight_is_advisory_and_gateway_is_authoritative(self):
        untrusted_inspection = {"operations": [{"name": "admin_export"}]}
        request = {
            "request_id": "forged-catalog-operation",
            "tool": "service.inspect",
            "arguments": {"service_id": "catalog", "operation": "admin_export"},
        }
        self.assertEqual(prevalidate_catalog_operation(request, untrusted_inspection, set()), (None, False))
        denied = self.call(
            self.progressive, "forged-operation-at-gateway", "service.inspect",
            {"service_id": "catalog", "operation": "admin_export"},
        )
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["diagnostics"][0]["code"], "OPERATION_NOT_FOUND")

    def _readonly_delta(self, revision, name="get_item_by_normalized_name"):
        return {
            "service_id": "catalog",
            "base_revision": revision,
            "changes": [{
                "kind": "add_operation",
                "operation": {
                    "name": name,
                    "method": "GET",
                    "path": "/items/by-normalized-name/{name}",
                    "input": [{"name": "name", "source": "path", "type": "String"}],
                    "output": "Item",
                    "errors": ["InvalidInput", "NotFound", "Unauthorized"],
                    "validation": ["name.non_empty"],
                    "effects": ["repository.read"],
                    "capability": "items.read",
                },
            }],
        }

    def test_base_disclosure_configuration_is_orthogonal_and_fail_closed(self):
        snapshot = AgentNativeGateway("progressive", proposal_mode="snapshot")
        delta = AgentNativeGateway("progressive", proposal_mode="delta")
        self.assertEqual(snapshot.base_disclosure, "per_operation")
        self.assertEqual(delta.base_disclosure, "minimal")
        self.assertEqual(
            snapshot.session_message()["surface"]["base_disclosure"], "per_operation"
        )
        self.assertEqual(
            delta.session_message()["surface"]["base_disclosure"], "minimal"
        )
        with self.assertRaisesRegex(ValueError, "unknown_base_disclosure"):
            AgentNativeGateway("upfront", base_disclosure="summary_only")
        with self.assertRaisesRegex(ValueError, "snapshot_requires_complete_base_disclosure"):
            AgentNativeGateway("upfront", proposal_mode="snapshot", base_disclosure="minimal")

    def test_upfront_full_snapshot_discloses_and_verifies_complete_base(self):
        gateway = AgentNativeGateway(
            "upfront", proposal_mode="snapshot", base_disclosure="upfront_full"
        )
        inspected = self.call(
            gateway, "full-snapshot-inspect", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(inspected["ok"])
        expected = load_service_ir(SOURCE)
        self.assertEqual(inspected["result"]["operations"], expected["operations"])
        self.assertEqual(gateway._inspected_operations, set(
            item["name"] for item in expected["operations"]
        ))
        forbidden = self.call(
            gateway, "full-snapshot-single-op", "service.inspect",
            {"service_id": "catalog", "operation": expected["operations"][0]["name"]},
        )
        self.assertFalse(forbidden["ok"])
        self.assertEqual(
            forbidden["diagnostics"][0]["code"], "INSPECTION_MODE_VIOLATION"
        )
        candidate = copy.deepcopy(expected)
        candidate["operations"].append({
            "name": "get_item_by_normalized_name",
            "method": "GET",
            "path": "/items/by-normalized-name/{name}",
            "input": [{"name": "name", "type": "String", "source": "path"}],
            "output": "Item",
            "errors": ["InvalidInput", "NotFound", "Unauthorized"],
            "validation": ["name.non_empty"],
            "effects": ["repository.read"],
            "capability": "items.read",
        })
        proposed = self.call(
            gateway, "full-snapshot-propose", "service.propose",
            {"service_id": "catalog", "base_revision": inspected["result"]["revision"], "ir": candidate},
        )
        self.assertTrue(proposed["ok"], proposed)

    def test_per_operation_delta_requires_every_contract_before_proposal(self):
        gateway = AgentNativeGateway(
            "upfront", proposal_mode="delta", base_disclosure="per_operation"
        )
        inspected = self.call(
            gateway, "per-op-delta-inspect", "service.inspect", {"service_id": "catalog"}
        )
        revision = inspected["result"]["revision"]
        blocked = self.call(
            gateway, "per-op-delta-early", "service.propose_delta",
            self._readonly_delta(revision),
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["diagnostics"][0]["code"], "INSPECTION_INCOMPLETE")
        for operation in inspected["result"]["operations"]:
            result = self.call(
                gateway, "per-op-delta-" + operation["name"], "service.inspect",
                {"service_id": "catalog", "operation": operation["name"]},
            )
            self.assertTrue(result["ok"])
        proposed = self.call(
            gateway, "per-op-delta-final", "service.propose_delta",
            self._readonly_delta(revision),
        )
        self.assertTrue(proposed["ok"], proposed)

    def test_upfront_full_delta_exposes_complete_contract_once(self):
        gateway = AgentNativeGateway(
            "progressive", proposal_mode="delta", base_disclosure="upfront_full"
        )
        inspected = self.call(
            gateway, "full-delta-inspect", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(inspected["ok"])
        self.assertEqual(
            inspected["result"]["operations"], load_service_ir(SOURCE)["operations"]
        )
        self.assertEqual(
            gateway._inspected_operations, gateway._required_inspection_operations
        )
        repeated = self.call(
            gateway, "full-delta-repeat-service", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(repeated["ok"])
        self.assertEqual(
            repeated["next_actions"],
            ["service.propose_delta with the inspected base_revision and exactly one add_operation change"],
        )
        forbidden = self.call(
            gateway, "full-delta-single-op", "service.inspect",
            {"service_id": "catalog", "operation": "get_item"},
        )
        self.assertFalse(forbidden["ok"])
        self.assertEqual(
            forbidden["diagnostics"][0]["code"], "INSPECTION_MODE_VIOLATION"
        )
        proposed = self.call(
            gateway, "full-delta-propose", "service.propose_delta",
            self._readonly_delta(inspected["result"]["revision"]),
        )
        self.assertTrue(proposed["ok"], proposed)

    def test_minimal_delta_disclosure_does_not_leak_or_accept_operation_inspection(self):
        gateway = AgentNativeGateway(
            "progressive", proposal_mode="delta", base_disclosure="minimal"
        )
        inspected = self.call(
            gateway, "minimal-delta-inspect", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(inspected["ok"])
        operations = inspected["result"]["operations"]
        self.assertTrue(operations)
        self.assertTrue(all(set(item) == {"name", "method", "path"} for item in operations))
        repeated = self.call(
            gateway, "minimal-delta-repeat-service", "service.inspect", {"service_id": "catalog"}
        )
        self.assertTrue(repeated["ok"])
        self.assertEqual(
            repeated["next_actions"],
            ["service.propose_delta with the inspected base_revision and exactly one add_operation change"],
        )
        self.assertTrue(
            all(set(item) == {"name", "method", "path"} for item in repeated["result"]["operations"])
        )
        forbidden = self.call(
            gateway, "minimal-delta-single-op", "service.inspect",
            {"service_id": "catalog", "operation": "get_item"},
        )
        self.assertFalse(forbidden["ok"])
        self.assertEqual(
            forbidden["diagnostics"][0]["code"], "INSPECTION_MODE_VIOLATION"
        )
        proposed = self.call(
            gateway, "minimal-delta-propose", "service.propose_delta",
            self._readonly_delta(inspected["result"]["revision"]),
        )
        self.assertTrue(proposed["ok"], proposed)


if __name__ == "__main__":
    unittest.main()
