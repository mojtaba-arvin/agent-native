# Go v0.1 job supervisor implementation

Research issue: #565

## Execution model

The Go service starts its worker only when a signed `AGENT_NATIVE_WORKER_BEARER_TOKEN` is configured. The token must carry both `jobs.submit` and `jobs.stop` for the worker's authenticated principal and tenant. Free-form tenant and worker IDs are not accepted from environment variables.

The claim loop is tenant-scoped and bounded. It claims only `jobs.submit` events and dispatches only the server-authored `items.rebuild` operation. The HTTP handler supplies that operation identifier; request bodies cannot select arbitrary executors.

## Durable page semantics

Each execution processes at most 100 source items per PostgreSQL transaction. The transaction verifies the current tenant, job, event, worker, lease token, live lease, job state, and execution generation. Projection rows and the resume cursor commit together.

A new execution allocates a tenant-local catalog revision. A reclaimed execution resumes the existing job revision and cursor after the new claim advances the lease token and execution generation. Publication, stable result, job terminal state, outbox delivery, and final audit commit in one transaction. A stale worker cannot publish or acknowledge.

## Cancellation and shutdown

The stop-command consumer resolves the active tenant/job handle and validates both durable cancellation generation and execution generation before signalling it. The stop acknowledgement is written only after the task's done channel confirms termination and the stop-command lease remains valid.

SIGINT/SIGTERM cancels the supervisor context. Bounded page transactions are cancelled/rolled back; unresolved jobs remain non-terminal and become reclaimable after lease expiry. No shutdown path fabricates a completed or cancelled state.

## PostgreSQL regression

The companion storage test covers a 250-row source set, 100-row page boundaries, tenant isolation, stale generation rejection, process-loss lease expiry, reclaim with advanced fences, cursor resume, active revision publication, stable result, terminal state, outbox delivery, and final audit.

## Evidence boundary

This implementation is one runtime's execution host, not a production runtime selection or an exactly-once external side-effect guarantee. Exact-head PostgreSQL and container CI are required before #565 can close. Cross-runtime health/lifecycle metrics remain in #566.


## Exact-generation registry correction (2026-12-03)

The live handle registry is keyed by the exact tuple `(tenant_id, job_id, execution_generation)`. A stop outbox command carries the cancellation generation, which is a separate monotonic value and must not be used as the registry key.

For each stop command, the supervisor resolves the current execution generation from PostgreSQL using tenant, job, pending cancellation state, and the command's cancellation generation. It then resolves only that exact in-memory handle, rechecks the durable cancellation/execution-generation fence, waits for the execution goroutine to terminate, commits the durable acknowledgement while the stop-command lease remains valid, and unregisters only the same execution-generation key.

A missing, stale, or mismatched generation is deferred. It is never treated as proof of termination and never produces an acknowledgement.

Deterministic tests cover distinct generation keys, generation-zero rejection, stale lookup, duplicate registration, and exact unregister. PostgreSQL integration coverage verifies that a cancellation generation resolves only its current execution generation.

This correction closes only the registry-identity gap. #565 remains open until exact-source Go and Rust observations cover successful execution, cancellation/join/ack ordering, lease reclaim, crash/restart, shutdown/drain, and equivalent health/readiness/lifecycle metrics. No capacity score or runtime-selection claim is made.


## Live PostgreSQL supervisor lifecycle evidence (2026-12-04)

The Go runtime test `go_supervisor_postgres_lifecycle` now drives the actual supervisor against PostgreSQL. It admits a rebuild through the HTTP handler, verifies terminal completion and exact-generation handle removal, requests cancellation while a rebuild is active, and verifies that the worker joins before the durable stop acknowledgement is committed. It also shuts down during a nonterminal rebuild, verifies that no terminal state is manufactured, expires the durable lease, restarts the supervisor, and verifies the next execution generation completes the job.

The Go worker now unregisters successful executions immediately after terminal completion; cancellation handles remain registered until the authenticated stop consumer commits the acknowledgement. On service shutdown, the HTTP process waits for the worker supervisor to drain within the same bounded 10-second shutdown budget. The bind address is configurable through `AGENT_NATIVE_BIND_ADDR` for isolated candidate testing.

The test emits source-SHA-pinned `e002.lifecycle.v1` JSONL evidence. The CI parity checker compares its execution, cancellation/acknowledgement, shutdown, reclaim, and restart stages with the Rust supervisor trace on the same PostgreSQL service and workflow run.
