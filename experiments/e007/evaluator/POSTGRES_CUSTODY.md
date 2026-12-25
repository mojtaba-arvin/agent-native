# M3 PostgreSQL reference-data custody

## Decision

PostgreSQL is the authoritative private reference-data store for the M3 evaluator. The project does not require a separate oracle service, an encrypted oracle package, or an oracle-decryption key. In this document, *reference data* means the private expected outcomes, assertions, fixtures, and scoring inputs used by the evaluator.

This decision does not make reference data public and does not relax the E-007 isolation boundary. The agent must not be able to query, infer, mount, enumerate, or retrieve the reference dataset.

## Trust topology

1. The agent-generation job receives only the public task statement and its disposable workspace. It receives no PostgreSQL credential, DNS/network route, connection string, schema name, reference-data identifier, or evaluator environment.
2. The protected evaluator job runs separately on an ephemeral runner and receives the candidate artifact as untrusted, read-only input.
3. The evaluator connects to the owner-provisioned PostgreSQL service using a dedicated evaluator credential supplied only through the protected `m3-evaluator` GitHub Environment.
4. PostgreSQL stores the private reference dataset in a dedicated schema/database. The evaluator role is read-only and has only the minimum required schema/table/function privileges. The owner/admin role is never used by the workflow.
5. The evaluator emits only public result classes, score summaries, and opaque evidence digests. It never exports rows, SQL text containing hidden values, query parameters, connection details, or raw database errors to agent-visible outputs.

The public score boundary is enforced by `public-score.schema.json`: the evaluator output directory may contain only one `score.json` with the exact allowlisted fields. The adapter verifies its cohort, task, tier, model, candidate hash, and dataset metadata against the frozen inputs. Extra files, unknown fields, hidden diagnostics, and inconsistent failure states are rejected; raw stdout/stderr remain in the private evaluator log directory.

## PostgreSQL controls

