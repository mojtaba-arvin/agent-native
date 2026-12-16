# Research: repository-scoped issue reference regression

Research issue: #631

## Question

Does task acceptance resolve a numeric research issue reference strictly inside the repository that owns the pull request, or could an issue with the same number in another repository satisfy the reference?

## Method

The regression test supplies deterministic Issues and Pulls API doubles. Each API request asserts the owner is `mojtaba-arvin` and repository is `agent-native`. A same-number fixture that exists only outside the PR repository is modeled as a 404 from the in-repository Issues API.

## Expected result

The resolver must reject the reference as not found in the PR repository. It must not search other repositories, accept a foreign issue, or change the required `Research issue: #N` syntax.

## Scope and evidence boundary

This is a resolver-scope regression, not evidence of cross-repository issue support. The test verifies request routing and fail-closed behavior; it does not change repository protections or acceptance policy.
