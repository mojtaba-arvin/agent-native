# E-011 independent-process idempotency and recovery evidence

**Research issue:** #357  
**Evidence type:** deterministic local failure-model tests  
**Topology:** one receiver process, twelve independent client processes, one shared SQLite database file on a single host.

## Covered failure model

The receiver owns the durable idempotency ledger and business effect. Client workers use the Python `spawn` process model rather than threads, so concurrent duplicate requests originate from independent OS processes. The receiver is also a separate process.

The regression suite covers:
- Concurrent same-key/same-payload requests from independent clients: exactly one durable effect.
- Same key with a different payload: conflict without another effect.
- Receiver commit followed by a crash before the HTTP response: restart against the same database and reconcile with the original idempotency key.
- Injected pre-commit failure: rollback of effect and idempotency state, followed by a valid retry.
- Trusted fixture-side identity mapping: the registered principal determines its tenant and allowed capabilities; caller-supplied tenant/capability headers are assertions only. Unknown principals, cross-tenant assertions, and ungranted capabilities are denied before any durable effect.

## Executable evidence

`experiments/e011/test_multiprocess.py` contains:
- `test_concurrent_duplicate_requests_from_independent_clients_apply_once`
- `test_same_key_with_different_payload_is_conflict`
- `test_crash_after_commit_is_reconciled_after_process_restart`
- `test_precommit_failure_rolls_back_effect_and_same_key_can_retry`
- `test_tenant_assertion_and_capability_are_not_caller_authority` (registered principal-to-tenant/capability policy, unknown-principal denial, cross-tenant denial, and capability escalation denial)

## Explicit limitations

This proves a local, single-host SQLite failure model. It does not prove multi-node consensus, cross-host durability, production authentication, distributed locking, or exactly-once external side effects. External delivery remains at-least-once and requires an independently durable consumer inbox/effect transaction.


The identity mapping is an in-process trusted test fixture, not a production authentication mechanism. It closes the specific test gap where the previous receiver only checked that caller-supplied principal and capability headers were non-empty / equal to a hard-coded capability. Production identity verification, credential validation, and policy distribution remain out of scope.
