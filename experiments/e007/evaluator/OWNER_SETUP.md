# M3 evaluator owner setup checklist

This checklist prepares the owner-controlled execution boundary. It does not
create secrets, provision databases, configure GitHub settings, approve
spending, or enable dispatch.

## 1. Protected GitHub Environment

- [x] Create an environment named `m3-evaluator`.
- [x] Do not configure required reviewers; reviewer approval is not part of this acceptance.
- [x] Restrict deployment branches to `main` with the GH-019 custom branch policy.
- [x] Set `can_admins_bypass=false`.
- [x] Keep agent-generation jobs outside the Environment; only protected PostgreSQL preflight and evaluator jobs bind it.
- [x] Record the environment protection configuration as reviewable evidence.

## 2. PostgreSQL reference-data custody

- [ ] Provision a dedicated PostgreSQL database or isolated M3 reference schema.
- [ ] Load reviewed expected outcomes, fixtures, and scoring inputs; assign an immutable dataset revision and canonical digest.
- [ ] Create separate owner/migration and evaluator roles. The workflow must use only the evaluator role, with no membership in any other role and no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION, or BYPASSRLS attributes.
- [ ] Grant the evaluator role only required CONNECT, USAGE, and SELECT privileges; verify it cannot write, alter schema, create objects, or grant privileges.
- [ ] Revoke default PUBLIC access and do not rely on row-level security as the sole isolation boundary.
- [ ] Provision a WireGuard gateway and one private database CIDR; its peer AllowedIPs must contain exactly that CIDR, with no default route, extra routes, DNS overrides, or shell hooks.
- [ ] Set the `M3_EVALUATOR_DATABASE_CIDR` Environment variable to the same CIDR pinned in the cohort and all run locks.
- [ ] Add `M3_EVALUATOR_WIREGUARD_CONFIG` and `M3_POSTGRES_DSN` only as secrets in the protected `m3-evaluator` Environment. Never place either in repository secrets, workflow inputs, Gateway requests, artifacts, or chat.
- [ ] Require TLS certificate verification for remote connections. The DSN host must be a private IP literal inside the pinned database CIDR.
- [ ] Keep the agent job on a separate GitHub-hosted runner with no secrets and a network-disabled sandbox; only the protected evaluator job establishes the WireGuard route.
- [ ] Keep protected jobs using the shared WireGuard peer serialized; the workflow concurrency group enforces this. Provision distinct per-run peers before enabling parallel evaluator jobs.
- [ ] Verify the evaluator can read the pinned dataset while the agent job cannot connect, enumerate, mount, or read it.
- [ ] Preserve an immutable snapshot/backup and rotate credentials after the cohort.

## 3. Runner and image

