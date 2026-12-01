# Issue #529 — durable worker stop acknowledgement

## State transition

Cancellation-command consumption is not proof of worker termination. A running job remains `cancellation_requested` until a worker acknowledgement for its current cancellation generation commits. The generation is monotonically incremented when the durable cancellation consumer creates a stop request.

## Durable stop request

The cancellation consumer creates a `jobs.stop` command job and outbox event in the same PostgreSQL transaction that records the cancellation effect, audit, and acknowledgement of the original `jobs.cancel` event. The stop payload contains the tenant-scoped target job ID and cancellation generation. A unique event for an already-existing generation is reused; duplicate cancellation delivery does not create another stop request.

Workers claim only `jobs.stop` events. Claims use the existing lease owner, lease expiry, and monotonically increasing lease token as a fencing token.

## Acknowledgement contract

The internal worker adapter calls `V01PostgresStore::acknowledge_worker_stop` with the claimed event ID, authenticated tenant and worker identities, target job ID, cancellation generation, lease token, stable acknowledgement UUID, and timestamp. The storage layer re-reads the event and verifies:

- event operation is `jobs.stop`;
- tenant, target job, and generation exactly match the persisted payload;
- the caller's worker identity and lease token match the active lease;
- the lease has not expired and the event is not already delivered;
- the target is still `cancellation_requested` at the exact generation.

The storage method is an internal adapter API, not a new public T02 HTTP operation. The caller must derive tenant and worker identities from its authenticated worker context; the storage layer binds those identities to the persisted lease.

## Atomic commit and replay

One PostgreSQL transaction inserts the unique acknowledgement, transitions the target to `cancelled`, writes the final route-neutral audit record, and marks the `jobs.stop` outbox event delivered. Any failure rolls all four effects back. The acknowledgement UUID is idempotent: the same acknowledgement and exact context returns the prior outcome; reuse with different context is rejected. Stale generations, wrong tenant/job, and expired or fenced leases cannot mutate the target.

A crash before commit leaves the job `cancellation_requested`, no durable acknowledgement, no worker-ack audit, and an undelivered stop event. After lease expiry another worker can claim the event with a higher fencing token and complete the acknowledgement. No timeout, shutdown, or cancellation-command consumption marks a running job cancelled.
