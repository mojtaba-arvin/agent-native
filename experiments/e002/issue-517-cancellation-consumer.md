# Issue #517 — durable cancellation-command consumer

## Durable processing boundary

The Rust v0.1 service claims only `jobs.cancel` outbox events. PostgreSQL row locking with `FOR UPDATE SKIP LOCKED`, a lease owner, and a monotonically increasing lease token fence competing consumers. The production process runs a bounded asynchronous poller (one-second interval, batch limit 32, 30-second lease); it does not block the Tokio runtime or invoke the legacy `psql` adapter.

For each event, target lookup is scoped by both the event's tenant and target job ID. The consumer applies these transitions:

| Current target state | Result |
|---|---|
| queued | cancelled |
| running | cancellation_requested |
| cancellation_requested | stable accepted result |
| completed / failed / cancelled | terminal conflict |
| missing or owned by another tenant | not found; no target mutation |

The consumer effect, final consumer audit, target transition, consumed-event marker, and outbox acknowledgement commit in one PostgreSQL transaction. The acknowledgement is conditional on the current lease owner and token. A duplicate delivery reads the previously committed effect and does not repeat the transition. A crash before commit leaves the event eligible for lease expiry and retry; no partial state/effect/audit/ack is exposed.

## Regression coverage

The PostgreSQL tests cover queued, running, already-requested, terminal, missing, duplicate-delivery, lease expiry/fencing, and crash-before-ack restart behavior. The cross-tenant fixture deliberately creates a Tenant A cancellation event targeting a Tenant B job; the consumer records a not-found outcome and leaves the Tenant B job queued.

The HTTP path independently authorizes the caller's signed-token tenant before enqueueing the cancellation command. The consumer's tenant predicate is a second boundary, not a substitute for request authorization.

## Scope boundary

This is product-readiness work under #514. It does not change the T02 Rust/Go candidate cohort, the #483 Gate 4 evidence, benchmark weights, or D-0016. No runtime winner, performance result, or exactly-once external side-effect guarantee is claimed.
