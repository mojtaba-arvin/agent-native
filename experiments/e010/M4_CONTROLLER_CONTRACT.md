# E-010 M4 — Trusted development apply controller contract

**Status:** implementation preparation only. This document does not satisfy M4 acceptance and does not enable apply or deployment.

## 1. Verified starting boundary

The current E-010 path is a bounded demonstration, not a trusted controller:

- `experiments/e005/interface.py` creates an in-process `ApplyAuthorization` value from in-memory validation and plan evidence.
- `experiments/e009/agent_gateway.py` exposes `service.apply` only when an apply callback is injected; the default E-009 Gateway keeps it disabled.
- `experiments/e010/demo_apply.py` injects `SandboxApplyCoordinator.apply` into that process. The coordinator's lock and idempotency state are process-local.
- The demo coordinator accepts an in-process authorization object and checks that validation/plan evidence digests are well-formed and that the proposal binding matches. It does not independently verify an external trusted attestation.
- The demo uses a temporary SQLite store and an allowlisted candidate. It is not an OS sandbox, cross-process controller, production mutation path, or deployment mechanism.

These are observed implementation boundaries, not claims about a future controller.

## 2. M4 trust-boundary invariants

The implementation must preserve all of the following:

1. **Principal separation.** The agent-writer process has no controller credential, signing key, database write credential, publication permission, or ability to start the controller with altered policy. A prompt, tool payload, environment variable controlled by the writer, or claimed identity cannot grant authority.
2. **Independent controller identity.** The controller runs under a distinct OS/service principal and obtains its authority only from operator-controlled configuration and credential custody. If the deployment cannot establish distinct principals and protected credential custody, the controller must remain disabled.
3. **Development-only target.** Apply is disabled by default. Enabling it is an operator-controlled, explicit setting bound to one isolated development target. The controller rejects production targets, unknown targets, and attempts to broaden the target through request fields.
4. **Exact immutable binding.** The controller verifies service identity, base revision, candidate revision, candidate artifact digest, proposal/change-set digest, validation evidence, plan evidence, and the complete effect set. Every binding is recomputed from canonical bytes; caller-supplied digest strings are not accepted as proof.
5. **Independent candidate gates.** The exact candidate is checked by the registered conformance suite and bounded health/readiness probes in an isolated candidate context. These checks cannot write success audit, change the active revision, or inherit production credentials.
6. **Atomic durable publication.** The durable source of truth exposes one active immutable revision. Readers observe the complete previous revision or the complete candidate revision. Audit intent/result and active-revision transition are committed in one transactional authority; ambiguous commit outcomes fail closed and are resolved by read-back.
7. **Conditional rollback.** Rollback is a new audited state transition. It may restore the recorded prior revision only if the active revision is still the exact revision created by the apply being rolled back. It must never overwrite a later valid apply.
8. **No production deployment.** This milestone is development-only. It does not add production credentials, deployment targets, release publication, or production apply.

## 3. Proposed process and authority topology

```text
untrusted agent writer
  |  proposal / read-only evidence request
  v
E-009 interface (apply disabled by default)
  |  bounded request over authenticated local IPC
  v
trusted development controller (separate OS principal)
  |-- verifies peer credentials and operator-owned dev-only enablement
  |-- verifies trusted validation + plan attestations and exact candidate bytes
  |-- runs isolated conformance + health gates
  |-- stages immutable candidate
  |-- commits audit + active-revision CAS in one durable transaction
  v
development-only runtime readers
```

The diagram is a target architecture, not an implemented or tested isolation claim. The writer must not be able to read controller credentials or write controller state. A socket path is not a credential: access must be enforced by OS peer identity and restrictive directory/socket permissions. Same-UID processes do not constitute principal separation.

The controller must not trust a Python object, callback, boolean `approved` field, claimed actor, or opaque digest supplied by the writer. It must authenticate the caller at the IPC boundary and verify evidence produced by a trusted component whose signing/attestation key is unavailable to the writer. If the trusted evidence issuer is not independently established, apply remains disabled.

## 4. Request contract and verification order

