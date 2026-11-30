from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
ADR = ROOT / "docs" / "decisions" / "v0.1-runtime-scope.md"
WASI_BEAM = ROOT / "docs" / "WASI_BEAM_SCOPE.md"
T02 = ROOT / "docs" / "T02_SLO_AND_RUNTIME.md"
V1_PLAN = ROOT / "docs" / "V1_PLAN.md"


class V01RuntimeScopeDocumentationTests(unittest.TestCase):
    def test_scope_record_keeps_rust_go_pair_and_no_selection(self):
        text = ADR.read_text(encoding="utf-8")
        self.assertIn("Rust/Tokio + Hyper", text)
        self.assertIn("Go/net/http", text)
        self.assertIn("No Selection", text)
        self.assertIn("selects neither candidate", text)
        self.assertIn("#58", text)
        self.assertIn("#209", text)
        self.assertIn("#483", text)
        self.assertIn("#484", text)

    def test_wasi_and_beam_are_deferred_with_independent_entry_gates(self):
        text = WASI_BEAM.read_text(encoding="utf-8")
        self.assertIn("deferred research", text)
        self.assertIn("WASI P2 re-entry conditions", text)
        self.assertIn("BEAM/OTP re-entry conditions", text)
        self.assertIn("separate preregistration", text)
        self.assertIn("host-owned", text)
        self.assertIn("exactly-once", text)

    def test_canonical_t02_and_v1_scope_are_not_replaced_by_new_docs(self):
        t02 = T02.read_text(encoding="utf-8")
        plan = V1_PLAN.read_text(encoding="utf-8")
        self.assertIn("Rust/Tokio + Hyper", t02)
        self.assertIn("Go/net/http", t02)
        self.assertIn("No runtime is selected", t02)
        self.assertIn("WASI", plan)
        self.assertIn("BEAM", plan)

    def test_relative_markdown_links_resolve(self):
        for source in (ADR, WASI_BEAM):
            text = source.read_text(encoding="utf-8")
            for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
                if target.startswith(("https://", "http://", "#")):
                    continue
                path = (source.parent / target.split("#", 1)[0]).resolve()
                self.assertTrue(path.exists(), f"broken relative link in {source.relative_to(ROOT)}: {target}")


if __name__ == "__main__":
    unittest.main()
