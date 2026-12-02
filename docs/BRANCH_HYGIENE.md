# Branch Hygiene and Safe Cleanup

**Updated:** 2026-12-02  
**Default branch:** `research/reboot-core`  
**Observed snapshot:** 158 branches across two GitHub API pages; no open PRs at the time of this audit.

## Why the branch count grew

The repository has multiple branches for the same issue, including `clean-current-base`, `final-current-base`, `current-base`, `stacked`, and `fmt` variants. Some are legitimate independent slices or preserved evidence; others are temporary synchronization attempts. A branch name alone does not establish whether its commits are merged, superseded, or still needed.

The current #556 and #565 branches must not be merged as implementation: each contains design evidence only, and #556 is divergent from the integration branch. Preserve these histories until useful commits have been explicitly assessed.

## Policy: one authoritative implementation branch per issue

1. Use the repository default branch as the only integration base: `research/reboot-core`.
2. Prefer one active implementation branch per issue, named `feat/issue-<number>-<short-purpose>` or `fix/issue-<number>-<short-purpose>`.
3. Create a second branch for the same issue only for a genuinely independent, separately reviewable slice that can merge without depending on the first. Record the slice and rationale in the issue comment first.
4. Do not create `current-base`, `final`, `clean`, `synced`, or `fmt` branches just to repeatedly rebase/restack. Update the authoritative branch with normal fast-forward commits, or create one replacement branch after explicitly deciding the old branch is superseded.
5. Never force-push, reset, squash away existing work, or delete a divergent branch as a cleanup shortcut. Compare it with the integration head and preserve unique commits first.
6. After a PR merges, rely on GitHub's delete-on-merge setting if enabled. Verify the ref is actually gone; do not assume the setting is enabled.
7. If an issue remains open after a prerequisite PR merges, retain exactly one current implementation branch for the remaining acceptance criteria. Historical branches become cleanup candidates only after useful commits are merged, cherry-picked with provenance, or explicitly archived.
8. Do not delete a branch if it has an open PR, is the head of an active issue, contains unique unreviewed commits, is protected, or is referenced by an active workflow/release/evidence process.
9. For orphaned branches with unique commits and no active issue/PR, create or identify a tracking issue before deciding whether to archive or discard. Preserve commit SHAs and rationale.
10. Cleanup is two-phase: inventory/report first; approved deletion second. The default script is read-only and never deletes refs.

## Safe inventory commands

Run from a clean clone:

```bash
gh auth status
git fetch origin --prune
git remote show origin
git for-each-ref --format='%(refname:short) %(objectname:short) %(committerdate:iso8601) %(subject)' refs/remotes/origin
gh pr list --repo mojtaba-arvin/agent-native --state all --limit 200 --json number,state,title,headRefName,baseRefName,mergedAt
gh issue list --repo mojtaba-arvin/agent-native --state open --limit 500 --json number,title,labels,updatedAt
```

This read-only report prints only branches already ancestors of the current integration branch, with no open PR and not named for an open issue. It does not delete anything:

```bash
set -euo pipefail
repo=mojtaba-arvin/agent-native
base=origin/research/reboot-core
git fetch origin --prune
git rev-parse --verify "$base" >/dev/null
while IFS= read -r ref; do
  branch="${ref#origin/}"
  [[ "$branch" == "HEAD" || "$branch" == "research/reboot-core" ]] && continue
  git merge-base --is-ancestor "$ref" "$base" || continue
  open_prs="$(gh pr list --repo "$repo" --state open --head "$branch" --json number --jq 'length')"
  [[ "$open_prs" == "0" ]] || continue
  issue_number="$(sed -nE 's#.*issue-([0-9]+).*#\1#p' <<< "$branch")"
  if [[ -n "$issue_number" ]]; then
    issue_state="$(gh issue view "$issue_number" --repo "$repo" --json state --jq '.state' 2>/dev/null || true)"
    [[ "$issue_state" == "OPEN" ]] && continue
  fi
  printf '%s\t%s\n' "$branch" "$(git rev-parse --short "$ref")"
done < <(git for-each-ref --format='%(refname:short)' refs/remotes/origin)
```

Review each candidate and its issue/PR/evidence references before deletion. This report is conservative but cannot discover every free-form issue reference or workflow dependency.

## Explicit deletion command

Only after a branch is confirmed merged/superseded, has no open PR or active issue, and has no unique work to preserve, delete that exact branch:

```bash
gh api --method DELETE "repos/mojtaba-arvin/agent-native/git/refs/heads/<URL-ENCODED-BRANCH-NAME>"
```

Never use a wildcard. URL-encode slashes as `%2F`; e.g. `feat/issue-123-old` becomes `feat%2Fissue-123-old`.

## Next-chat execution rule

At the start of every repository session:
- re-read live default branch, open PRs, open issues, branch refs, and exact commit SHAs;
- group branches by issue and compare each with `research/reboot-core`;
- classify as active-authoritative, open-PR, merged-cleanup-candidate, superseded-with-unique-work, or orphaned-unique-work;
- do not infer mergeability from names or ahead/behind counts alone;
- select one authoritative branch per issue and record the decision in the issue;
- delete only individually verified cleanup candidates; if direct deletion is unavailable, provide exact commands.

The objective is not the smallest possible branch count. It is zero ambiguous active work, zero lost commits, and a traceable path from every retained branch to an open issue, PR, release, or archived decision.
