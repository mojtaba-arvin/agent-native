# E-002 v0.1 worker observability contract

Research issue: #566

## Purpose

Rust/Tokio+Hyper and Go/net/http must expose equivalent operational health and lifecycle signals. Process liveness alone is not proof that the worker is healthy.

## Readiness model

The four readiness signals remain distinct:
- **Process liveness:** the event loop responds; this proves neither database health nor worker progress.
- **HTTP readiness:** the listener and durable HTTP admission dependencies are ready.
- **Database readiness:** a bounded PostgreSQL health query succeeds.
- **Worker readiness:** the worker is enabled, the database is ready, and claim-loop progress is recent.

An empty claim is progress. A healthy idle queue is not the same as a stalled claim loop. Worker degradation must not disable durable HTTP admission.

The authenticated internal health representation is `GET /internal/worker/health`; the Prometheus text exposition is `GET /internal/worker/metrics`. Both endpoints require the same signed worker capability. It returns only bounded process/http/database/worker readiness, claim-loop freshness, active execution count, and shutdown drain state. It must not expose tenant/job/event identifiers, payloads, names, credentials, or raw errors.

## Metric label policy

Allowed label dimensions are fixed enums:
- `service`: `agent-native`
- `runtime_candidate`: `rust` or `go`
- `operation_class`: `items.rebuild`, `jobs.stop`, or `other`
- `outcome`: `success`, `failure`, `empty`, `deferred`, `reclaimed`, or `unresolved`
- `reason_class`: `none`, `database`, `lease_lost`, `cancelled`, `timeout`, `unsupported_operation`, `executor`, or `unknown`

Never use tenant, job, request, event, worker, payload, credential, raw error, or arbitrary string values as metric labels. Ordinary logs must also exclude sensitive identifiers and raw payload/error content. Per-job diagnostics belong only in access-controlled audit/evidence records.

## Canonical metrics

The machine-readable contract defines separate process, HTTP, database, and worker readiness gauges; claim count and claim-loop progress; oldest eligible queue age; active executions; lease renewal, reclaim, and fencing rejection; execution duration; retry; cancellation; drain duration; and unresolved live handles.

Both runtimes must use the exact same metric names, types, and label dimensions from `worker-observability-contract.json`. New high-cardinality labels are not permitted.

## Shutdown

Stop claiming new work, allow bounded page transactions to commit or roll back, and join execution tasks. Work not proven terminal remains non-terminal and is reclaimed only after lease expiry. Shutdown never writes a false completed/cancelled state.

## Required conformance fixtures

- healthy idle versus stalled claim loop
- database unavailable versus worker disabled
- empty claim, claim error, lease renewal, reclaim, and fencing rejection
- execution success/failure, retry, and bounded concurrency
- cancellation requested, confirmed, and deferred
- shutdown drained, cancelled, and unresolved

## Evidence boundary

The JSON and static tests define the shared contract; they do not prove runtime instrumentation. Rust and Go must expose equivalent readiness transitions, metrics, redaction behavior, and shutdown outcomes. Exact-head PostgreSQL integration tests and operational health probes remain required in #566. No exactly-once external side-effect, capacity, performance, or runtime-selection claim follows from these signals.
