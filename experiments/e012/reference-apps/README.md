# E-012 clean-room reference applications

This directory contains runnable, framework-specific HTTP adapters for the E-012
candidate-neutral service contract. These are experimental fixtures, not product
dependencies, framework rankings, or production deployment templates.

## Controlled comparison

Every candidate must expose the same public contract and use the same PostgreSQL
schema, test identities, request budgets, health/readiness behavior, and durable
job-admission semantics. The framework is responsible for routing, request
validation, dependency/auth composition, and its normal application lifecycle.
The database contract is intentionally held constant so that differences in
framework behavior are not confused with differences in data shape or queue
semantics.

The reference adapters use the same SQL migration and PostgreSQL transaction
boundaries. They do not claim that a framework supplies an ORM, migration system,
or production worker when that capability is an external integration. Those
capability boundaries remain documented in
`../feature-matrix.md` and `../../research/framework-baseline-evidence.md`.

## Contract

- `GET /healthz`: readiness only after the migration has been applied and the
  database is reachable.
- `POST /v1/items`: create a tenant-scoped item with a required non-empty title
  and an idempotency key.
- `GET /v1/items/{id}`: read only within the authenticated tenant.
- `POST /v1/items/{id}/rebuild`: admit one durable job and one outbox event in
  the same PostgreSQL transaction; return `202` and the stable job ID.
- Test-only bearer tokens map to fixed tenant and permission identities. A
  caller-supplied tenant ID is never trusted.
- Same idempotency key and same request returns the original resource/job.
  Reusing a key with a different request returns `409`.
- Cross-tenant reads return `404`; a read-only principal cannot enqueue work.
- Job admission is tested; no worker execution or production queue claim is made.

The schema in `schema/001_reference_contract.sql` is the single migration
source for all arms. Each arm must run it through a migration step using the
migration credential; the running application receives only the least-privileged
application DSN. No DSN, token, or private evaluator data may be written to
artifacts or logs.

## Staged candidates

Source adapters are now present for three distinct language/framework
ecosystems: Django, Ruby on Rails, and NestJS. They are marked
`source_ready`, not executable or conformant: dependency lock files, immutable
OCI digests, clean-room builds, and retained conformance traces are still
required. FastAPI and ASP.NET Core remain planned candidates in the E-012
first-tranche matrix. This staging meets the issue's minimum of three
ecosystems without silently dropping the two remaining planned candidates.

Runtime and framework versions are pinned in `versions.json`. Dependency lock
files and immutable OCI image digests must be committed before a conformance
run is considered evidence. A tag-only image or an unlocked dependency
resolution may be used only by the lock-generation step, never by the accepted
smoke run.

## Evidence rules

The CI matrix must retain, per candidate:

- exact source SHA, framework/runtime versions, dependency lock hashes, and
  OCI image digests;
- sanitized build and startup logs;
- the raw E-012 conformance trace and a summary derived from it;
- failure output and container logs even when a candidate fails;
- PostgreSQL migration and least-privilege checks.

No trace may contain bearer tokens, DSNs, credentials, or evaluator-only data.
A failed candidate remains a failed/ineligible outcome; it is not retried
selectively to manufacture a green matrix. The experiment is not a real-agent
cohort and does not change model/runtime selection. E-007 evaluator custody
and authorization in Issue #15 remain separate gates.
