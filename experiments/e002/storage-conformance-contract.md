# E-002 — Shared durable storage conformance contract v1

**Status:** preregistered contract; SQLite and PostgreSQL reference adapters independently pass their current conformance suites; no product adapter selected and no runtime-candidate adapter parity established.  
**Purpose:** isolate persistence guarantees from runtime/language comparisons.  
**Normative language:** MUST / MUST NOT describe acceptance requirements for this experiment, not a production certification.

## 1. Decision boundary

The E-002 product workload requires an atomic durable outcome for job admission. A successful admission is one logical commit containing:

- the job record;
- exactly one outbox event for that job;
- the idempotency result;
- the corresponding audit outcome.

A candidate MUST NOT return an accepted response before this transaction satisfies the configured durability profile. A log line, in-memory queue, buffered file write, or independent writes to multiple stores do not satisfy this contract.

This contract deliberately does not choose SQLite, PostgreSQL, an embedded KV store, or a distributed database. It defines the behavior each adapter must demonstrate before performance is compared.

## 2. Minimal adapter surface

Each adapter exposes equivalent operations (names are illustrative; wire/API shape is not selected):

1. `append_audit(event)`: append one immutable event and return its durable sequence/identifier.
2. `admit_job(job, outbox_event, idempotency_record, audit_event)`: atomically commit all four records or none.
3. `lookup_idempotency(tenant, operation, key)`: return the canonical request hash and original logical outcome.
4. `read_job(job_id)` and `read_outbox(event_id)`: inspect committed state for conformance and recovery.
5. `claim_outbox(consumer, limit, lease)` and `ack_outbox(event_id, consumer)`: support at-least-once delivery; acknowledgement is not proof of exactly-once external effects.
6. `recover()`: reopen/recover after process termination and expose committed state.

Adapters may have richer internal APIs, but benchmark code must use only this common semantic surface. A no-persistence control benchmark is a separate tier and cannot pass this contract.

## 3. Identity, idempotency and ordering

- Idempotency scope is the tuple `(authenticated_tenant_id, operation_id, idempotency_key)`.
- The canonical request hash is computed from the validated semantic request, with a versioned canonicalization algorithm pinned in the fixture manifest.
- Same scope + same hash returns the original logical outcome and MUST NOT create another job, outbox event, or canonical admission event. The retry attempt still receives its own request ID and a durable audit event recording the replayed outcome.
- Same scope + different hash returns a stable conflict and MUST NOT mutate the original job/outbox/idempotency records; the rejected attempt receives its own durable denial audit event.
- Concurrent requests racing on the same scope are linearizable: exactly one new logical admission may win.
- A retry after an ambiguous client timeout MUST reconcile by the same idempotency key; it MUST NOT invent a new key automatically.
- Request/attempt IDs identify individual attempts and are distinct from the idempotency key.
- Audit events are append-only. The adapter exposes a stable per-tenant or global ordering token sufficient to prove the admission audit event is committed with the job. The exact ordering scope is a design choice, but it must be declared and consistently tested.

## 4. Transaction and durability profile

The conformance profile is **local durable commit**: after an adapter reports success, a process crash or operating-system crash followed by supported recovery MUST preserve the committed transaction. Power-loss guarantees are reported separately because they depend on filesystem, device cache, virtualization and storage configuration.

For each candidate, the run manifest records:
- engine and exact version;
- journal/WAL mode and synchronous/flush settings;
- filesystem and mount options;
- storage medium and virtualization/container boundary;
- transaction isolation and locking mode;
- replication mode, if any;
- backup/recovery assumptions;
- any acknowledged durability downgrade.

A configuration that acknowledges commits before its documented durability point is not equivalent to the profile. Such a mode may be measured as a separately labelled relaxed-durability arm, never silently pooled with the durable arm.

Research basis:
- PostgreSQL documents that `fsync=off` risks unrecoverable corruption after OS/hardware failure and that `synchronous_commit=off` can acknowledge before WAL is safely flushed, allowing recent transactions to be lost after a crash: https://www.postgresql.org/docs/current/runtime-config-wal.html
- SQLite WAL commits append a commit record to the WAL; `synchronous=NORMAL` may omit a sync on each commit and can lose recent transactions after power loss/hard reset, while `FULL` syncs the WAL at each commit: https://www.sqlite.org/wal.html

