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

The required default branch is `main`. At audit time, the repository default is `research/reboot-core`, while a separate protected `main` ref exists. The refs have diverged: `research/reboot-core` is 131 commits ahead and 1 behind `main`. Both refs have active rulesets, but their protections are not equivalent: `research/reboot-core` requires PRs, resolved review threads, and the `gate` + `acceptance` checks; `main` currently has only deletion and non-fast-forward protection. There are zero open PRs at this audit. Changing the default to `main` now would risk making the current development line and open PR integration path unavailable as the default. This rollout therefore does not rename refs, change the default branch, or weaken protections. The default-branch migration remains an explicit blocker tracked by [#572](https://github.com/mojtaba-arvin/agent-native/issues/572). The 504-commit divergence is not a fast-forward or safe default-branch toggle; do not change the default, rewrite refs, or retire branches until the lossless reconciliation and ruleset migration are completed and verified.

## Ownership and changes

This document and `scripts/validate_branch_name.py` are the canonical policy sources. Any future policy change must update the validator, its tests, this document, contributor/agent guidance, and the PR gate together.
