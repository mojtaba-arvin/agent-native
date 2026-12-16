# E-002 Rust v0.1 PostgreSQL HTTP integration

Research issue: #558
Parent: #514
Gate: T02 / v0.1 product contract only. This work does not change benchmark scoring, runtime selection, or D-0016.

## Production request path

The production entrypoint constructs `V01HttpDependencies` with the HMAC bearer resolver, default-deny capability authorizer, request validator, command handler, and `Arc<V01PostgresStore>`. The HTTP lifecycle owns request ordering and dispatches resource reads directly through `DurableStore::authorize_resource` and `DurableStore::read_resource` before invoking the synchronous mutation handler. This is intentional: PostgreSQL reads are asynchronous and must not be hidden behind a synchronous `RequestHandler`.

The PostgreSQL read path is tenant-scoped for item ID, item name, and job ID. Resource ownership is checked before route validation; the final lifecycle commit writes one audit record before returning the selected result. Read operations do not enqueue jobs or invoke cancellation consumers.

## Cancellation generation protocol

- Queued jobs have no live execution handle; the existing durable queued-cancellation consumer remains responsible for that state.
- Running jobs transition atomically to `cancellation_requested`, increment `cancellation_generation`, and enqueue one `jobs.stop` outbox event carrying both the job ID and exact generation.
- The authenticated worker adapter resolves only the matching `(tenant, job, generation)` execution handle and acknowledges only after that handle confirms termination.
- A repeated cancellation sees the already-requested state, returns the persisted generation, and does not enqueue a duplicate stop event.
- Terminal jobs remain terminal and do not enqueue stop work.

The actual supervisor and live execution-handle registration remain #556; this issue persists the correct cancellation request and worker command but does not pretend a missing handle is terminated.

## Evidence

PostgreSQL HTTP integration tests exercise the production `v01_http::handle` lifecycle and real `V01PostgresStore`, including tenant-scoped read-only behavior, one-audit semantics, running cancellation generation, stop-command identity, and replay without duplicate outbox insertion. Lifecycle evidence is pinned to the test source SHA and PostgreSQL server version.

## Non-goals

No exactly-once external side-effect guarantee, performance ranking, capacity claim, or runtime-selection result is produced.
