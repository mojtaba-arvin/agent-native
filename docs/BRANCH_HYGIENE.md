# Branch Hygiene and Lifecycle

**Integration branch:** `main`  
**Canonical procedure:** [Bootstrap branch-lifecycle Skill](https://github.com/mojtaba-arvin/github-repository-bootstrap/blob/main/.agents/skills/branch-lifecycle/SKILL.md)  
**Related execution record:** [Issue #787](https://github.com/mojtaba-arvin/agent-native/issues/787)

## Operating rule

A branch is a temporary working reference, not a deliverable to preserve for its own sake. Every non-default branch must end in one of three practical outcomes:

1. **Use it:** integrate wanted unique work through a reviewed PR.
2. **Complete it:** repair incomplete wanted work until it is reviewable, tested, and mergeable, then integrate it.
3. **Discard it:** close obsolete work and delete the branch when no useful change or active dependency remains.

Do not archive branches or create archive tags merely to retain a commit pointer. Preserve useful information in the default-branch history and ordinary PR, Issue, release, or evidence records. A tag is not a substitute for integrating wanted work.

## Required inspection

For each lifecycle pass:

- Read the current default branch and exact head SHA.
- Exhaust branch and open-PR pagination independently.
- Resolve each open PR head directly in its actual head repository.
- Compare each branch's exact head with the current default; inspect unique commits, changed files, and their current contents.
- Check linked Issues, dependent PRs, non-terminal workflows, release/evaluation checkpoints, and evidence indexes.
- Classify each branch independently. Age, name, divergence, or lack of an open PR is not proof that it is obsolete.

A branch whose useful content is already present in the default branch is superseded; do not create a redundant PR. If it contains only a subset of a newer implementation, do not replace the newer implementation with the older one.

## Integration

- Create or reuse a branch from the exact current default SHA.
- Port only wanted changes; do not carry unrelated historical changes or stale frozen project state.
- Keep the PR focused and link its owning Issue or evidence record.
- Resolve dependencies in order. After a parent merges, re-evaluate dependent work against the new base.
- Run required checks on the exact final PR head. Missing, skipped, pending, or infrastructure-failed checks are not passes.
- Merge only through the repository's permitted PR path. Never push directly to the protected default branch, force-push shared history, bypass protections, or weaken CI.

## Deletion

After a branch is merged or determined to have no remaining useful work:

- Verify its exact live ref and SHA.
- Confirm it is not the default/protected branch and has no open PR, active workflow, release/evaluation checkpoint, or dependent work.
- Check whether GitHub auto-deleted the source ref after merge; verify absence rather than assuming it happened.
- For manual deletion, use the configured Gateway GH-005 exact-SHA guarded operation only. Its preflight must verify the exact target ref and SHA, current default branch and SHA, open PRs, linked Issue work, active Actions runs, and the branch's lifecycle disposition.
- For a multi-ref cleanup, create one closed `gateway-authorization:v1` Issue authored by the trusted repository owner. Bind the exact repository, default branch and SHA, each branch ref and expected SHA, and each `DELETE` or `DISCARD` disposition; acknowledge the non-atomic delete-ref race once in that record and pin its exact body SHA-256 in each child request. This is the standing authorization for that exact batch; do not ask for per-branch approval or repeat the race-window acknowledgement.
- Use `DELETE` when no unique useful content remains. Use `DISCARD` only when unique paths are intentionally retired under that standing authorization. If useful changes were replayed into a different merged PR, supply its exact PR number so Gateway can verify every changed path's type, mode, and blob SHA against the replacement merge tree.
- Re-read the exact ref after deletion and verify authoritative absence. A queued request or successful dispatch is not proof of deletion.

Do not use raw REST, GraphQL mutations, shell, or CLI as a fallback for a missing privileged Gateway capability. If the required authorization or route is unavailable, preserve the ref and continue with independent work.

## Outcome accounting

Record these separately:

- PR merged, with merge SHA;
- source branch ref deleted, with exact ref/SHA and verified absence;
- required evidence present at the exact default-branch SHA.

A merged PR does not prove its source ref was deleted. A deleted ref does not prove evidence was preserved. No numeric branch-count limit applies; the goal is no ambiguous work and no lost useful changes.
