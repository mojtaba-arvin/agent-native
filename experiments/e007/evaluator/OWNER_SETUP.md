# M3 evaluator owner setup checklist

This checklist tracks engineering-owned prerequisites and explicit execution gates. The PostgreSQL service and evaluator credential are provisioned ephemerally by the protected workflow; no owner-provisioned database, DSN secret, WireGuard peer, or reviewer approval is required.

## 1. Protected GitHub Environment

- [x] Create an environment named `m3-evaluator`.
- [x] Do not configure required reviewers; reviewer approval is not part of this acceptance.
- [x] Restrict deployment branches to `main` with the GH-019 custom branch policy.
- [x] Set `can_admins_bypass=false`.
- [x] Keep agent-generation jobs outside the Environment; only protected PostgreSQL preflight and evaluator jobs bind it.
- [x] Record the environment protection configuration as reviewable evidence.

## 2. PostgreSQL reference-data custody

- [x] Use an ephemeral PostgreSQL 16.16 service, pinned by digest created and destroyed with each protected evaluator job; no persistent or paid database is required.
- [x] Pin the synthetic CI fixture and manifest at experiments/e007/reference-fixtures/m3-postgres-ci-v1.json; canonical SHA-256 and case count are checked before loading.
- [x] Pass only an ephemeral PostgreSQL admin password to the evaluator container. Construct admin/evaluator DSNs inside the container, remove the admin password before scoring, and never export a DSN to the host or GITHUB_ENV.
- [x] Create a non-superuser, non-inheriting evaluator role with no CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- [x] Grant only CONNECT, schema USAGE, and SELECT on the exact manifest and reference-case tables; revoke PUBLIC CREATE/TEMP and verify no write, sequence, role-membership, or schema-create privileges.
- [x] Pin the active network policy to a per-job Docker internal network: subnet 172.30.0.0/28, PostgreSQL 172.30.0.2:5432, evaluator CIDR 172.30.0.2/32, no host port mapping, and agent network mode none.
- [x] Keep the agent on a separate runner/container with no PostgreSQL service, DSN, credential, database route, or reference-fixture mount; the container remains --network none.
- [x] Keep TLS certificate verification mandatory for any future remote PostgreSQL policy. The no-TLS exception is accepted only for the validated job-local Docker internal-network service.
- [ ] Replace the synthetic CI-only fixture (qualification_eligible=false) with a separately reviewed, qualification-eligible M3 reference dataset before any model cohort can run. Bake it only into the private evaluator GHCR image, set `M3_REFERENCE_FIXTURE_PATH` and `M3_REFERENCE_MANIFEST_PATH` inside that image, and require exact manifest-to-run-lock equality. The trusted runner/Docker daemon caches the image layers; this is not a boundary against a compromised host.
- [ ] Verify the production evaluator consumes only the pinned manifest/reference table and that raw expected outcomes never enter agent-visible files or public artifacts.

## 3. Runner and image

