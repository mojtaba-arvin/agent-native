from __future__ import annotations

import unittest

from agent_gateway import AgentNativeGateway


class InspectionProgressionRegressionTests(unittest.TestCase):
    def setUp(self):
        self.gateway = AgentNativeGateway("upfront")

    def call(self, request_id, arguments):
        result = self.gateway.handle_message({
            "type": "tool_call",
            "request_id": request_id,
            "tool": "service.inspect",
            "arguments": arguments,
        })
        self.assertEqual(result["type"], "tool_result")
        return result["response"]

    def inspect_service(self, request_id="service-overview"):
        response = self.call(request_id, {"service_id": "catalog"})
        self.assertTrue(response["ok"])
        return response

    def test_failed_operation_inspection_does_not_advance_progress(self):
        overview = self.inspect_service()
        operation_names = [item["name"] for item in overview["result"]["operations"]]

        failed = self.call(
            "unknown-operation",
            {"service_id": "catalog", "operation": "not_a_real_operation"},
        )
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["diagnostics"][0]["code"], "OPERATION_NOT_FOUND")

        retry = self.call("repeat-overview-after-failure", {"service_id": "catalog"})
        self.assertFalse(retry["ok"])
        self.assertEqual(retry["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")
        self.assertEqual(
            retry["next_actions"],
            [f"service.inspect with operation={name}" for name in operation_names],
        )
        self.assertEqual(self.gateway._inspected_operations, set())

    def test_progress_allowance_is_scoped_to_remaining_operations(self):
        overview = self.inspect_service()
        operation_names = [item["name"] for item in overview["result"]["operations"]]

        first_retry = self.call("first-no-progress", {"service_id": "catalog"})
        self.assertEqual(first_retry["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")

        first_operation = self.call(
            "inspect-first-operation",
            {"service_id": "catalog", "operation": operation_names[0]},
        )
        self.assertTrue(first_operation["ok"])

        second_retry = self.call("second-no-progress", {"service_id": "catalog"})
        self.assertEqual(second_retry["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")
        self.assertEqual(
            second_retry["next_actions"],
            [f"service.inspect with operation={name}" for name in operation_names[1:]],
        )

        exhausted = self.call("repeat-same-remaining-set", {"service_id": "catalog"})
        self.assertFalse(exhausted["ok"])
        self.assertEqual(
            exhausted["diagnostics"][0]["code"],
            "INSPECTION_PROGRESS_REPAIR_EXHAUSTED",
        )

        second_operation = self.call(
            "inspect-second-operation",
            {"service_id": "catalog", "operation": operation_names[1]},
        )
        self.assertTrue(second_operation["ok"])
        next_state_retry = self.call("retry-after-new-progress", {"service_id": "catalog"})
        self.assertEqual(
            next_state_retry["diagnostics"][0]["code"],
            "INSPECTION_OPERATION_REQUIRED",
        )
        self.assertEqual(
            next_state_retry["next_actions"],
            [f"service.inspect with operation={name}" for name in operation_names[2:]],
        )

    def test_new_base_revision_resets_no_progress_repair_state(self):
        initial = self.inspect_service()
        old_revision = initial["result"]["revision"]
        first_retry = self.call("initial-no-progress", {"service_id": "catalog"})
        self.assertEqual(first_retry["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")
        exhausted = self.call("initial-no-progress-repeat", {"service_id": "catalog"})
        self.assertEqual(
            exhausted["diagnostics"][0]["code"],
            "INSPECTION_PROGRESS_REPAIR_EXHAUSTED",
        )

        # A changed trusted base is a new inspection state, not another retry
        # against the previous revision's exhausted remaining-operation set.
        self.gateway.interface.services["catalog"]["service"]["version"] = "2"
        refreshed = self.inspect_service("new-base-revision")
        self.assertNotEqual(refreshed["result"]["revision"], old_revision)
        self.assertEqual(
            self.gateway._service_inspection_repeat_attempts,
            set(),
        )

        retry = self.call("new-revision-no-progress", {"service_id": "catalog"})
        self.assertEqual(retry["diagnostics"][0]["code"], "INSPECTION_OPERATION_REQUIRED")


if __name__ == "__main__":
    unittest.main()
