# M3 evaluator owner setup checklist

This checklist prepares the owner-controlled execution boundary. It does not
create secrets, configure GitHub settings, approve spending, or enable dispatch.

## 1. Protected GitHub Environment

- [x] Create an environment named `m3-evaluator`.
- [x] Do not configure required reviewers; reviewer approval is not part of this acceptance.
- [x] Restrict deployment branches to `research/reboot-core` with the GH-019 custom branch policy.
- [x] Set `can_admins_bypass=false`.
- [ ] Keep the environment unavailable to the agent-generation job.
- [x] Record the environment protection configuration as reviewable evidence.

## 2. Oracle custody

- [ ] Store the oracle decryption key only as an environment-scoped secret in
      `m3-evaluator`; never as a repository-wide secret or agent-job secret.
- [ ] Add the secret through GitHub Environment settings only after the workflow
      defines its exact secret name. Gateway does not read or write Environment
      secrets; never send the secret value to Gateway or chat.
- [ ] Keep oracle fixtures in a private owner-controlled source, not in the
      repository, workflow artifacts, caches, or agent workspace.
- [ ] Provision the oracle into a fresh evaluator-only directory with directory
      mode `0700` and file mode `0600`.
- [ ] Verify the evaluator sees the oracle while the agent job cannot list,
      mount, decrypt, or read it.
- [ ] Ensure the evaluator job never uploads oracle contents, paths, keys, or
      derived answer text. Upload only score summaries and opaque evidence IDs.
- [ ] Rotate the key after the evaluation and remove temporary runner storage.

## 3. Runner and image

- [x] Initial topology smoke run #44493638711 passed separate ephemeral GitHub-hosted agent/evaluator jobs; do not reuse a persistent self-hosted runner shared with the agent job.
- [x] Rerun after runtime probes were added and verify non-root, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, blocked network, and cgroup limits — [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958).
- [x] Pin the topology-smoke Python container image by immutable multi-platform digest.
- [x] Verify the synthetic smoke has no m3-evaluator environment binding or Environment-secret reference; reserve that Environment for the future real evaluator job.
- [x] Configure and verify the Environment branch restriction: exactly `research/reboot-core`, no required reviewers, and no admin bypass. Gateway read-back: policy ID `70796353`, config SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`.
- [ ] Provision evaluator-only oracle custody.
- [ ] Pin the OS, Python/runtime versions, evaluator dependencies, and scoring
      code revision.
- [ ] Disable unnecessary network egress from the evaluator job.
- [ ] Confirm the agent job and evaluator job do not share writable volumes,
      caches, home directories, or process namespaces.
- [ ] Preserve the runner image digest and environment inventory in the run
      manifest.

## 4. Model and spend approval

- [x] Record the owner-approved zero-paid-spend ceiling: GitHub Actions free usage for this public repository only.
- [ ] Select exact open-weight model identifiers and immutable model versions for strong, medium, and weak tiers using a qualifying free route.
- [ ] Record inference runtime version, quantization, sampling parameters, context limits, and tool configuration.
- [ ] Set token, tool-call, wall-time, retry, and concurrency budgets for the selected free route.
- [ ] Ensure any future agent credential cannot access the oracle.
- [ ] If no free model path meets the preregistered quality threshold, do not run a decision-grade cohort; do not substitute a paid provider.

## 5. Freeze the preregistration

- [ ] Pin the three public task files and their SHA-256 hashes.
- [ ] Pin the evaluator/scoring revision and schema version.
- [ ] Freeze the 2x2 proposal/disclosure design, randomization seed procedure,
      repetitions per cell, and sampling parameters.
- [ ] Define eligibility, timeout, retry, failure, and missing-data treatment.
- [ ] Preserve all raw traces, failed runs, timeouts, invalid trials, and
      ineligible runs; never convert unknown cost or missing results to zero.
- [ ] Hash the complete cohort manifest and add it to
      `project-control/PREREGISTRATIONS.json` only after every required field
      is fixed.

## 6. Automated preflight and owner verification

- [x] Run the boundary tests and verify the candidate hash is identical across
      proposal, semantic validation, and plan.
- [x] Verify `no_apply=true` and prove no apply endpoint or handler is invoked.
- [x] Implement a synthetic-oracle topology smoke with no paid provider calls.
- [x] Initial smoke run #44493638711 completed successfully; agent artifact contained only candidate/trace and evaluator artifact contained only score.json.
- [x] Run the updated sandbox-attestation version after merge and preserve its score artifact — score artifact `15659493637`; agent artifact `15659356881`.
- [ ] Verify protected environment configuration, oracle custody, and separate runner trust zones.
- [x] Run automated checks for the workflow, environment boundary, artifact handling, and zero-cost controls; preserve their evidence. A separate reviewer approval is not required.
- [ ] Keep the real model cohort disabled until every required checkbox has evidence; paid execution is not authorized.

## Current status

The integrated synthetic topology smoke completed successfully on the research branch in [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958). Its agent and evaluator jobs ran on separate ephemeral GitHub-hosted runners and both runtime probes reported non-root UID 1001, read-only root, noexec `/tmp`, no-new-privileges, zero effective capabilities, blocked outbound networking, 2 GiB memory, one CPU, and 64 PIDs. The agent artifact contained only `candidate.json` and `trace.jsonl`; the evaluator artifact contained only `score.json`. The score artifact reports `passed=true`, `no_apply=true`, and no oracle path/content disclosure. This is synthetic topology evidence only. The `m3-evaluator` Environment branch restriction is now configured through Gateway and independently read back: exactly `research/reboot-core`, no required reviewers, no wait timer, and `can_admins_bypass=false` (policy ID `70796353`; config SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`). GitHub does not return branch/tag type in the policy list; Gateway submitted type `branch` but cannot verify that field by read-back. The synthetic smoke no longer binds to this Environment. Real hidden-oracle provisioning, qualifying model tiers, frozen preregistration, and real cohort execution remain unimplemented. Required reviewers are intentionally not part of the Environment policy. The owner-approved spend ceiling is zero paid spend. Keep `execution_allowed=false` until the remaining owner gates above are verified.


## Runtime-attestation regression coverage

The synthetic smoke's runtime probe is implemented in `sandbox_probe.py`. The regression suite now explicitly exercises fail-closed behavior for every reported restriction: non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero effective capabilities, blocked outbound networking, writable allowlisted output, and bounded memory/CPU/PID cgroups. Malformed capability masks and boolean/unbounded resource values are rejected.

Changes under `experiments/e007/evaluator/**` and `tests/test_m3_evaluator_workflow.py` trigger the integrated `m3-evaluator` synthetic topology smoke after merge to `research/reboot-core`. The live Environment branch policy is already configured and read back as documented above; this smoke validates only the disposable two-job topology and does not provision the real hidden oracle, establish a production-grade tenant boundary, or authorize model cohorts.
