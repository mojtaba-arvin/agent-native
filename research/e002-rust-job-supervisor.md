# E-002 v0.1 durable job supervisor design

Research issue: #556
Parent: #514
Dependencies: #537 authenticated stop adapter; #558 PostgreSQL HTTP admission/cancellation; #548 Go HTTP admission where applicable.

## Job lifecycle

1. Claim only durable `jobs.submit` outbox events with `FOR UPDATE SKIP LOCKED`, a bounded lease, and a monotonically increasing lease token.
2. Validate the server-owned allowlisted operation in the stored payload before transitioning the job from queued to running.
3. Register a live execution handle under the exact tenant, job, and expected cancellation generation before the executor starts.
4. Renew the job lease while the task is active. Every completion/failure write is fenced by event ID, worker identity, and lease token.
5. On cancellation, the authenticated worker adapter resolves the exact registered handle, requests cooperative stop, waits for the execution future to finish, and only then acknowledges the stop command.
6. A stale worker cannot complete a job after its lease token has been superseded. Expired leases may be reclaimed; cancellation-requested jobs are never restarted as ordinary work.
7. Shutdown stops new claims, signals active tasks, waits for bounded termination, and never writes a cancelled/completed state without the corresponding terminal evidence.

## Execution boundary

Only server-authored operations are executable. Request payloads are data, not code or command lines. The first allowlisted operation is `items.rebuild`; unsupported operation names and malformed payloads fail closed and produce a durable failure outcome. The executor has no arbitrary shell, network, or plugin capability.

## Test strategy

PostgreSQL-backed tests must cover concurrent claims, lease renewal, lease expiry/reclaim with higher fencing tokens, stale completion rejection, cancellation before and during execution, repeated cancellation, missing-handle deferral, shutdown, and restart without false terminal acknowledgement. A deterministic test executor controls task completion and cancellation timing; production execution uses the same supervisor and store contracts.

## Non-goals

No exactly-once external side-effect guarantee, benchmark score, capacity claim, or runtime selection. The supervisor provides durable admission, bounded execution, lease fencing, and truthful terminal-state transitions.