The request is data only. The draft executable schema is `experiments/e010/controller-request-v1.schema.json`; it uses JSON Schema 2020-12, rejects unknown fields, fixes the target environment to `development`, and binds immutable revisions, artifact/proposal/change-set digests, signed validation/plan attestation references, effects, and policy version. `experiments/e010/test_m4_controller_contract.py` protects the schema and documented invariants. These are contract tests, not evidence that a controller or signature verifier is implemented. Its semantic fields are:

- protocol/schema version and unique idempotency request ID;
- fixed development target ID and service ID;
- expected active base revision;
- immutable candidate revision and artifact digest;
- proposal/change-set digest;
- validation attestation reference and digest;
- plan attestation reference and digest;
- canonical effect set and policy version.

The request must not carry controller credentials, a caller-selected publication path, an arbitrary command, a callback, an executable artifact, a production target selector, or a self-asserted approval identity.

The controller processes a request in this order:

1. Authenticate the OS peer and verify the configured controller instance is enabled for the exact development target.
2. Parse the strict versioned schema and reject unknown fields, duplicate keys, invalid encodings, oversized payloads, and unsupported versions.
3. Load candidate bytes from the controller-owned immutable staging area; recompute the candidate and proposal digests.
4. Verify trusted validation and plan attestations, issuer identity, policy version, service ID, base revision, candidate revision, change-set ID, and effect set. Reject expired, replayed, stale, cross-service, or mismatched evidence.
5. Read the current active revision and require exact equality with the attested base revision.
6. Run registered conformance and bounded health/readiness checks against the exact candidate in an isolated, no-publication context.
7. Stage the candidate under its content digest and verify the staged bytes again.
8. Commit the apply audit record and active-revision compare-and-swap in one durable transaction.
9. Read back the committed request ID, audit record, and active revision before returning success.

Any failure before the durable commit leaves the active revision unchanged and records no success event. If the commit response is lost or ambiguous, the controller queries the durable request ID: an exact committed record is replayed without applying again; absence permits a safe retry only after revalidating the unchanged base; contradictory state fails closed.

## 5. Durable state and atomicity

Use the transactional database as the authority for the active revision and apply journal. Candidate bytes are immutable and staged before publication. Readers resolve the active revision from the transactional authority rather than following an independently updated filesystem symlink.

The publication transaction must:

- insert one uniquely keyed apply decision/audit record;
- compare-and-swap the service's active revision from the exact attested base to the exact candidate revision;
- record the prior revision, candidate digest, request ID, policy version, and evidence digests;
- commit both the audit and active-revision update together.

A unique constraint on the idempotency request ID prevents duplicate apply records. A uniqueness constraint on the attested change-set/application identity prevents duplicate application under a different retry request ID where policy requires one application per change set. The implementation must define and test the exact replay rule.

Do not claim atomicity across a database and filesystem rename. If the selected storage cannot atomically commit the audit and active-revision pointer, it is not an acceptable publication design for M4.

## 6. Rollback and crash-recovery contract

Rollback is a separate authorized controller operation, not a writer-selected filesystem restore:

- identify the exact apply record and its prior/candidate revisions;
- verify the current active revision still equals that apply's candidate revision;
- verify the prior immutable candidate is still present and passes the required recovery integrity check;
- commit a rollback audit event and compare-and-swap active revision back to the prior revision in one transaction;
- reject stale rollback if another apply has changed the active revision;
- make retries idempotent by rollback request ID and apply-record identity.

Crash recovery must distinguish at least: failure before staging, after staging but before transaction, transaction rollback, durable commit before response, and rollback commit before response. Startup must reconcile the journal against the active revision and fail closed on impossible or contradictory combinations; it must not guess or replay external side effects.

## 7. Required failure-injection matrix

