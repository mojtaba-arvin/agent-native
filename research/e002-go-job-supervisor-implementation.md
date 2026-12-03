# Go v0.1 durable job supervisor — implementation slice

## Scope

This slice implements the PostgreSQL storage boundary for `jobs.submit` execution in #565. It is not yet a running execution worker or a selected production runtime.

## Invariants

- Claims are tenant-scoped and use `FOR UPDATE SKIP LOCKED`.
- Only queued or expired-running jobs with an undelivered `jobs.submit` event are eligible; cancellation-requested jobs are excluded.
- Claim increments a monotonically increasing outbox lease token.
- Lease expiry, renewal, and terminal commit use PostgreSQL `clock_timestamp()`; workers never submit wall-clock timestamps for ownership decisions.
- Renewal requires the same tenant, worker, token, an unexpired lease, and a running job.
- Terminal completion atomically updates the job, acknowledges the outbox event, and appends the audit record.
- Job rows are locked before outbox rows during claims to align with cancellation's lock order.

## Validation

The accompanying PostgreSQL test covers first claim, live-lease exclusion, expiry/reclaim, stale-worker renewal and completion rejection, terminal completion, and audit persistence. Exact-head CI is the source of validation evidence; no local database run is claimed.

## Remaining

- Authenticated execution worker and bounded task lifecycle.
- Graceful shutdown, retry/backoff, and live cancellation handle integration.
- Metrics and restart/crash recovery evidence.


## Independent execution-generation fence — PR #619

The Go storage API now persists `execution_generation` separately from the outbox `lease_token`, plus an `attempt_count`. Additive schema evolution keeps existing databases upgradeable. Every successful claim/reclaim increments both job counters in the same transaction that changes the job to running; the claimed event carries the generation.

Renewal and terminal completion require the tenant, worker, live lease token, and current execution generation. The PostgreSQL regression test proves that a worker presenting the newest lease token with an older generation is rejected, and that attempt count advances on reclaim.

This remains a storage/fencing slice. It does not provide the bounded executor, service-owned supervisor loop, live handle registration, cancellation-to-handle integration, bounded shutdown, or crash/restart proof. Exact-head PostgreSQL CI remains required.
