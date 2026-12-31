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


## Separate M4 development controller

The process-separated controller is implemented in controller_runtime.py. It is independent of the earlier in-process SandboxApplyCoordinator demo above.

Create a new private controller workspace while logged in as the controller service identity. Supply three distinct operating-system UIDs: controller, operator, and agent writer.

The setup defaults to disabled:

```bash
python experiments/e010/controller_setup.py \
  --root /var/lib/agent-native/m4-dev \
  --operator-uid 0 \
  --writer-uid 65534
```

Only an explicit development-only opt-in enables the isolated dev-catalog target:

```bash
python experiments/e010/controller_setup.py \
  --root /var/lib/agent-native/m4-dev-enabled \
  --operator-uid 0 \
  --writer-uid 65534 \
  --enable-development-apply
```

Run the controller under its configured controller UID:

```bash
python experiments/e010/controller_runtime.py serve \
  --config /var/lib/agent-native/m4-dev-enabled/controller.json
```

The trusted issuer runs as the controller UID and emits a short-lived request bound to the exact staged candidate. The resulting request JSON is passed to the controller by the separate operator UID:

```bash
python experiments/e010/controller_issuer.py attest \
  --candidate-root /var/lib/agent-native/m4-dev-enabled/candidates \
  --key-path /var/lib/agent-native/m4-dev-enabled/attestor.key \
  --controller-uid "$(id -u)" \
  --request-id m4-dev-apply-20261228-0001 \
  > /tmp/m4-request.json

python experiments/e010/controller_client.py \
  --socket /var/lib/agent-native/m4-dev-enabled/socket/controller.sock \
  --request-file /tmp/m4-request.json
```

For a conditional rollback, use controller_issuer.py rollback with the database path, controller UID, a new rollback request ID, and the original apply request ID; submit that request through the same operator client.

The controller accepts IPC only from the configured operator UID. Linux SO_PEERCRED rejects the agent-writer UID; the writer cannot read the controller-owned 0600 attestor key, 0400 candidate artifacts, private database, or 0600 config. The controller checks signed validation and plan attestations, exact candidate digests, fixed conformance/readiness in a credential-free subprocess, and then commits immutable bytes, audit, and active revision in one SQLite transaction. Readers use the database active-revision record, not a filesystem symlink.

This path is development-only and hard-pinned to dev-catalog. It does not expose a production target, run a real model/cohort, or enable the E-007 hidden-oracle workflow. M4 remains gated by Issue #564; this implementation is not an M4 acceptance or production-readiness claim.

#### Restart integrity checks

On every controller restart, `ControllerStore` revalidates persisted candidate payload digests and the append-only audit chain against the active revision before serving requests. Tampering fails closed with `candidate_store_corrupt` or `journal_active_mismatch`. The regression suite explicitly corrupts both a candidate payload and an audit-chain record, then verifies that a fresh controller instance refuses to start.
