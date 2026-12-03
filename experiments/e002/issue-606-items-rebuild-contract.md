# Issue #606 — deterministic `items.rebuild` effect contract

Status: **normative v0.1 contract proposal**. This document and the adjacent JSON are a design/fixture slice, not evidence that either runtime has implemented the executor.

## Product decision

`POST /items/rebuild` admits a server-authored `items.rebuild` job. The job rebuilds a tenant-scoped, PostgreSQL-backed materialized item-catalog projection from the immutable v0.1 item rows. It is not a no-op completion, a generic workflow, a shell command, or a request to execute stored payload data.

The source of truth remains `e002_v01_items`. The projection is a derived, rebuildable read model. No item mutation or deletion is introduced by this operation.

## Input and trust boundary

The HTTP body is exactly an empty JSON object. Unknown fields are rejected. The server constructs the durable job payload `{"operation":"items.rebuild"}`; the worker obtains tenant, job, event, lease and generation identity from the durable database records. It never trusts a tenant or job identifier from the payload.

The only executable operation in v0.1 is `items.rebuild`. Unsupported operations and malformed payloads fail closed with stable error codes. The executor has no shell, network, plugin, or dynamic-code capability.

## Durable effect

The executor materializes source rows into `e002_v01_item_catalog_projection`, keyed by tenant, rebuild revision and item ID. Each projected row contains the original item ID/name/created timestamp and a deterministic search key:

```sql
lower(btrim(name) COLLATE "C")
```

Using PostgreSQL's pinned `C` collation keeps the normalization operation identical for Rust and Go and intentionally limits case folding to the database's deterministic ASCII behavior. It does not claim full Unicode case folding.

The active catalog pointer is stored separately in `e002_v01_item_catalog_state`. Readers must only expose rows for the active revision; partially built revisions are never visible.

## Bounded work and resume

- Sort by `item_id ASC` and process at most 100 source rows per page.
- Each page is one short PostgreSQL transaction. No transaction stays open while a worker waits, renews a lease, or performs application work.
- Projection upserts, the run cursor, and processed count commit atomically.
- The durable cursor is the last committed item ID. A crash before page commit rolls back both rows and cursor; a crash after commit resumes after that cursor.
- A run is keyed by tenant and job. Retry/reclaim reuses its revision and resumes the same run.

## Concurrent rebuilds

The first start of a job allocates a monotonically increasing per-tenant revision under a row lock. A retry reuses that revision. Publication atomically advances the active pointer only if the finishing revision is newer than the active one. Therefore an older run finishing late cannot roll back a newer published catalog; it completes with `published=false`.

## Cancellation and fencing

Check cancellation before every page and again before publication. Every page and publication transaction must verify the exact current tenant/job/event/worker/lease/execution-generation fence. Once the executor reports termination for a generation, it must be impossible for that generation to commit another page or publish.

A partially built revision remains unpublished. The durable job remains `cancellation_requested` until the exact live handle has terminated and the authenticated stop adapter commits its acknowledgement. Cancellation is not inferred from a timeout or a lost lease.

## Idempotency and terminal result

Admission idempotency remains the existing tenant + `jobs.submit` + idempotency-key contract: same key/same request replays the original job; same key/different request conflicts without invoking another executor.

Execution idempotency is scoped to tenant + job ID. A page is an idempotent upsert, and its cursor/count share the same transaction. The stable success result is:

```json
{"operation":"items.rebuild","status":"completed","revision":7,"processed_items":123,"published":true}
```

A superseded revision returns `published:false`. Failure results contain only an allowlisted error code. Result persistence, terminal job transition, and outbox delivery must be atomic. No external side effects are performed and no exactly-once external-effect guarantee is claimed.

## Required shared conformance fixtures

The scenario list in `items-rebuild-contract.json` is normative. Rust and Go must consume the same fixtures and produce identical persisted projection rows, cursor/revision transitions, terminal results, and cancellation outcomes from identical initial database state.

Required scenarios include empty input, page boundaries, restart/resume, both sides of the page-commit crash boundary, same-job replay, stale generation, cancellation at both checkpoints, out-of-order concurrent revisions, tenant isolation, and malformed payloads.

## Implementation boundary

This contract does not claim #556, #565 or #566 complete. Both runtimes must implement the same schema/migrations, bounded page worker, registry-bound cancellation, result commit, shutdown/drain behavior and exact-head PostgreSQL evidence before #514 can close. The adjacent JSON is the machine-readable source of truth for the contract values.
