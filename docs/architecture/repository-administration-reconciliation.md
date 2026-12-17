# Repository administration reconciliation

## Purpose and boundary

Bootstrap has two independent state domains:

1. **Repository content** — files represented by `desired_state.managed_paths`, reconciled through the normal immutable-source, issue-linked PR workflow.
2. **GitHub administration** — repository settings, rulesets, branch protection, Actions permissions, App installations, collaborators, environments, and other resources that are not Git files.

A successful file Preview, Apply, adoption PR, or manifest update is never evidence that GitHub administration is configured. Administrative state must be observed and reconciled independently.

## Manifest contract

Schema-v2 manifests may carry the optional `repository_administration` object (contract version 1). It contains:

- `desired`: policy intent, not an assertion about current GitHub state.
- `observed`: values read from the exact destination repository, observation timestamp, and explicit completeness status.
- `reconciliation`: operation identity, terminal status, and independent read-back result.

The default Bootstrap baseline is intentionally narrow:

- `allow_auto_merge = true`.
- `delete_branch_on_merge = true`.
- Preserve the destination's existing enabled merge methods.
- Preserve existing rulesets and branch protection exactly; do not create, replace, weaken, or bypass them through this contract.

The policy does not infer a desired merge-method set from the source template. A destination may legitimately have a different allowed method set.

Legacy schema-v2 manifests without this optional object remain valid. They are reported as `NOT_CONFIGURED` by administrative audit; they are not silently backfilled as verified.

## Lifecycle

1. **Preview:** read-only. Read repository metadata and every required ruleset/branch-protection resource. Record `OBSERVED`, `PARTIAL`, `FORBIDDEN`, or `UNKNOWN`. An inaccessible endpoint is never interpreted as an absent rule or as success.
2. **File Apply:** create only the issue-linked content PR. Do not mutate repository settings during adoption or template-file synchronization.
3. **Post-merge audit:** re-read settings from the destination. Compare with `desired`; if Auto-merge is disabled, record `NEEDS_UPDATE`. Do not enable Auto-merge on a PR before repository-level Auto-merge is enabled.
4. **Authorized reconciliation:** a separate administrator-authorized operation may enable Auto-merge. Use the configured and positively qualified Gateway instance. Before submitting, verify the exact deployed operation catalog, strict request schema, handler, target installation permission, and pinned Skill compatibility. GH-024 (`rest.repository.auto_merge.update`) is eligible only when all of those checks confirm support. A documentation string or a stale consumer lock alone is not proof of deployed support.
5. **Read-back:** require the Gateway terminal result for the exact request and independently re-read `allow_auto_merge`. Record `APPLIED_VERIFIED` only when the value is `true`. A queued request, successful dispatch, missing read permission, or unreadable response is not success.
6. **PR-level Auto-merge:** only after repository-level capability is verified, confirm the selected merge method is enabled and all exact-head checks, reviews, branch protections, and merge-queue requirements remain satisfied. Then enable Auto-merge on the exact PR. Never merge directly to work around an Auto-merge setting failure.

## Status semantics

| Status | Meaning |
|---|---|
| `NOT_OBSERVED` | No current destination observation exists. |
| `OBSERVED` | All fields in the contract were read successfully. |
| `PARTIAL` | Some administrative resources could not be read. |
| `FORBIDDEN` | GitHub explicitly denied a required read or write. |
| `UNKNOWN` | The result is missing, ambiguous, stale, or cannot be correlated. |
| `NEEDS_UPDATE` | A verified observation differs from desired state. |
| `AWAITING_ADMIN_AUTHORIZATION` | The change is eligible but no explicit administrator authorization exists. |
| `APPLIED_VERIFIED` | The Gateway operation succeeded and independent read-back matches desired state. |
| `BLOCKED` | The operation is unsupported, ineligible, unauthorized, or violates a safety invariant. |

## Safety invariants

- Never disable a merge method as a side effect of enabling Auto-merge.
- Never alter rulesets, branch protection, required checks, review requirements, bypass actors, or merge-queue policy through this reconciliation.
- Never treat a 403 as an empty ruleset collection.
- Never infer target admin rights from the connected agent's access to Issues or PRs.
- Never use direct Connector REST/GraphQL or a local CLI fallback implicitly when Gateway is the required privileged path.
- Keep secrets, App private keys, installation tokens, and PATs out of target files and manifests.
- Reconcile settings only after an explicit administrator authorization; file adoption remains read-only with respect to repository administration.
