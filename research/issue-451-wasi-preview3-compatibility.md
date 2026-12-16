# WASI Preview 3 runtime and HTTP-host compatibility

**Research issue:** #451  
**Assessment date:** 2026-11-30  
**Decision:** GO for a pinned compile/run feasibility probe; NO-GO for using WASI P3 as the E-002 production HTTP substrate today.

## Executive decision

WASI 0.3 (Preview 3) is a stable specification release, Rust has a stable `wasm32-wasip3` target in the Rust 1.100 toolchain line, and Wasmtime 46+ can execute P3 components. This is enough to justify a small, reproducible command-component compile/run probe.

It is **not** enough to promote P3 as an E-002 HTTP service candidate. The Wasmtime `wasmtime_wasi_http::p3` host API is explicitly documented as experimental, unstable, incomplete, and not production-ready. The `wasmtime serve` CLI is a development/test server and its own documentation warns that it lacks production controls such as request-size limits, authentication, rate limiting, connection throttling, and TLS termination. The WASI HTTP and sockets proposals also remain in the upstream implementation phase. Keep the existing WASI P2 arm unchanged; do not silently substitute P3 into Issue #8's measured matrix.

## Pinned compatibility probe

| Layer | Pin | Purpose |
|---|---|---|
| Rust | 1.100.1 stable | Stable `wasm32-wasip3` target |
| WASI | 0.3 / Preview 3 | Component Model async generation |
| Wasmtime | 50.0.2 | Execute the built command component |
| Wasmtime Linux x86_64 archive | SHA-256 `5db0ca8e838ab95a51ba9acdf11f42888bcd0092dda45a86129ae540c4fa952c` | Immutable runner artifact verification |
| Guest | `experiments/e002/wasi-p3` | No third-party dependencies; emits a deterministic success marker |

The Layer 1 CI job builds with `cargo build --locked --release --target wasm32-wasip3`, verifies the official Wasmtime archive checksum and exact version, runs the component, and checks its exact output. This proves toolchain/format/runtime command compatibility only; it does not prove P3 HTTP host compatibility or semantic parity.

## HTTP and host compatibility findings

1. **Specification:** WASI 0.3 is the current stable WASI release and adds native Component Model async primitives (`async func`, `stream<T>`, and `future<T>`). Wasmtime 46+ executes P3 components. Most non-Rust toolchains still primarily target P2.
2. **Rust toolchain:** Rust 1.100.0 shipped on 2026-11-12; Rust 1.100.1 shipped on 2026-11-27. The Bytecode Alliance Rust component guide identifies `wasm32-wasip3` as the stable-toolchain target after Rust 1.100.
3. **Runtime:** Wasmtime 50.0.2 was released on 2026-11-16. The CI probe pins this patch release and verifies its published Linux archive digest.
4. **HTTP host:** Wasmtime's P3 `wasi:http` module is documented as experimental, unstable, incomplete, and not ready for production. A stable guest target does not make the host-side HTTP implementation production-ready.
5. **Operational boundary:** The guest is a component, not a process with ambient socket access. The host owns listener creation, network policy, request admission, TLS termination, authentication, limits, and lifecycle. Those controls must be explicit, observable, and included in the measured deployment boundary.
6. **CLI boundary:** `wasmtime serve` is explicitly intended for local development/testing, not direct production exposure. A production candidate would need a custom, reviewed host embedding or an external gateway that enforces the missing controls.

## Security and upgrade risks

- Treat guest imports and host-provided resources as a capability boundary; grant only the WIT interfaces and resources required by the component.
- Keep network egress allowlists, filesystem preopens, clocks, randomness, and resource limits host-owned and explicit. Do not infer isolation from the component format alone.
- P3 async cancellation, stream/future lifecycle, HTTP body limits, connection lifecycle, and error mapping need adversarial conformance tests before a service can be compared with native Go/Rust.
- P3 host APIs are unstable and may change incompatibly; pin exact Wasmtime/toolchain versions and lock guest dependencies. Revalidate on every runtime upgrade.
- Do not use the CLI development server as a production listener. Do not claim HTTP readiness based on the command-component smoke test.

## Go/no-go

- **GO:** keep a separate P3 compile/run probe in CI as an early warning for toolchain and runtime compatibility.
- **NO-GO:** do not add P3 to the E-002 HTTP benchmark matrix, do not claim HTTP service parity, and do not replace the pinned P2 candidate until a stable, complete P3 HTTP host can pass the same authenticated, bounded, streaming, cancellation, failure, and security contract as the other candidates.
- **Next gate:** build a custom host probe only after the P3 HTTP embedding API is declared stable; test incoming/outgoing HTTP, body limits, network allowlists, cancellation, streaming, shutdown, and denial cases before enabling any benchmark arm.

## Primary sources

- WASI releases and runtime support: https://wasi.dev/releases
- WASI roadmap and 0.3 release status: https://wasi.dev/roadmap
- Bytecode Alliance Rust component guide: https://component-model.bytecodealliance.org/language-support/creating-runnable-components/rust.html
- Wasmtime P3 HTTP host API status: https://docs.wasmtime.dev/api/wasmtime_wasi_http/p3/index.html
- Wasmtime P3 WASI host API status: https://docs.wasmtime.dev/api/wasmtime_wasi/p3/index.html
- Wasmtime `serve` operational/security warning: https://docs.wasmtime.dev/cli-options.html
- Rust 1.100.0 release: https://blog.rust-lang.org/2026/11/12/Rust-1.100.0/
- Rust 1.100.1 release: https://blog.rust-lang.org/2026/11/27/Rust-1.100.1/
- Wasmtime 50.0.2 release: https://github.com/bytecodealliance/wasmtime/releases/tag/v50.0.2

No performance, production HTTP readiness, or E-002 semantic parity claim is made by this research.
