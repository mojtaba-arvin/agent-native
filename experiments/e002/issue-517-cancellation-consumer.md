# Issue #517 — durable cancellation-command consumer

## Durable processing boundary

The Rust v0.1 service claims only `jobs.cancel` outbox events. PostgreSQL row locking with `FOR UPDATE SKIP LOCKED`, a lease owner, and a monotonically increasing lease token fence competing consumers. The production process runs a bounded asynchronous poller (one-second interval, batch limit 32, 30-second lease); it does not block the Tokio runtime or invoke the legacy `psql` adapter.

For each event, target lookup is scoped by both the event's tenant and target job ID. The HTTP final-commit transaction owns the registered `queued → cancelled` and `running → cancellation_requested` request transitions. The consumer never cancels a queued or running target merely because it consumed a command.

| Current target state | Consumer result |
|---|---|
| queued | `not_cancelled`; leave target queued (the normal HTTP path must already have committed `cancelled`) |
| running | transition to `cancellation_requested`, increment generation, and enqueue one `jobs.stop` event |
| cancellation_requested | preserve state and ensure the current-generation `jobs.stop` event exists |
| cancelled | stable already-cancelled result |
| completed / failed | terminal conflict |
| missing or owned by another tenant | not found; no target mutation |

The consumer effect, final consumer audit, any `cancellation_requested` transition/generation, worker-stop outbox insertion, consumed-event marker, command-job completion, and original outbox acknowledgement commit in one PostgreSQL transaction. The acknowledgement is conditional on the current lease owner and token. A duplicate delivery reads the previously committed effect and does not repeat the transition or enqueue another stop event. A crash before commit leaves the cancellation event eligible for lease expiry and retry; no partial state/effect/audit/stop-event/ack is exposed. The separate worker acknowledgement in #529 is the only path that moves a running target from `cancellation_requested` to `cancelled`.

## Regression coverage

The PostgreSQL tests cover queued, running, already-requested, terminal, missing, duplicate-delivery, lease expiry/fencing, and crash-before-ack restart behavior. The cross-tenant fixture deliberately creates a Tenant A cancellation event targeting a Tenant B job; the consumer records a not-found outcome and leaves the Tenant B job queued.

The HTTP path independently authorizes the caller's signed-token tenant before enqueueing the cancellation command. The consumer's tenant predicate is a second boundary, not a substitute for request authorization.

## Scope boundary

This is product-readiness work under #514. It does not change the T02 Rust/Go candidate cohort, the #483 Gate 4 evidence, benchmark weights, or D-0016. No runtime winner, performance result, or exactly-once external side-effect guarantee is claimed.