- [x] Initial topology smoke run #44493638711 passed separate ephemeral GitHub-hosted agent/evaluator jobs.
- [x] Use GitHub-hosted ephemeral runners for this public repository; PostgreSQL is a job-local service on the protected evaluator runner, not a persistent self-hosted or managed database.
- [x] Rerun after runtime probes were added and verify non-root, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, blocked network, and cgroup limits — [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958).
- [x] Pin the topology-smoke Python container image by immutable multi-platform digest.
- [x] Verify the synthetic smoke and real agent-generation job have no m3-evaluator Environment binding or Environment-secret reference; only the protected preflight and evaluator jobs bind that Environment.
- [x] Configure and verify the Environment branch restriction: exactly `main`, no required reviewers, and no admin bypass. Gateway read-back: policy ID `71303783`, config SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`.
- [ ] Publish immutable digest-pinned agent and evaluator images to GHCR and record their digests in each run lock. Keep the evaluator image private when it contains hidden reference data. The host pulls with short-lived `packages:read` auth in a temporary Docker config, logs out before launch, and never passes the token to either runtime. The evaluator image must emit only schema-valid public score/evidence files.
- [ ] Pin the OS, Python/runtime versions, evaluator dependencies, and scoring code revision.
- [x] Disable public network egress from the evaluator container by placing it and PostgreSQL on a dedicated Docker internal network and verifying blocked public-IP connectivity.
- [x] Confirm the agent job and evaluator job do not share writable volumes, caches, home directories, or process namespaces; the evaluator receives only the agent artifact through a read-only mount.
- [ ] Preserve the runner image digest and environment inventory in the run manifest.

## 4. Model and spend configuration (engineering-owned)

- [x] Record the owner-approved zero-paid-spend ceiling: GitHub Actions free usage for this public repository only.
- [ ] Select exact open-weight model identifiers and immutable model versions for strong, medium, and weak tiers using a qualifying free route.
- [ ] Record inference runtime version, quantization, sampling parameters, context limits, and tool configuration.
- [ ] Set token, tool-call, wall-time, retry, and concurrency budgets for the selected free route.
- [ ] Ensure any future agent credential cannot access the PostgreSQL reference store.
- [ ] If no free model path meets the preregistered quality threshold, do not run a decision-grade cohort; do not substitute a paid provider.

## 5. Freeze the preregistration (engineering-owned)

- [ ] Pin the three public task files and their SHA-256 hashes.
- [ ] Pin the PostgreSQL schema revision, dataset revision, canonical dataset digest, and evaluator/scoring revision.
- [ ] Freeze the 2x2 proposal/disclosure design, randomization seed procedure, repetitions per cell, and sampling parameters.
- [ ] Define eligibility, timeout, retry, failure, and missing-data treatment.
- [ ] Preserve all raw traces, failed runs, timeouts, invalid trials, and ineligible runs; never convert unknown cost or missing results to zero.
- [ ] Hash the complete cohort manifest and add it to `research/registry/preregistrations.json` only after every required field is fixed; initialize its append-only `run_ids` ledger as an empty list.
- [ ] After each successful cell, append its exact target workflow run ID to the registry record before issuing the next Gateway request in randomized order.

## 6. Automated preflight and release gates

- [x] Run the boundary tests and verify the candidate hash is identical across proposal, semantic validation, and plan.
- [x] Verify `no_apply=true` and prove no apply endpoint or handler is invoked.
- [x] Implement a synthetic topology smoke with no paid provider calls.
- [x] Initial smoke run #44493638711 completed successfully; agent artifact contained only candidate/trace and evaluator artifact contained only score.json.
- [x] Run the updated sandbox-attestation version after merge and preserve its score artifact — score artifact `15659493637`; agent artifact `15659356881`.
- [x] Implement the PostgreSQL preflight contract and DB-API unit tests for role identity, privileged attributes and memberships, TLS, privilege denial, manifest pinning, job-scoped DSN handling, and diagnostic redaction.
- [x] Add disposable local-PostgreSQL CI integration tests for least-privilege success, reference-table access, write denial, manifest/content-digest mismatch, and internal-network enforcement.
- [x] Merge the protected manual preflight-only workflow mode; it does not dispatch a model cohort.
- [x] Provision the internal-network PostgreSQL service and generated evaluator role from inside the protected evaluator container; no host DSN is exported.
- [ ] Run the updated PR container CI and preserve its sanitized attestation as evidence for the new agent-to-evaluator internal-network path. Historical loopback preflight evidence does not substitute for this validation.
- [x] Verify agent/evaluator job separation: the agent job has no service, DSN, credential, fixture mount, or database route; the protected evaluator job owns the ephemeral service.
- [ ] Run the updated automated checks for the workflow, Environment boundary, artifact handling, container-owned database custody, and zero-cost controls; preserve their evidence. A separate reviewer approval is not required.
- [ ] Keep the real model cohort disabled until every required checkbox has evidence; paid execution is not authorized.

## GHCR package-publish credential

The hidden-oracle preflight uses fresh package names ending in `-v2`: `agent-native-m3-evaluator-hidden-preflight-v2` and `agent-native-m3-evaluator-evidence-hidden-preflight-v2`. GitHub's documented default visibility for newly created personal-account packages is private. The workflow publishes a non-sensitive bootstrap tag, logs out, and requires an anonymous pull to be denied before it stores any evaluator key or evidence. If the job-scoped `GITHUB_TOKEN` cannot publish to a fresh package, the paired Environment secrets `M3_EVALUATOR_REGISTRY_TOKEN` and `M3_EVALUATOR_REGISTRY_USERNAME` can supply a classic PAT with `write:packages` and `read:packages`.

The earlier package name without `-v2` was found to be anonymously readable. GitHub does not allow a public package to be changed back to private; that old package is deprecated and is not used by the current workflow. It contains only the non-sensitive bootstrap image; no evaluator key or private evidence was stored in it. The new workflow never reuses it or attempts to change its visibility. See [GitHub's package visibility guidance](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility).

The `packages: write` permission is scoped only to the hidden-oracle preflight job for its non-sensitive bootstrap tags; it is not granted to real-cohort jobs. Registry credentials are host-side only and are not passed to the agent or evaluator container. The real-cohort pull path remains read-only and continues to use its short-lived `GITHUB_TOKEN` with `packages: read`.

## Current status

The live Environment branch policy is already configured and read back as main, no required reviewers, no wait timer, and can_admins_bypass=false. Historical run #46981151958 validated the earlier two-job topology: the agent and evaluator ran on separate ephemeral GitHub-hosted runners, and the agent artifact contained only candidate.json and trace.jsonl. That run predates the current PostgreSQL-owning evaluator-container design and is not evidence for the new internal-network boundary. The updated PR CI now exercises the networkless agent, read-only artifact handoff, internal PostgreSQL service, evaluator-owned DSNs, and sanitized score/attestation path; its result is still pending.

The PostgreSQL design uses a digest-pinned, job-local PostgreSQL 16.16 service on a per-job Docker internal network. The trusted host broker receives the agent artifact, validated public metadata contract, ephemeral admin password, service-image identity, and short-lived GHCR `packages:read` token for image pulls. It never opens a database connection or receives query results, DSNs, or raw logs. The evaluator container constructs both DSNs in-process, creates a random least-privilege evaluator role, and removes the admin password before scoring. The host has no database route or published PostgreSQL port; its Docker daemon caches the evaluator image layers. No persistent database, paid managed service, manually configured WireGuard peer, or stored DSN secret is required. The remote WireGuard policy remains supported only for future remote endpoints and continues to require TLS certificate verification.

The CI fixture is intentionally synthetic and marked qualification_eligible=false. It is intended to prove service provisioning, digest integrity, read-only grants, internal-network routing, blocked public egress, and the guarded preflight boundary; it is not model-qualification evidence and cannot authorize a cohort. The protected preflight-only workflow mode runs the live database check and preflight tests inside the evaluator container without dispatching a model. The real-cohort workflow also provisions its own service, but remains fail-closed until a qualification-eligible reference dataset, exact model revisions, immutable evaluator/agent images, complete run locks, randomized trial order, budgets, and a frozen preregistration exist. No real cohort has been dispatched or scored. The earlier experiments/e007/m3-cohort-draft.json remains a byte-pinned historical snapshot and must not be changed.

The evaluator container and job-local PostgreSQL service now share a dedicated Docker internal network with no public egress and no host port mapping. The host broker passes the ephemeral admin password, pinned service-image identity, and validated public metadata contract; the agent artifact is mounted read-only. The evaluator container owns DSN construction, database reads, preflight, and scoring. The host uses short-lived GHCR pull credentials only on the host and never passes them to either runtime. The evaluator command runs directly inside the digest-pinned container, with no nested Docker or Docker socket. The run-lock schema v4 contract pins the service image, reference table, fixture revision/digest, and internal-network policy. The owner-approved spend ceiling remains zero paid spend. Keep `execution_allowed=false` until the remaining research and preregistration requirements are satisfied; the synthetic PostgreSQL fixture must never be substituted for a qualification-eligible dataset.

## Runtime-attestation regression coverage

The synthetic smoke's runtime probe is implemented in `sandbox_probe.py`. The regression suite exercises fail-closed behavior for non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero effective capabilities, blocked outbound networking, writable allowlisted output, and bounded memory/CPU/PID cgroups. Malformed capability masks and boolean/unbounded resource values are rejected.

Changes under `.github/workflows/m3-evaluator.yml`, `experiments/e007/evaluator/**`, `experiments/e007/agent_smoke/**`, the M3 authorization/runner scripts, and both M3 workflow test modules trigger PR CI for the complete agent-to-evaluator artifact flow. The smoke provisions the synthetic PostgreSQL fixture inside the evaluator container, checks role/digest custody and blocked egress, and emits only sanitized score/attestation files. It does not qualify a model or authorize a real cohort.

## Containerized synthetic custody CI status

The PR topology CI now runs the agent stub in a networkless container with only the agent-smoke source mount, then passes its read-only artifact into a bounded evaluator container on the internal PostgreSQL network. PostgreSQL provisioning, evaluator-DSN creation, privilege/digest checks, egress checks, and the focused integration tests run inside the evaluator container. The host passes only the ephemeral admin password and pinned service-image identity; it receives only sanitized score and attestation JSON. This rehearsal is explicitly non-qualifying and cannot authorize a model or cohort.

The real-cohort workflow is wired to use the same host broker and run-lock digest-pinned evaluator container for preflight and per-cell scoring. The host authorization job validates prior-run history and passes a metadata-only contract; the container repeats local validation without a GitHub token. The path remains fail-closed because no qualification-eligible dataset, frozen preregistration, or complete per-tier run locks are present. No real cohort is authorized.
