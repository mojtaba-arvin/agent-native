# M3 PostgreSQL reference-data custody

## Decision and active implementation

PostgreSQL is the evaluator-only reference store for M3. The active implementation is a zero-managed-cost PostgreSQL 16.16 service created and destroyed with each protected GitHub Actions evaluator job. No persistent database, paid managed service, manually provisioned endpoint, WireGuard peer, or stored DSN secret is required for the active job-local policy.

The workflow pins the PostgreSQL service image by digest in run-lock schema v4. Two execution paths must be distinguished:

- **Synthetic custody CI:** the host creates a Docker internal network and attaches the ephemeral PostgreSQL service and bounded probe container. It passes only the ephemeral admin password and pinned service-image identity. The container validates the fixture, creates the schema and reference tables, generates the random evaluator-role password, and constructs the evaluator DSN in-process. The host receives no evaluator DSN, database rows, or raw test logs.
- **Legacy real-cohort path:** the protected workflow still uses the host-side setup helper and exports the evaluator DSN into the protected job environment before the loopback preflight. This is not the final trust boundary; moving real-cohort preflight and per-cell scoring into the digest-pinned container remains open under #1191. No real cohort is authorized.

## Trust topology

1. The agent job receives only the public task, frozen cohort metadata, run lock, and its disposable workspace. It receives no PostgreSQL service, DSN, credential, database route, or reference-fixture mount.
2. The agent runs in a separate GitHub-hosted job/container with network disabled. Its Docker invocation mounts only the cohort manifest, selected run lock, public task, and output directory. It does not mount experiments/e007/reference-fixtures.
3. The protected evaluator job starts its own ephemeral PostgreSQL service and receives the candidate artifact as untrusted, read-only input. In the synthetic custody rehearsal, the probe container is attached to the service on the dedicated internal network; the runner does not receive an evaluator DSN.
4. The evaluator role can SELECT only the manifest and explicitly pinned reference_cases table. It cannot write, create objects, create roles/databases, or grant privileges.
5. The evaluator validates the role, effective privileges, schema/dataset revisions, case count, and reconstructed canonical fixture digest before scoring.
6. Only allowlisted public score summaries and evidence hashes leave the evaluator job. Reference rows, SQL diagnostics, credentials, connection strings, and raw evaluator logs are never uploaded.

The public score boundary is enforced by public-score.schema.json. The adapter rejects extra files, unknown fields, hidden diagnostics, and mismatches against the pinned cohort, candidate, model, and dataset. Raw stdout/stderr remain in the private evaluator log directory.

## Active network policy

The active policy is m3-evaluator-job-local-postgres-v1:

- PostgreSQL image: amd64/postgres:16.16 pinned by the exact digest in the workflow, fixture manifest, and run-lock schema v4.
- Network interface: lo.
- Database CIDR: 127.0.0.1/32.
- DSN host and port: literal 127.0.0.1:5432.
- Database: m3_reference.
- Legacy real-cohort evaluator container network mode: host, only after the DSN and loopback route are validated. This currently shares the runner network namespace, so evaluator-specific outbound egress denial is not claimed; moving this path to the internal network remains open under #1191.
- Synthetic custody CI probe: dedicated Docker internal network `m3-evaluator-internal` with subnet `172.30.0.0/28`; PostgreSQL is fixed at `172.30.0.2:5432`; only the PostgreSQL service and the bounded probe container join it. The probe constructs its DSNs internally, and the runner receives only a sanitized attestation.
- Agent container network mode: none, on a separate runner with no service or credential.
- TLS: sslmode=disable is accepted only for the validated loopback-only service. The validator rejects hostnames, remote IPs, other CIDRs, and any non-disabled TLS mode for this policy.

A remote WireGuard policy remains supported for a future remote PostgreSQL endpoint. That policy must use a private IP inside the pinned private CIDR, a single WireGuard AllowedIPs route, no default route or DNS/shell hooks, and sslmode=verify-full. The local-service exception cannot be used to downgrade a remote connection.

## Least-privilege database contract

The ephemeral service setup:

- Creates a non-superuser, non-inheriting evaluator role with no CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- Revokes CREATE and TEMP from PUBLIC on the job database and revokes CREATE on the public schema.
- Grants the evaluator role CONNECT on the job database, USAGE on m3_reference, and SELECT on exactly dataset_manifest and reference_cases.
- Grants no INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, sequence, schema-create, database-create, temporary-table, or role-membership privileges.
- Stores the fixture revision, canonical SHA-256, case count, purpose, and qualification_eligible flag in the manifest.
- Preserves case order explicitly so the preflight can reconstruct the canonical fixture and compare its digest to the pinned manifest.

The preflight checks effective privileges, including inherited PUBLIC privileges, rather than relying only on direct grants. It returns sanitized metadata and never returns reference rows or raw database diagnostics.

## Protected preflight

The manual postgres-preflight mode runs only on main and binds the m3-evaluator Environment. Its synthetic custody rehearsal builds the evaluator runtime image from the pinned Python base, provisions the evaluator role inside the isolated container, verifies the live database custody boundary and blocked egress, runs the relevant database/preflight tests inside that container, and emits a sanitized attestation. The runner only validates and uploads/read-backs that attestation; it does not receive the evaluator DSN or raw test logs. It does not dispatch a model or cohort.

The real-cohort workflow still provisions a separate ephemeral service in its protected preflight and evaluator jobs using the legacy host-side setup path. The cohort preflight validates the frozen cohort manifest, append-only registry entry, per-tier run-lock hashes, and selected network policy, but its database connection and per-cell scoring have not yet moved inside the digest-pinned evaluator container. That remaining migration is part of #1191. A cohort cannot proceed unless execution is explicitly authorized and every preregistration gate passes.

## CI fixture and authorization boundary

The checked-in fixture at experiments/e007/reference-fixtures/m3-postgres-ci-v1.json is synthetic and intentionally public. Its manifest pins the canonical digest, schema revision, dataset revision, case count, purpose, qualification flag, and service image. It exists only to test ephemeral provisioning, database grants, content integrity, and the preflight boundary.

The fixture is marked qualification_eligible=false. The guarded cohort preflight rejects it if execution_allowed is true. It is not a model-qualification dataset and cannot authorize an M3 cohort. A separate qualification-eligible reference dataset, exact model revisions, immutable evaluator/agent images, complete run locks, randomized order, budgets, and frozen preregistration are still required before real execution.

## What this implementation does not claim

The PostgreSQL infrastructure and CI fixture do not prove model quality, do not authorize a cohort, and do not replace the required qualification-eligible dataset. The active draft remains preregistered=false, execution_allowed=false, and no_apply=true. No real cohort has been dispatched or scored by this work. The earlier experiments/e007/m3-cohort-draft.json is a byte-pinned historical snapshot and must remain unchanged.


## Evaluator egress limitation

The evaluator container currently uses host networking to reach the loopback PostgreSQL service. This shares the runner network namespace; the implementation does not claim that evaluator-specific outbound egress is blocked. The agent container remains separately isolated with network disabled. Closing the evaluator egress gap requires placing the PostgreSQL service and evaluator container on a dedicated Docker internal network and using a distinct container-side DSN; this is tracked as remaining work.
