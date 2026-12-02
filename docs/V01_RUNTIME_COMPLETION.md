# v0.1 Runtime-Selection Completion Plan

**Updated:** 2026-12-02  
**Integration base:** `research/reboot-core`  
**Decision:** Rust vs Go only. **No runtime is selected.**  
**Priority:** finish the v0.1 product contract before running the decision-grade runtime cohort.

GitHub Issues remain the task-status source of truth. This document records the shared architecture contract and acceptance order.

## 1. Decision boundary

The v0.1 comparison is limited to Rust/Tokio + Hyper and Go/net/http. WASI P2, BEAM, and WASI P3 remain separate research tracks and are not v0.1 benchmark candidates. Do not expand the candidate matrix while these two candidates have incomplete lifecycle parity.

A candidate is not v0.1-complete merely because it accepts HTTP requests or durably enqueues jobs. Both candidates must implement the same observable lifecycle for an admitted job: claim, lease, execution, cancellation, recovery, shutdown, and operational health.

## 2. Shared durable-job contract

### Claim and lease

Use PostgreSQL as the durable authority. Claim in one short transaction:
1. Select an eligible queued or expired job in tenant/operation scope using `FOR UPDATE SKIP LOCKED`, bounded batch size, and deterministic ordering.
2. Atomically assign worker owner, increment a monotonically increasing per-job generation/fencing token, set lease expiry using database time, and transition to running.
3. Commit before executing work. Never hold a row lock or transaction open for the duration of a job.

PostgreSQL documents `SKIP LOCKED` as useful for queue-like consumers while warning that it produces an inconsistent view and is not appropriate for general-purpose reads. That trade-off is appropriate for competing queue workers, not product query APIs.

Use database time (e.g. `clock_timestamp()`) for lease decisions, not worker wall clocks. Renewal, completion, failure, and cancellation transitions must use conditional updates fenced by tenant, job, worker owner, and current generation. Renewal after expiry must fail. A worker that loses its lease has lost authority even if its process continues running.

A generation is a fencing token only at resources that validate it. It cannot fence an arbitrary external API that ignores it. Do not claim exactly-once arbitrary external side effects.

### Execution and idempotency

- Execute only the server-authored, explicitly allowlisted `items.rebuild` operation in this v0.1 slice.
- Treat stored payloads as validated data, never code, shell, tool instructions, or a dynamic handler name.
- Bound worker concurrency, per-job runtime, lease duration/renewal, retry count, and backoff.
- Register the exact live execution handle keyed by `(tenant_id, job_id, generation)` before execution can be observed as active.
- Unregister only after the task is joined or process reaped.
- Make local durable effects idempotent by stable `(job_id, step)` identity and commit the effect and terminal transition atomically where they share PostgreSQL.
- Keep non-transactional external side effects outside this executor unless they have their own outbox/idempotency/fencing contract.

### Cancellation and shutdown

Cancellation is a request, not proof of termination:
1. Persist the cancellation request.
2. Signal the exact generation-bound live handle.
3. Join the task or reap the process.
4. Commit terminal cancellation/stop acknowledgement only after confirmed termination, using the same generation fence.

Resolve cancellation-vs-completion races through one durable conditional transition/row-lock ordering. Exactly one terminal transition wins; the loser observes the committed outcome and cannot overwrite it.

On SIGTERM/SIGINT, stop claiming first, drain active work until a fixed deadline, then request cancellation and join/reap. If work remains unresolved, report it as unresolved and let lease expiry/reclaim recover it. Never report a timed-out drain as successful cancellation or mark a job terminal without executor confirmation.

## 3. Rust/Go implementation parity

#556 and #565 are independent implementations of one contract, not opportunities for candidate-specific semantics.

Both must prove:
- concurrent workers cannot claim the same active generation;
- expired leases can be reclaimed with a higher generation;
- stale owners cannot renew or write terminal state;
- lease expiry during execution cannot permit stale completion;
- cancellation targets the exact tenant/job/generation handle;
- cancellation/completion races have one durable winner;
- process crash/restart recovers work without false terminal state;
- SIGTERM and SIGINT stop claims and produce truthful drain outcomes;
- tenant boundaries are enforced in every claim and transition;
- PostgreSQL integration tests exercise real concurrent transactions and process lifecycle, not mocks alone.

Use shared language-neutral fixtures and expected semantic outcomes where practical. Compare externally observable state transitions and trace outcomes, not implementation details.

## 4. Operational health contract

#566 is a sibling acceptance gate, not a cosmetic dashboard task.

Keep process liveness, HTTP readiness, database readiness, worker/supervisor readiness, and graceful-drain state distinct. Durable HTTP admission can remain available while a worker is unavailable, but the service must expose the degraded worker state. Do not make liveness fail merely because the queue is idle or a worker is temporarily unavailable.

Use bounded, low-cardinality labels only (e.g. runtime, operation class, outcome, reason class). Never put tenant IDs, job IDs, request IDs, credentials, payloads, or arbitrary error text into metric labels.

At minimum expose:
- oldest eligible job age / queue lag;
- claim-loop last progress and claim success/empty/error;
- active executions and configured capacity;
- lease renewal, expiry/reclaim, and fencing rejection;
- execution duration and outcome;
- retry/backoff;
- cancellation requested/confirmed/deferred;
- shutdown drain duration and unresolved handles.

A healthy idle queue must be distinguishable from a stalled claim loop. Per-job diagnosis belongs in access-controlled audit/evidence records, not metric labels.

## 5. Runtime-selection gate

1. Complete #556 Rust and #565 Go supervisors against the same contract.
2. Complete #566 equivalent observability and prove redaction/cardinality constraints.
3. Run shared PostgreSQL lifecycle, crash/restart, cancellation, and shutdown fixtures against both candidates.
4. Accept #483's fresh matched product workload with exact source-SHA-pinned traces and all registered conformance/integrity gates. Do not reuse exhausted T32/#209 evidence.
5. Close parent #514 only when its child acceptance list is complete and exact-head evidence is attached.
6. Only then run #484's preregistered controlled-host cohort. Keep its 10 × 5,000-request paired design, 1 vCPU / 1 GiB envelope, 100 completed requests/s, concurrency 32, p99 ≤ 100 ms, CPU/memory hard gates, raw failures, and D-0015 decision rule unchanged.
7. D-0016 remains **No Selection** unless the full registered decision rule yields a winner. Missing evidence is not zero and is not a pass.

The benchmark workload and full v0.1 product lifecycle are separate evidence gates. A passing workload cannot hide an incomplete supervisor; a passing supervisor test cannot substitute for matched workload traces.

## 6. Research basis

- PostgreSQL `SELECT` locking clause: `SKIP LOCKED` avoids waiting on locked rows and is explicitly described as useful for queue-like consumers; the resulting view is intentionally inconsistent: https://www.postgresql.org/docs/current/sql-select.html
- PostgreSQL explicit locking: row locks are held until transaction end, and long transactions increase contention/deadlock risk: https://www.postgresql.org/docs/current/explicit-locking.html
- PostgreSQL transaction isolation: serializable transactions can abort and require retry; do not add SERIALIZABLE indiscriminately where a short row-lock/CAS protocol is sufficient: https://www.postgresql.org/docs/current/transaction-iso.html

These sources support the database primitives and their limits; they do not prove this repository's implementation. Repository-specific acceptance still requires tests and exact-head artifacts.
