# Rust E-002 worker observability implementation

Research issue: #660
Shared contract: [E-002 v0.1 worker observability contract](e002-worker-observability-contract.md)
Go reference: [Go worker observability implementation](e002-go-job-supervisor-implementation.md)

## Implementation map

The Rust runtime keeps bounded counters and gauges in `WorkerObservability`, shared through `Arc` between the Tokio supervisor and Hyper request handlers.

| Contract signal | Rust source and observation point |
|---|---|
| Process liveness | Authenticated internal health handler responds while the HTTP process is serving |
| HTTP readiness | Bounded PostgreSQL readiness probe succeeds |
| Database readiness | `V01PostgresStore::ping` executes `SELECT 1` |
| Worker readiness | Worker enabled, database ready, and successful/empty claim-loop progress no older than five seconds |
| Claim outcomes/progress | Supervisor records successful, empty, and failed claim iterations |
| Queue age | Tenant-scoped oldest queued or expired-lease `jobs.submit` age query |
| Active executions | Increment before task spawn; decrement on task completion or join failure |
| Lease/fencing | Renewal success/failure, database failure distinction, stale-fence rejection, and reclaim token |
| Execution duration | Fixed `items.rebuild` class, success/failure counters, sum, and bounded histogram buckets |
| Retry | Bounded executor failure count |
| Cancellation | Authenticated stop-adapter acknowledgement and deferral totals |
| Drain | Shutdown start, elapsed drain duration, drained/unresolved outcome, and unresolved handle count |

## HTTP and authorization boundary

- `GET /internal/worker/health` returns separate process, HTTP, database, and worker readiness plus bounded claim freshness, active execution count, and shutdown state.
- `GET /internal/worker/metrics` exposes Prometheus text format.
- Both endpoints require exactly one Authorization header containing the existing signed worker bearer capability.
- The principal must be authorized for both `jobs.submit` and `jobs.stop`; missing, duplicate, malformed, invalid, or insufficient credentials fail closed.
- Database probes are bounded by 500ms request timeouts. Queue age is evaluated only for the authenticated principal's tenant.
- Metrics use fixed service/runtime/operation/outcome/reason dimensions. No tenant, job, event, request, worker, payload, credential, or raw-error values are emitted.

## Readiness semantics

An empty successful claim refreshes worker progress: an idle queue is healthy when the claim loop is still running. A failed claim does not refresh progress. Worker readiness degrades when the worker is disabled, PostgreSQL is unavailable, or successful claim-loop progress is stale. HTTP readiness remains independent of worker progress so a degraded worker does not automatically disable durable HTTP admission.

The five-second freshness bound is intentionally larger than the default 500ms poll cadence. It is a liveness threshold, not a latency or throughput SLO.

## Verification and evidence boundary

The Rust unit tests cover idle-versus-stalled readiness, failed-claim progress behavior, fixed-label redaction, execution duration exposition, and bounded shutdown counters. The shared E-002 conformance test asserts that Rust routes, authorization checks, PostgreSQL probes, and every canonical metric name remain wired.

The exact-head Agent Native CI and T16 preflight exercise the Rust runtime, PostgreSQL supervisor lifecycle, container image, and shared acceptance contracts. A successful CI run is implementation evidence only; it is not a capacity benchmark, production SLO, or runtime-selection decision.

## Explicit limitations

- The histogram uses finite buckets at 0.1, 0.5, 1, 5, and 30 seconds plus +Inf; it does not claim statistically representative workload distributions.
- Retry is a bounded aggregate of execution failures, not an externally observed retry-delivery guarantee.
- The HTTP readiness gauge reflects the listener's ability to answer and the durable database dependency; it is not a promise that every application route is healthy.
- Shutdown drain metrics report only handles tracked by this process. Durable non-terminal jobs remain reclaimable through the existing lease protocol.
- No performance, capacity, exactly-once external side-effect, availability, or production-readiness claim follows from these signals alone.
