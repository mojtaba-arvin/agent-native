# T11 production readiness evidence and gaps

**Research issue:** #359  
**Implementation status:** T11's bounded implementation is complete and merged.  
**Production status:** readiness is not established.

## Historical implementation evidence

The repository records T11 delivery in three merged implementation PRs:

- [PR #160](https://github.com/mojtaba-arvin/agent-native/pull/160) established the T11 acceptance contract (head `0488a72e4c7503195ff42e95685b5b1f92c90502`; merge `04dead8f961aef6b2a0a41873fc8cb80e91692b3`).
- [PR #161](https://github.com/mojtaba-arvin/agent-native/pull/161) corrected the acceptance assertion to the production `ServiceRuntime.dispatch` API (head `d6d9dce57bbb5911599a0b19368f6e91e6aa1e65`; merge `3cb2c579e219b085274615f29431e0951d82c60f`).
- [PR #162](https://github.com/mojtaba-arvin/agent-native/pull/162) delivered the PostgreSQL-backed service host/resource adapter and Catalog/Inventory parity tests (exact tested head `909541f249c87778c3616a0a3c4ef5f81ef63eda`; protected-base merge `0c63e073813b1356d643bb75510525b5e3bf80d2`).

The [T11 completion record on Issue #115](https://github.com/mojtaba-arvin/agent-native/issues/115#issuecomment-248?plain=1) records Layer 0 and Layer 1 success, including the disposable-PostgreSQL adapter invocation and cross-engine parity. PR #162's own description confirms its PostgreSQL tests were included in that Layer 1 invocation. These are historical repository records, not newly executed evidence; no historical run is relabeled as a current production test.

## Source map for the implementation claims

The following files at the T11 protected-base merge commit are the source basis for the bounded implementation description:

- [PostgreSQL adapter](https://github.com/mojtaba-arvin/agent-native/blob/0c63e073813b1356d643bb75510525b5e3bf80d2/src/agent_native/postgres.py): adapter implementation and SQL access paths.
- [PostgreSQL production-core tests](https://github.com/mojtaba-arvin/agent-native/blob/0c63e073813b1356d643bb75510525b5e3bf80d2/tests/test_production_core_postgres.py): database-backed transaction, tenant-scoped behavior, and recovery test coverage.
- [T11 acceptance script](https://github.com/mojtaba-arvin/agent-native/blob/0c63e073813b1356d643bb75510525b5e3bf80d2/acceptance/T11.sh): bounded implementation acceptance contract.
- [T18 deployment pilot README](https://github.com/mojtaba-arvin/agent-native/blob/0c63e073813b1356d643bb75510525b5e3bf80d2/deploy/t18/README.md): explicitly scoped single-node disposable pilot and its exclusions.

These sources support implementation claims only; they do not prove the operational controls listed below.

## Outstanding production qualification

The audit must continue to distinguish implementation completion from production readiness. The current repository evidence does not establish:

- Database-enforced tenant isolation (row-level security / PostgreSQL RLS or equivalent) and least-privilege runtime roles.
- TLS/mTLS or a documented trusted-proxy/network boundary.
- Secret-manager integration, secret rotation, key versioning/overlap, and tested revocation.
- Bounded connection pooling and dependency-aware readiness during database outages.
- Automated backups, PITR/WAL retention, restore drills, failover, and measurable RPO/RTO.
- A production outbox dispatcher, retries, retention, dead-letter policy, and end-to-end delivery/replay.
- Representative sustained/overload workload evidence, production SLOs, alerting, and capacity envelope.
- Independent deployment-specific security assessment.

## Evidence boundary

The PostgreSQL prototype provides transactional resource/audit/outbox/idempotency behavior and process-crash recovery evidence in the tested environment. It does not establish HA, disaster recovery, cross-host durability, database-enforced tenant isolation, or production certification. The T18 deployment artifact remains a single-node disposable pilot.

No production execution, deployment, operational acceptance, or security certification is claimed by this audit.
