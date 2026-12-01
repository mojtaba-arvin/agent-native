# Issue #516 — tenant-scoped PostgreSQL read models

## Read contract

The Rust v0.1 production path serves `GET /items/{id}`, `GET /items/by-name/{name}`, and `GET /jobs/{id}` from the asynchronous PostgreSQL adapter. Every query is scoped by the tenant resolved from the signed bearer token; caller-provided tenant data is never an authority source. A resource owned by another tenant returns 403, while an absent resource returns 404. Read handlers do not execute mutation handlers and do not synthesize persisted records.

## Atomic item admission

`POST /items` creates the item read-model row in the same PostgreSQL transaction as its idempotency reservation/result and final audit, matching the registered `repository.write` operation (it does not enqueue a job or outbox event). The committed response stores only the registered Item fields: stable ID and name. Same-key/same-payload replay returns the original identifier and response body without creating another item.

Injected failure after the item write rolls back the item, idempotency reservation/result, and audit together. Retrying after reopening the store creates one complete committed item. Job admission remains a separate `POST /items/rebuild` operation and is covered independently through its durable job/outbox/idempotency path.

## Regression coverage

Real PostgreSQL HTTP tests exercise item lookup by ID and name, job lookup, not-found, cross-tenant denial, same-key replay identity, and item-admission rollback/restart. The read projections expose only the registered Item fields (ID and name); tenant filters remain in the SQL query even after the authorization guard.

## Scope boundary

This is product-readiness work under #514. It does not claim #483 Gate 4 or Gate 5 acceptance, does not alter the T02 workload/candidate cohort, and does not change D-0016. No benchmark or runtime selection is claimed.
