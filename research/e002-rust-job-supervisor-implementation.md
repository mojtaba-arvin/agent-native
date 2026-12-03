# Rust v0.1 job supervisor implementation

Research issue: #556

## Execution model

The Rust service starts the worker only when a signed `AGENT_NATIVE_WORKER_BEARER_TOKEN` is configured. The token must carry both `jobs.submit` and `jobs.stop` for the authenticated principal and tenant. The worker identity is resolved by the same HMAC capability verifier used by the HTTP and stop-command paths.

The claim loop is tenant-scoped and bounded to 16 active executions. It claims only `jobs.submit` events and dispatches only the server-authored `items.rebuild` operation. The HTTP handler creates that operation payload; request bodies cannot select arbitrary executors.

## Durable page semantics

Each execution processes at most 100 source items per PostgreSQL transaction. The transaction verifies tenant, job, event, worker, lease token, live lease, job state, and execution generation. Projection rows and the resume cursor commit together.

A new execution allocates a tenant-local catalog revision. A reclaimed execution resumes the existing job revision and cursor after the claim advances the lease token and execution generation. Publication, stable result, job terminal state, outbox delivery, and final audit commit in one transaction. A stale worker cannot publish or acknowledge.

## Cancellation and shutdown

The authenticated stop adapter resolves the active tenant/job handle. The handle independently verifies the current durable cancellation generation and execution generation before signalling the task. The adapter acknowledges only after the task's done signal confirms termination.

Shutdown stops new claims and allows active bounded page transactions to finish or roll back. Unfinished work remains non-terminal and is reclaimed after lease expiry; shutdown does not manufacture completion or cancellation.

## PostgreSQL regression

The companion storage test covers a 250-row source set, 100-row page boundaries, tenant isolation, stale generation rejection, process-loss lease expiry, reclaim with advanced fences, cursor resume, active revision publication, stable result, terminal state, outbox delivery, and final audit.

## Evidence boundary

This implementation is one runtime's execution host, not a production runtime selection or an exactly-once external side-effect guarantee. Exact-head PostgreSQL and container CI are required before #556 can close. Gate 5–7 T02 workload evidence remains in #483.