These are engine-specific mechanisms, not evidence that the engines have identical latency or durability under arbitrary configurations.

## 5. Required conformance tests

Every test runs against each adapter using the same deterministic fixture set.

### Atomicity
1. Commit a valid job admission; verify all four records are visible.
2. Inject failure before transaction begin; verify no records.
3. Inject failure after each logical write but before commit; verify no partial records after recovery.
4. Inject failure at commit; classify outcome as committed or not committed only after recovery, never by assuming the client-side exception means rollback.
5. Kill the process immediately after commit but before response delivery; retry with the same key/hash and verify the original outcome is returned without duplicate job/outbox/admission effects, while the retry attempt is separately audited.

### Idempotency and concurrency
6. Repeat same key/hash sequentially; one job, one outbox event, one canonical admission audit event, plus one audit event per retry attempt.
7. Repeat same key with a different hash; stable conflict, unchanged original job/outbox/idempotency records, and one denial audit event for the conflicting attempt.
8. Race at least 32 concurrent same-key/same-hash requests; exactly one logical admission.
9. Race same-key/different-hash requests; at most one hash wins, all conflicting hashes are rejected.
10. Reuse the same key under another tenant; verify scope isolation.
11. Reuse the same key under another operation; verify scope isolation.

### Audit and recovery
12. Verify audit append-only behavior through adapter-supported mutation attempts.
13. Verify the canonical admission audit record, job, outbox and idempotency result share the same transaction outcome; verify replay/conflict attempt audit records are durable without creating a second logical admission.
14. Reopen the adapter after clean shutdown and after forced process termination.
15. Verify committed sequence/order tokens remain stable after recovery.
16. Make audit storage unavailable; admission fails closed and creates no job/outbox record.

### Outbox delivery semantics
17. Publish event, crash before acknowledgement, redeliver; consumer deduplicates by stable event ID.
18. Consumer applies local effect and records consumed event ID in one local transaction; replay causes no second local effect.
19. Lease expiry allows recovery by another consumer without losing the event.
20. Queue-capacity rejection creates no accepted job and has a durable denial audit event if the audit store is available.

The suite distinguishes adapter guarantees from the delivery system: the storage contract guarantees atomic durable outbox admission, not exactly-once network delivery or exactly-once external side effects.

### Terminal outcome outbox

Every durable terminal transition MUST append exactly one row to the dedicated e002_v01_terminal_outbox in the same PostgreSQL transaction as the job-state transition and its terminal audit/acknowledgement. This applies to normal completion/failure, queued deadline expiry, and exact-generation cancellation/deadline/retry-exhaustion settlement. The uniqueness key is (tenant_id, job_id, execution_generation, cancellation_generation); queued expiry uses generation 0/0, while an executed generation records its exact positive execution and cancellation generations. Each row binds the source submit/stop event ID and a canonical payload. A stale worker, duplicate acknowledgement, or lease timeout without termination proof MUST NOT create a terminal outcome. Terminal-event persistence and job settlement roll back together.

## 6. Common result schema

Each test result records:
- adapter ID, version, configuration hash and source SHA;
- test ID, deterministic seed and attempt ID;
- operation outcome and stable reason code;
- expected and observed record counts;
- canonical request hash and idempotency scope (never credentials);
- transaction/commit duration;
- recovery duration and recovered state;
- injected fault point;
- durability profile and any downgraded guarantees.

A missing measurement is null/unknown, never zero. Failed trials remain in the corpus.

## 7. Benchmark fairness and measurement

Only adapters passing all mandatory atomicity, idempotency, audit and recovery gates enter the durable product benchmark. A candidate cannot trade away correctness to improve p99 or throughput.

Use identical request fixtures, transaction contents, key distributions, concurrency, host, filesystem, and durability profile. Randomize candidate order and run at least ten repetitions after warm-up. Report p50/p95/p99, throughput, CPU, peak memory, transaction/commit latency, recovery time, lock/contention indicators and failure outcomes.

