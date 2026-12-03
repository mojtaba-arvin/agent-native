# E-002 v0.1 worker observability contract

Research issue: #566

## Purpose
Rust/Tokio+Hyper and Go/net/http must expose equivalent operational health and lifecycle signals. Process liveness alone is not proof that the worker is healthy.

## Metric label policy
Allowed labels: `runtime` (rust/go), `operation` (items.rebuild), `outcome` (success/failure/deferred/confirmed/unresolved), and a fixed `reason` allowlist. Never use tenant, job, event, item, principal, request, credential, payload, item name, or raw error values as metric labels. Ordinary logs must not contain those values either.

## Canonical metrics
- `agent_native_worker_ready` — gauge; 1 only when startup, database, and claim-loop health are current.
- `agent_native_worker_database_connected` — gauge.
- `agent_native_worker_claim_loop_last_success_timestamp_seconds` — gauge.
- `agent_native_worker_claim_total` — counter by runtime/operation/outcome.
- `agent_native_worker_lease_renewal_total` — counter by runtime/outcome.
- `agent_native_worker_lease_reclaim_total` — counter by runtime.
- `agent_native_worker_fencing_rejection_total` — counter by runtime/reason.
- `agent_native_worker_execution_active` — gauge by runtime.
- `agent_native_worker_execution_duration_seconds` — histogram by runtime/operation/outcome.
- `agent_native_worker_queue_age_seconds` — histogram by runtime/operation.
- `agent_native_worker_retry_total` — counter by runtime/reason.
- `agent_native_worker_cancellation_total` — counter by runtime/outcome.
- `agent_native_worker_shutdown_drain_total` — counter by runtime/outcome.

## Readiness semantics
- `ready`: database connected, supervisor started, and claim loop completed a successful iteration within the configured freshness window.
- `degraded`: HTTP admission may still durably accept work, but worker is unavailable, database disconnected, or claim-loop progress is stale.
- `stopping`: no new claims; active bounded page transactions finish or roll back.
- Queue idle is healthy when the claim loop progresses and no eligible work exists.
- HTTP admission readiness is separate from worker readiness.

## Health endpoint
Both runtimes expose the same authenticated internal representation at `GET /internal/worker/health`. It requires a signed worker capability and returns only status, runtime, database state, claim-loop state, active execution count, and shutdown counts (drained/reclaimable/unresolved). No tenant/job/event identifiers, payloads, names, credentials, or raw errors.

## Shutdown
Stop claiming, let bounded page transactions finish or roll back, and join tasks. Work not proven terminal remains non-terminal and is reclaimed only after lease expiry. Never write a false completed/cancelled state.

## Evidence boundary
This contract is normative for both runtimes. Static tests do not prove instrumentation; exact-head PostgreSQL integration tests and operational health probes remain required in #566.
