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
- Remaining shared-gate gaps: process-crash-after-commit/before-response and consumer inbox/outbox recovery are not implemented across all four candidates; tenant mismatch is not yet demonstrated at the authenticated HTTP boundary; and there is no shared generated trace whose outcome digest is identical across all four candidates. The Go/Rust-specific 32-way same-key/different-hash race and publish-before-ack redelivery gaps were closed by merged PRs #452 and #468 respectively.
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


## 2026-11-30 source verification snapshot

**Branch inspected:** `feat/issue-58-control-plane-conformance`  
**Branch head observed:** `b48a6f0aac92b974d4fe90b1cc204199cb91e5e6`  
**Scope:** source/test inspection only. No test execution or independent acceptance is claimed by this snapshot.

### Go PostgreSQL adapter

Inspected `go/storage/postgres_test.go`, `conformance_test.go`, and `fault_injection_test.go`.

Observed coverage includes:
- Atomic job + outbox + idempotency + admission-audit state and PostgreSQL metadata checks (`fsync=on`, `synchronous_commit=on`, WAL level, isolation and canonicalization version).
- Sequential same-key replay and different-hash conflict; sequential tenant and operation scope isolation.
- 32 concurrent same-key/same-hash admissions with exactly one create and 31 replays.
- Rollback injection after job, outbox, idempotency and audit writes and before commit.
- Audit insert outage fail-closed behavior, append-only mutation rejection, lease expiry/reclaim and stale-owner fencing.
- Consumer-effect deduplication and recovered effect/marker counts.
- A subprocess is killed after its post-commit marker and before the response; reopening and retrying the original key must replay the original job.

Not demonstrated by these tests: a 32-way same-key/different-hash race with all losing attempts durably audited; a real publish-then-crash-before-ack redelivery sequence; OS/power-loss durability; or authenticated HTTP tenant isolation.

### Rust PostgreSQL adapter

Inspected `rust/src/storage.rs` and `Cargo.toml`.

Observed implementation/test evidence includes direct `tokio-postgres` transactions, transaction-scoped advisory idempotency locks, a required `fsync=on` and `synchronous_commit=on` check, injected failures after each logical admission write and before commit, same-key/same-hash concurrency, process exit after commit/before response, lease expiry/fencing, and consumer effect plus consumed-event state.

Not demonstrated by the inspected suite: a 32-way same-key/different-hash race with per-attempt audit assertions; a publish-before-ack process crash and subsequent redelivery; power-loss/replication behavior; or authenticated HTTP tenant isolation.

### WASI P2 and BEAM

The inspected BEAM `mix.exs` declares no dependencies, and `Server.route/2` exposes only toy `/health`, `/work`, and `/stream` routes. No durable adapter, idempotency store, audit store, or tenant/capability control path is present. The audit's corresponding WASI P2 finding remains unchanged: HTTP component only, with no E-002 adapter. These candidates are **not measured** for durable conformance, not failed storage implementations.

### CI and acceptance evidence boundary

The branch's CI workflow contains Go and Rust PostgreSQL adapter tests, Python SQLite/PostgreSQL reference tests, and SQLite/PostgreSQL trace parity. Those are distinct gates; none substitutes for WASI/BEAM adapter conformance. The commit-run lookup for the observed branch head returned no pull-request workflow runs, so this audit does not claim exact-head CI success. Historical reference-adapter workflow IDs in the contract are not evidence for the inspected branch head.

### Updated gate decision

Go and Rust have meaningful single-candidate PostgreSQL adapter evidence in source and tests, but their normal E-002 HTTP paths are still toy handlers rather than the shared authenticated lifecycle. Their conformance is not fully proven for the differing-hash race and publish-before-ack crash cases above. WASI P2 and BEAM have no durable adapter. The four-way gate therefore remains **blocked**, and no E-002 performance comparison is authorized.


## 2026-11-30 follow-up — concurrent different-hash race

PR #452 adds 32-way same-key/different-payload race tests to both the Go and Rust PostgreSQL adapters. Each test requires exactly one created admission, 31 conflict outcomes, one durable job/outbox/idempotency record, and 32 durable audit records (including every losing conflict attempt). The Go test uses a synchronized start gate; the Rust test uses 32 independent PostgreSQL adapter connections.

This is candidate-level race coverage only. Merged via PR #452 after exact-head CI and native/container validation passed. This closes the Go/Rust adapter-level 32-way same-key/different-hash race gap only; it does not establish authenticated HTTP tenant isolation, cross-candidate trace parity, WASI P2/BEAM adapter conformance, or controlled performance. The four-way gate remains blocked.

## 2026-11-30 follow-up — publish-before-ack crash/redelivery

This branch adds matching Go and Rust PostgreSQL adapter regressions for the critical consumer sequence: claim outbox event, commit the local consumer effect plus inbox/dedupe marker, simulate relay process death before outbox acknowledgement, reopen the adapter, reclaim after lease expiry, redeliver, verify the local effect is not repeated, and acknowledge with the current fencing token. The final durable state must contain one outbox event, one consumed-event marker, and one consumer effect.

Merged via PR #468 after exact-head checks passed. This proves only adapter-level local-effect deduplication under publish-before-ack redelivery; it does not prove external side-effect exactly-once semantics, authenticated HTTP tenant isolation, or four-way WASI P2/BEAM parity.


## 2026-11-30 merge verification

- PR #452 is merged to `research/reboot-core` (merge commit `57224f45d87d6e5d805d48a83e3847db8149a973`): Go/Rust 32-way same-key/different-hash race tests with one winner, 31 conflicts, and per-attempt durable audit assertions.
- PR #468 is merged to `research/reboot-core` (merge commit `2b36c589dbaaa56b15e448a25f82975ff1d32ff3`): Go/Rust publish-before-ack crash/redelivery tests with inbox deduplication and fencing.
- PR #457 was closed unmerged because its base-sync merge commits could not be rebased under the repository's merge policy; its six feature commits were replayed without merge commits into PR #468. No feature behavior was discarded.
- These merges improve Go/Rust adapter evidence only. They do not close Issue #58 or authorize a performance matrix. WASI P2/BEAM durable adapters, authenticated request-path integration, four-candidate generated-trace parity, and controlled-host product workload evidence remain outstanding.
