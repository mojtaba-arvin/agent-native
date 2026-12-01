# Issue #516 — tenant-scoped PostgreSQL read models

## Read contract

The Rust v0.1 production path serves `GET /items/{id}`, `GET /items/by-name/{name}`, and `GET /jobs/{id}` from the asynchronous PostgreSQL adapter. Every query is scoped by the tenant resolved from the signed bearer token; caller-provided tenant data is never an authority source. A resource owned by another tenant returns 403, while an absent resource returns 404. Read handlers do not execute mutation handlers and do not synthesize persisted records.

## Atomic item admission

`POST /items` creates an item read-model row and its job/outbox admission in the same PostgreSQL transaction as the idempotency reservation/result and final audit. The committed response stores the item ID, job ID, and queued state. Same-key/same-payload replay returns those original identifiers and response body without creating another item or job.

Injected failure after the item write rolls back the item, job, outbox event, idempotency reservation/result, and audit together. Retrying after reopening the store creates one complete committed admission. This preserves the invariant that a visible item is never detached from its durable admission record.

## Regression coverage

Real PostgreSQL HTTP tests exercise item lookup by ID and name, job lookup, not-found, cross-tenant denial, same-key replay identity, and item-admission rollback/restart. The read projections include the persisted item description and creation timestamp; tenant filters remain in the SQL query even after the authorization guard.

## Scope boundary

This is product-readiness work under #514. It does not claim #483 Gate 4 or Gate 5 acceptance, does not alter the T02 workload/candidate cohort, and does not change D-0016. No benchmark or runtime selection is claimed.
