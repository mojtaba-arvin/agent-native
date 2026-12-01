# Issue #528 — registered cancel_job HTTP contract

## HTTP contract

`POST /jobs/{id}/cancel` is a tenant-scoped mutation with HTTP 200 and a WorkTicket projection containing the target job's `id` and current post-request `state`. The registered operation does not require an `Idempotency-Key`; repeated cancellation requests are stable because the target state is locked and checked transactionally.

## Transaction

The PostgreSQL final-commit path owns the response projection because it determines the target state under row lock. In one transaction it:

1. Locks the tenant-owned target job.
2. Applies `queued → cancelled` or `running → cancellation_requested`; already-requested and terminal states remain stable.
3. For a newly applied queued/running cancellation, writes a durable `jobs.cancel` command job and outbox event.
4. Writes the final audit with HTTP 200 and the target WorkTicket state.
5. Commits before the HTTP response is emitted.

The generic idempotency reservation path is not used for cancellation. Repeated requests for an already-cancelled or already-requested target do not enqueue duplicate cancellation commands.

## Consumer compatibility

The #517 consumer continues to claim and acknowledge durable cancellation events. It treats an already-cancelled target as a stable successful outcome and an already-requested running target as still awaiting worker stop. It does not claim that a worker has stopped.

The explicit worker-stop acknowledgement transition `cancellation_requested → cancelled` is tracked separately in #529 and is not simulated by this HTTP endpoint.

## Evidence

PostgreSQL-backed HTTP tests cover queued, running, already-requested, terminal, missing, and cross-tenant cases. Fault injection after target update, command-job insertion, outbox insertion, and audit insertion proves the target state, command job, outbox event, and audit all roll back together. The test also proves repeated cancellation does not add another outbox event.

## Scope boundary

This is a Gate 5 operation-contract slice. It does not claim worker-stop acknowledgement, full Gate 5 completion, crash/restart trace artifacts, performance results, or runtime selection. D-0016 remains `No Selection`.
