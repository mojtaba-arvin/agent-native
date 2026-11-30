# T11 production-core readiness audit

**Status:** T11 implementation is merged; production readiness is **not established**.  
**Audit branch:** `feat/issue-115-t11-production-core`  
**Scope:** Issue #115, production IR loader/router, catalog and inventory PostgreSQL parity, security, durability, tenant isolation, and operational readiness.  
**Evidence cutoff:** repository state at `research/reboot-core` when this audit branch was created.

## Executive decision

Issue [#115](https://github.com/mojtaba-arvin/agent-native/issues/115) is correctly recorded as completed for its bounded implementation scope. PRs [#160](https://github.com/mojtaba-arvin/agent-native/pull/160), [#161](https://github.com/mojtaba-arvin/agent-native/pull/161), and [#162](https://github.com/mojtaba-arvin/agent-native/pull/162) delivered the acceptance contract, corrected the dispatch assertion to `ServiceRuntime.dispatch`, and merged the production service host/PostgreSQL adapter and parity tests.

The issue's completion comment records Layer 0 and Layer 1 success on PR #162's exact head `909541f249c87778c3616a0a3c4ef5f81ef63eda`, including PostgreSQL-backed Catalog/Inventory tests, the E-002 PostgreSQL adapter invocation, cross-engine parity, and an E-009 cgroup smoke. It records the protected-base merge commit as `0c63e073813b1356d643bb75510525b5e3bf80d2`. This is the repository's recorded evidence; this audit does not relabel those historical runs as newly executed.

The original `task/T11-production-core` branch is not a safe continuation base: comparison with `research/reboot-core` reported 8 commits ahead, 208 behind, and a divergent history from merge base `04dead8f961aef6b2a0a41873fc8cb80e91692b3`. Its T11 acceptance script still asserted a nonexistent `ServiceRuntime.handle` method, while the corrected current-base script asserts `dispatch`. No attempt was made to merge, reset, or rewrite that historical branch. This audit branch starts from the current `research/reboot-core` base instead.

**Decision:** accept T11's implementation completion; do not describe the resulting service as production-ready. The code provides a credible PostgreSQL-backed single-node service slice, not a fully qualified production platform.

## Evidence-backed strengths

### IR, routing, and trusted execution

- `ServiceRegistry` loads explicit declarative service manifests and validates their IR; manifests select host-owned handler IDs and do not import arbitrary modules.
- `TrustedHandlerRegistry` binds operation names to host-registered factories and checks declared effects against service policy.
- `ServiceRuntime.dispatch` performs route matching, typed input binding, validation, capability authorization, handler dispatch, and structured response handling.
- `ServiceHost.dispatch_authenticated` is the network ingress path: it authenticates the bearer token before passing a trusted request identity to the runtime. The lower-level `dispatch` method accepts a trusted in-process identity and must not be exposed directly to untrusted clients.
- The operational HTTP server has explicit concurrency, request-body, and socket-timeout bounds; rejects unsupported transfer encoding and duplicate JSON keys; provides readiness/liveness/metrics endpoints; and implements graceful draining.
- Non-loopback binding is opt-in. The server itself uses Python's HTTP server implementation; TLS is not implemented in this ingress component.

### PostgreSQL durability and transactional behavior

- PostgreSQL connections set `synchronous_commit=on` and a 10-second statement timeout.
- Catalog/Inventory resource tables are generated from validated IR migration plans. Tenant identity is included in resource primary keys and uniqueness constraints.
- Mutations can commit resource data, audit rows, outbox rows, and idempotency records in one database transaction.
- Idempotency keys are scoped by tenant, resource, and key; the request digest is checked so reuse with a different payload is rejected.
- The test suite includes rollback injection, atomic data/audit/outbox checks, retry after process SIGKILL following commit but before response, and Catalog/Inventory reference-trace tests.
- Audit rows have database triggers rejecting UPDATE, DELETE, and TRUNCATE under ordinary table operations.

These properties establish useful transaction and process-crash behavior in the tested PostgreSQL environment. They do not establish host/database disaster recovery or external event delivery.

### Tenant isolation

- Repository CRUD statements include explicit tenant predicates.
- Resource primary keys and uniqueness constraints are tenant-qualified.
- Idempotency records use a composite tenant/resource/key primary key.
- Trusted identity is sourced from the authenticated request context, not agent-supplied body fields.

These are application-enforced tenant boundaries. The PostgreSQL adapter does not install row-level security policies; a database role with direct table access can read across tenants. The present design therefore relies on every access path continuing to apply the tenant predicate and on database credentials remaining inside the trusted service boundary.

## Readiness gaps and blockers

| Area | Observed state | Evidence still required before production qualification |
|---|---|---|
| Database-enforced isolation | Tenant predicates and tenant-qualified keys are present; no PostgreSQL RLS policy is installed by the adapter | RLS (or an equivalently enforced DB boundary), least-privilege roles, and adversarial cross-tenant tests using the actual application DB role |
| Network security | Loopback default and explicit non-loopback opt-in; operational ingress is plain HTTP | Documented TLS termination/mTLS or trusted proxy boundary, forwarded-header policy, deployment network controls, and external security testing |
| Credentials | DSN and token signing key are environment inputs; signing key minimum length is enforced | Rotation procedure, key versioning/overlap, secret-manager integration, and tested credential revocation |
| Database lifecycle | A new psycopg connection is opened per adapter operation; schema initialization/migrations are performed by the service repository | Bounded connection pooling, connection exhaustion tests, separate migration/runtime roles, migration rollout/rollback policy |
| Readiness | HTTP readiness reflects server draining/stopped state; it does not verify PostgreSQL or required dependencies | Dependency-aware readiness and startup/reconnect behavior under database loss |
| Disaster recovery | Transactional commits and a process SIGKILL recovery test are present | Automated backups, restore drills, PITR/WAL retention, RPO/RTO targets, host/database failure and failover tests |
| Multi-node operation | T18 documents a single-node disposable integration pilot | Multi-instance concurrency, coordinated migrations, deployment/rollback, failover, and cross-node correctness evidence |
| Outbox/event delivery | T11 PostgreSQL mutations write outbox rows transactionally. E-009 separately tests a SQLite single-process worker/relay lifecycle, lease reclamation/fencing, retries, redelivery, and inbox deduplication; it is a reference prototype, not the T11 PostgreSQL deployment path | A deployed PostgreSQL-backed dispatcher/worker boundary, cross-process or multi-node lease/retry/fencing, dead-letter and retention policy, authenticated remote worker identity, and external delivery/replay/reconciliation evidence |
| Audit durability | Append-only triggers and transactional writes are present | External replication/retention, privileged-operator tamper threat model, monitoring and restore verification |
| Capacity and SLOs | T11 has a narrow cgroup smoke; E-009 reports prototype-only shared-runner diagnostics and explicitly disclaims a stable capacity/SLO guarantee | Representative authenticated Catalog/Inventory workload on the deployed PostgreSQL path, controlled sustained/soak and overload tests, DB pool sizing, explicit latency/error SLOs, alerting, and a capacity envelope |
| Security assurance | Static threat/security reviews and deterministic negative tests exist | Independent penetration test and deployment-specific threat review; static review is not certification |

E-009's README documents outbox lease reclamation, worker completion, relay redelivery, inbox deduplication, and a full **single-process** HTTP/worker/relay lifecycle using SQLite. The same document explicitly calls the worker/relay a single-node process prototype, not a distributed scheduler or production deployment. T18 separately states that its PostgreSQL pilot does not operationally back queue/event handlers or prove event delivery. Thus the gap is production deployment and cross-process/external delivery qualification—not absence of any prototype outbox tests.

The repository's T18 deployment README explicitly classifies its integration as a **single-node disposable pilot** and says it does not prove HA, backup/restore, failover, multi-node coordination, production secret rotation, external job-worker execution, or event delivery. That limitation remains material to this audit.

## Acceptance-script quality note

`acceptance/T11.sh` is a useful presence/contract smoke, but its source checks are heuristic string tests. Its PostgreSQL unittest target is guarded by `skipUnless(DSN, ...)`; the script itself does not require the DSN or fail when the suite is skipped. The recorded PR #162 Layer 1 execution is stronger evidence because the issue completion note says the T11 tests were included in the disposable-PostgreSQL CI invocation. Future acceptance should explicitly assert that PostgreSQL integration tests ran and were not skipped.

The script's combined label "negative route and malformed IR coverage" is also broader than its source predicate: the predicate accepts any one route/IR marker, and the T11 PostgreSQL test module explicitly contains unknown-route/method coverage. Malformed-IR behavior should be asserted by a dedicated test rather than inferred from that marker.

## Required follow-up gates

1. Decide and implement the database isolation boundary: PostgreSQL RLS with a non-owner runtime role is the preferred defense-in-depth option; prove tenant isolation even when application query code is accidentally missing a predicate.
2. Separate schema migration privileges from runtime DML privileges and add a least-privilege deployment fixture.
3. Add dependency-aware readiness, bounded connection pooling, and explicit database outage/recovery tests.
4. Specify and exercise backup/restore, PITR, failover, migration compatibility, and measurable RPO/RTO.
5. Operationalize outbox delivery, retries, retention, and audit replication.
6. Publish a deployment security model covering TLS termination, trust proxies, secret rotation, metrics exposure, and incident response.
7. Run a representative sustained workload and independent security assessment against the deployment topology.
8. Make `acceptance/T11.sh` fail closed when PostgreSQL is absent or its integration tests are skipped, and split malformed-IR acceptance from route-negative acceptance.

## Final status

- **T11 implementation:** completed and merged (historical evidence retained above).
- **Current code audit:** identified meaningful safeguards and material production-readiness gaps.
- **Production readiness:** not demonstrated; no production deployment or operational acceptance is claimed.
- **Measurements:** none newly generated by this audit.
- **Sealed observations:** none modified.
