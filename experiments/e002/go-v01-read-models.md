# Go v0.1 tenant-scoped read-model storage

## Contract slice

The Go candidate's generic durable adapter is extended with a tenant-scoped v0.1 item catalog and read operations while preserving its existing generic jobs, idempotency, outbox, and audit tables.

- `e002_v01_items` stores UUID item IDs, tenant IDs, names, and creation timestamps. A unique constraint prevents duplicate names within one tenant while allowing different tenants to use the same name.
- Item creation inserts the item and its final audit row in one serializable transaction with `synchronous_commit=on`.
- Item reads by ID and by name use a repeatable-read transaction and commit the final audit row before returning a result.
- Job reads are scoped by tenant and commit their audit row in the same transaction.
- Read outcomes distinguish `found`, `not_found`, and `tenant_mismatch`. Foreign-tenant data is never returned; a mismatch audit contains only the requested identifier/name and outcome.
- Malformed UUIDs are treated as not-found without issuing a database UUID cast.
- Duplicate tenant/name creation is audited as a conflict and returns `ErrConflict`.

## Transaction failure model

Item creation exposes fault-injection boundaries before transaction begin, before/after item insert, before/after audit insert, and before commit. Tests assert that both item and audit rows roll back at every pre-commit boundary.

Read paths do not mutate jobs, outbox, idempotency, or cancellation state. The HTTP layer remains responsible for principal/capability authorization and mapping storage outcomes to the v0.1 status contract.

## Scope boundary

This is the Go storage prerequisite for #548. It does not wire HTTP routes, implement cancellation generations/stop-outbox semantics (#550), run worker execution, or make performance/candidate-selection claims.
