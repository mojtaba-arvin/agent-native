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
- Tenant assertion and capability checks: caller-supplied values are not authority.

## Executable evidence

`experiments/e011/test_multiprocess.py` contains:
- `test_concurrent_duplicate_requests_from_independent_clients_apply_once`
- `test_same_key_with_different_payload_is_conflict`
- `test_crash_after_commit_is_reconciled_after_process_restart`
- `test_precommit_failure_rolls_back_effect_and_same_key_can_retry`
- `test_tenant_assertion_and_capability_are_not_caller_authority`

## Explicit limitations

This proves a local, single-host SQLite failure model. It does not prove multi-node consensus, cross-host durability, production authentication, distributed locking, or exactly-once external side effects. External delivery remains at-least-once and requires an independently durable consumer inbox/effect transaction.
