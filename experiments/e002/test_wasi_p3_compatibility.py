from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/wasi-p3-compatibility.yml").read_text(encoding="utf-8")
REPORT = (ROOT / "research/issue-451-wasi-preview3-compatibility.md").read_text(encoding="utf-8")
CARGO = (ROOT / "experiments/e002/wasi-p3/Cargo.toml").read_text(encoding="utf-8")


class WasiP3CompatibilityProbeTests(unittest.TestCase):
    def test_ci_pins_stable_rust_target_and_wasmtime_runtime(self):
        self.assertIn("dtolnay/rust-toolchain@stable", WORKFLOW)
        self.assertIn("toolchain: 1.100.1", WORKFLOW)
        self.assertIn("wasm32-wasip3", WORKFLOW)
        self.assertIn("wasmtime-v50.0.2-x86_64-linux.tar.xz", WORKFLOW)
        self.assertIn("5db0ca8e838ab95a51ba9acdf11f42888bcd0092dda45a86129ae540c4fa952c", WORKFLOW)

    def test_ci_compiles_and_executes_the_preview3_component(self):
        self.assertIn("cargo +1.100.1 build --locked --release --target wasm32-wasip3", WORKFLOW)
        self.assertIn('run target/wasm32-wasip3/release/agent-native-e002-wasi-p3.wasm', WORKFLOW)
        self.assertIn("agent-native-e002-wasi-p3:component-ok", WORKFLOW)

    def test_probe_is_path_scoped_and_does_not_change_the_p2_matrix(self):
        self.assertIn("paths:", WORKFLOW)
        self.assertNotIn("wasm32-wasip3", (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))

    def test_research_boundary_does_not_claim_production_http_readiness(self):
        self.assertIn("NO-GO", REPORT)
        self.assertIn("experimental, unstable, incomplete", REPORT)
        self.assertIn("not production-ready", REPORT)
        self.assertIn("does not prove P3 HTTP host compatibility", REPORT)
        self.assertIn('name = "agent-native-e002-wasi-p3"', CARGO)


if __name__ == "__main__":
    unittest.main()
