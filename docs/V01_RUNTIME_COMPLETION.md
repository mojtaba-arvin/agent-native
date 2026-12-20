# v0.1 Runtime-Selection Completion Plan

**Candidates:** Rust/Tokio + Hyper and Go/net/http only.  
**Decision:** No runtime selected; D-0016 remains **No Selection**.  
**Task state:** GitHub Issues are authoritative.

## Current gate status — 20 December 2026

- **#514 — durable execution lifecycle and observability:** closed. Its ten canonical children, including Rust #556, Go #565, and parity/observability #566, are complete and were originally integrated into the former `research/reboot-core` base; their history is reachable from current default `main` through the history-preserving migration in PR #934.
- **#483 — fresh matched Rust/Go product workload:** closed. Its seven-gate workload acceptance and paired semantic/trace equivalence are complete.
- **#571 — controlled host and cohort preregistration:** closed. The owner-controlled Linux amd64 host, cgroup-v2 envelope, equivalent separately measured PostgreSQL instances, open-loop generator calibration, immutable preregistration, measured execution, publication, receipt verification, and ownership-checked cleanup are complete for attempt `20261219T190520Z-f1be6c850209`. The host plan forbids installing or registering a GitHub Actions runner on that host; the completed measured operation used no Actions runner.
- **#1067 — candidate payload and ecosystem evidence:** complete through [PR #1069](https://github.com/mojtaba-arvin/agent-native/pull/1069). Complete candidate-attributable payloads are Rust **12,434,928 B** and Go **14,801,200 B**; provisional ecosystem scores are **3.0/5** each. Neither result alone selects a runtime.
- **#1066 — immutable T02 evidence adapter:** complete and closed through [PR #1071](https://github.com/mojtaba-arvin/agent-native/pull/1071), merged at main SHA `19515a6db89390a199e3aacd834f97eca620be5b`. Its exact-release analysis run [#50596030377](https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377) and [artifact 17353936055](https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377/artifacts/17353936055) verify the published receipts, raw and redacted preregistration digests, pinned runner/workload source, ten pairs, and twenty measured runs. The report correctly remains `no_selection`.
- **#484 — final D-0015 decision gate:** remains blocked and open because the frozen cohort lacks `startup_ms`, per-run `failure_assertions_passed/total` for the complete registered failure suite, and a preregistered `bootstrap_seed`. The immutable adapter and D-0016 follow-up record are complete; the report preserves these omissions as missing and returns `no_selection`. Rust also fails the per-run throughput threshold in pair-03; Go passes throughput in all ten runs. No score, paired bootstrap, or sensitivity analysis is valid with the missing inputs. Any future cohort requires a new preregistration and separate authorization.
- **#719 — self-contained external-host benchmark image:** closed complete. The digest-pinned T02 image/runner and reviewed launcher are published; T16 tooling is not a substitute.

The [preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517) and [measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209) bind source `c29572fc6e9588feed6fb6085d39a548a88e5938` to immutable image `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`. The measured archive SHA-256 is `c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc`.

**D-0016 remains No Selection. Do not rerun the installer or measured cohort for this attempt.** A new cohort would require a new preregistration and separate authorization; it is not needed to record the current no-selection outcome.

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

## T02 decision cohort — completed controlled-host attempt

#484 is a separate Rust-versus-Go capacity decision, not the broader four-candidate E-002 #58 research track.

The published attempt satisfied the dispatch prerequisites:

1. #483's seven gates and paired semantic/trace equivalence were accepted on exact source SHAs.
2. #514's lifecycle/readiness acceptance was complete.
3. #719's digest-pinned T02 image/runner and reviewed launcher were complete and published.
4. #571 verified the owner-controlled Linux amd64 host, 1-vCPU / 1-GiB cgroup-v2 service envelope, equivalent separately measured PostgreSQL instances, and the 100 completed requests/s open-loop generator at concurrency 32; the host met the launcher memory preflight and did not register a GitHub Actions runner.
5. The frozen preregistration pinned source/image/config/fixture/toolchain/seed inputs, ten matched repetitions, 5,000 measured requests per candidate, 250 warm-ups, thresholds, failure rules, and D-0015.

The dispatch contract was executed once and the measured evidence was published. Do not rerun the cohort, substitute GitHub-hosted runners or T16 tooling, change thresholds/weights, or treat missing evidence as zero or a pass. Preserve every failed/invalid run. Apply D-0015 exactly. The missing startup, failure-assertion, and bootstrap-seed inputs prevent the complete decision rule from yielding a winner; D-0016 remains **No Selection**.

## Research boundaries

- E-002 #58 remains the broader four-candidate durable-adapter/conformance contract; WASI and BEAM evidence does not enter the T02 Rust/Go cohort.
- E-007 agent-evaluation evidence must retain its own preregistration, evaluator isolation, raw traces, and acceptance boundaries.
- No benchmark result alone establishes production readiness; the repository's EVALUATION.md G0–G6 evidence remains required.

## Research basis

- [PostgreSQL SELECT locking clause](https://www.postgresql.org/docs/current/sql-select.html): `SKIP LOCKED` is suitable for queue-like consumers but intentionally yields an inconsistent view.
- [PostgreSQL explicit locking](https://www.postgresql.org/docs/current/explicit-locking.html): row locks persist to transaction end; keep claim transactions short.
- [PostgreSQL transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html): serialization failures require retry; do not add SERIALIZABLE indiscriminately where a bounded row-lock/CAS protocol suffices.

These sources explain database primitives and their limits; repository-specific acceptance still requires tests and exact-head evidence.
