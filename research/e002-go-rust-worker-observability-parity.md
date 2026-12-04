# E-002 Go/Rust worker observability parity

Research issue: #566
Shared contract: [E-002 worker observability contract](e002-worker-observability-contract.md)

## Readiness freshness invariant

Worker readiness is a claim-loop liveness signal, not a proxy for active execution progress.

Only a successful claim iteration or a successful empty claim refreshes the claim-loop progress timestamp. A failed claim, lease renewal, or completed execution must not refresh it. Otherwise a stalled claim loop could remain falsely ready merely because an already-claimed execution continues renewing its lease or eventually completes.

Both runtimes now apply this invariant:
- Go: `workerObservability.observeClaim` refreshes progress for `success` and `empty` only.
- Rust: `WorkerObservability.observe_claim` refreshes progress only when the claim operation succeeds, including an empty result.
- Go and Rust tests prove that lease renewal and successful execution do not mask a stalled claim loop, while a successful empty claim restores readiness.

## Histogram parity

Both runtimes use the same fixed execution/drain duration boundaries: 0.1, 0.5, 1, 5, and 30 seconds, plus +Inf. The shared conformance test checks canonical metric names, fixed service/runtime labels, and these bucket boundaries.

## Retry reason parity

Both runtimes now expose `agent_native_worker_retry_total` with bounded `database` and `executor` reason classes. Rust increments the database class when lease renewal fails because of a database error, and the executor class for failed executions or task joins, matching the corresponding Go counter semantics. A Rust regression test asserts both label/value series.

## Evidence boundary and remaining parity work

The parity tests are deterministic contract checks, not a performance benchmark or production SLO. They do not prove identical scheduler timing or identical runtime overhead.

The Rust stop-command poll report still exposes only an aggregate deferred count, while Go retains bounded per-reason deferred-cancellation counters. Cancellation reason-class granularity remains outstanding; the parent issue stays open until it is reconciled or explicitly accepted against the shared contract.
