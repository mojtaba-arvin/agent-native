# Main Default-Branch Migration

## Objective

Make `main` the canonical default and integration branch without rewriting existing history, discarding active work, weakening branch protections, or retiring evidence-bearing refs prematurely.

No existing commit or protected ref is rewritten.

## Verified history and current state — 2026-12-17

- The original shared migration base was `f0ca627fef4392ebe538caaec6e66b50b76c3c98`.
- The original `main` integration line included `6dbd86b691fa0f915fbd28033770d6978bd8cfee`; preservation commit `6807eef334efe08457ddaeabdeec97bd480e26fa` connected that line to the shared base without rewriting either parent.
- The original target commit `6dbd86b691fa0f915fbd28033770d6978bd8cfee` is a two-parent merge whose tree `815e98d1430b70e5ec4a704833d05bb3af543760` is identical to its second parent `ff626effaa7c2c490407e56060b23ef02fc04400`, already reachable from the integration line. The preservation merge `6807eef334efe08457ddaeabdeec97bd480e26fa` has parents `f0ca627fef4392ebe538caaec6e66b50b76c3c98` and `6dbd86b691fa0f915fbd28033770d6978bd8cfee`.
- [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934) subsequently merged the development history into `main` with merge commit `e2be5d6f629b9de1300cad627943494e15349070`.
- Current protected refs at the latest live inspection: `main` = `e2be5d6f629b9de1300cad627943494e15349070`; `research/reboot-core` = `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`.
- The current compare still reports 7 commits unique to `main` and 13 unique to `research/reboot-core`. Process-policy changes from PRs #936 and #938 remain on the research ref and must be reconciled before the old ref can be retired.
- The repository default is still `research/reboot-core`. Do not describe the migration as complete until the default is changed and independently read back.
- PR #939 is the operational-alignment validation PR. It must pass the full required checks before its exact head is integrated into `main`.
- PR #937 is a separate documentation PR targeting `main`; recheck it after operational workflow changes land.

## Operational alignment

The migration PR aligns active workflow branch filters, checkout refs, evidence lookups, task-gate targeting, T19 acceptance, and maintained agent/V1/branch-governance guidance with `main`.

The existing protected `pull_request_target` task-gate on `main` initially still filtered only `research/reboot-core`. A one-time, read-only `task-gate-repair` run was therefore scoped to owner-authored PR #939, checked out that exact PR head, and executed its commit-message and task-gate validators. Both checks passed; no ruleset or required-check setting was changed. After this PR merges, the standard `task-gate.yml` on `main` will handle future PRs targeting `main`.

The current E-007 dispatch runbook and runner now require `main`. Historical run records that actually used `research/reboot-core` remain unchanged and are labeled as historical evidence.

The installed Agent Native Gateway skill remains pinned to the independently qualified `0.1.0-rc.5` source revision. GH-026 was subsequently merged through [Gateway PR #7549](https://github.com/mojtaba-arvin/github-agent-gateway/pull/7549), merge commit `e11e3affb8dfa1ec61d2db27e5eb6b257f3c1477`, with Gateway version `0.1.0-rc.7`. The target App installation was requalified against that exact immutable source in [Gateway Issue #7554](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7554): `administration:write`, `actions:read`, `contents:write`, and `pull_requests:write` were verified; attestation digest `f94bd56c53fe2a65b538e54e80d3f002b99f7cb211340a52c10350a128871fdc`. The target files and Bootstrap manifest are still pinned to rc.5; adopt rc.7 in a separate normal PR and independently read back the installed lock before invoking GH-026.

## Governance and safety invariants

- Both protected refs must retain PR-only updates, resolved review threads, the required status checks `gate` and `acceptance`, deletion protection, and non-fast-forward protection.
- Keep the existing rulesets and review requirements intact. Do not weaken or bypass them to make the migration pass.
- The `m3-evaluator` Environment branch policy must name `main`; record the API's limitation that it does not expose per-policy branch/tag type in read-back.
- The Gateway operation for changing the default branch must bind the exact current default, exact target branch, and full target SHA; mutate only `default_branch`; and independently verify both metadata and target-ref read-back.
- No force-push, direct protected-branch update, PAT-based fallback, or branch-protection bypass is permitted.

## Required completion sequence

1. Pass task-gate, acceptance policy, commit-identity, and full CI on PR #939.
2. Integrate the exact validated head through a normal PR targeting `main`; preserve all unique commits and verify the resulting merge ancestry.
3. Re-run checks on PR #937 after the main workflow alignment, update its head through Gateway if required, and merge its maintainer-authored documentation change.
4. Verify all active workflow triggers, scheduled acceptance, task-gate paths, T19, E-007 dispatch, and maintained documentation target `main`.
5. Re-read both rulesets and the `m3-evaluator` Environment policy; preserve required status checks and branch protections.
6. Implement, merge, and release the guarded Gateway default-branch operation, then execute it with the exact current default and target SHA. Independently read back the new default and unchanged `main` ref.
7. Inventory every branch, open PR, issue, release, Environment, workflow, and deployment dependency. Remove only branches whose complete content is reachable from `main` and whose replacement PR is merged; remove a legacy-only ruleset before deleting its branch. Do not retain obsolete branches as archives by default.
8. Keep `NEW_WORK_PAUSED=false` until the recovery criteria in [issue #931](https://github.com/mojtaba-arvin/agent-native/issues/931) are satisfied; do not re-enable it merely because the default-branch migration is complete.

## Completion evidence

The migration is complete only after the final main PR and required checks pass, protections remain unchanged, the Environment policy is verified, the Gateway default-branch operation returns a correlated success and independent read-back, PR #937 is merged, and the complete branch/workflow dependency inventory is recorded with exact URLs and SHAs.
