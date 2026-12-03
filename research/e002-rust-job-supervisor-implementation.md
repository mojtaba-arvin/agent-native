# Rust v0.1 job supervisor implementation ledger

Research issue: #556
Implementation branch: `feat/issue-556-rust-v01-job-supervisor`

## Implemented storage slice

The Rust PostgreSQL adapter now has a dedicated `jobs.submit` claim path rather than reusing the generic outbox relay:

- Candidate rows are selected in deterministic order with `FOR UPDATE SKIP LOCKED`, joining the job and outbox records.
- Only queued or expired-running jobs are eligible; cancellation-requested jobs are excluded.
- Claim commits a worker owner, a monotonically incremented outbox lease token, and a bounded lease expiry before execution.
- Renewal is a compare-and-set over event, tenant, worker, lease token, and a still-live lease; it also requires the job to remain running.
- Completion/failure is fenced by the same live lease. The job transition, outbox delivery, and final audit insert share one PostgreSQL transaction. If cancellation has already changed the state, terminal completion returns false without mutating it.
- `V01PostgresStore` exposes the claim, renewal, and finish operations for the supervisor layer.

The outbox lease token is currently the fencing token. It is monotonically incremented per outbox event; a separate per-job execution-generation column, attempt counter, and database-clock lease comparison remain to be implemented before this slice satisfies the full maintainer decision.

## Registry hardening

The existing generation-keyed in-memory handle registry now rejects duplicate live registrations instead of silently replacing an active handle. A regression test covers duplicate registration.

## PostgreSQL test added

`v01_job_claim_reclaim_fences_stale_worker_and_commits_terminal_audit` covers:
- first claim and exclusive live lease;
- expiry and reclaim by another worker with a higher token;
- stale worker completion rejection;
- current worker completion;
- durable terminal state, outbox acknowledgement, and exactly one terminal audit row.

This test requires the repository's PostgreSQL integration environment and must pass on the exact PR head.

## Still open before #556 acceptance

- Add a bounded execution loop and concrete, server-owned `items.rebuild` executor.
- Register the exact `(tenant, job, execution generation)` handle before task execution starts.
- Renew leases while tasks execute; stop and join work on lease loss.
- Wire the same registry into the authenticated #537 stop adapter and make cancellation-vs-completion ordering atomic and tested.
- Implement bounded shutdown/drain with unresolved work left non-terminal.
- Add PostgreSQL concurrency, crash/restart, tenant-isolation, cancellation-race, and SIGTERM/SIGINT tests.
- Persist a per-job execution generation and attempt count, and use database time for lease comparisons as required by the maintainer decision.

No performance result, workload Gate 5–7 acceptance, or runtime selection is implied by this implementation slice.


## Independent execution-generation fence — PR #620

The Rust storage API now persists `execution_generation` separately from the outbox `lease_token`, plus an `attempt_count`. Additive schema evolution keeps existing databases upgradeable. Every successful claim/reclaim increments both job counters in the same transaction that changes the job to running; the claim result carries the generation.

Renewal and terminal completion require the tenant, worker, live lease token, and current execution generation. The PostgreSQL regression test proves that even a worker presenting the newest lease token with an older generation is rejected, and that attempt count advances on reclaim.

This remains a storage/fencing slice. It does not provide the bounded executor, service-owned supervisor loop, live handle registration, cancellation-to-handle integration, bounded shutdown, or crash/restart proof. Exact-head PostgreSQL CI remains required.
