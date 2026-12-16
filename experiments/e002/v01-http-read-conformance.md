# v0.1 PostgreSQL HTTP read conformance

## Scope

This test exercises the production `V01HttpDependencies` + `V01PostgresStore` request path. It does not call storage read helpers directly and does not use the separate `ServiceHost`/catalog repository path.

## Request matrix

The test creates one item and one durable job through authenticated POST requests, then exercises:

- Item read by name and by ID.
- Job read by ID.
- Cross-tenant item ID, item name, and job ID denial.
- Missing item ID, missing item name, and missing job ID.
- Malformed item and job identifiers.

Each GET is issued through the actual HTTP handler with signed HMAC bearer credentials and the same tenant/capability rules used by the product path.

## Invariants

For every GET, the test snapshots PostgreSQL counts before and after the request and requires:

- Exactly one additional final audit row before the response is observed.
- No changes to item count, job count, cancellation-generation total, outbox, idempotency records/reservations/results, consumed events, consumer effects, or worker-stop acknowledgements.
- No mutation-handler invocation.
- No response data on not-found or cross-tenant outcomes.

The storage count snapshot includes the sum of job cancellation generations so an accidental generation change is observable even when job row counts remain constant.

## Evidence

The Rust test records one source-SHA-pinned JSONL stream through `LifecycleEvidence`, including PostgreSQL version/schema, per-request route/status, before/after counts, audit delta, and mutation-handler invocation count. It records only synthetic fixture identifiers and never bearer tokens or database credentials.

## Boundary

This is HTTP read-path conformance evidence. It does not alter T02 workload mix, scoring, candidate ranking, runtime selection, or D-0016.
