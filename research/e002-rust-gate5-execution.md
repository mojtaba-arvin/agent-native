# Rust v0.1 Gate 5 execution

Issue: #483

## Purpose

Run the candidate-local Rust Gate 5 black-box workload against the exact checked-out source and an isolated PostgreSQL 16.4 service. This is a functional conformance gate, not a capacity benchmark, a latency SLO measurement, or a runtime-selection result.

## Execution contract

- The workflow checks out the exact PR-head SHA (or exact pushed integration SHA) and verifies `git rev-parse HEAD` against the recorded source SHA.
- The Rust candidate is tested and built with the repository-pinned Rust 1.100.0 toolchain and committed lockfile.
- The runner executes the registered 5,000-request mix at concurrency 32: 3,000 authorized reads, 1,000 validate/plan requests, 500 durable job admissions, and 500 expected denials.
- PostgreSQL uses an isolated `e002_gate5_rust` schema. The runner seeds deterministic fixtures, checks durable audit-before-response behavior, validates job idempotency replay, and injects an audit-write failure to verify rollback and the stable error contract.
- The run retains per-request traces, server logs, the deterministic schedule, a source/config/database/toolchain manifest, and SHA-256 checksums as a 90-day Actions artifact.

## Acceptance boundary

A green workflow is necessary but not sufficient to accept Gate 5. The exact-head artifact must be reviewed for the expected request mix, zero conformance violations, 5,000 raw request observations, durable audit evidence, replay behavior, audit-failure rollback, and complete provenance. Any failure remains recorded and blocks the gate.

This workflow does not execute Gate 6 crash/restart recovery or Gate 7 final evidence review. It does not start Go Attempt 2, calculate a score, run the controlled T02 cohort, or modify D-0016. Those steps remain governed by #483, #484, #514, and #571.
