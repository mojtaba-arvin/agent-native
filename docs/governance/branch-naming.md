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

The canonical integration and current default branch is `main`. GitHub repository metadata independently confirms `default_branch=main`; current `main` SHA is `f96e88493c98b7e57440c37c8b8033ecd7d64250`. The history-preserving integration was completed by [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934), operational CI and documentation alignment by [PR #939](https://github.com/mojtaba-arvin/agent-native/pull/939), and E-005 protocol documentation by [PR #937](https://github.com/mojtaba-arvin/agent-native/pull/937). The former `research/reboot-core` ref was 146 commits behind and 0 ahead at the final pre-deletion comparison; Gateway GH-005 subsequently deleted it after the migration was complete. The `m3-evaluator` Environment branch policy names `main`; GitHub does not expose per-policy branch/tag type in read-back. Gateway GH-026 changed the default through [Issue #7556](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7556). The E-007 manual pilot runbook, dispatch envelope, runner, evaluator setup, and regression tests now target `main`. The old ref was retired through exact-SHA Gateway GH-005 after linked-work and active-run checks passed; it is no longer a live ref or integration dependency.

## Ownership and changes

This document and `scripts/validate_branch_name.py` are the canonical policy sources. Any future policy change must update the validator, its tests, this document, contributor/agent guidance, and the PR gate together.
