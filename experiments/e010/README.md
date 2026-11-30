# E-010 isolated sandbox apply demo

This experiment demonstrates a real-agent service lifecycle:

`inspect → propose → validate → plan → apply → runtime request → audit`.

The only apply path is an explicitly injected `SandboxApplyCoordinator` backed by a private temporary SQLite directory. It constructs a new `ServiceRuntime` instance with one allowlisted built-in handler, smoke-tests the candidate before publication, serializes apply transitions within one coordinator process, and makes repeated application of the same immutable revision idempotent. The process-local lock is not a cross-process lock. The current `ServiceRuntime` implementation does not enforce deep immutability of its IR or handler mappings.

The default E-009 Gateway continues to reject `service.apply`. No production service, deployment target, external database, or external credential is configured by this experiment. The callback requires the E-005 typed `ApplyAuthorization` bound to fresh validation and plan evidence plus the coordinator's fixed `service.apply.sandbox` grant. This is an in-process authorization contract, not a cryptographic credential or a defense against malicious code in the same process.

Run locally after starting Ollama:

```bash
python experiments/e010/run_demo.py --model qwen3:8b
```

The run artifact includes the provider trace, per-turn prompt-state snapshots, run record, sandbox database, and audit database.


## Filesystem and restart boundary

The coordinator rejects symlink roots and roots with group/world permissions. Its SQLite audit record binds the exact allowlisted candidate revision. After restart, it rehydrates only that one revision after a fresh audit-disabled runtime smoke; legacy, mismatched, duplicate, or failed-smoke recovery blocks startup. This is deterministic single-host recovery for one fixed demo candidate, not cross-process locking, general durable runtime publication, or an OS sandbox. The `sandbox_only` surface label is descriptive metadata.
