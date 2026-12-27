# M3 Gateway dispatch result contract

## Purpose

This note records the live Gateway GH-001 `workflow.dispatch` result protocol observed while executing the non-executing E-007 hidden-oracle preflight for Issue #1192. The target workflow validates that the exact owner-authored request was accepted and that GitHub returned a read-back-confirmed run ID. Dispatch acceptance is not model/cohort authorization.

## Current publisher and envelope

The current Gateway workflow-token publisher is `github-actions[bot]`. Its result comment declares the Gateway App identity separately as `Gateway App: mojtaba-repository-automation[bot]`. Legacy direct-App comments authored by `mojtaba-repository-automation[bot]` remain supported. An unrelated bot author is not trusted.

The comment starts with `gateway-result:v1` and contains the request ID, target repository, `Status: dispatched`, and a JSON result object.

The JSON result contains:

- `protocol_version: 1`
- `capability_id: GH-001`
- `operation: workflow.dispatch`
- repository and request ID
- top-level `status: dispatched`
- `data` with correlation source, head branch, head SHA, workflow ID/path, run ID/URL, repository, request ID, and target workflow observation
- `mutation_evidence` with one accepted POST to the exact workflow dispatch endpoint and a GET read-back of the exact Actions run

The current read-back uses `observation: read`; older results may use `found`. Mutation evidence includes response digests and `retry_safe: false`. An accepted dispatch POST must never be repeated under the same idempotency key.

## Authorization boundary

The target validator accepts the current Gateway v1 envelope only when all of the following hold:

1. The source Gateway issue is closed and authored by the trusted maintainer identity.
2. The request ID, operation, target repository, workflow path, ref, and correlation-input names match exactly.
3. The result comment author is either the current workflow publisher `github-actions[bot]` with the declared Gateway App identity, or the legacy direct-App identity.
4. The top-level result identifies GH-001, the same request ID, repository, and dispatched status.
5. Exactly one accepted POST targets `.github/workflows/m3-evaluator.yml/dispatches`.
6. Exactly one HTTP 200 GET read-back identifies the same target run as `GITHUB_RUN_ID`.
7. The result binds the target run to `main` and `.github/workflows/m3-evaluator.yml`.

The validator does not require the target workflow to have completed successfully while the authorization job is running inside that same workflow. The read-back proves that GitHub accepted and created the exact run; subsequent workflow jobs provide the actual preflight outcome. Compatibility with the earlier `Status: ok` / `Mutation evidence` response shape remains for existing regression fixtures.

## Execution limits

This result contract only confirms dispatch. The hidden-oracle preflight request sets `execution_authorized: false`, omits model/tier/cohort identifiers, and must report `execution_allowed: false`, `model_or_cohort_dispatched: false`, and `no_apply: true`. It is not evidence that a real cohort or model run was authorized or executed.

## Evidence and regression coverage

- Initial Gateway request: #18187; target run #52171966563 failed closed on the retired result-comment format.
- Second Gateway request: #18222; target run #52174876160 passed the generic guard and exact POST/GET read-back, then failed closed because the validator expected the App login as the GitHub comment author rather than the actual `github-actions[bot]` publisher.
- The current parser correction is merged in PR #1221; publisher identity binding is merged in PR #1224.
- The next fresh preflight request is #18231. Its outcome is pending at the time this note is authored.
- `tests/test_m3_hidden_oracle_authorization.py` covers the current v1 envelope, exact run binding, rejected mutation, missing read-back, legacy compatibility, trusted workflow publisher, legacy direct-App publisher, and rejection of untrusted/misdeclared bot comments.

Each accepted dispatch consumes its idempotency key. A follow-up dispatch must use a new request ID and idempotency key; an accepted POST is never retried under the original key.
