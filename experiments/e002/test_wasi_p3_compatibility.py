from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
REPORT = (ROOT / "research/issue-451-wasi-preview3-compatibility.md").read_text(encoding="utf-8")
CARGO = (ROOT / "experiments/e002/wasi-p3/Cargo.toml").read_text(encoding="utf-8")


class WasiP3CompatibilityProbeTests(unittest.TestCase):
    def test_ci_pins_stable_rust_target_and_wasmtime_runtime(self):
        self.assertIn("dtolnay/rust-toolchain@1.100.0", WORKFLOW)
        self.assertIn("rustup toolchain install 1.100.1 --profile minimal --target wasm32-wasip3", WORKFLOW)
        self.assertIn("wasmtime-v50.0.2-x86_64-linux.tar.xz", WORKFLOW)
        self.assertIn('[[ "$WASMTIME_VERSION_OUTPUT" == "wasmtime 50.0.2"* ]]', WORKFLOW)
        self.assertIn("5db0ca8e838ab95a51ba9acdf11f42888bcd0092dda45a86129ae540c4fa952c", WORKFLOW)

    def test_ci_compiles_and_executes_the_preview3_component(self):
        self.assertIn("cargo +1.100.1 build --locked --release --target wasm32-wasip3", WORKFLOW)
        self.assertIn('"$WASMTIME_BIN" run target/wasm32-wasip3/release/agent_native_e002_wasi_p3.wasm', WORKFLOW)
        self.assertIn("agent-native-e002-wasi-p3:component-ok", WORKFLOW)

    def test_research_boundary_does_not_claim_production_http_readiness(self):
        self.assertIn("NO-GO", REPORT)
        self.assertIn("experimental, unstable, incomplete", REPORT)
        self.assertIn("not production-ready", REPORT)
        self.assertIn("does not prove P3 HTTP host compatibility", REPORT)
        self.assertIn('name = "agent-native-e002-wasi-p3"', CARGO)


if __name__ == "__main__":
    unittest.main()
