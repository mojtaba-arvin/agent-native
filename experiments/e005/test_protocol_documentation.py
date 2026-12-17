from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "experiments" / "e005" / "README.md"
ADAPTERS = ROOT / "experiments" / "e005" / "adapters.py"


class ProtocolDocumentationTests(unittest.TestCase):
    def test_documented_protocols_match_implemented_adapters(self):
        documentation = README.read_text(encoding="utf-8")
        implementation = ADAPTERS.read_text(encoding="utf-8")
        for heading, adapter in (
            ("Provider-native structured tool call", "NativeToolAdapter"),
            ("JSON-RPC 2.0", "JsonRpcAdapter"),
            ("MCP-compatible", "McpAdapter"),
            ("CLI", "CliAdapter"),
        ):
            with self.subTest(adapter=adapter):
                self.assertIn(heading, documentation)
                self.assertIn(f"class {adapter}:", implementation)

    def test_documentation_preserves_shared_dispatcher_and_no_selection_boundary(self):
        documentation = README.read_text(encoding="utf-8")
        self.assertIn("same trusted dispatcher", documentation)
        self.assertIn("No provider or protocol winner is selected.", documentation)
        self.assertIn("They do not measure model behavior", documentation)
        self.assertIn("production apply remain out of scope", documentation)


if __name__ == "__main__":
    unittest.main()
