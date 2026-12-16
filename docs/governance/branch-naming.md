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

The canonical integration and target default branch is `main`. The history-preserving integration was merged in [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934) at `e2be5d6f629b9de1300cad627943494e15349070`; GitHub compare now reports `main` 7 commits ahead and 0 behind `research/reboot-core`, with the two histories connected. Both protected refs have equivalent active rulesets requiring PRs, resolved review threads, and the `gate` and `acceptance` checks, plus deletion and non-fast-forward protection. Both allow merge and rebase so existing history can be preserved. The sole open research PR #902 has been retargeted to `main`; its head update and fresh checks are still pending. The repository default remains `research/reboot-core` until the guarded Gateway GH-026 operation is available and the exact `main` SHA is independently read back. Do not delete the old integration ref until the complete branch, PR, issue, release, and workflow dependency inventory proves it has no unique active work.

## Ownership and changes

This document and `scripts/validate_branch_name.py` are the canonical policy sources. Any future policy change must update the validator, its tests, this document, contributor/agent guidance, and the PR gate together.
