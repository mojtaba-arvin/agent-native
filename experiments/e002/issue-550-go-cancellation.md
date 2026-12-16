# Go v0.1 durable cancellation storage slice

**Research issue:** #550  
**Implementation PR:** #554

## Contract

The Go PostgreSQL adapter keeps cancellation state separate from the generic admission outbox. Each cancellation generation is identified by the tuple (tenant, job, generation) and receives at most one stop-command event.

The job row is locked before the generation is advanced. A running job transitions to cancellation_requested with a strictly increasing generation. Repeated delivery for that active generation reuses its stop event. The request idempotency key stores the request hash and response projection so an ambiguous post-commit retry can recover the same result.

## Durable records

- e002_jobs.cancellation_generation stores the monotonic generation.
- e002_v01_stop_outbox stores one tenant/job/generation stop command, independent of the admission outbox, including lease owner, fencing token, expiry, and delivery timestamp.
- e002_v01_cancellation_idempotency stores the cancellation request hash and result.
- e002_v01_stop_acks stores the unique acknowledgement UUID, event/generation identity, authenticated worker identity, and terminal outcome.

## Transaction boundaries

Cancellation request commits the job transition, stop event, idempotency result, and final audit in one PostgreSQL transaction with synchronous commit. Acknowledgement rejects any outcome without termination_confirmed=true, then commits the unique ack, generation-checked job terminal transition, final audit, and stop-outbox delivery in one transaction. Fault hooks cover each write boundary, the pre-commit boundary, and ambiguous post-commit responses.

## Lease and fencing rules

Claims use FOR UPDATE SKIP LOCKED; only expired/unleased events are eligible. Each claim increments a monotonic fencing token. Lease renewal and acknowledgement require the exact tenant, worker, token, and a lease that has not expired. A stale worker or stale generation cannot commit an acknowledgement.

## Verification

PostgreSQL integration tests cover same-key replay, reuse of an active generation, concurrent claimers, expired-lease reclaim, stale token rejection, stale generation rejection, duplicate acknowledgement idempotency, conflicting acknowledgement rejection, explicit termination-confirmation enforcement, injected rollback at each cancellation/acknowledgement transaction boundary, and idempotent retry after an ambiguous post-commit response.

This slice does not implement HTTP route wiring (#548) or execution-handle integration (#537), and makes no benchmark or runtime-selection claim.