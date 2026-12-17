# v0.1 Runtime-Selection Completion Plan

**Candidates:** Rust/Tokio + Hyper and Go/net/http only.  
**Decision:** No runtime selected; D-0016 remains **No Selection**.  
**Task state:** GitHub Issues are authoritative.

## Current gate status

- **#514 — durable execution lifecycle and observability:** closed. Its ten canonical children, including Rust #556, Go #565, and parity/observability #566, are complete and were originally integrated into the former `research/reboot-core` base; their history is reachable from current default `main` through the history-preserving migration in PR #934.
- **#483 — fresh matched Rust/Go product workload:** closed. It remains a distinct seven-gate workload acceptance from #514; do not reuse exhausted T32/#209 work or evidence.
- **#484 — decision-grade T02 cohort:** open and blocked until the accepted source artifacts, controlled host, PostgreSQL instances, calibrated load generator, and immutable preregistration are ready.
- **#571 — controlled host and cohort preregistration:** open and the only remaining T02 entry prerequisite. The complete external launcher and image are published; owner-controlled Linux host preflight, cgroup-v2 and PostgreSQL verification, generator calibration, and frozen preregistration remain outstanding. Its contract explicitly forbids installing or registering a GitHub Actions runner on the controlled host.
- **#719 — self-contained external-host benchmark image:** closed complete. The digest-pinned T02 image/runner and reviewed launcher are published; T16 tooling is not a substitute.

## Shared durable-job contract

PostgreSQL is the durable authority. Both candidates must preserve equivalent observable semantics:

### Claim, lease, and fencing

- Claim eligible work in a short bounded transaction using `FOR UPDATE SKIP LOCKED`; never hold a transaction open during execution.
- Use database time for lease decisions.
- Bind every claim, renewal, completion, failure, and cancellation transition to tenant, job, worker owner, and current generation.
- Increment the fencing generation on reclaim; stale owners must not renew or write terminal state.
- Bound batch size, concurrency, lease duration, renewal, runtime, retry count, and backoff.

### Execution and idempotency

- Execute only server-authored, validated, allowlisted v0.1 operations.
- Persisted payloads are data, never code, shell, or tool instructions.
- Register the exact live execution handle by `(tenant_id, job_id, generation)` before work is observable as active; unregister only after the task is joined or process reaped.
- Make local durable effects idempotent and commit business effects, applicable outbox/idempotency state, and final audit atomically where they share PostgreSQL.
- Do not claim exactly-once arbitrary external side effects.

### Cancellation and shutdown

- Cancellation is a request, not proof of termination. Signal the exact generation-bound handle, join/reap it, then commit the durable acknowledgement.
- Resolve cancellation-versus-completion through one durable conditional transition; exactly one terminal state wins.
- On shutdown, stop claiming first, drain to a fixed deadline, then request cancellation and join/reap. Report unresolved work truthfully and allow lease recovery; never mark timed-out work terminal.

### Operational health

- Keep process liveness, HTTP readiness, database readiness, worker progress, and graceful-drain state distinct.
- Expose queue age, claim progress, active executions, lease/reclaim/fencing outcomes, retries, cancellation outcomes, and unresolved shutdown work.
- Use bounded low-cardinality labels. Never expose tenant/job/request identifiers, credentials, payloads, or arbitrary error text in metric labels.

## T02 decision cohort

#484 is a separate Rust-versus-Go capacity decision, not the broader four-candidate E-002 #58 research track.

Before dispatch, verify:

1. #483's seven gates and paired semantic/trace equivalence are accepted on exact source SHAs.
2. #514's lifecycle/readiness acceptance is complete (now closed).
3. #719's digest-pinned T02 image/runner and reviewed launcher are complete and published.
4. #571 verifies the owner-controlled Linux amd64 host, 1-vCPU / 1-GiB cgroup-v2 service envelope, equivalent separately measured PostgreSQL instances, and the 100 completed requests/s open-loop generator at concurrency 32; the host must meet the launcher memory preflight and must not register a GitHub Actions runner.
5. The immutable preregistration pins source/image/config/fixture/toolchain/seed inputs, ten matched repetitions, 5,000 measured requests per candidate, 250 warm-ups, thresholds, failure rules, and D-0015.

Do not dispatch early, substitute GitHub-hosted runners or T16 tooling, change thresholds/weights, or treat missing evidence as zero or a pass. Preserve every failed/invalid run. Apply D-0015 exactly; D-0016 remains **No Selection** unless the full registered decision rule yields a winner.

## Research boundaries

- E-002 #58 remains the broader four-candidate durable-adapter/conformance contract; WASI and BEAM evidence does not enter the T02 Rust/Go cohort.
- E-007 agent-evaluation evidence must retain its own preregistration, evaluator isolation, raw traces, and acceptance boundaries.
- No benchmark result alone establishes production readiness; the repository's EVALUATION.md G0–G6 evidence remains required.

## Research basis

- [PostgreSQL SELECT locking clause](https://www.postgresql.org/docs/current/sql-select.html): `SKIP LOCKED` is suitable for queue-like consumers but intentionally yields an inconsistent view.
- [PostgreSQL explicit locking](https://www.postgresql.org/docs/current/explicit-locking.html): row locks persist to transaction end; keep claim transactions short.
- [PostgreSQL transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html): serialization failures require retry; do not add SERIALIZABLE indiscriminately where a bounded row-lock/CAS protocol suffices.

These sources explain database primitives and their limits; repository-specific acceptance still requires tests and exact-head evidence.
