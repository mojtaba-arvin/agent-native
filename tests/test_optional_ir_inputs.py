import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_native.ir import Diagnostic, Parser, validate_ir  # noqa: E402

LEGACY_SOURCE = (
    ROOT / "experiments" / "e001" / "examples" / "catalog.an"
).read_text(encoding="utf-8")
FOLLOWUP_SOURCE = LEGACY_SOURCE.replace(
    "id: UUID from path;",
    "id: UUID from path;\n      include_archived: Boolean from query optional;",
)


class OptionalInputIRTests(unittest.TestCase):
    def test_optional_query_input_is_parsed_and_validated(self):
        ir = Parser(FOLLOWUP_SOURCE).parse()
        validate_ir(ir)
        get_item = next(operation for operation in ir["operations"] if operation["name"] == "get_item")
        include_archived = next(field for field in get_item["input"] if field["name"] == "include_archived")
        self.assertEqual(
            include_archived,
            {"name": "include_archived", "type": "Boolean", "source": "query", "optional": True},
        )

    def test_legacy_catalog_remains_unchanged(self):
        ir = Parser(LEGACY_SOURCE).parse()
        validate_ir(ir)
        get_item = next(operation for operation in ir["operations"] if operation["name"] == "get_item")
        self.assertFalse(any("optional" in field for field in get_item["input"]))

    def test_optional_modifier_is_query_only(self):
        invalid = FOLLOWUP_SOURCE.replace("from query optional;", "from header optional;")
        with self.assertRaises(Diagnostic) as caught:
            Parser(invalid).parse()
        self.assertEqual(caught.exception.code, "AN042")

    def test_structured_ir_requires_boolean_optional_flag(self):
        ir = Parser(FOLLOWUP_SOURCE).parse()
        get_item = next(operation for operation in ir["operations"] if operation["name"] == "get_item")
        include_archived = next(field for field in get_item["input"] if field["name"] == "include_archived")
        include_archived["optional"] = "true"
        with self.assertRaises(Diagnostic) as caught:
            validate_ir(ir)
        self.assertEqual(caught.exception.code, "AN041")

    def test_package_schema_declares_optional_flag_without_requiring_it(self):
        schema = json.loads(
            (
                ROOT / "src" / "agent_native" / "schemas" / "service-ir-v1.schema.json"
            ).read_text(encoding="utf-8")
        )
        input_field = schema["$defs"]["inputField"]
        self.assertEqual(input_field["properties"]["optional"]["type"], "boolean")
        self.assertNotIn("optional", input_field["required"])


if __name__ == "__main__":
    unittest.main()