- Use a dedicated database or isolated schema for M3 reference data; do not share application/test credentials.
- Create separate owner/migration and evaluator roles. The workflow uses only the evaluator role; it must not own tables, create objects, alter schema, write, or grant privileges. The evaluator role must have no membership in any other role and must not have SUPERUSER, CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- Revoke default PUBLIC access and explicitly grant only required CONNECT, USAGE, and SELECT privileges. Do not rely on row-level security as the sole isolation boundary.
- Keep the database network-private and allow connections only through the evaluator-only WireGuard route. The agent job has no WireGuard configuration, no database credential, and no route to the database.
- Use an ephemeral GitHub-hosted runner for the protected evaluator job. This public repository must not use a persistent self-hosted runner for untrusted workflow content; GitHub documents private networking for hosted runners, including WireGuard overlays ([private networking docs](https://docs.github.com/en/actions/concepts/runners/private-networking), [secure-use guidance](https://docs.github.com/en/actions/reference/security/secure-use)).
- Store the WireGuard peer configuration only as the `M3_EVALUATOR_WIREGUARD_CONFIG` secret in the protected `m3-evaluator` Environment. Store the database CIDR as the `M3_EVALUATOR_DATABASE_CIDR` Environment variable. The peer must have exactly one `AllowedIPs` route equal to that CIDR; reject default routes, additional routes, DNS overrides, and shell hooks.
- Require the `M3_POSTGRES_DSN` host to be a private IP literal inside the pinned database CIDR. The evaluator job validates the WireGuard configuration and DSN route before bringing up `wg0`, verifies the interface and PostgreSQL connection, and tears the tunnel down in an `always()` cleanup step.
- The evaluator container uses host networking only after the protected runner has established and validated the private route. It receives the database DSN by environment-variable name, but never receives the WireGuard private key/config. The agent container remains `--network=none` on a separate runner.
- The workflow serializes use of the shared WireGuard peer key with the `m3-evaluator-wireguard` concurrency group. If parallel evaluator runs are required, provision a distinct peer/config per run instead of sharing one peer key.
- Require TLS with certificate verification for remote connections. Do not disable certificate checks.
- Pin schema revision, dataset revision, and a deterministic digest of the exported canonical reference dataset in the preregistration. The digest is evidence metadata, not a substitute for access control.
- Preserve a recoverable, immutable snapshot or backup for each frozen cohort. Never mutate a dataset revision after cohort dispatch; corrections require a new revision and preregistration.
- Apply query timeouts, statement/connection limits, and bounded result sizes. Do not return raw SQL errors or database diagnostics to the agent.
- Keep connection credentials in the protected Environment only. Never commit credentials, place them in workflow inputs, echo them, or upload them as artifacts.
- Record database engine/version, schema migration revision, dataset digest, TLS mode, role identity (not secret material), and resource limits in the private run manifest.

## Fail-closed preflight

A future real evaluator entrypoint must refuse to execute unless all of the following hold:

- The run is on the protected `main` ref and the `m3-evaluator` Environment is attached only to the evaluator job.
- The database endpoint and credential are present only in that job; agent job environment and artifact inventories contain no database secret or reference-data material.
- The connection uses TLS verification where remote and authenticates as the dedicated evaluator role.
- A live privilege probe proves the role can read the required reference tables but cannot INSERT, UPDATE, DELETE, TRUNCATE, CREATE, ALTER, or GRANT; the role has no memberships that could enable privilege escalation and no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- The schema and dataset revisions and canonical dataset digest exactly match the frozen preregistration.
- Candidate artifact validation, candidate-hash continuity, and `no_apply=true` checks pass before scoring.
- Agent and evaluator jobs have no shared writable volume, cache, home directory, or process namespace.

Missing configuration, privilege ambiguity, digest mismatch, network reachability from the agent boundary, or database errors must fail closed. Do not fall back to local fixtures, SQLite, public files, or a synthetic dataset for real M3 qualification.

## What this change does not claim

The PostgreSQL service, roles, private dataset, TLS configuration, and network policy are not provisioned by this repository change. No database credential is created or accessed here. The draft cohort remains `preregistered=false` and `execution_allowed=false`; no M3 trial is authorized. The synthetic topology smoke remains synthetic-only evidence.

## Owner provisioning checklist

- [ ] Provision the PostgreSQL instance/database and a dedicated private reference schema.
- [ ] Load the reviewed M3 expected outcomes and fixtures; freeze a dataset revision and canonical digest.
- [ ] Create separate owner/migration and read-only evaluator roles; verify negative write/DDL/grant permissions.
- [ ] Provision the WireGuard gateway and choose one private database CIDR; ensure the peer's only AllowedIPs route is exactly that CIDR, with no default route, extra routes, DNS overrides, or shell hooks.
- [ ] Set the `M3_EVALUATOR_DATABASE_CIDR` Environment variable to the same CIDR pinned in the cohort and all run locks.
- [ ] Add `M3_EVALUATOR_WIREGUARD_CONFIG` and `M3_POSTGRES_DSN` only as secrets in the protected `m3-evaluator` Environment.
- [ ] Configure private networking and TLS certificate verification.
- [ ] Verify agent-job network isolation and evaluator-only database access.
- [ ] Record engine/version, schema revision, dataset revision, digest, role grants, and backup identity in the preregistration evidence.
- [ ] Complete model-tier, immutable-version, repetition, budget, runner-image, and trial-order fields before freezing the cohort.



## CI fixture and authorization boundary

The checked-in fixture at `experiments/e007/reference-fixtures/m3-postgres-ci-v1.json` is synthetic and intentionally public. Its manifest pins the canonical digest and case count. It exists only to test ephemeral provisioning, database grants, content integrity, and the preflight boundary; it is not a qualification dataset and cannot authorize an M3 cohort. A separate qualification-eligible reference dataset and frozen model/evaluator run locks are still required before real execution.
