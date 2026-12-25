# CI policy staging audit (Issue #311)

**Audit date:** 2026-11-30  
**Integration base:** `research/reboot-core`  
**Working branch:** `docs/issue-311-ci-policy-staging`  
**Scope:** Read-only audit of the historical `research/ci-policy-staging` candidate and the live CI/merge-policy contract. This change does not modify workflows, repository settings, required checks, branch protections, or the default branch.

## Decision

Do not merge `research/ci-policy-staging` wholesale. Its CI-policy work is historical and its history is materially divergent from the current integration branch. The unified CI workflow was already selected and ported through PR #65; subsequent CI-cost work is tracked by Issue #311 and PR #312/#323. Re-applying the staging history would risk reintroducing superseded workflows and stale E-007/E-009 content.

Preserve the historical branch and its research evidence. Port an individual artifact only after comparing its current implementation, provenance, tests, and decision relevance against `research/reboot-core`.

## Historical branch evidence

A fresh GitHub compare against the current integration ref reports:

- Base: `research/reboot-core`
- Candidate: `research/ci-policy-staging`
- Relation: `diverged`
- Candidate commits ahead: 179
- Candidate commits behind: 913
- Merge base: `aba2a54f05e9e3cace7c004b2b4e520b243cd0fe`

The prior branch inventory records the candidate tip as `982c675c5d8e6b49e837c14d88b3a6cbb3d24fd8` and explicitly says not to merge it wholesale. The inventory also identifies research artifacts on this branch, including E-002 SQLite/PostgreSQL adapters and parity tests, E-009 audit/HTTP/kernel/performance work, and E-007 dispatch/runner history. These are preservation/reconciliation candidates, not evidence that the branch is a current integration base.

The branch `ci/m2-fast-pipeline` shares the old merge base; PR #65 is the selected unified-workflow port. No ref was deleted, rewritten, force-pushed, or retargeted in this audit.

## Current required-check authority

The repository API confirms the current default branch is `research/reboot-core`; this audit does not change it.

The live GitHub ruleset API read on 2026-11-30 confirms that the active **Protect research/reboot-core** ruleset (ID `27708604`) requires these GitHub Actions status contexts:

1. `gate`
2. `acceptance`

The same ruleset requires all review threads resolved and zero approving reviews. The evidence explicitly records that `Commit identity` is not in the required status-check list. Therefore:

- `gate` and `acceptance` are the hard required-check contexts under the recorded active ruleset.
- `Commit identity` is an additional PR validation workflow, not a hard merge gate under that ruleset snapshot.
- The Agent Native CI Layer 0/Layer 1 jobs and T16 workflows provide additional validation; do not describe them as required merge contexts unless a fresh ruleset read proves that they have been added.
- A workflow running successfully is not equivalent to that workflow being required by branch protection.

The ruleset snapshot is recorded in the repository's commit-identity attribution evidence (2026-11-28). The GitHub integration used for this audit does not provide repository-administration writes, and the classic branch-protection endpoint is not readable through the current integration. Consequently, no claim is made that classic protection settings on `main` have been inspected or that every setting on every ref is independently verified live.

The repository's owner-action/blocker records distinguish the active research-branch PR flow from the separate `main` administration question. The classic `main` protection audit remains owner-controlled. This is not a reason to change the default branch, relax the active research ruleset, or bypass a merge gate.

## Live ruleset verification (2026-11-30)

The repository ruleset collection and both ruleset records were read directly through GitHub's repository API:

### `Protect research/reboot-core` — ruleset 27708604

- Enforcement: active; applies only to `refs/heads/research/reboot-core`.
- Required status contexts: `gate` and `acceptance`, both produced by GitHub Actions integration `15368`.
- `strict_required_status_checks_policy`: **false**.
- Pull-request rule: zero approving reviews; required review-thread resolution enabled; stale reviews are not dismissed on push; code-owner approval and last-push approval are not required.
- Allowed merge methods: squash and rebase.
- Deletion and non-fast-forward protections are enabled.
- Bypass actors: none; `current_user_can_bypass` is `never`.

### Consequence: base freshness is not a native required-check condition

The Agent Native CI Layer 0 workflow checks that the PR head contains the latest target-branch commit. However, Layer 0 is not one of the ruleset's required contexts. Since the ruleset's strict-required-status-check setting is false, GitHub's native ruleset does not independently require the PR branch to be up to date.

The current task-gate and task-acceptance workflows also do not perform that merge-base ancestry check. Therefore the repository documentation's desired freshness condition is implemented as an additional CI validation, but is **not guaranteed as a hard merge prerequisite by the active ruleset**. A failing, skipped, or absent Agent Native CI Layer 0 result is not equivalent to a failing required context.

This is a governance gap to report, not a reason to bypass or weaken anything. If freshness must be a hard merge gate, an authorized owner must separately review and change the ruleset's strictness or require a trusted freshness context, then verify the resulting live ruleset. No such administrative change was made here.

### `Protect Main Branch` — ruleset 27363699

- Enforcement: active; applies only to `refs/heads/main`.
- Rules present in this ruleset: deletion and non-fast-forward protection only.
- Bypass actors: none; `current_user_can_bypass` is `never`.
- The classic `main` branch-protection endpoint returned HTTP 403 (Resource not accessible by integration). Classic protection may coexist with the ruleset and remains unverified.

