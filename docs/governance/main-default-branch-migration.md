# Main Default-Branch Migration

## Objective

Make `main` the canonical default and integration branch without rewriting existing history, discarding active work, weakening branch protections, or retiring evidence-bearing refs prematurely.

## Current verified state

- Repository default: `research/reboot-core`.
- Protected target: `main` at `e2be5d6f629b9de1300cad627943494e15349070`.
- Current protected research head: `research/reboot-core` at `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`.
- GitHub compare from shared base `f0ca627fef4392ebe538caaec6e66b50b76c3c98` reports 7 commits unique to `main` and 13 unique to `research/reboot-core`.
- The original research history was integrated into `main` without rewriting refs by [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934), merge commit `e2be5d6f629b9de1300cad627943494e15349070`.
- Process-policy changes subsequently landed on the legacy research ref through [PR #936](https://github.com/mojtaba-arvin/agent-native/pull/936) and [PR #938](https://github.com/mojtaba-arvin/agent-native/pull/938). They are not yet in `main`.
- The final operational reconciliation is [PR #939](https://github.com/mojtaba-arvin/agent-native/pull/939), a validation PR based on the current research head. It is not to be merged into `research/reboot-core`; after checks pass, the same head will be opened against `main` as the final integration PR.

## Operational alignment in the final PR

The final reconciliation aligns:

- Active workflow branch filters, checkout refs, evidence lookups, and task-gate targeting to `main`.
- Agent instructions, V1 planning guidance, branch hygiene, branch naming, and migration documentation to `main`.
- T19 acceptance runner to `main`, using the one-time owner-only exception for exact path `acceptance/T19.sh` under migration issue #572.
- GitHub merge-commit provenance validation, so only standard merge commits backed by an associated merged PR are exempted from ordinary Conventional Commit checks.
- Agent Native's Gateway pin to skill `0.1.0-rc.7` at immutable source commit `aa4152fa0b4193078e78c1803b32bb343f19f3f8`, including guarded operation GH-026.

Research-specific evaluator/lifecycle runbooks and acceptance plans remain unchanged in this process PR; they retain their research ownership and are not silently reclassified as general operational documentation.

## Protection and environment invariants

- Both `main` and `research/reboot-core` have active rulesets requiring pull requests, resolved review threads, and the `gate` and `acceptance` checks, plus deletion and non-fast-forward protection.
- Both rulesets allow merge and rebase; preserve these requirements.
- The `m3-evaluator` Environment branch policy now names `main`. GitHub read-back verifies the policy name and environment configuration, but the API does not expose per-policy branch/tag type; record that verification limitation rather than claiming type read-back.
- No force-push, direct protected-branch update, bypass, or temporary weakening is part of this migration.

## Required completion sequence

1. Pass task gate, acceptance skip-process policy, commit identity, and CI on validation PR #939.
2. Open the exact same head against `main` and merge through the normal protected PR path. The resulting merge must connect the current research and main histories.
3. Verify on `main` that active workflows, scheduled acceptance, task-gate, and maintained operational documentation target `main`.
4. Re-read both rulesets and the `m3-evaluator` Environment branch policy.
5. Execute Gateway GH-026 with expected current default `research/reboot-core`, exact target `main` SHA, and independently verify the new default branch and unchanged target ref.
6. Re-run checks on PR #937 after the main workflow alignment, update its head through Gateway if required, and merge its maintainer-authored two-file documentation change.
7. Inventory every branch, open PR, issue, release, environment, workflow, and deployment dependency. Remove only branches whose complete content is reachable from `main` and whose replacement PR is merged; remove any legacy-only ruleset before deleting its branch. Do not retain obsolete branches as archives by default.
8. Keep `NEW_WORK_PAUSED=false` until the recovery criteria in [issue #931](https://github.com/mojtaba-arvin/agent-native/issues/931) are satisfied; do not re-enable it merely because the default-branch migration is complete.

## Completion evidence

The migration is complete only after the final main PR, required checks, unchanged protections, Environment policy, GH-026 read-back, PR #937 merge, and full branch/workflow dependency inventory are recorded here with exact URLs and SHAs.
