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
- [x] Generate a random evaluator-role password inside each protected job and expose M3_POSTGRES_DSN only through that job's GITHUB_ENV; it is not stored as a GitHub secret.
- [x] Create a non-superuser, non-inheriting evaluator role with no CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- [x] Grant only CONNECT, schema USAGE, and SELECT on the exact manifest and reference-case tables; revoke PUBLIC CREATE/TEMP and verify no write, sequence, role-membership, or schema-create privileges.
- [x] Pin the active network policy to loopback only: interface lo, database CIDR 127.0.0.1/32, host 127.0.0.1:5432, and agent network mode none.
- [x] Keep the agent on a separate runner/container with no PostgreSQL service, DSN, credential, database route, or reference-fixture mount; the container remains --network none.
- [x] Keep TLS certificate verification mandatory for any future remote PostgreSQL policy. The no-TLS exception is accepted only for the validated loopback-only ephemeral service.
- [ ] Replace the synthetic CI-only fixture (qualification_eligible=false) with a separately reviewed, qualification-eligible M3 reference dataset before any model cohort can run.
- [ ] Verify the production evaluator consumes only the pinned manifest/reference table and that raw expected outcomes never enter agent-visible files or public artifacts.

## 3. Runner and image

- [x] Initial topology smoke run #44493638711 passed separate ephemeral GitHub-hosted agent/evaluator jobs.
- [x] Use GitHub-hosted ephemeral runners for this public repository; PostgreSQL is a job-local service on the protected evaluator runner, not a persistent self-hosted or managed database.
- [x] Rerun after runtime probes were added and verify non-root, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, blocked network, and cgroup limits — [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958).
- [x] Pin the topology-smoke Python container image by immutable multi-platform digest.
- [x] Verify the synthetic smoke and real agent-generation job have no m3-evaluator Environment binding or Environment-secret reference; only the protected preflight and evaluator jobs bind that Environment.
- [x] Configure and verify the Environment branch restriction: exactly `main`, no required reviewers, and no admin bypass. Gateway read-back: policy ID `71303783`, config SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`.
- [ ] Provision the immutable evaluator image and record its digest in each run lock. It must emit exactly one score.json matching public-score.schema.json; no raw traces, diagnostics, hidden assertions, or extra files may enter the public output directory.
- [ ] Pin the OS, Python/runtime versions, evaluator dependencies, and scoring code revision.
- [ ] Disable unnecessary network egress from the evaluator job.
- [ ] Confirm the agent job and evaluator job do not share writable volumes, caches, home directories, or process namespaces.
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
- [x] Add disposable local-PostgreSQL CI integration tests for least-privilege success, reference-table access, write denial, manifest/content-digest mismatch, and local-route enforcement.
- [x] Merge the protected manual preflight-only workflow mode; it does not dispatch a model cohort.
- [x] Provision the loopback-only PostgreSQL service and generated evaluator role from the protected workflow.
- [ ] Verify live reference-store custody with the CI preflight. First live run #51874580545 reached the protected job and provisioned PostgreSQL, then exposed a repository-root import-path defect in the guarded preflight; fix is tracked in PR #1163.
- [x] Verify agent/evaluator job separation: the agent job has no service, DSN, credential, fixture mount, or database route; the protected evaluator job owns the ephemeral service.
- [x] Run automated checks for the workflow, Environment boundary, artifact handling, and zero-cost controls; preserve their evidence. A separate reviewer approval is not required.
- [ ] Keep the real model cohort disabled until every required checkbox has evidence; paid execution is not authorized.

## Current status

The live Environment branch policy is already configured and read back as main, no required reviewers, no wait timer, and can_admins_bypass=false. The integrated synthetic topology smoke completed successfully on the research branch in [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958). Its agent and evaluator jobs ran on separate ephemeral GitHub-hosted runners and both runtime probes reported non-root UID 1001, read-only root, noexec /tmp, no-new-privileges, zero effective capabilities, blocked outbound networking, 2 GiB memory, one CPU, and 64 PIDs. The agent artifact contained only candidate.json and trace.jsonl; the evaluator artifact contained only score.json.

The PostgreSQL design now uses a digest-pinned, job-local PostgreSQL 16.16 service. The protected job creates the database, loads the versioned synthetic fixture, and creates a random least-privilege evaluator role. No persistent database, paid managed service, manually configured WireGuard peer, or stored DSN secret is required. The first live Gateway-dispatched preflight (#51874580545) proved the service provisioning step and exposed only a Python import-path defect before reference verification; PR #1163 fixes that code-owned defect. The remote WireGuard policy remains supported only for future remote endpoints and continues to require TLS certificate verification.

The CI fixture is intentionally synthetic and marked qualification_eligible=false. It proves service provisioning, digest integrity, read-only grants, loopback-only routing, and the guarded preflight boundary; it is not model-qualification evidence and cannot authorize a cohort. The protected preflight-only workflow mode runs the live database check and preflight tests without dispatching a model. The real-cohort workflow also provisions its own service, but remains fail-closed until a qualification-eligible reference dataset, exact model revisions, immutable evaluator/agent images, complete run locks, randomized trial order, budgets, and a frozen preregistration exist. No real cohort has been dispatched or scored. The earlier experiments/e007/m3-cohort-draft.json remains a byte-pinned historical snapshot and must not be changed.

The evaluator container currently uses host networking to reach the job-local PostgreSQL service. That shares the runner network namespace, so container-specific outbound egress denial is not claimed yet; the agent container remains --network none on a separate runner. Closing evaluator egress requires moving the service and evaluator container onto a dedicated Docker internal network and passing a distinct container-side DSN; this is a remaining engineering task. The run-lock schema v4 contract pins the local service image, reference table, fixture revision/digest, and explicit loopback-only transport policy. The owner-approved spend ceiling remains zero paid spend. Keep `execution_allowed=false` until the remaining research and preregistration requirements are satisfied; the synthetic PostgreSQL fixture must never be substituted for a qualification-eligible dataset.

## Runtime-attestation regression coverage

The synthetic smoke's runtime probe is implemented in `sandbox_probe.py`. The regression suite exercises fail-closed behavior for non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero effective capabilities, blocked outbound networking, writable allowlisted output, and bounded memory/CPU/PID cgroups. Malformed capability masks and boolean/unbounded resource values are rejected.

Changes under `.github/workflows/m3-evaluator.yml`, `experiments/e007/evaluator/**`, the M3 authorization/runner scripts, and both M3 workflow test modules trigger the integrated `m3-evaluator` synthetic topology smoke after merge to `main`. This smoke validates only the disposable two-job topology and does not provision PostgreSQL, establish a production-grade tenant boundary, or authorize model cohorts.

## Containerized synthetic custody CI status

The PR and protected synthetic custody-preflight workflows now build the evaluator runtime into the container image and run PostgreSQL provisioning, evaluator-DSN creation, privilege/digest checks, egress checks, and the focused integration tests inside the bounded container. The host passes only the ephemeral admin password and pinned PostgreSQL image identity; it receives only the sanitized attestation. This rehearsal is explicitly non-qualifying and cannot authorize a model or cohort.

The legacy real-cohort preflight and per-cell scoring path still uses host-side DSN setup. It remains open under #1191 and must be moved to the run-lock's digest-pinned evaluator image before any real cohort is dispatched.
