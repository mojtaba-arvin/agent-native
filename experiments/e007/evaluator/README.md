# E-007 evaluator isolation preflight

This directory contains evaluator-boundary contracts and tests. The repository contains no provider credentials or qualification-eligible hidden M3 expected answers. The only checked-in reference fixture is a synthetic CI-only fixture explicitly marked `qualification_eligible=false`.

## Active evaluation topology

1. The agent job receives public task material and writes candidate/trace artifacts.
2. For real cohorts, the host pulls the digest-pinned agent image from GHCR with the configured short-lived `GITHUB_TOKEN` limited to `packages:read`, using a temporary Docker config and logging out before container start. The token is not passed to the agent. The agent container mounts only `experiments/e007/agent_smoke/`: a public artifact contract, deterministic stub, and generic sandbox probe. It does not mount evaluator modules, reference fixtures, acceptance rules, or oracle code. It runs with `--network none`, non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, and bounded CPU/RAM/PIDs.
3. The evaluator job downloads the agent artifact as untrusted, read-only input. It starts an ephemeral PostgreSQL 16.16 service with no host port mapping and attaches that service and the evaluator container to a per-job Docker internal network (`172.30.0.0/28)); PostgreSQL is fixed at `172.30.0.2:5432`.
4. The host-side broker receives no PostgreSQL DSN and never opens a database connection. The runner and its Docker daemon are trusted, but the public digest-pinned evaluator image contains code only—no hidden fixture, seed, raw trace, or decryption key. Each protected run generates hidden fixture material inside the evaluator container's private tmpfs. The host passes only the ephemeral service admin password, pinned service-image identity, and (for real cohorts) a previously validated public metadata contract. The public evaluator image is pulled by digest and verified with anonymous pull; no registry token is passed to the container. It does not mount the Docker socket or capture container stdout/stderr.
5. Inside the evaluator container, the admin DSN is constructed in process, the least-privilege evaluator role and random evaluator DSN are created, and the admin password is removed from the environment before scoring. The evaluator checks the effective role privileges, dataset revision, case count, canonical digest, and blocked public-IP egress.
6. The synthetic smoke scores the candidate inside the evaluator container. The real-cohort path runs preflight and the run-lock evaluator command directly inside the same digest-pinned container; it does not start nested Docker. The container uses tmpfs workspaces for candidate input, evaluator output, and private raw logs.
7. Only allowlisted public score summaries, evidence hashes, and sanitized attestations are written to the host output mount. Database query results, raw SQL diagnostics, DSNs, admin credentials, and raw evaluator stdout/stderr are never emitted to host processes or public outputs. The trusted runner's Docker daemon caches only the public evaluator code image; hidden fixture bytes and seeds are generated later inside private container tmpfs and are not present in image layers.

The service and evaluator container are destroyed with the job. No persistent database, paid managed service, manually provisioned endpoint, WireGuard peer, or stored DSN secret is required for this internal-network policy. The synthetic fixture is infrastructure evidence only, not a model-qualification dataset.

## PostgreSQL custody and network policy

See [POSTGRES_CUSTODY.md](POSTGRES_CUSTODY.md) for the authoritative architecture and privilege contract.

The active policy is `m3-evaluator-internal-network-v1`:

- PostgreSQL service image: `amd64/postgres:16.16`, pinned by digest in the workflow and run-lock schema v4.
- Per-job Docker internal network: subnet `172.30.0.0/28`; PostgreSQL service address `172.30.0.2`; evaluator database CIDR `172.30.0.2/32`.
- No published PostgreSQL host port. The host runner does not receive `M3_POSTGRES_DSN` or `M3_POSTGRES_ADMIN_DSN`.
- The container receives an ephemeral admin password only. It constructs the admin DSN in process, provisions the random read-only evaluator role, and constructs the evaluator DSN inside the container.
- Agent container network mode: `none`; evaluator container network mode: the dedicated Docker internal network, which blocks public egress.
- TLS is disabled only for this isolated, job-local internal-network service. Any future remote PostgreSQL policy must use a private IP and `sslmode=verify-full`; it cannot use the internal-service exception.

The evaluator role is non-superuser, non-inheriting, has no CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS, no write grants, no sequence grants, no schema CREATE, and no database CREATE/TEMP. Its only allowed relations are `dataset_manifest` and `reference_cases`.

The versioned CI fixture lives at `experiments/e007/reference-fixtures/m3-postgres-ci-v1.json`. Its manifest pins the canonical SHA-256, schema revision, dataset revision, purpose, case count, qualification flag, and service image. The preflight reconstructs the canonical fixture from database rows and compares the digest. The fixture is synthetic infrastructure evidence only; it is not eligible to qualify models and cannot authorize a cohort.

## Protected preflight and real-cohort execution

The manual `postgres-preflight` mode in `.github/workflows/m3-evaluator.yml` runs on `main` and binds the `m3-evaluator` Environment. It runs database custody verification and the focused PostgreSQL/preflight tests inside the bounded evaluator container. The host receives only the sanitized attestation. It does not dispatch a model or cohort.

For real-cohort mode, the authorization job validates the frozen preregistration, append-only registry, exact run-lock hashes, and prior completed-cell history on the host. It passes only the resulting base64-encoded public metadata contract to the protected container jobs. The container repeats local contract/run-lock validation without a GitHub token, performs PostgreSQL preflight, and runs each evaluator command directly in the digest-pinned image. The host broker verifies the image/lock contract and validates the public output allowlist; it does not provision PostgreSQL or run the evaluator command.

Real execution remains fail-closed until a separate qualification-eligible reference dataset, exact model revisions, immutable agent/evaluator images, complete per-tier run locks, randomized trial order, sampling parameters, budgets, raw-evidence retention policy, and frozen preregistration exist. The checked-in CI fixture cannot satisfy those gates. No real cohort has been dispatched or scored.

The current PostgreSQL design is recorded in `experiments/e007/m3-cohort-draft-postgres.json`. The earlier `experiments/e007/m3-cohort-draft.json` is an immutable historical snapshot pinned by `research/registry/preregistrations.json` and must not be edited.

## Implemented components

- `boundary.py` rejects private reference paths inside the agent workspace, symlinks, non-regular files, additional hard links, unsafe ownership/permissions, and candidate artifacts outside the agent workspace. It checks proposal/validation/plan candidate-hash continuity and no-apply evidence.
- `adapter.py` validates the immutable run-lock contract, the selected network policy, candidate-hash continuity, and no-apply evidence. It supports both legacy host invocation for unit tests and direct in-container execution; protected scoring uses direct mode and never starts nested Docker.
- `agent_smoke/` is the complete public source surface mounted into the topology-smoke agent container. Its contract file is byte-identical to the evaluator-side public contract; its stub has no evaluator imports.
- `postgres_reference.py` verifies evaluator identity, network/TLS policy, role memberships and attributes, effective database/schema/table/sequence privileges, the exact allowed relation set, active manifest metadata, reference case count, and canonical fixture digest. It returns only sanitized metadata.
- `postgres_preflight_entrypoint.py` validates the frozen cohort manifest, append-only registry entry, run-lock hashes, network route, and PostgreSQL custody before a cohort can execute. A synthetic fixture with `qualification_eligible=false` cannot authorize execution.
- `scripts/m3_evaluator_container_entrypoint.py` provisions/verifies the private store inside the container and runs smoke, protected preflight, or scoring modes. Raw logs remain on the container's private tmpfs.
- `scripts/run_m3_evaluator_container.py` is the host artifact broker. It prepares the internal network, starts the pinned container, discards container stdout/stderr, and accepts only sanitized public JSON outputs.
- `scripts/m3_evaluator_container_wrapper.py` redirects entrypoint stdout/stderr to the container-private tmpfs and emits only a bounded missing-module identifier or exception-class failure code if Python exits before the entrypoint can write its own failure attestation. The host never receives raw diagnostics; missing failure attestations now include only the Docker exit code.
- The Dockerfile-specific `Dockerfile.dockerignore` intentionally re-includes only the evaluator package and its required script dependencies. The Dockerfile imports the entrypoint and wrapper during image build, so an incomplete build context fails before the image is published.
- `telemetry.py` normalizes common OpenAI-compatible and Ollama usage envelopes plus provider-specific mappings. Missing usage/cost fields remain null; conflicting usage fields fail.
- `repeated_trials.py` aggregates randomized repeated trials and reports Wilson 95% acceptance intervals and deterministic bootstrap intervals. Missing observations remain incomplete.
- `public-score.schema.json` defines the only evaluator score format that may leave the protected boundary.
- `run-lock.schema.json` v4 pins model/provider identity, tool policy, image digests, corpus/schema hashes, PostgreSQL service image, reference table, internal network policy and dataset contract, randomization, repetitions, and resource limits.

## Topology smoke evidence

The topology smoke uses separate agent and evaluator jobs. The agent artifact contains only `candidate.json` and `trace.jsonl`; the evaluator container reads them from a read-only mount and emits only `score.json` plus a sanitized custody attestation. The evaluator's internal network blocks public egress, and PostgreSQL is reachable only from the evaluator container.

Historical runtime evidence from the earlier topology is recorded in run #46981151958 ([workflow](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958)). The current PR CI path additionally exercises the complete agent-to-evaluator artifact flow and runs the PostgreSQL/evaluator regression suite inside the container. A successful synthetic smoke is not model-qualification evidence.

## Hidden-oracle preflight target binding

The hidden-oracle preflight binds the public attestation's `target_issue_number` to the workflow-provided `M3_TARGET_ISSUE_NUMBER`. The current custody target is issue `#564`; the broker must not retain a historical issue number as a code constant. A missing, non-numeric, or mismatched runtime target fails closed. This check covers public custody metadata only and does not expose the private fixture, seed, reference rows, or raw evaluator trace.

## Remaining work

See [OWNER_SETUP.md](OWNER_SETUP.md) for the complete checklist. Remaining M3 work is research, image publication, and preregistration—not owner-side database provisioning:

- Replace the synthetic CI fixture with a separately reviewed, qualification-eligible reference dataset and pin its immutable revision/digest. Generate/load the per-run hidden reference data only inside the protected evaluator container's private tmpfs, set `M3_REFERENCE_FIXTURE_PATH` and `M3_REFERENCE_MANIFEST_PATH` inside that container, and require an exact manifest-to-run-lock match. Never bake hidden data or a decryption key into the public evaluator image.
- Freeze exact strong/medium/weak model identities and revisions, provider, sampling parameters, repetitions, randomized order, and resource budgets under the zero-paid-spend ceiling.
- Publish and pin immutable agent and public evaluator image digests and the scoring revision.
- Create and validate complete per-tier run locks and freeze the raw-evidence retention policy.
- Register the final cohort manifest and keep execution disabled until the separate explicit authorization is present.

The owner-approved spend ceiling remains zero paid spend. No cohort has been dispatched by this infrastructure work.

## Evaluator output confidentiality

The operational adapter never returns evaluator stdout/stderr content. For execution, `--private-log-dir` is required and must be disjoint from the agent workspace and candidate/score output directory. In protected container mode, raw logs are written only to a private tmpfs that is not mounted into the host. Public artifacts contain stable status, byte counts, SHA-256 digests, and allowlisted score fields—not log contents, DSNs, reference rows, or absolute private paths.