Prefer a dedicated cgroup v2 for whole-process-tree CPU accounting and record `cpu.max`, `cpu.stat` usage/user/system and throttling. The existing 5 ms `/proc` sampler is diagnostic only: it may miss short-lived descendants and is affected by shared-runner noise. Never promote its measurements to a controlled capacity claim.

## 8. Candidate adapter sequence

1. Implement the conformance suite and fixture manifest independently of any engine.
2. Implement one adapter at a time behind the same surface; first reference adapter should be chosen for ease of proving semantics, not presumed performance.
3. Add at least one materially different adapter only after the contract tests are stable.
4. Run conformance and fault injection before performance tests.
5. Keep no-persistence control-plane results separate from durable product-tier results.
6. Do not choose a default storage engine until adapter parity and controlled measurements exist.

## 8.1 Executable SQLite reference adapter (2026-11-18)

`experiments/e002/sqlite_reference_adapter.py` uses a file-backed SQLite WAL database with `synchronous=FULL`; job, outbox, tenant+operation-scoped idempotency result, and admission audit commit in one transaction. Its 24-test suite passed in [workflow 44339334484](https://github.com/mojtaba-arvin/agent-native/actions/runs/44339334484).

Coverage includes pre-commit rollback at each logical write boundary, same-key replay/conflict, tenant and operation isolation, 32-way same-hash and different-hash races, real process termination after commit but before response, audit-outage fail-closed behavior, append-only audit, and fenced outbox lease/ack.

## 8.2 Executable PostgreSQL reference adapter (2026-11-18)

`experiments/e002/postgres_reference_adapter.py` implements the same contract against PostgreSQL 16.4 with `fsync=on`, `synchronous_commit=on`, versioned canonical hashing, and transaction-scoped advisory locks for idempotency scope. Its 9-test suite passed in [workflow 44345013099](https://github.com/mojtaba-arvin/agent-native/actions/runs/44345013099), using pinned psycopg 3.2.9.

It covers atomic admission, rollback at every pre-commit write boundary, same-key replay/conflict, tenant+operation isolation, 32-way same-hash and different-hash races, process crash after commit/before response, audit outage fail-closed, append-only audit, and fenced outbox lease/ack.

These two adapters establish useful single-node reference evidence, not a product database choice. They do not certify power-loss behavior, replication, online migration, backup/PITR, or multi-node linearizability. No Go/Rust/WASI/BEAM runtime adapter parity is claimed. The shared generated-trace gate now passes across 25 deterministic seeds (60 operations each; 1,500 total) in [workflow 44345013099](https://github.com/mojtaba-arvin/agent-native/actions/runs/44345013099). It compares status sequences, replay/conflict outcomes, record counts, outbox claim/ack, expired-lease reclaim, stale-owner acknowledgement fencing and canonical digests. Four injected failures (after job, outbox, idempotency, and audit writes) produce identical zero-state rollback on both engines. A real subprocess exit after commit/before response also reconciles identically after reopening both stores in [workflow 44345013099](https://github.com/mojtaba-arvin/agent-native/actions/runs/44345013099). Remaining correctness work is broader property-based generation, lease-expiry fault traces, and power-loss/replication evidence before performance ranking.

## 9. Explicit non-goals

This contract does not establish multi-region durability, consensus, exactly-once message delivery, global ordering across shards, backup/PITR policy, tenant encryption-at-rest, online schema migration, or production operational readiness. Those require separate experiments and threat/failure models.

## Product-path job lifecycle extension (D-0015)

The v0.1 product path uses an absolute job deadline and exact execution-generation fencing. These are product semantics, not the legacy T07/T08 `GET /work` transport probe.

- Admission resolves same-key/same-payload replay and same-key/different-payload conflict before checking capacity. A new unique admission at global capacity is rejected with HTTP 429, `RateLimited`, and reason `durable_work_queue_at_capacity`; it does not create an accepted job.
- The absolute deadline is fixed at admission to 3,600 seconds. The worker's process wall clock is not authoritative; admission timestamps are derived from PostgreSQL transaction time.
- Global limits are 1,000 outstanding jobs and 16 running jobs. A job in `cancellation_requested` still occupies its running slot until the exact execution generation is confirmed stopped.
- `execution_generation` fences worker claims, page writes, lease renewal, and completion. `cancellation_generation` fences stop commands and acknowledgements. A stale generation must not mutate or terminalize the job.
- Stop commands persist a closed terminal intent/reason pair: `cancelled/manual_cancellation`, `expired/deadline_expired`, or `failed/retry_exhausted`. The worker acknowledgement must echo the same pair and exact `execution_generation`.
- A running deadline supervisor requests stop for the current execution generation when the absolute deadline is reached. Retry exhaustion requests stop for the third execution generation only after its lease expires; it must not start a fourth execution.
- A lease timeout by itself is not proof that the old worker process stopped. The job remains `cancellation_requested` and capacity remains held until an exact-generation termination acknowledgement or a durable host/process reaper proof exists.
- Terminal settlement is one transaction: transition the job to its requested terminal state, acknowledge the stop command and original submit outbox event, and append one reason-specific audit record. Completion and stop settlement race on the same job row and generation fence; exactly one terminal transition may win.

Implementation status on 2026-12-23: Draft PR #1108 extends the Go/Rust deadline, retry-exhaustion, and exact-generation stop path with process-incarnation capture and a durable trusted reaper. Each claim persists host identity, boot ID, PID namespace, PID, and Linux process-start token in the same transaction as the execution-generation increment. The reaper checks procfs only when it has a matching host identity and, for same-boot checks, the same PID namespace. It accepts process absence, PID reuse, or zombie exit. A boot-ID change is accepted only when `AGENT_NATIVE_REAPER_HOST_ID` is configured with a stable operator-owned host identity; runtime-derived machine-id/hostname is deliberately insufficient to prove reboot. The proof ledger, terminal transition, submit/stop outbox acknowledgements, audit, and unique terminal-outcome event commit atomically. Duplicate proof replay is idempotent. Go PostgreSQL tests and Rust PostgreSQL lifecycle coverage have been added; exact-head CI remains the acceptance source and has not yet been declared green. Keep PR #1108 in Draft and keep `SUITE_EXECUTOR_READY=false` until exact-head conformance and the candidate-neutral suite in Issue #1079 pass. No T02 cohort, image publication, or runtime selection is authorized by this document.

### Implemented reaper-proof contract — acceptance pending

A reaper proof is independent of lease expiry and identifies the exact process incarnation that owned the last execution:

- Exact target: tenant, job, `execution_generation`, `cancellation_generation`, stop-event ID, and original worker identity.
- Process identity: host identity, boot ID, PID-namespace identity, PID, and OS process-start token. PID alone is insufficient because it can be reused.
- Evidence: the trusted same-host reaper reads the exact `/proc/<pid>/stat` entry. A missing process, a changed start token (PID reuse), or a zombie/exited process proves that the stored incarnation is no longer executing. A live matching process is deferred.
- Scope: same-boot proof requires the same host identity and PID namespace. Reboot proof additionally requires the stable operator-owned `AGENT_NATIVE_REAPER_HOST_ID`; runtime-derived IDs cannot authorize reboot settlement. If the process is on another host or OS identity cannot be checked, leave the job in `cancellation_requested` and retain capacity.
- Durability: persist the proof with a unique proof ID and exact generation binding. Terminal settlement validates the stored process identity and atomically writes terminal state, submit/stop outbox acknowledgements, terminal audit, and exactly one terminal-outcome event. Duplicate proof replay is idempotent.
- Failure mode: missing/malformed/stale identity, out-of-range PID, cross-host, cross-namespace, mismatched-generation, permission/probe failure, or a live matching process fails closed; none may release capacity or mark a job `expired`/`failed`.

The implementation is present in PR #1108. Its exact-head PostgreSQL conformance, crash-recovery, and duplicate/rollback coverage must pass before this issue can close or the reaper can be treated as accepted.
