# M3 PostgreSQL reference-data custody

## Decision and active implementation

PostgreSQL is the evaluator-only reference store for M3. The active implementation is a zero-managed-cost PostgreSQL 16.16 service created and destroyed with each protected GitHub Actions evaluator job. No persistent database, paid managed service, manually provisioned endpoint, WireGuard peer, or stored DSN secret is required for the active job-local policy.

The workflow pins the PostgreSQL service image by digest in run-lock schema v4. The host runner is a trusted artifact broker, not a database client. It receives the agent artifact, validated public metadata contract, ephemeral PostgreSQL admin password, and pinned service-image identity. The public evaluator image is pulled by digest and verified anonymously; no registry credential is passed to the container. It never opens a database connection or receives query results through process environment or public outputs. Hidden reference material is generated inside the evaluator container's private tmpfs and is not baked into or cached as part of the public image. This architecture does not protect live in-container data from a compromised runner/host. The broker:

- It starts a per-job Docker internal network and attaches the ephemeral PostgreSQL service.
- It passes the ephemeral PostgreSQL admin password, pinned service-image identity, and validated public metadata contract to the evaluator container; the agent artifact is mounted read-only. It does not receive or export an evaluator DSN, admin DSN, database query results, or raw evaluator logs.
- The evaluator container constructs the admin DSN in process, provisions the schema and reference tables, creates a random least-privilege evaluator role and evaluator DSN, then removes the admin password from its environment before scoring.
- The evaluator container performs all PostgreSQL reads and real-cohort scoring. The host validates only the sanitized public output files.

## Trust topology

1. The agent job receives only the public task, frozen cohort metadata, run lock, and disposable workspace. It receives no PostgreSQL service, DSN, credential, database route, or reference-fixture mount.
2. The agent runs in a separate GitHub-hosted job/container with network disabled. Its topology-smoke mount is limited to `experiments/e007/agent_smoke/`: a public artifact contract, deterministic stub, and generic sandbox probe. It does not mount evaluator modules, reference fixtures, acceptance rules, or oracle code.
3. The protected evaluator job starts its own ephemeral PostgreSQL service without publishing a host port. The untrusted candidate artifact is mounted read-only into the evaluator container.
4. Only the PostgreSQL service and evaluator container join the per-job Docker internal network. The subnet is `172.30.0.0/28`; PostgreSQL is fixed at `172.30.0.2:5432`; the evaluator's permitted database CIDR is `172.30.0.2/32`. The network has no public egress.
5. The evaluator role can SELECT only the manifest and explicitly pinned `reference_cases` table. It cannot write, create objects, create roles/databases, or grant privileges.
6. The evaluator validates the role, effective privileges, schema/dataset revisions, case count, and reconstructed canonical fixture digest before scoring.
7. Only allowlisted public score summaries, evidence hashes, and sanitized attestations leave the evaluator container. Reference rows, SQL diagnostics, credentials, connection strings, and raw evaluator logs are never emitted as host process output or uploaded. The evaluator image layers remain inside the trusted runner's Docker storage and are not accessible to the agent.

For a private GHCR evaluator image, the host broker uses a short-lived `GITHUB_TOKEN` with `packages:read` only to pull the digest-pinned image. Login uses `--password-stdin` and an isolated temporary Docker config; the broker logs out and removes that config before starting the container. The token is not passed to the container. The host broker does not mount `/var/run/docker.sock` or capture container stdout/stderr. The evaluator container has a read-only root, non-root UID, dropped capabilities, no-new-privileges, bounded CPU/RAM/PIDs, and dedicated tmpfs mounts for `/input`, `/output`, and `/private-logs`. The private log tmpfs is not mounted into the host. Protected scoring runs the run-lock evaluator command directly inside the current digest-pinned evaluator container; nested Docker is not used.

The public score boundary is enforced by `public-score.schema.json` and the host broker's output allowlist. Extra files, unknown/private fields, DSNs, passwords, reference rows, raw log contents, and metadata mismatches fail closed.

## Active network policy

The active policy is `m3-evaluator-internal-network-v1`:

