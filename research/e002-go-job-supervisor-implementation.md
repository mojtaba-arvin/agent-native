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
