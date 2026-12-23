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

The reference adapters use the same SQL migration, the same PostgreSQL schema,
and the same PostgreSQL transaction boundaries. They do not claim that a framework supplies an ORM, migration system,
or production worker when that capability is an external integration. Those
capability boundaries remain documented in
`../feature-matrix.md` and `../../research/framework-baseline-evidence.md`.

## Contract

- `GET /healthz`: readiness only after the migration has been applied and the
  database is reachable.
- `POST /v1/items`: create a tenant-scoped item with a required non-empty title,
  an optional description, and an idempotency key. Omitted or whitespace-only
  descriptions normalize to `null`; existing title-only clients remain valid.
- `GET /v1/items/{id}`: read only within the authenticated tenant.
- `POST /v1/items/{id}/rebuild`: admit one durable job and one outbox event in
  the same PostgreSQL transaction; return `202` and the stable job ID.
- Test-only bearer tokens map to fixed tenant and permission identities. A
  caller-supplied tenant ID is never trusted.
- Same idempotency key and same request returns the original resource/job.
  Reusing a key with a different request returns `409`.
- Cross-tenant reads return `404`; a read-only principal cannot enqueue work.
- Job admission is tested; no worker execution occurs and no production queue claim is made.

The ordered migrations `schema/001_reference_contract.sql` and
`schema/002_optional_description.sql` are the shared schema source for all
arms. Migration 002 adds the nullable description column without changing the
existing title-only request contract. The Compose migration service applies
both migrations using the dedicated migration credential; running application
containers receive only the least-privileged application DSN. No DSN, token,
or private evaluator data may be written to artifacts or logs.

## Staged candidates

Source adapters are now present for Django, FastAPI, Ruby on Rails, NestJS,
and ASP.NET Core, covering four distinct language ecosystems. All five are
marked `source_ready`, not `smoke_passed`: dependency lock files, immutable
OCI digests, clean-room builds, and retained conformance traces are still
required. These adapters are not considered complete until the dependency locks,
immutable image digests, clean-room builds, and retained conformance traces are
verified.

ASP.NET Core uses the .NET SDK 10.0.405 for builds and the .NET/ASP.NET Core runtime 10.0.16 for execution. These are distinct SDK/runtime version schemes; both build and runtime images use their supported Ubuntu 24.04 Noble variants. Exact pins and source references are in `versions.json` and `image-tags.json`.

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


## CI lock-generation lifecycle

The `E-012 reference app matrix` workflow first generates five dependency lockfiles plus `images.lock.json` and uploads them as an artifact. This generation step does not modify the PR branch and does not publish an image. Commit the six generated lock artifacts to this branch and rerun the workflow; only a reproducible committed lock state enables the five-candidate clean-room smoke matrix. A lock-generation success alone is not application or conformance evidence.


## Runtime image entrypoints

- FastAPI is copied to `/app/reference_app`; its pinned requirements lock is
  installed from that same directory and Uvicorn imports
  `reference_app.main:app`, avoiding a collision with the installed
  `fastapi` framework package.
- The Rails runtime image copies the build-stage Bundler directory
  (`/usr/local/bundle`) and serves the Rack application through Puma. The
  runtime image retains the PostgreSQL client library but not build toolchains.
- NestJS is an ES module package so the pinned Node16 TypeScript module
  resolution and ESM dependency declarations agree. Regenerate its lock with
  the pinned Node/npm toolchain after package metadata changes.
- ASP.NET Core receives an Npgsql connection string (`Host`, `Port`,
  `Database`, `Username`, `Password`); the PostgreSQL URI form used by the
  other adapters is not accepted by Npgsql's connection-string parser.
