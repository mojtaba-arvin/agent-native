# Main Default-Branch Migration

## Objective

Make `main` the repository's canonical default branch without rewriting history, discarding active development, weakening branch protections, or retiring evidence-bearing refs prematurely.

## Verified source history

- Current integration line: `research/reboot-core` at `f0ca627fef4392ebe538caaec6e66b50b76c3c98`.
- Protected target: `main` at `6dbd86b691fa0f915fbd28033770d6978bd8cfee`.
- GitHub compare reports the integration line as 1,303 commits ahead and 1 behind the target.
- The only target-side commit is a merge commit whose tree is identical to its second parent, `ff626effaa7c2c490407e56060b23ef02fc04400`; that parent is already in the integration line. It contributes merge topology, not unique file content.

## History-preserving integration

A migration branch is based on the exact integration-line SHA and adds a two-parent merge commit:

- First parent: `f0ca627fef4392ebe538caaec6e66b50b76c3c98`.
- Second parent: `6dbd86b691fa0f915fbd28033770d6978bd8cfee`.
- Merge commit: `6807eef334efe08457ddaeabdeec97bd480e26fa`.

The merge commit retains the integration-line tree unchanged and makes the protected `main` history an ancestor. No existing commit or protected ref is rewritten.

## Required rollout

1. Review and merge the history-reconciliation PR into the current protected integration branch using the configured PR-only path.
2. Open the same migration head against `main`; require the existing `gate` and `acceptance` checks and the active main ruleset.
3. Align workflow branch filters, checkout refs, task-gate targeting, scheduled acceptance, process-health measurement, release/evidence dispatches, and maintained operational documentation with `main`. Keep historical audit records and immutable experiment provenance unchanged.
4. Verify that both protected branches retain equivalent PR, review-thread, and required status checks before changing the default.
5. Change the repository default to `main` only through the guarded Gateway operation, binding the expected old default and exact target SHA, then independently read back the result.
6. Retain `research/reboot-core` until a complete post-switch inventory proves no unique active work, PR, issue, release, or workflow depends on it. Do not delete it as part of this migration.

## Protection invariants

Both `main` and `research/reboot-core` currently have active rulesets requiring pull requests, resolved review threads, and the `gate` and `acceptance` status checks. Preserve these requirements. No force-push, direct protected-branch update, bypass, or temporary weakening is part of this plan.

## Completion evidence

The migration is complete only when the history comparison, merged PRs, required checks, both rulesets, final default-branch read-back, and complete branch/workflow dependency inventory are recorded here with exact URLs and SHAs.