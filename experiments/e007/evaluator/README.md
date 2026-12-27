# E-007 evaluator isolation preflight

This directory contains evaluator-boundary contracts and tests. The repository contains no provider credentials or qualification-eligible hidden M3 expected answers. The only checked-in reference fixture is a synthetic CI-only fixture explicitly marked qualification_eligible=false.

## Active evaluation topology

1. The agent job receives public task prompts and writes candidate and trace artifacts.
2. The agent job has no PostgreSQL service, DSN, credential, database route, evaluator Environment, or reference-fixture mount. Its container remains network-disabled.
3. A separate protected evaluator job provisions a digest-pinned PostgreSQL 16.16 service for that job only.
4. The synthetic custody CI path attaches that service and a bounded evaluator-probe container to a Docker internal network. The runner passes only the ephemeral admin password; the container provisions the schema and creates the random evaluator password and DSN in-process.
5. Inside that container, the evaluator role's effective privileges, dataset revision, case count, canonical digest, and blocked public-IP egress are verified. No evaluator DSN or database rows are exported to the runner.
6. The legacy real-cohort path still performs host-side setup and loopback preflight; moving its preflight and per-cell scoring into the digest-pinned container is the remaining work tracked by #1191. No real cohort is authorized.
7. Only the sanitized non-authorizing CI attestation, validated score summaries, and evidence hashes leave their respective boundaries. Reference rows, SQL diagnostics, credentials, connection strings, and raw evaluator logs are never uploaded.

The service is ephemeral and destroyed with its job. No persistent database, paid managed service, manually provisioned endpoint, WireGuard peer, or stored DSN secret is required for the active job-local policy. In synthetic custody CI, the evaluator DSN exists only inside the probe container. The legacy real-cohort workflow still exports its DSN to the protected job environment until the remaining #1191 migration is complete.

## PostgreSQL custody and network policy

See POSTGRES_CUSTODY.md for the authoritative architecture and privilege contract.

The active policy is m3-evaluator-job-local-postgres-v1:
- PostgreSQL service image: amd64/postgres:16.16 pinned by digest in the workflow and draft.
- Database route: literal 127.0.0.1:5432, CIDR 127.0.0.1/32, loopback interface lo.
- Protected CI preflight: a dedicated Docker internal network (`m3-evaluator-internal`, `172.30.0.0/28`) is attached only to the ephemeral PostgreSQL service and a bounded evaluator-probe container. PostgreSQL uses the fixed service address `172.30.0.2`; the probe receives a separate container-side DSN, verifies the read-only role and dataset digest, and proves public-IP egress is blocked. Only a sanitized attestation is emitted. This is infrastructure acceptance for the synthetic CI fixture, not a qualification run. The real-cohort adapter's host-side orchestration and per-trial evaluator-image network migration remain separate work; no real cohort is authorized.
- Agent container network mode: none; it runs in a separate job and receives no database service or credential.
- Evaluator role: non-superuser, non-inheriting, no CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS, no write grants, no sequence grants, no schema CREATE, and no database CREATE/TEMP.
- Allowed relations: dataset_manifest and reference_cases only.
- TLS: disabled only for the validated loopback-only ephemeral service. The retained remote WireGuard policy continues to require sslmode=verify-full and cannot use the local-service exception.

The versioned CI fixture lives at experiments/e007/reference-fixtures/m3-postgres-ci-v1.json. Its manifest pins the canonical SHA-256, schema revision, dataset revision, purpose, case count, and service image. The preflight reconstructs the canonical fixture from the database rows and compares the digest. The fixture is synthetic infrastructure evidence only; it is not eligible to qualify models and cannot authorize a cohort.

## Protected PostgreSQL preflight mode

The manual postgres-preflight mode in .github/workflows/m3-evaluator.yml runs on main and binds the m3-evaluator Environment. It starts the ephemeral PostgreSQL service, provisions the evaluator role, verifies the live custody boundary, and runs the database and guarded-preflight test suites. It does not dispatch a model or cohort.

The workflow's real-cohort path uses the same ephemeral service in its protected preflight and evaluator jobs. It remains fail-closed until a separate qualification-eligible reference dataset, exact model revisions, immutable agent/evaluator images, complete per-tier run locks, trial order, sampling parameters, budgets, raw-evidence policy, frozen preregistration, and explicit Gateway authorization exist. The checked-in CI fixture cannot satisfy those gates. No real cohort has been dispatched or scored.

