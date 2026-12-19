# M3 research execution preflight

**Status:** preparation only; no model cohort dispatched.  
**Baseline:** `research/reboot-core@ec3975ff11f33516e0d98e349283cbf7b3f19789`  
**Purpose:** remove repository-side uncertainty while staying within the owner's zero-paid-spend ceiling (GitHub Actions free usage only).

## First topology-smoke result (2026-11-19)

The first synthetic topology smoke passed after PR #92 was integrated:
[run #44493638711](https://github.com/mojtaba-arvin/agent-native/actions/runs/44493638711)
on `research/reboot-core@329c0ed4e19571d9cfad5c98197c0a2a60612bc7`.

- The agent and evaluator ran as separate GitHub-hosted jobs.
- The agent artifact ZIP contained exactly `candidate.json` and `trace.jsonl`.
- The evaluator artifact ZIP contained exactly `score.json`.
- The score reported `passed=true`, `no_apply=true`, and both oracle path/content disclosure flags false.
- The smoke used a deterministic stub and a synthetic oracle created only inside the evaluator container; it is not an LLM or hidden-oracle evaluation.

PR #93 added fail-closed runtime probes and the integrated rerun passed. Both containers reported UID 1001, read-only root, noexec /tmp, no-new-privileges, zero effective capabilities, blocked outbound networking, 2 GiB memory, 1 CPU, and 64 PIDs. M3-000 is complete; M3-001 remains blocked on a qualifying free model cohort and protected hidden-oracle custody.

## Current verified state

| Area | Observed state | M3 consequence |
|---|---|---|
| Existing E-007 pilot | `dispatch.json` is preregistered as `ready_for_manual_dispatch`, `no_apply=true`; Qwen3 8B, one repetition, four matched A–D cells | Feasibility pilot only; not a three-tier evaluation |
| Task coverage | The frozen pilot still uses one task (`e009-add-readonly-operation`); PR #74 adds three public draft tasks for operation addition, backward-compatible field addition, and tenant isolation | Public task prompts now exist; hidden evaluator oracles, pinned baseline fixtures, and independent scoring contracts remain outstanding |
| Model coverage | One local model ID, `qwen3:8b` | Strong/medium/weak tiers and immutable provider/model versions remain unselected |
| Cost telemetry | Case manifests use `unpriced_local`; monetary prices and cost ceilings are null | Cannot produce decision-grade cost-per-accepted-task comparisons |
| Agent/oracle separation | PR #89 hardens preflight: rejects symlinks/hard links, verifies oracle file/parent ownership and owner-only permissions, and removes the oracle path from public evidence objects. The integrated M3-000 topology smoke passed on run #44494715332 with runtime attestations for non-root, read-only, noexec, no-new-privileges, zero capabilities, network isolation, and cgroup limits | These checks are defense-in-depth only; disposable agent and evaluator process/filesystem/network sandboxes are still not implemented |
| Execution route | `.github/workflows/ci.yml` has manual CPU diagnostics explicitly labeled not M3 acceptance; `e007-provider-diagnostic.yml` is a one-cell Qwen3 diagnostic | Neither is the M3 acceptance runner |
| Dispatch guard | The factorial runner pins the revision, validates the four-cell manifest before provisioning, enforces no-apply, and accepts only `main` | Preserve this boundary; do not dispatch from a feature branch |

## Work required before M3 can be called decision-grade

1. **Task corpus:** three public task prompts are now drafted under `experiments/e007/tasks/` and recorded in the unregistered `experiments/e007/m3-cohort-draft.json`. Still required: immutable baseline fixtures, hidden evaluator oracles stored outside the agent workspace, candidate contracts, explicit failure classes, and stable task/candidate identities.
2. **Cohort design:** preregister strong, medium, and weak model tiers; exact provider/model version or immutable model digest; sampling parameters; repetitions; randomized order; per-run and cohort-level token/tool/time ceilings; abort rules; and exclusion rules. Keep each model tier separately scored.
3. **Cost accounting:** pin input/output tariffs or declare the run self-hosted with measured hardware/energy cost. Unknown prices must remain unknown, never zero. Establish per-run and total spend ceilings before credentials are used.
4. **Isolation:** the synthetic topology smoke now verifies separate ephemeral agent/evaluator jobs, non-root no-network containers, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, and cgroup resource limits. The remaining work is to bind the real agent runtime and protected hidden-oracle custody to this proven topology; a subprocess or separate directory is not sufficient.
5. **Evidence integrity:** pin source revision, task/case manifests, model identity, runtime image/tool versions, oracle revision, and all artifact hashes. Proposal, validation, and safe plan must carry the exact same candidate hash. Preserve failures, timeouts, infrastructure-invalid trials, and missing telemetry.
6. **Runner:** create a dedicated manual-only M3 workflow that validates all frozen manifests and approval inputs before provisioning. It must not be reachable from ordinary PR, push, or scheduled CI events.
7. **Acceptance:** run deterministic validators and isolation negative tests before any model request; then independently inspect the complete raw artifact. A green workflow alone is not acceptance.

## Remaining protected setup

- The repository owner has authorized a zero-paid-spend ceiling, limited to GitHub Actions free usage for this public repository. Paid API/GPU workloads are not authorized.
- A protected GitHub Environment and evaluator-only oracle custody are still required. The current GitHub integration cannot create or write protected Environment secrets, so this administrative setup remains unavailable through the current connection.
- Prefer a qualifying open-weight/free-tier model path. Do not treat the existing CPU-only Qwen3 diagnostic as M3 acceptance.

## Safety and dispatch decision

No paid API/GPU workload has been started. No hidden-oracle cohort or real LLM run has been executed. M3-000 synthetic topology verification is complete; M3-001 remains blocked until a qualifying zero-cost model path, protected Environment, hidden-oracle custody, and the three-task/three-tier preregistered cohort are implemented and verified.

## Immediate next engineering steps

- Complete protected `m3-evaluator` Environment configuration and evaluator-only hidden-oracle custody; do not expose oracle files or keys to the agent job.
- Identify and pin qualifying free/open-weight model tiers; if none meet the preregistered quality threshold, keep M3 blocked rather than weakening acceptance.
- Build isolated baseline fixtures and hidden evaluator contracts for the three task drafts without exposing assertions or oracle data to agent workspaces.
- Implement a separate manual-only real-cohort dispatch workflow and validate its fail-closed manifest/approval gate.
- Do not request or incur paid spend; only proceed with a no-cost path that meets the same isolation and evidence standards.

## 2026-12-19 implementation update

This addendum supersedes older draft-path and oracle-custody statements above.

- `experiments/e007/m3-cohort-draft.json` is the immutable historical snapshot pinned by `project-control/PREREGISTRATIONS.json`. Its Git blob hash must not change.
- The current PostgreSQL design is kept separately in `experiments/e007/m3-cohort-draft-postgres.json`. It remains unregistered, `status=draft`, `preregistered=false`, `execution_allowed=false`, and `no_apply=true`.
- PR #998 merged the PostgreSQL reference-store preflight helper, run-lock schema v2, TLS enforcement, exact manifest checks, and least-privilege role checks. It also rejects privileged PostgreSQL role attributes and membership in any other role.
- PR #999 merged a manual, main-only `postgres-preflight` mode bound to the `m3-evaluator` GitHub Environment. It is preflight-only and does not dispatch a model or score a candidate. The agent and synthetic evaluator jobs remain credential-free.
- The E-007 CI suite now includes disposable local PostgreSQL integration coverage for read-only access, role-membership rejection, write-grant rejection, and manifest-digest mismatch. This is not a test against the owner-provisioned M3 database.
- PR #1000 restores the historical snapshot byte-for-byte, moves the PostgreSQL draft to its own unregistered path, and adds preregistration-integrity regression checks.

The `m3-evaluator` Environment branch policy is configured for `main` and was verified with no required reviewers, no wait timer, and administrator bypass disabled. No `M3_POSTGRES_DSN` secret, owner-provisioned PostgreSQL dataset, evaluator-only private network, or ephemeral private evaluator runner has been provisioned.

The full real scoring workflow is still incomplete: it must consume a real agent candidate artifact, invoke the PostgreSQL preflight before any reference-data query, execute the evaluator in a network-isolated protected job, and publish only public score summaries. Exact strong/medium/weak model identities, immutable revisions, sampling parameters, repetitions, randomized order, and zero-cost runner details remain unselected. No model cohort or paid workload has been dispatched.
