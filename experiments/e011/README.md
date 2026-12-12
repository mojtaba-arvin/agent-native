# E-011 - Executable semantics and multi-process failure model

This directory contains:
- A deterministic, transport-neutral model of call lifecycle, retry classification, remaining-deadline propagation, capability attenuation, and idempotency replay/conflict.
- A legacy loopback HTTP fixture with a single receiver_effects ledger. It is useful for transport-loss and client/receiver process-topology probes, but it is not evidence for the E-002 durable-adapter contract.
- A multi-process conformance harness that invokes the E-002 SQLite reference adapter from independent processes and verifies recovery by counting all four durable record types.

Run:

```sh
python -m unittest discover -s experiments/e011 -p 'test*.py' -v
```

The legacy HTTP tests cover independent client processes, same-key conflict, tenant/capability request checks, receiver crash after commit, restart/retry, and pre-commit rollback. Their receiver_effects table is a deliberately smaller ledger and must not be described as proof of atomic jobs/outbox/idempotency/audit durability.

The durable-adapter tests use the canonical experiments/e002/sqlite_reference_adapter.py implementation. They cover:
- 32 concurrent submissions across up to 8 independently spawned processes racing on one key and payload: one created result, 31 replays, and one job/outbox/idempotency record with 32 audit attempts.
- 32 concurrent submissions across up to 8 independently spawned processes racing on one key with different payload hashes: one winner, 31 conflicts, and the same four-table counts.
- Tenant-scoped idempotency using the same operation and key across two tenants, with distinct returned job IDs and separate durable records.
- Retry, replay, and payload conflict audit behavior.
- Real process termination after each uncommitted record write, followed by restart and zero-record recovery.
- Real process termination after commit but before the caller receives a result, followed by restart, replay, and exact four-table recovery counts.
- A pre-commit process crash followed by a clean retry.

**Evidence boundary:** this proves single-host, file-backed SQLite behavior under independent local processes. It does not prove multi-node consensus, replicated storage, production workload identity, cross-host durability, exactly-once external effects, or conformance of the Go, Rust, WASI P2, and BEAM candidates. E-011 does not replace the full four-candidate E-002 acceptance gate in Issue #58 or the E-008 outbox/inbox recovery tests. No performance matrix or runtime/storage selection is authorized by these tests.
