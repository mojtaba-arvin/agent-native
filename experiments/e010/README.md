# E-010 isolated sandbox apply demo

This experiment demonstrates a bounded, real-agent service lifecycle:

`inspect → propose → validate → plan → apply → runtime request → audit`.

## Apply contract and authorization

The default E-009 Gateway continues to reject `service.apply`. E-010 injects one host-owned callback for this exact demonstration. The E-005 interface rechecks the proposal's current base revision, IR validation, and current plan immediately before invoking it. The callback receives a trusted in-process authorization envelope bound to the exact change-set ID, service ID, base revision, candidate revision, validated/plan state, effect set, and no-deployment decision. The coordinator independently checks that binding and a dedicated synthetic `service.apply.sandbox` grant for its fixed demo principal. A direct callback call without the envelope or grant fails before audit or publication.

This envelope is an internal contract, not a cryptographic credential or a defense against malicious code in the same Python process. The demo principal and grant are host-injected test authority, not user authentication, workload identity, or production authorization.

## Filesystem and execution boundary

The coordinator uses a caller-selected private directory for its SQLite repository and audit database. It rejects a symlink root and any root directory with group/world access or missing owner access. The real-agent runner creates a fresh per-run directory with mode `0700`.

This is **not an OS sandbox**: it does not isolate processes, restrict network access, constrain CPU/memory, prevent same-UID access, or provide a cross-process lock. The `sandbox_only` surface label is descriptive metadata, not an enforcement boundary. No production service, deployment target, external database, or external credential is configured or reachable through this apply callback.

## Crash and replay behavior

Within one coordinator process, an `RLock` serializes validation, candidate smoke, audit, and publication. Repeated application of the same immutable revision replays the committed result. Candidate and publication smoke checks happen before the durable apply audit row.

The audit row binds the exact allowlisted candidate revision. After process restart, the coordinator rehydrates only that exact revision after repeating a no-audit runtime smoke check; it does not append a second apply event. A legacy, mismatched, or multiple apply audit rows, or a failed recovery smoke, block startup. This is deterministic recovery for the single fixed demo candidate, not general durable runtime state, multi-process coordination, or a production crash-recovery guarantee. The previous runtime remains active when candidate validation or smoke fails before the apply audit is committed.

## Research and evidence limits

The experiment uses the complete snapshot proposal path; it does not establish delta-proposal apply semantics. E-007's snapshot/delta factorial remains no-apply. The current `ServiceRuntime` implementation does not enforce deep immutability of its IR or handler mappings.

Run locally after starting Ollama:

```bash
python experiments/e010/run_demo.py --model qwen3:8b
```

The run artifact includes the provider trace, per-turn prompt-state snapshots, run record, sandbox database, and audit database. Deterministic CI and fixture tests do not constitute a real-model result or production isolation certification.
