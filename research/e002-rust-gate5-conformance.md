# E-002 Rust Gate 5 conformance foundation

Research issue: #483

## Scope

This change carries forward the deterministic V0.1 request schedule and lifecycle-evidence validator onto the current integration base. It formalizes the registered 60/20/10/10 workload mix, seeded ten-request cycles, balanced expected-denial variants, and validation of ordered lifecycle/audit evidence.

## What this proves

- The workload schedule is deterministic for a fixed seed and contains exactly the registered request-class proportions.
- Expected-denial variants are balanced across an even number of ten-request cycles.
- Evidence records are validated for required lifecycle ordering, final audit outcome, and forbidden high-cardinality or sensitive fields.

## What this does not prove

This is a test-harness foundation only. It does not execute the Rust candidate through a live HTTP process, does not prove PostgreSQL behavior, does not prove worker completion/cancellation/restart, and does not consume Rust Attempt 1. Gate 5 remains open until candidate-local black-box HTTP/PostgreSQL evidence is produced on the exact candidate SHA.

## Next acceptance

A separate live runner must start the exact Rust binary with a dedicated PostgreSQL schema, exercise authorized reads, plan validation, durable job admission, expected denials, tenant isolation, idempotency replay/conflict, and audit-failure rollback, then persist raw request traces and a provenance manifest.
