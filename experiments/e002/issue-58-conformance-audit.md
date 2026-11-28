# Issue #58 — control-plane adapter conformance audit

**Scope:** Issue #58 only. The 60/20/10/10 workload specification is treated as a frozen contract input; this change does not implement or duplicate Issue #209's separate product-representative workload. No E-007 or model-experiment files are changed.

**Audit base:** `research/reboot-core`  
**Status:** implementation is incomplete; no candidate has passed the four-way control-plane adapter gate.

## Candidate map

| Candidate | Existing durable adapter evidence | Existing request-path evidence | Issue #58 status |
|---|---|---|---|
| Go / net-http | `experiments/e002/go/storage/postgres.go` is a language-native PostgreSQL adapter. Its conformance tests cover atomic admission, scoped replay/conflict, same-key concurrency, audit fail-closed/append-only, outbox lease fencing, consumer-effect deduplication and recovery. | The ordinary `main.go` routes `/health`, `/work`, and `/stream`. `product.go` is T16-specific and delegates to `t16_handle`; it is not E-002 product-path parity. | Storage slice exists; shared product lifecycle is not established. |
| Rust / Tokio + Hyper | `experiments/e002/rust/src/storage.rs` is a language-native PostgreSQL adapter with the same logical records, transaction-scoped idempotency locking, durable commit checks, audit immutability, outbox/inbox state and recovery metadata. | `src/lib.rs` serves only the toy HTTP routes. `src/product.rs` is T16-specific; it is not E-002 product-path parity. | Storage slice exists; shared product lifecycle is not established. |
| WASI P2 / Wasmtime | No E-002 durable storage adapter is present in `experiments/e002/wasi-p2`. The component is a `wstd` HTTP handler only. | `src/lib.rs` implements `/health`, `/work`, and `/stream`; it has no authenticated principal, tenant/capability enforcement, durable audit, idempotency, job admission, or inbox/outbox integration. | Adapter and control-plane path missing. Any host-owned storage boundary must be explicit and included in end-to-end accounting. |
| BEAM / Elixir OTP | No E-002 durable storage adapter is present in `experiments/e002/beam`; `mix.exs` currently has no dependencies. | `Server.route/2` and the raw `:gen_tcp` server implement only the toy HTTP routes. There is no authenticated principal, tenant/capability enforcement, durable audit, idempotency, job admission, or inbox/outbox integration. | Adapter and control-plane path missing. |

## Shared semantic gate

The following must be identical at the adapter boundary and observable request boundary:

1. Append-only audit with a durable sequence/order token.
2. One local durable transaction for job + outbox + idempotency result + canonical admission audit.
3. Idempotency scope `(tenant, operation, key)`, versioned canonical hash, same-hash replay and different-hash conflict.
4. Linearizable same-key races: exactly one logical admission; each retry/conflict attempt is separately audited.
5. Tenant and operation isolation; caller-supplied tenant is never authority.
6. Audit outage and every injected pre-commit write/commit failure fail closed; recovery determines ambiguous commit outcomes.
7. Process death after commit/before response reconciles by the original key without duplicate logical effects.
8. Outbox at-least-once delivery, lease expiry/reclaim and fencing; consumer inbox marker + local effect are one transaction. No arbitrary external exactly-once claim.
9. Reopen/recovery exposes stable committed records and ordering metadata.
10. The control-plane request path additionally has bounded strict parsing, trusted authentication, contract pinning, default-deny capability/resource checks, declared handlers, durable allow/deny audit and stable versioned response envelopes.

## Test coverage and gaps

- Go and Rust adapter suites already contain same-key replay/conflict, tenant/operation scope, 32-way same-hash race, audit outage, append-only audit, outbox lease fencing, consumer dedupe and recovery tests. These are adapter-level evidence, not proof that their ordinary E-002 HTTP servers use the adapters.
- Required explicit gaps for the shared gate: 32-way same-key/different-hash races with one winner and all other attempts audited; process crash after commit but before response on every candidate; atomic consumer effect + inbox marker and publish-before-ack redelivery; tenant mismatch at the authenticated HTTP boundary; and a shared generated trace whose outcome digest is identical across all four candidates.
- WASI P2 and BEAM currently have no adapter tests because the corresponding adapters do not exist. They cannot be marked pass by reusing the Python, Go, Rust, or T16 test results.
- The Python SQLite/PostgreSQL trace parity is reference-adapter evidence only; it is not four-candidate parity.

## CPU and provenance boundary

- `experiments/e002/controlled_host_matrix.py` already contains cgroup-v2 snapshot parsing and whole-cgroup `cpu.stat` accounting for the existing controlled-host probe. That is not product-workload evidence.
- The 5 ms `/proc` process-tree sampler remains diagnostic-only and must never be substituted for cgroup-v2 usage deltas.
- A future product run manifest must pin source SHA, engine/runtime/compiler versions, database version and sync settings, canonicalization version, filesystem/mount options, storage medium/container boundary, kernel/host CPU model, cgroup `cpu.max`, `cpu.stat` and throttling counters. Load generation must remain outside the candidate cgroup.
- No product-path run currently supplies this complete provenance. GitHub-hosted runner results cannot establish controlled capacity.

## Gate decision

**Do not start or interpret a performance matrix.** The current Go/Rust adapter slices are not integrated into a common E-002 product request path, and WASI P2/BEAM lack durable adapters. Keep toy HTTP results in their existing diagnostic tier. No runtime or storage winner is selected.

## Implementation order

1. Freeze one language-neutral adapter trace/result schema and deterministic fixture corpus without changing the workload definition.
2. Add the missing WASI P2 and BEAM adapter boundaries; for WASI, explicitly identify and account for host-owned storage work rather than pretending guest-only execution is end-to-end.
3. Extend the Go/Rust adapters to satisfy any trace-level differences found by the shared contract tests; do not route through T16 stored procedures.
4. Add a single cross-candidate fault/trace runner for atomicity, race/conflict, tenant isolation, audit outage, post-commit crash, outbox redelivery, inbox dedupe and recovery.
5. Integrate the same authenticated control-plane lifecycle only after adapter behavior is common; do not duplicate Issue #209's separate workload implementation.
6. Record complete engine/durability/filesystem/host provenance and run correctness gates before considering any controlled performance work.

No performance result, runtime choice, or storage choice is authorized by this audit.
