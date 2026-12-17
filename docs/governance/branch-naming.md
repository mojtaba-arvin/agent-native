# Branch naming policy

## Canonical contract

All new human-authored branches MUST match this exact full-string pattern:

```regex
^(main|(feat|fix|test|docs|refactor|perf|ci|build|chore|audit|quality)/issue-[0-9]+-[a-z0-9]+(-[a-z0-9]+)*)$
```

The only human-authored exception is exactly `main`. Allowed prefixes are: `feat`, `fix`, `test`, `docs`, `refactor`, `perf`, `ci`, `build`, `chore`, `audit`, `quality`.

Examples:
- `main`
- `feat/issue-123-add-audio-ingestion`
- `fix/issue-124-handle-empty-transcript`
- `docs/issue-125-update-contributor-guide`
- `chore/issue-126-refresh-ci-cache`

Names such as `feature/foo`, `agent/...`, `task/T10-...`, uppercase segments, underscores, spaces, missing Issue IDs, or extra path segments are invalid for new human-authored work.

## Issue linkage and slug

Create or reuse a real, relevant GitHub Issue in this repository before creating a human task branch. The decimal number in `issue-<number>` must identify that Issue. The remaining slug is lowercase ASCII kebab-case and describes the work; it must not identify an agent, command, session, date, or opaque run.

## Local validation

Run:

```bash
python3 scripts/validate_branch_name.py "$(git branch --show-current)"
python3 -m unittest discover -s scripts -p 'test*.py'
```

The validator is the executable source of truth and uses a full match. The test suite checks every allowed prefix, malformed names, and CLI exit behavior.

## CI enforcement boundary

The `Agent Native CI` fast job validates the actual `github.head_ref` on `pull_request` events. This is a PR-time gate after a branch already exists. It is not a GitHub ref-creation hook and does not prevent a nonconforming ref from being created or pushed. No bot exemption is currently configured; bot refs are not valid human branch names.

## Legacy transition

This policy applies immediately to new human-authored branches and PR heads. Existing historical refs are inventoried in [the legacy branch audit](branch-naming-legacy-audit.md). Historical refs are preserved; they are not approved naming alternatives. Existing open PR heads are not renamed or deleted in this rollout because GitHub branch renames can close PRs and discard continuity of review history. Their exact head SHAs and PR references remain recorded in the audit.

## Default branch

The canonical integration and target default branch is `main`. The history-preserving integration was merged in [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934) at `e2be5d6f629b9de1300cad627943494e15349070`. Process-policy fixes were merged into the legacy integration ref in [PR #936](https://github.com/mojtaba-arvin/agent-native/pull/936) and [PR #938](https://github.com/mojtaba-arvin/agent-native/pull/938). GitHub compare currently reports 7 commits unique to `main` and 13 unique to `research/reboot-core` from shared base `f0ca627fef4392ebe538caaec6e66b50b76c3c98`. The first operational-alignment attempt, PR #935, was superseded after Gateway GH-020 returned `FORBIDDEN` while updating its head; the final reconciliation is [PR #939](https://github.com/mojtaba-arvin/agent-native/pull/939), based on the current research head and used for validation only. After its required checks pass, the same head will be opened against `main` for the final merge. Both protected refs retain equivalent rulesets requiring PRs, resolved review threads, and the `gate` and `acceptance` checks, plus deletion and non-fast-forward protection; both allow merge and rebase. PR #902 was superseded by maintainer-authored [PR #937](https://github.com/mojtaba-arvin/agent-native/pull/937), which preserves the exact two-file diff and passes commit identity and CI. The `m3-evaluator` Environment branch policy now names `main`; GitHub verifies the policy name but does not expose per-policy branch/tag type in read-back. The repository default remains `research/reboot-core`; Gateway GH-026 is available in pinned Skill `0.1.0-rc.7` at `aa4152fa0b4193078e78c1803b32bb343f19f3f8`. Execute it after the main alignment PR is merged and independently verify the exact target SHA and default-branch read-back. Do not delete the old integration ref until the complete branch, PR, issue, release, and workflow dependency inventory proves it has no unique active work.

## Ownership and changes

This document and `scripts/validate_branch_name.py` are the canonical policy sources. Any future policy change must update the validator, its tests, this document, contributor/agent guidance, and the PR gate together.