- PostgreSQL image: `amd64/postgres:16.16`, pinned by the exact digest in the workflow, fixture manifest, and run-lock schema v4.
- Per-job Docker internal network: `172.30.0.0/28`.
- PostgreSQL service address: `172.30.0.2:5432`.
- Evaluator database CIDR: `172.30.0.2/32`.
- Database: `m3_reference`.
- No published PostgreSQL host port and no host-side database connection.
- Agent container network mode: `none`, on a separate runner with no service or credential.
- Evaluator container network mode: the dedicated Docker internal network. Public-IP egress probes must fail before scoring.
- TLS: `sslmode=disable` is accepted only for this isolated, job-local internal-network service. The validator rejects hostnames, remote IPs, other CIDRs, and any non-disabled TLS mode for this policy.

A remote WireGuard policy remains supported for a future remote PostgreSQL endpoint. That policy must use a private IP inside the pinned private CIDR, a single WireGuard AllowedIPs route, no default route or DNS/shell hooks, and `sslmode=verify-full`. The internal-service exception cannot be used to downgrade a remote connection.

## Least-privilege database contract

The ephemeral service setup:

- Creates a non-superuser, non-inheriting evaluator role with no CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- Revokes CREATE and TEMP from PUBLIC on the job database and revokes CREATE on the public schema.
- Grants the evaluator role CONNECT on the job database, USAGE on `m3_reference`, and SELECT on exactly `dataset_manifest` and `reference_cases`.
- Grants no INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, sequence, schema-create, database-create, temporary-table, or role-membership privileges.
- Stores the fixture revision, canonical SHA-256, case count, purpose, and `qualification_eligible` flag in the manifest.
- Preserves case order explicitly so preflight can reconstruct the canonical fixture and compare its digest to the pinned manifest.

The preflight checks effective privileges, including inherited PUBLIC privileges, rather than relying only on direct grants. It returns sanitized metadata and never returns reference rows or raw database diagnostics.

## Protected preflight and real-cohort execution

The manual `postgres-preflight` mode runs only on `main` and binds the `m3-evaluator` Environment. Its synthetic custody rehearsal builds the evaluator runtime image from the pinned Python base, provisions the evaluator role inside the isolated container, verifies live database custody and blocked egress, runs the focused database/preflight tests inside that container, and emits a sanitized attestation. The host validates and uploads/read-backs only that attestation. It does not dispatch a model or cohort.

The real-cohort authorization job validates the frozen cohort manifest, append-only registry entry, per-tier run-lock hashes, and prior completed-cell history on the host. It passes only the validated public metadata contract to the protected container jobs. The real-cohort preflight and per-cell scoring then run inside the run-lock's digest-pinned evaluator image. The container repeats local contract/run-lock validation without a GitHub token, creates its database credentials internally, performs PostgreSQL preflight, and runs the evaluator command directly. The host broker validates only public score/evidence JSON and never receives a DSN or raw log.

A cohort cannot proceed unless execution is explicitly authorized and every preregistration gate passes. The host-side `setup_m3_ephemeral_postgres.py` command now fails closed unless `M3_EVALUATOR_CONTAINER=true`; it no longer writes a DSN to `GITHUB_ENV`.

## CI fixture and authorization boundary

The checked-in fixture at `experiments/e007/reference-fixtures/m3-postgres-ci-v1.json` is synthetic and intentionally public. Its manifest pins the canonical digest, schema revision, dataset revision, case count, purpose, qualification flag, and service image. It exists only to test ephemeral provisioning, database grants, content integrity, and the preflight boundary.

The fixture is marked `qualification_eligible=false`. The guarded cohort preflight rejects it if `execution_allowed` is true. It is not a model-qualification dataset and cannot authorize an M3 cohort. A separate qualification-eligible reference dataset, exact model revisions, immutable evaluator/agent images, complete run locks, randomized order, budgets, and frozen preregistration are still required before real execution. Bake the private fixture only into the private evaluator GHCR image, set `M3_REFERENCE_FIXTURE_PATH` and `M3_REFERENCE_MANIFEST_PATH` inside that image, and require an exact manifest-to-run-lock match; the trusted runner/Docker daemon caches the image layers.

## What this implementation does not claim

The PostgreSQL infrastructure and CI fixture do not prove model quality, do not authorize a cohort, and do not replace the required qualification-eligible dataset. The active draft remains `preregistered=false`, `execution_allowed=false`, and `no_apply=true`. No real cohort has been dispatched or scored by this work. The earlier `experiments/e007/m3-cohort-draft.json` is a byte-pinned historical snapshot and must remain unchanged.

