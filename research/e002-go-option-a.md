# Go v0.1 Option A idempotency implementation note

**Status:** implementation PR #579 is under validation. This note is a design/traceability artifact, not acceptance evidence. PostgreSQL-backed CI must pass on the exact PR head before #568 can be considered complete.

## Canonical boundary

The v0.1 mutation routes use the machine-readable contract in `experiments/e002/v01-rust-go-control-plane.json`:

- `items.create` — tenant + operation + idempotency key; request digest is the canonical hash of the item-create payload.
- `jobs.submit` — tenant + operation + idempotency key; request digest includes the operation ID and canonical job payload.
- The unique reservation row is created before business effects. The transaction that inserted it is the only owner.
- A contender whose INSERT conflicts reads the committed stored response in a fresh READ COMMITTED statement snapshot.
- Same digest replays the stored outcome without repeating the item/job/outbox mutation. Different digest returns conflict without repeating business effects.
- The replay or conflict request writes its own final audit in the same transaction before the HTTP response.

## Go implementation mapping

| Contract step | Go implementation |
|---|---|
| Unique owner election | `storage.reserveV01IdempotencyTx` uses INSERT ... ON CONFLICT DO NOTHING and RowsAffected |
| Committed response lookup | `storage.loadV01IdempotencyResultTx` runs after the conflicting INSERT in a fresh statement |
| Item mutation | `PostgresAdapter.CreateItemIdempotent` |
| Job + outbox mutation | `PostgresAdapter.AdmitJob` for `jobs.submit` |
| Stored response | `e002_v01_idempotency_results` via `storeV01IdempotencyResultTx` |
| Durable audit | `insertAuditTx` before transaction commit |
| Legacy key continuity | First owner transaction upgrades existing item/job idempotency rows into the v0.1 stored-response table |

The generic E-002 operations that are not `jobs.submit` retain their existing adapter idempotency path; this PR does not silently change their protocol.

## Verification matrix added in PR #579

- 32 concurrent same-key item creates: one item, one legacy item key, one reservation, one stored response, and one audit per request.
- 32 concurrent same-key job submissions: one job, one outbox event, one idempotency record, one reservation, one stored response, and one audit per request.
- Same-key/different-digest job submission: conflict, no second job/outbox, and a final conflict audit.
- Pre-commit failure: reservation and all business/result/audit effects roll back; a retry can become owner.
- Commit-before-response failure: retry replays the committed result without creating a second job/outbox.
- Legacy item/job keys: first Option A request upgrades the existing committed result rather than creating duplicate work.
- Stored item business conflict: the 409 outcome is replayed and separately audited.

These are PostgreSQL integration tests. A skipped test due to missing PostgreSQL is not a pass. The exact-head Layer 1 job must execute them against the registered PostgreSQL environment.

## Acceptance boundary

This implementation note does not claim that #568, Go Gate 5, Rust/Go semantic parity, the #483 Attempt, T02 capacity, or D-0016 runtime selection has passed. Those remain blocked on their exact acceptance evidence and registered dependencies.
