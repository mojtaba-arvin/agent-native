# E-002 v0.1 `items.rebuild` operation contract

Research issue: #612

## Decision

The first v0.1 executable operation is `items.rebuild`. It rebuilds a tenant-scoped PostgreSQL item-catalog projection from immutable v0.1 item rows. The source rows remain authoritative; the projection is derived and rebuildable.

## Trust boundary

The public request is an empty JSON object. The server authors the durable `items.rebuild` operation payload. Tenant, job, event, lease, and execution-generation identity come from durable records, never caller-controlled payload fields. Unknown request fields and unsupported operations fail closed. No shell, network, plugin, or dynamic-code execution is available to this operation.

## Bounded durable effect

The worker materializes at most 100 source rows per transaction into a revisioned tenant catalog projection. Each page commits its projection rows and cursor atomically. Retries resume the same job revision and are idempotent. Publication is monotonic so an older concurrent rebuild cannot replace a newer active revision. Cancellation is checked between pages; a cancellation acknowledgement is not terminal until the executor has stopped and joined.

## Stable outcome

The result records the operation, job/revision identity, projected row count, published revision, and stable terminal status/error code. Tenant/job/request identifiers and payloads are not metric labels or ordinary log fields. Per-job diagnostics belong in access-controlled audit/evidence records.

## Shared runtime requirements

Rust and Go must consume the same machine-readable JSON contract and scenario set. Each implementation must prove tenant isolation, page bounds, atomic cursor/projection commits, retry/resume idempotency, monotonic publication, cancellation checkpoints, and identical stable outcomes using PostgreSQL integration tests. Their execution-generation fence is independent from the outbox lease token.

## Evidence boundary

The adjacent JSON and Python regression tests validate the normative contract shape and static invariants only. They do not prove PostgreSQL behavior or either runtime executor. Runtime implementation and parity evidence remain in #556 and #565. No benchmark or runtime-selection claim follows from this contract.
