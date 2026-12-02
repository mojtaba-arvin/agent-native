# E-002 v0.1 Go durable job supervisor design

Research issue: #565
Parent: #514
Dependencies: #537 authenticated worker-stop semantics and #548 Go v0.1 HTTP contract (merged into research/reboot-core).

## Scope

Implement the Go/net/http execution host for admitted, server-authored `jobs.submit` work. Keep observable lifecycle semantics equivalent to the Rust supervisor tracked by #556. This is not a benchmark, runtime-selection, or exactly-once external-side-effect claim.

## Required lifecycle

1. Claim only eligible durable job/outbox work for the authenticated tenant using PostgreSQL row locking (`FOR UPDATE SKIP LOCKED`), a bounded lease, worker ownership, and a monotonically increasing fencing token.
2. Validate the server-authored operation against a code-owned allowlist before execution. Stored request payloads are data, never shell commands or executable instructions.
3. Register a generation-bound live execution handle keyed by tenant, job ID, and execution generation before starting the executor. Reject duplicate/stale registrations; unregister only after the goroutine/task is joined.
4. Renew leases while work is active. Fence every completion/failure transition by event ID, worker identity, lease token, and execution generation.
5. Connect #537 stop commands to the exact registered handle. A stop acknowledgement and terminal cancelled state may commit only after the executor confirms termination.
6. Bound worker concurrency, per-job runtime, retries/backoff, and shutdown/drain time. HTTP admission must remain available when the worker is unavailable.
7. On crash/restart, reclaim expired leases with a higher fencing token. Never turn an unconfirmed cancellation into a terminal state or restart cancellation-requested work as ordinary work.

## Initial allowlist

Start with the server-authored `items.rebuild` operation only. Unsupported operations and malformed payloads fail closed with a durable failure outcome. The executor receives no arbitrary shell, network, or plugin capability.

## Required PostgreSQL evidence

- Concurrent workers cannot claim the same live job.
- Lease renewal and expiry/reclaim work; reclaimed work has a higher fencing token.
- Stale worker/generation completion is rejected.
- Exact-handle cancellation waits for termination before the atomic acknowledgement.
- Tenant mismatch, duplicate stop, missing handle, executor error, and cancellation races preserve safe state.
- Crash/restart and bounded shutdown never write false terminal states.
- Preserve raw lifecycle traces, schema/runtime versions, and exact source SHA.

## Non-goals

No exactly-once external side-effect guarantee, capacity/performance claim, benchmark score, or runtime selection. Do not change T02 scoring, candidate weights, or D-0016.
