# v0.1 worker observability contract

Version: 1  
Owners: Rust/Tokio+Hyper (#556), Go/net/http (#565), observability acceptance (#566)

## Purpose

Define equivalent, low-cardinality health and lifecycle observations for both v0.1 supervisors. Process liveness, HTTP readiness, database readiness, and worker readiness are separate signals. Durable HTTP admission must remain available when the worker is degraded or unavailable; the service must report that degraded worker state explicitly rather than hiding it or treating process uptime as queue health.

## Readiness semantics

- **Liveness**: the process event loop is responsive. It does not assert database or worker health.
- **HTTP readiness**: listener and HTTP admission path are initialized and the database dependencies required by the HTTP contract are reachable.
- **Database readiness**: the supervisor's PostgreSQL connection can execute a bounded health query.
- **Worker readiness**: the worker is enabled, its claim loop has made recent progress, and the database is reachable. A successful empty claim counts as progress; an idle queue is healthy.
- **Degraded worker**: worker readiness is false while liveness and HTTP readiness may remain true. Do not remove durable admission merely because the executor loop is unavailable.
- **Shutdown**: stop claims first; report drained, cancelled-and-joined, or unresolved work separately. An unresolved handle is never counted as a terminal success or cancellation.

## Metric contract

Export separate boolean readiness gauges for process liveness, HTTP readiness, database readiness, and worker readiness. A readiness gauge is `1` when that signal is healthy and `0` otherwise; worker readiness must not be folded into HTTP readiness.

All metrics are bounded and use only the label dimensions listed in the JSON contract. Implementations must not add labels dynamically.

- Claim loop: total claims by outcome, last successful claim-loop progress timestamp, oldest eligible queue age, and active executions.
- Leases: renewal outcomes, expiry/reclaim count, and stale-owner/fencing rejection count.
- Execution: duration and terminal outcome by fixed operation class; retries and backoff by fixed reason class.
- Cancellation: requested, confirmed, and deferred outcomes; confirmation is emitted only after the exact task/process is joined or reaped. Deferred reasons use fixed classes (`cancelled`, `lease_lost`, `timeout`, `database`, `unknown`); an unrecognized internal reason is never counted as a cancellation.
- Shutdown: drain duration, drained/cancelled/unresolved counts, and unresolved live-handle gauge.

Queue age and lease state must use database-authoritative timestamps. A successful empty poll refreshes claim-loop progress, so a healthy idle queue is distinguishable from a stalled loop.

## Cardinality and privacy boundary

Allowed labels: service, runtime candidate, fixed operation class, outcome, and fixed reason class. Do not put tenant IDs, job IDs, request IDs, event IDs, worker IDs, payload fields, credentials, raw errors, or arbitrary strings into metric labels. Ordinary logs contain stable reason codes and aggregate lifecycle facts only. Per-job diagnostics remain in access-controlled audit/evidence records with the existing redaction rules.

## Cross-runtime acceptance fixtures

Run the same deterministic lifecycle scenarios against Rust and Go and compare the semantic observations, not internal implementation details:

1. healthy idle queue versus stalled claim loop;
2. database unavailable versus worker disabled;
3. successful claim, empty claim, claim error, lease renewal, expiry/reclaim, and stale fencing rejection;
4. execution success/failure/retry with bounded active count;
5. cancellation requested, confirmed after join, and deferred because the exact handle is missing;
6. shutdown drained, shutdown cancelled-and-joined, and shutdown with unresolved work.

Tests must assert bounded label sets, absence of tenant/job/request/payload values in labels and ordinary logs, and equivalent readiness/outcome semantics. Preserve exact source SHA and fixture/schema versions for both candidates.

## Non-goals

No exactly-once arbitrary external side-effect guarantee, capacity claim, performance score, or runtime selection. This contract does not authorize new executable job operations.
