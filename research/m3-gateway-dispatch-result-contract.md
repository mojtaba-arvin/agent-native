# M3 Gateway dispatch result contract

## Purpose

This note records the live Gateway GH-001 workflow.dispatch result shape observed while executing the non-executing E-007 hidden-oracle preflight for Issue #1192. The target workflow must validate that the exact owner-authored request was accepted and that GitHub returned a read-back-confirmed run ID. It must not infer model/cohort authorization from dispatch acceptance.

## Observed protocol

The Gateway result comment is authored by mojtaba-repository-automation[bot] and starts with gateway-result:v1. The human-readable envelope contains the request ID, target repository, Status: dispatched, and a JSON result object.

The JSON result contains:

- protocol_version: 1
- capability_id: GH-001
- operation: workflow.dispatch
- repository and request_id
- top-level status: dispatched
- data with correlation_source, head_branch, head_sha, workflow_id, workflow_path, run_id, run_url, repository, request ID, and the target workflow observation
- mutation_evidence with one accepted POST to the exact workflow dispatch endpoint and a GET read-back of the exact Actions run

The observed read-back uses observation: read rather than the older found value. The mutation evidence includes response digests and retry_safe: false. A dispatch POST is not safe to repeat after acceptance.

## Authorization boundary

The target validator accepts the current Gateway v1 envelope only when all of the following hold:

1. The source issue is closed and authored by the trusted maintainer identity.
2. The request ID, operation, target repository, workflow path, ref, and correlation-input names match exactly.
3. The result comment is authored by the Gateway App bot and its top-level result identifies GH-001, the same request ID, repository, and dispatched status.
4. Exactly one accepted POST targets .github/workflows/m3-evaluator.yml/dispatches.
5. Exactly one HTTP 200 GET read-back identifies the same target run as GITHUB_RUN_ID.
6. The result binds the target run to main and .github/workflows/m3-evaluator.yml.

The validator intentionally does not require the target workflow to have completed successfully while the authorization job is running inside that same workflow. The read-back proves that GitHub accepted and created the exact run; subsequent workflow jobs provide the actual preflight outcome. It also retains compatibility with the earlier Status: ok / Mutation evidence response shape for existing regression fixtures.

## Execution limits

This result contract only confirms dispatch. The hidden-oracle preflight request must set execution_authorized: false, omit model/tier/cohort identifiers, and report execution_allowed: false, model_or_cohort_dispatched: false, and no_apply: true. It is not evidence that a real cohort or model run was authorized or executed.

## Evidence and regression coverage

- Gateway request issue: #18187
- Gateway preview: run 52171392083
- Gateway queue/apply: run 52171342229
- Gateway dispatch result: run 52171635767
- Target run: 52171966563
- The first target run exposed the stale result-parser expectation (Status: ok, Mutation evidence, and found) and failed closed before any model/cohort execution.
- tests/test_m3_hidden_oracle_authorization.py now covers the current v1 envelope, run-ID mismatch, rejected dispatch, missing read-back, and legacy compatibility.

The request's idempotency key was consumed by the first dispatch. A follow-up dispatch must use a new request ID and idempotency key; the accepted POST must never be retried under the original key.
