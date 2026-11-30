# Research evidence: CI policy staging audit

This file is the research artifact required by Issue #311 for the accompanying [CI policy audit](../docs/issue-311-ci-policy-staging.md).

## Observations

- Current integration base at audit time: `research/reboot-core`.
- Historical candidate: `research/ci-policy-staging`.
- GitHub compare: diverged, 179 commits ahead and 913 behind; merge base `aba2a54f05e9e3cace7c004b2b4e520b243cd0fe`.
- Active ruleset evidence for `research/reboot-core`: ruleset `27708604`, required status contexts `gate` and `acceptance`, review-thread resolution enabled, zero required approvals.
- `Commit identity` runs on PRs but is not in the recorded required-check list.
- T16 image and preflight workflows have explicit input-path filters and retain manual dispatch.
- PR #323 validated the path-filter regression on a research/test head; it was not a docs-only event.

## Interpretation

The hard merge contract is the native ruleset's required contexts, not every workflow that happens to run. The two required contexts are produced by task-gate and task-acceptance. Commit identity and Agent Native CI provide additional validation, but their presence in Actions must not be misreported as native required-check enforcement.

A live docs-only PR observation remains outstanding in Issue #311. The current research gate and research acceptance mode both require a research artifact and a test file, so a pure docs-only PR referencing Issue #311 is not a valid test vehicle: it would be rejected by the policy being observed. Do not weaken that gate to manufacture the observation. Identify an already-valid process/docs vehicle or obtain a separately scoped policy decision before attempting a pure docs-only probe.

## Preservation boundary

The historical candidate is retained unchanged. Its old CI workflow history is not copied into the current branch; selected unified CI work already exists through PR #65, and the current cost/path-filter work is tracked through Issue #311 and PR #312/#323. No default-branch or ruleset change is proposed.

## Live ruleset read (2026-11-30)

- Repository API confirms default branch `research/reboot-core`.
- Active ruleset 27708604 applies to `research/reboot-core`; required contexts are `gate` and `acceptance` (GitHub Actions integration 15368).
- The ruleset has `strict_required_status_checks_policy=false`, requires zero approvals, requires review-thread resolution, permits squash/rebase, protects deletion/non-fast-forward, and has no bypass actors (`current_user_can_bypass=never`).
- Agent Native CI Layer 0 checks merge-base freshness but is not a required context. Neither `gate` nor `acceptance` performs that ancestry check. Consequently, freshness is not guaranteed by native merge protection; treat this as a governance gap.
- Active ruleset 27363699 for `main` contains deletion and non-fast-forward protection only. The classic branch-protection endpoint returned 403, so classic settings remain unknown.
- No ruleset, branch protection, required-check, bypass, or default-branch setting was changed.