- [x] Initial topology smoke run #44493638711 passed separate ephemeral GitHub-hosted agent/evaluator jobs.
- [x] Use GitHub-hosted ephemeral runners for this public repository; private PostgreSQL access is designed through the protected evaluator job's WireGuard overlay, not a persistent self-hosted runner.
- [x] Rerun after runtime probes were added and verify non-root, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, blocked network, and cgroup limits — [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958).
- [x] Pin the topology-smoke Python container image by immutable multi-platform digest.
- [x] Verify the synthetic smoke and real agent-generation job have no m3-evaluator Environment binding or Environment-secret reference; only the protected preflight and evaluator jobs bind that Environment.
- [x] Configure and verify the Environment branch restriction: exactly `main`, no required reviewers, and no admin bypass. Gateway read-back: policy ID `71303783`, config SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`.
- [ ] Provision the immutable evaluator image and record its digest in each run lock. It must emit exactly one score.json matching public-score.schema.json; no raw traces, diagnostics, hidden assertions, or extra files may enter the public output directory.
- [ ] Pin the OS, Python/runtime versions, evaluator dependencies, and scoring code revision.
- [ ] Disable unnecessary network egress from the evaluator job.
- [ ] Confirm the agent job and evaluator job do not share writable volumes, caches, home directories, or process namespaces.
- [ ] Preserve the runner image digest and environment inventory in the run manifest.

## 4. Model and spend approval

- [x] Record the owner-approved zero-paid-spend ceiling: GitHub Actions free usage for this public repository only.
- [ ] Select exact open-weight model identifiers and immutable model versions for strong, medium, and weak tiers using a qualifying free route.
- [ ] Record inference runtime version, quantization, sampling parameters, context limits, and tool configuration.
- [ ] Set token, tool-call, wall-time, retry, and concurrency budgets for the selected free route.
- [ ] Ensure any future agent credential cannot access the PostgreSQL reference store.
- [ ] If no free model path meets the preregistered quality threshold, do not run a decision-grade cohort; do not substitute a paid provider.

## 5. Freeze the preregistration

- [ ] Pin the three public task files and their SHA-256 hashes.
- [ ] Pin the PostgreSQL schema revision, dataset revision, canonical dataset digest, and evaluator/scoring revision.
- [ ] Freeze the 2x2 proposal/disclosure design, randomization seed procedure, repetitions per cell, and sampling parameters.
- [ ] Define eligibility, timeout, retry, failure, and missing-data treatment.
- [ ] Preserve all raw traces, failed runs, timeouts, invalid trials, and ineligible runs; never convert unknown cost or missing results to zero.
- [ ] Hash the complete cohort manifest and add it to `research/registry/preregistrations.json` only after every required field is fixed; initialize its append-only `run_ids` ledger as an empty list.
- [ ] After each successful cell, append its exact target workflow run ID to the registry record before issuing the next Gateway request in randomized order.

## 6. Automated preflight and owner verification

- [x] Run the boundary tests and verify the candidate hash is identical across proposal, semantic validation, and plan.
- [x] Verify `no_apply=true` and prove no apply endpoint or handler is invoked.
- [x] Implement a synthetic topology smoke with no paid provider calls.
- [x] Initial smoke run #44493638711 completed successfully; agent artifact contained only candidate/trace and evaluator artifact contained only score.json.
- [x] Run the updated sandbox-attestation version after merge and preserve its score artifact — score artifact `15659493637`; agent artifact `15659356881`.
- [x] Implement the PostgreSQL preflight contract and DB-API unit tests for role identity, privileged attributes and memberships, TLS, privilege denial, manifest pinning, secret handling, and diagnostic redaction.
- [x] Add disposable local-PostgreSQL CI integration tests for least-privilege success, role-membership rejection, write-grant rejection, and manifest-digest mismatch.
- [x] Merge the protected manual preflight-only workflow mode; it does not dispatch a model cohort.
- [ ] Provision the WireGuard peer and Environment secrets/variable, then verify the live private PostgreSQL route and custody from the protected job.
- [ ] Verify agent/evaluator network separation and the owner-provisioned database after provisioning.
- [x] Run automated checks for the workflow, Environment boundary, artifact handling, and zero-cost controls; preserve their evidence. A separate reviewer approval is not required.
- [ ] Keep the real model cohort disabled until every required checkbox has evidence; paid execution is not authorized.

## Current status

The live Environment branch policy is already configured and read back as `main`, no required reviewers, no wait timer, and `can_admins_bypass=false`. The integrated synthetic topology smoke completed successfully on the research branch in [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958). Its agent and evaluator jobs ran on separate ephemeral GitHub-hosted runners and both runtime probes reported non-root UID 1001, read-only root, noexec `/tmp`, no-new-privileges, zero effective capabilities, blocked outbound networking, 2 GiB memory, one CPU, and 64 PIDs. The agent artifact contained only `candidate.json` and `trace.jsonl`; the evaluator artifact contained only `score.json`. This is synthetic topology evidence only. The `m3-evaluator` Environment branch restriction is configured and read back as `main`, no required reviewers, no wait timer, and `can_admins_bypass=false`; GitHub does not return branch/tag type in the policy list. The active PostgreSQL design draft is `experiments/e007/m3-cohort-draft-postgres.json`; the earlier `experiments/e007/m3-cohort-draft.json` is a byte-pinned historical snapshot and must remain unchanged.
The PostgreSQL preflight code has DB-API fake tests and disposable local-PostgreSQL CI integration tests. The owner-provisioned M3 database, private dataset, evaluator role, WireGuard gateway, Environment secrets, and database CIDR variable are not yet provisioned or tested. The run-lock schema v3 pins the PostgreSQL secret-variable name, WireGuard secret-variable name, network policy/interface/mode, private database CIDR, evaluator role, schema/manifest, dataset revision and digest, and TLS requirement. The protected preflight-only mode remains non-executable until those owner values are supplied; it does not run an agent or score a candidate. The new `real-cohort` workflow path now wires one preregistered task/tier cell through Gateway authorization, frozen manifest/run-lock validation, protected PostgreSQL preflight, a network-disabled agent job outside the Environment, and a separate protected evaluator job. It remains fail-closed until the canonical frozen preregistration is registered, all tier run-locks and a public digest-pinned agent image exist, `execution_allowed=true`, and the owner-provisioned database, secrets, and CIDR are verified. No real cohort has been dispatched or scored by this path. See [REAL_COHORT_DISPATCH.md](REAL_COHORT_DISPATCH.md) and [AGENT_IMAGE_CONTRACT.md](AGENT_IMAGE_CONTRACT.md). Qualifying model tiers, frozen preregistration, and real cohort execution also remain incomplete. The owner-approved spend ceiling is zero paid spend. Keep `execution_allowed=false` until the remaining owner gates above are verified.

## Runtime-attestation regression coverage

The synthetic smoke's runtime probe is implemented in `sandbox_probe.py`. The regression suite exercises fail-closed behavior for non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero effective capabilities, blocked outbound networking, writable allowlisted output, and bounded memory/CPU/PID cgroups. Malformed capability masks and boolean/unbounded resource values are rejected.

Changes under `.github/workflows/m3-evaluator.yml`, `experiments/e007/evaluator/**`, the M3 authorization/runner scripts, and both M3 workflow test modules trigger the integrated `m3-evaluator` synthetic topology smoke after merge to `main`. This smoke validates only the disposable two-job topology and does not provision PostgreSQL, establish a production-grade tenant boundary, or authorize model cohorts.