| Boundary | Injected condition | Required observation |
|---|---|---|
| IPC | writer has no controller identity | request denied; no state change |
| IPC | forged claimed identity or approval field | request denied; no state change |
| Enablement | apply disabled or target is not development | request denied; no state change |
| Evidence | invalid signature, issuer, expiry, or policy version | request denied; no state change |
| Binding | stale base, altered candidate bytes, wrong service, changed effects | request denied; no state change |
| Validation | candidate conformance fails | no success audit; active revision unchanged |
| Health | candidate readiness fails or times out | no success audit; active revision unchanged |
| Concurrency | two candidates race from the same base | at most one CAS succeeds |
| Audit | durable audit insert fails | publication does not occur |
| Commit | crash before transaction commit | old revision remains active |
| Commit | commit succeeds but response is lost | read-back returns one exact committed result; retry creates no duplicate |
| Rollback | current revision has advanced beyond target apply | stale rollback rejected |
| Rollback | rollback commits but response is lost | read-back returns one exact rollback result |
| Recovery | journal and active pointer disagree | startup fails closed; no guessed repair |

Tests must exercise at least two independent OS processes and the actual durable database path. Thread-only tests do not establish cross-process exclusion.

## 8. Implementation sequence and gates

1. **Contract/schema:** freeze the strict request, attestation, journal, and response schemas; add negative schema tests.
2. **Authority split:** implement a separate controller executable/service, distinct OS identity, protected credential custody, authenticated IPC, and a negative test proving the writer cannot invoke controller operations or read controller credentials.
3. **Evidence verification:** implement trusted validation/plan attestation verification and exact-byte recomputation; test replay, expiry, policy, service, base, candidate, and effect mismatches.
4. **Candidate gates:** execute conformance and health checks without active-runtime mutation or success audit.
5. **Transactional publication:** implement durable journal, unique idempotency constraints, active-revision CAS, concurrent-process tests, and commit ambiguity read-back.
6. **Rollback/recovery:** implement conditional rollback and failure-injection tests at every durable boundary.
7. **Security review:** record the threat review, inspect actual OS/container controls, and run exact-head CI. Do not call the boundary an OS sandbox unless the OS/container isolation is independently demonstrated.

M4 remains blocked for acceptance until dependency #564 is satisfied. Design and deterministic local implementation work may proceed, but no hidden-oracle cohort is dispatched by this work, no production apply is enabled, and no M4 completion claim is made.


## 9. Implemented development boundary

The current development implementation adds:

- a separate controller executable using a Unix-domain socket and Linux SO_PEERCRED;
- distinct controller, operator, and writer UIDs, with the controller accepting requests only from the configured operator UID;
- a default-off setup utility with an explicit development-only enable flag and a fixed dev-catalog target;
- controller-owned 0600 configuration/key files, a private 0700 candidate store, and immutable 0400 candidate artifacts;
- short-lived HMAC validation and plan attestations bound to request, operation, service, target, base/candidate revisions, exact artifact digest, proposal/change-set digest, effects, and policy version;
- a fixed credential-free subprocess for candidate conformance and readiness checks;
- a SQLite WAL-backed journal in which candidate bytes, apply/rollback records, audit events, and the active revision are committed transactionally;
- compare-and-swap apply, conditional rollback, idempotent request read-back, startup journal reconciliation, and failure-injection tests;
- a multi-process test using two controller processes sharing the same durable database, plus a separate writer UID and operator UID.

The Unix-socket server checks Linux `SO_PEERCRED` immediately after accept and rejects non-operator UIDs with `unauthorized_os_principal` before reading request bytes. The complete authorized request has one absolute 10-second monotonic deadline; each read uses the remaining budget, so slow-trickle traffic cannot reset the timeout. Expiry returns `request_timeout`. The socket node is currently mode `0666` so the distinct operator UID can connect; authorization therefore comes from kernel peer identity, not filesystem socket mode. This closes the prior slow-payload stall path but does not claim resistance to connection-flood resource exhaustion; that remains a local-host residual risk.

The controller is intentionally not wired as a default E-009 apply callback. The agent-writer UID cannot connect as an operator, read the attestor key, alter the controller configuration, or select a production target. A trusted operator process must submit a short-lived request that the controller verifies independently.

This is implementation progress only. The test suite proves the local development boundary and the selected failure cases; it does not prove a general OS sandbox, production deployment isolation, or an end-to-end hardware/runtime environment. Issue #809 remains open, and M4 acceptance remains blocked by dependency #564. No model/cohort dispatch or production apply is authorized by this implementation.
