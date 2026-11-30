# E-002 WASI Preview 3 compatibility probe

This is a toolchain/runtime smoke test only. It is not an E-002 candidate, semantic-conformance result, performance measurement, or isolation claim.

## Pinned probe

- Rust: 1.100.0 stable
- Target: `wasm32-wasip3` (Rust Tier 2)
- WASI: 0.3.0
- Wasmtime CLI: 50.0.1
- Host: Ubuntu 24.04 x86_64 GitHub Actions runner
- Dependencies: none; Cargo.lock is committed

The CI job installs the stable target, builds this command component, verifies the official Wasmtime release archive SHA-256, then executes the component and checks its exact stdout marker.

## Compatibility findings (2026-11-30)

### Guest toolchain: viable for a separate prototype

Rust 1.100.0 first made `wasm32-wasip3` available on stable, as a Tier 2 target. It targets WASI 0.3.0 and supports the Rust standard library. The target's ABI differs from older WASI targets because the component task context owns the shadow stack pointer and TLS base pointer management differs.

The default target still does **not** support `std::thread` spawning. Cooperative threading support remains in development and requires an experimental sysroot/flags; do not assume normal native-thread behavior.

### CLI runtime and HTTP host: usable for a constrained prototype

Wasmtime 46+ implements final WASI 0.3.0 and enables the component-model async ABI by default. Wasmtime's CLI can run P3 command components and `wasmtime serve` can host P3 `wasi:http/service` and `wasi:http/middleware` components. Pin the WIT package version to 0.3.0 with the runtime; do not mix the earlier 0.3.0 release-candidate snapshots used by Wasmtime 41–45.

For HTTP service components, the listener, bind address, admission path, and request-to-component invocation are host-owned. A guest handler does not own the listening socket. Outbound HTTP/network access is a host capability and must be explicitly granted/allowlisted; it is not ambient guest access. Durable database/storage is also host-owned and must be exposed through an explicit host interface or an external service. WASI P3 does not make the guest a durable database host.

### Embedder/API maturity: not yet a production green light

The Wasmtime CLI's P3 HTTP serving path is available, but the `wasmtime-wasi` Rust crate still documents its P3 implementation as experimental, unstable, and incomplete. That distinction matters: a CLI-hosted prototype is feasible; embedding P3 host services directly inside Agent Native's runtime is not yet a production-ready assumption.

## Decision

**GO** for a separately scoped, non-production P3 compatibility prototype using the pinned Rust target and Wasmtime CLI.

**NO-GO** for adding P3 to the current E-002 four-way benchmark matrix, selecting P3 as the Agent Native runtime, or claiming semantic/performance/security parity. First establish a real `wasi:http/service@0.3.0` Rust guest smoke test, verify host-owned network and storage policies, cover request deadlines/cancellation/streaming, and validate the embedder API maturity. Issue #8 remains unchanged and is not blocked by this probe.

## Reproduction

From this directory:

```sh
rustup target add wasm32-wasip3 --toolchain 1.100.0
cargo +1.100.0 build --locked --release --target wasm32-wasip3
wasmtime run target/wasm32-wasip3/release/agent-native-e002-wasi-p3.wasm
```

Expected stdout: `agent-native-e002-wasi-p3-ok`.

## Sources

- Rust target support and limitations: https://doc.rust-lang.org/rustc/platform-support/wasm32-wasip3.html
- Rust component build instructions and Wasmtime minimum: https://component-model.bytecodealliance.org/language-support/creating-runnable-components/rust.html
- Wasmtime 0.3.0 CLI and HTTP service support: https://component-model.bytecodealliance.org/running-components/wasmtime.html
- Wasmtime P3 host API maturity: https://docs.wasmtime.dev/api/wasmtime_wasi/index.html
- Pinned runtime release: https://github.com/bytecodealliance/wasmtime/releases/tag/v50.0.1

This record is a source-backed compatibility decision plus a command-component smoke. It does not claim the HTTP service path or embedded host API has been exercised by this probe.
