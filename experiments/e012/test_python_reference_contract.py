from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

REFERENCE_ROOT = Path(__file__).resolve().parent / "reference-apps"
sys.path.insert(0, str(REFERENCE_ROOT))

from python_shared.contract import (  # noqa: E402
    Conflict,
    Principal,
    get_item,
    _payload_hash,
    principal_from_authorization,
    validate_item_payload,
)


class PythonReferenceContractTests(unittest.TestCase):
    def test_test_tokens_map_to_fixed_server_owned_principals(self) -> None:
        env = {
            "E012_TOKEN_TENANT_A": "tenant-a-test-secret",
            "E012_TOKEN_TENANT_B": "tenant-b-test-secret",
            "E012_TOKEN_READ_ONLY": "read-only-test-secret",
        }
        with patch.dict(os.environ, env):
            self.assertEqual(
                principal_from_authorization("Bearer tenant-a-test-secret"),
                Principal("tenant-a", True, True),
            )
            self.assertEqual(
                principal_from_authorization("Bearer tenant-b-test-secret"),
                Principal("tenant-b", True, True),
            )
            self.assertEqual(
                principal_from_authorization("Bearer read-only-test-secret"),
                Principal("tenant-a", False, False),
            )
            self.assertIsNone(principal_from_authorization("Bearer caller-selected-tenant"))
            self.assertIsNone(principal_from_authorization(None))
            self.assertIsNone(principal_from_authorization("Basic tenant-a-test-secret"))

    def test_item_payload_is_strict_and_normalized(self) -> None:
        self.assertEqual(
            validate_item_payload({"title": "  valid title  "}),
            {"title": "valid title", "description": None},
        )
        self.assertEqual(
            validate_item_payload({"title": "  valid title  ", "description": "  details  "}),
            {"title": "valid title", "description": "details"},
        )
        self.assertEqual(
            validate_item_payload({"title": "valid title", "description": "   "}),
            {"title": "valid title", "description": None},
        )
        for payload in (
            {},
            {"title": ""},
            {"title": "   "},
            {"title": 42},
            {"title": "valid", "tenant_id": "tenant-b"},
            ["valid"],
            None,
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    validate_item_payload(payload)

    def test_get_item_returns_optional_description(self) -> None:
        item_id = uuid.uuid4()

        class Cursor:
            def fetchone(self):
                return {"id": item_id, "title": "item", "description": "details"}

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def execute(self, query, params):
                self.query = query
                self.params = params
                return Cursor()

        connection = Connection()
        with patch("python_shared.contract._connect", return_value=connection):
            result = get_item(Principal("tenant-a", True, True), str(item_id))

        self.assertIn("SELECT id, title, description", connection.query)
        self.assertEqual(connection.params, ("tenant-a", item_id))
        self.assertEqual(result, {"id": str(item_id), "title": "item", "description": "details"})

    def test_canonical_payload_hash_is_stable(self) -> None:
        self.assertEqual(
            _payload_hash({"title": "item"}),
            _payload_hash({"title": "item"}),
        )
        self.assertNotEqual(
            _payload_hash({"title": "item"}),
            _payload_hash({"title": "different"}),
        )

    def test_conflict_is_a_distinct_contract_error(self) -> None:
        self.assertTrue(issubclass(Conflict, Exception))


if __name__ == "__main__":
    unittest.main()
