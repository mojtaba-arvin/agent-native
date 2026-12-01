# Authenticated v0.1 worker stop adapter

**Research issue:** #537  
**Implementation PR:** #557 (current-base replacement; supersedes closed, unmerged PR #555)

## Identity and authorization

The adapter accepts a bearer credential only. It resolves the signed principal through the existing v0.1 principal resolver and derives worker_id from principal_id and tenant_id from the signed tenant claim. It requires the jobs.stop capability before claiming and re-authorizes each target job route after decoding the stop command. No caller-supplied tenant or worker identity is accepted.

## Stop lifecycle

The adapter claims tenant-scoped jobs.stop outbox events with a lease/fencing token. It resolves an execution handle using the exact tenant, target job ID, and cancellation generation. It makes bounded, idempotent stop requests while renewing the lease, waits for terminal confirmation, and only then submits the stop event UUID as the stable acknowledgement UUID. Because one stop event has one terminal acknowledgement, retries after a lost response and worker restart reuse the same acknowledgement identity.

A missing handle, executor error, timeout, lost lease, stale generation, or worker shutdown does not produce an acknowledgement. The command remains reclaimable after lease expiry. The storage transaction owns the final job transition, audit record, unique acknowledgement, and outbox delivery.

## Runtime integration boundary

The current service entrypoint does not yet run a general job execution supervisor or register live execution handles. The adapter exposes a generation-bound registry and deliberately defers commands when no real handle is registered. Issue #556 tracks the separate execution supervisor required to connect admitted jobs to this registry. A deterministic fake executor is used only for adapter tests, not represented as production workload execution.

## Verification

Unit tests prove authenticated identity derivation, capability denial before claim, exact-generation handle selection, explicit termination confirmation, lease renewal, and no-handle deferral. A PostgreSQL integration test uses the real V01PostgresStore claim/renew/ack path and a deterministic fake executor, then verifies the persisted job reaches cancelled only after the fake handle reports termination.

No exactly-once external side-effect guarantee, benchmark ranking, or runtime-selection claim is made.