The current PostgreSQL design is an unregistered draft at experiments/e007/m3-cohort-draft-postgres.json. The earlier experiments/e007/m3-cohort-draft.json is an immutable historical snapshot pinned by research/registry/preregistrations.json and must not be edited.

## Implemented components

- boundary.py rejects private reference paths inside the agent workspace, symlinks, non-regular files, additional hard links, unsafe ownership/permissions, and candidate artifacts outside the agent workspace. It checks proposal/validation/plan candidate-hash continuity and no-apply evidence.
- adapter.py validates the immutable run-lock contract, the selected network policy, candidate-hash continuity, and no-apply evidence before constructing the evaluator invocation. The agent sandbox remains network-disabled.
- postgres_reference.py verifies evaluator identity, TLS policy, role memberships and attributes, effective database/schema/table/sequence privileges, the exact allowed relation set, active manifest metadata, reference case count, and canonical fixture digest. It returns only sanitized metadata.
- postgres_preflight_entrypoint.py validates the frozen cohort manifest, append-only registry entry, run-lock hashes, network route, and PostgreSQL custody before a cohort can execute. A synthetic fixture with qualification_eligible=false cannot authorize execution.
- telemetry.py normalizes common OpenAI-compatible and Ollama usage envelopes plus provider-specific mappings. Missing usage/cost fields remain null; conflicting usage fields fail.
- repeated_trials.py aggregates randomized repeated trials and reports Wilson 95% acceptance intervals and deterministic bootstrap intervals. Missing observations remain incomplete.
- public-score.schema.json defines the only evaluator output that may leave the protected boundary.
- run-lock.schema.json v4 pins model/provider identity, tool policy, image digests, corpus/schema hashes, PostgreSQL service image, reference table, local/remote network policy and dataset contract, randomization, repetitions, and resource limits.

## Topology smoke evidence

The synthetic topology smoke uses two separate GitHub-hosted jobs. The agent container runs non-root with no network, bounded CPU/RAM/PIDs, read-only root, noexec tmpfs, no-new-privileges, and zero effective capabilities. It uploads only candidate.json and trace.jsonl. The evaluator job downloads those files on a separate runner and uploads only score.json.

The integrated runtime-probe rerun passed in run #46981151958. GitHub's m3-evaluator Environment branch policy is restricted to main, with no required reviewers or wait timer and can_admins_bypass=false (policy ID 71303783; configuration SHA-256 aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773). The m3-evaluator Environment branch policy is configured for main, with no required reviewers or wait timer and no admin bypass (policy ID 71303783; configuration SHA-256 aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773).

## Remaining work

See OWNER_SETUP.md for the complete checklist. Remaining M3 work is research and preregistration, not database provisioning:
- Replace the synthetic CI fixture with a separately reviewed, qualification-eligible reference dataset and pin its immutable revision/digest.
- Freeze exact strong/medium/weak model identities and revisions, provider, sampling parameters, repetitions, randomized order, and resource budgets under the zero-paid-spend ceiling.
- Publish and pin immutable agent and evaluator images and the scoring revision.
- Create and validate complete per-tier run locks and freeze the raw-evidence retention policy.
- Register the final cohort manifest and keep execution disabled until the separate explicit authorization is present.

The owner-approved spend ceiling remains zero paid spend. No cohort has been dispatched by this infrastructure work.

## Evaluator output confidentiality

The operational adapter never returns evaluator stdout/stderr content. For execution, --private-log-dir is required and must be disjoint from the agent workspace and candidate/score output directory. Raw logs remain only in the owner-private evaluator directory; public artifacts contain stable status, byte counts, and SHA-256 digests, not log contents or absolute paths.


## Protected preflight custody artifact

The protected `postgres-preflight` mode in `.github/workflows/m3-evaluator.yml` publishes a short-retention, sanitized custody attestation after the live database privilege and internal-network checks pass. The artifact name is `m3-postgres-custody-preflight-<run_id>` and retention is seven days.

The same workflow run downloads the artifact again and verifies byte-for-byte equality with the source attestation, then validates the exact allowlisted JSON shape. The artifact contains only the schema version and non-authorizing booleans for database connectivity, fixture digest verification, read-only evaluator role, blocked outbound egress, qualification eligibility, and model/cohort dispatch state. It contains no DSNs, passwords, reference rows, raw stdout/stderr, private traces, or model outputs.

This artifact is infrastructure-custody evidence only. The synthetic fixture remains `qualification_eligible=false`, and the protected preflight records `model_or_cohort_dispatched=false`. Upload/read-back success does not authorize a model run, a cohort, or a controlled-host capacity benchmark.