The repository API also confirms `research/reboot-core` is still the default branch. No default-branch migration or repository-setting change was attempted.

## Workflow-to-policy map

| Workflow | Trigger / behavior | Enforcement meaning |
|---|---|---|
| `.github/workflows/task-gate.yml` | `pull_request_target` for `research/reboot-core`; checks task/research issue linkage and changed-path policy; checks out base-branch gate code; read-only permissions | Produces the required `gate` context |
| `.github/workflows/task-acceptance.yml` | `pull_request` for `research/reboot-core`; checks out the exact PR head with `persist-credentials: false`; selects task/research acceptance | Produces the required `acceptance` context |
| `.github/workflows/commit-identity.yml` | PR metadata/commit validation; read-only contents and PR permissions | Active validation, but not listed as required by ruleset 27708604 |
| `.github/workflows/ci.yml` | PR, review, merge-group, push, schedule and manual dispatch; fast Layer 0; impact-classified Layer 1; classifier failure selects the extended lane | Additional technical validation; not listed among the two required ruleset contexts |
| `.github/workflows/t16-image.yml` | PR path filters for T16 inputs; task-branch push and manual dispatch; publish job is separately restricted to the T16 task branch | Targeted T16 validation/publication; not a universal PR check |
| `.github/workflows/t16-preflight.yml` | PR path filters for T16 inputs; task-branch push and manual dispatch | Targeted T16 contract validation; not a universal PR check |

### Security and fail-safe observations

- The privileged `pull_request_target` task gate checks out the base branch, not PR-supplied code, and its declared permissions are read-only.
- Task Acceptance uses the unprivileged `pull_request` event, checks out the exact PR head, and disables persisted checkout credentials.
- The CI impact classifier runs Layer 1 for merge groups/schedules and fails safe to Layer 1 if path classification errors or returns an unexpected result.
- Layer 0 verifies that a PR head contains the latest target branch and validates the actual `github.head_ref`.
- T16 PR workflows retain explicit input-path filters and manual dispatch. The T16 image publication job is not enabled for arbitrary PRs.

## Issue #311 progress and remaining observation

Issue #311 records PR #312's measured CI-cost changes and PR #323's path-filter regression. PR #323's exact-head evidence (head `c3fc8ec2bff99c121f22ec1642e167a652c5a79a`) records Agent Native CI Layer 0 passed, Layer 1 skipped for a research-only change, Task Acceptance passed, Commit identity passed, and both T16 workflows did not run.

That PR was a research/test change, not a pure docs-only PR. Issue #311 therefore correctly remains open: the specific live docs-only observation has not yet been established. Static path-filter tests and a research-only PR are not substitutes for observing a genuinely docs-only PR event.

This audit PR adds a separate static contract regression test. It does not claim that its own test results establish the missing docs-only observation. If a docs-only PR is run under the research-issue gate, it must still satisfy that gate's research/test file requirements; a pure docs-only PR may be rejected by the current task-gate/acceptance policy before it can serve as the requested observation. A process-policy exception or a suitable existing process Issue would need to be identified without weakening the research gate.

## Blockers and non-actions

1. **Live docs-only trigger observation remains open** under Issue #311. Do not mark the Issue complete from static assertions or the PR #323 result.
2. **Base-branch freshness is not enforced by the active ruleset.** Layer 0 checks freshness but is not required; ruleset strictness is false. This must not be described as a hard merge gate until an authorized ruleset change is made and verified.
3. **Classic `main` branch protection remains unverified** through the current integration. Its active ruleset has deletion/non-fast-forward rules only; classic settings returned 403. It is a separate owner-controlled audit and does not block the current `research/reboot-core` PR flow.
4. **Commit identity is not currently a required status context** in ruleset 27708604. Making it required would require a separately authorized repository-administration change; this audit does not attempt one.
5. **Historical staging branch is deeply divergent** (179 ahead / 913 behind). Preserve it; do not merge wholesale, rename, delete, force-update, or use it as the PR base.
6. **Default branch remains unchanged.** No branch protection, required-check list, approval count, bypass actor, or repository setting was modified.

## Validation performed

- Compared `research/ci-policy-staging` against the current `research/reboot-core` ref.
- Inspected the active ruleset evidence and the current task-gate, task-acceptance, commit-identity, Agent Native CI, T16 image, and T16 preflight workflow definitions.
- Added deterministic static regression tests for the workflow-to-policy contract.
- Exact-head remote workflow results must be recorded after this PR's checks finish; none are pre-claimed here.

## Sources

- [Issue #311](https://github.com/mojtaba-arvin/agent-native/issues/311)
- [PR #312](https://github.com/mojtaba-arvin/agent-native/pull/312)
- [PR #323](https://github.com/mojtaba-arvin/agent-native/pull/323)
- [PR #65](https://github.com/mojtaba-arvin/agent-native/pull/65)
- [Branch inventory](https://github.com/mojtaba-arvin/agent-native/blob/research/reboot-core/research/archive/project-control-2026-12-26/BRANCH_INVENTORY.md)
- [Commit identity and ruleset evidence](https://github.com/mojtaba-arvin/agent-native/blob/research/reboot-core/research/commit-identity-attribution.md)
