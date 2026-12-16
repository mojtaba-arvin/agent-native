# Research issue reference resolution

Issue: #622

## Problem

The task-acceptance workflow rejected PR #618's exact `Research issue: #556` reference as a pull request, even though the issue endpoint/tooling reported #556 as an open research issue and the Pulls endpoint lookup for #556 returned 404.

## Decision

Resolve the issue through the Issues API, then independently query the Pulls API using the same owner, repository, and number. A successful Pulls lookup means the reference is a PR; a 404 means it is not a PR. Do not classify from the optional `issue.pull_request` shape alone. Non-404 errors fail closed with actionable diagnostics.

The resolver is loaded from the trusted base checkout, preserving the existing rule that a PR cannot replace the logic evaluating itself.

## Regression coverage

The Node-backed tests exercise:
- a valid issue whose Issues API object contains a misleading pull-request-shaped field;
- a real pull request, which the Pulls API confirms;
- a missing issue;
- explicit owner/repository scoping.

The workflow contract test verifies that the task-acceptance workflow loads the trusted base resolver and no longer branches on `issue.pull_request`.

## Safety boundary

This change does not weaken the research issue label, Goal/Acceptance, branch naming, artifact, test, commit identity, or required-check gates. It does not change issue #556's scope or close any product issue.


## Staged rollout

This PR merges the trusted resolver and its behavioral tests first. The workflow wiring is a separate follow-up PR so that the helper exists in the trusted base checkout before the required workflow begins loading it.


Current-base follow-up: this resolver/test slice is rebased after Rust generation-fencing PR #621 merged. The task-acceptance workflow wiring remains the next staged change.


## Stage 2 — workflow wiring

The trusted resolver and behavioral tests merged in PR #627. This follow-up now loads that helper from the trusted base checkout in `.github/workflows/task-acceptance.yml` and removes the ambiguous `issue.pull_request` classification. The workflow contract test verifies the trusted-base path and guards against reintroducing the old check.

After this PR merges, an integration smoke PR will use the exact `Research issue: #556` reference to prove the formerly rejected child issue is accepted without a workaround.
