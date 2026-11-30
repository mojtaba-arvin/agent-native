# WASI Preview 3 compile/run probe

This is intentionally a command component, not an HTTP server. The CI job builds it for `wasm32-wasip3` and runs it with the pinned Wasmtime host. The deterministic output marker confirms compile/execute compatibility only.

The P3 HTTP host API is still experimental and incomplete; see [Issue #451 compatibility assessment](../../../../research/issue-451-wasi-preview3-compatibility.md). Do not use this probe as evidence of HTTP service parity or production readiness.
