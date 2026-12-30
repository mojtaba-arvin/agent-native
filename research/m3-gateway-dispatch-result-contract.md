# M3 Gateway dispatch result contract

## Purpose

This note records the live Gateway GH-001 `workflow.dispatch` protocol used for the non-executing E-007 hidden-oracle preflight for Issue #564. The Gateway validates the owner-authored request in its private issue inbox, dispatches the exact target workflow, and records the HTTP mutation plus run read-back. The target workflow independently validates that the current run was dispatched by the installed Gateway App. Dispatch acceptance is not model/cohort authorization.

## Gateway request and result envelope

A request starts with `gateway-request:v1` and identifies:

- a unique `request_id` and matching idempotency key
- operation `workflow.dispatch`
- target repository `mojtaba-arvin/agent-native`
- workflow filename `m3-evaluator.yml` (resolved to `.github/workflows/m3-evaluator.yml`)
- ref `main`
- explicit inputs `mode=hidden-oracle-preflight` and `execution_authorized=false`
- correlation input names for request ID, source Gateway issue number, requester ID, and requester login

The Gateway result comment starts with `gateway-result:v1`. Its JSON result contains protocol version, capability `GH-001`, operation, repository, request ID, top-level `status: dispatched`, and data binding the workflow ID/path, head branch/SHA, run ID/URL, repository, and request ID. Its mutation evidence records exactly one accepted POST to the workflow dispatch endpoint and one HTTP 200 GET read-back of the exact Actions run. The current read-back uses `observation: read`; older results may use `found`. The current Gateway workflow-token comment publisher is `github-actions[bot]` and its envelope separately declares `Gateway App: mojtaba-repository-automation[bot]`.

An accepted dispatch POST consumes its idempotency key and must never be repeated under that key.

## Target authorization boundary

The original target Issue #1192 is closed; active parent Issue #564 is now the target for this non-executing preflight. The Gateway source issue repository is private. A target-repository `GITHUB_TOKEN` is repository-scoped and cannot read that private source issue. The target therefore does not fetch Gateway issues or comments. Instead, it validates the current same-run GitHub event:

1. `GITHUB_EVENT_NAME=workflow_dispatch`.
2. `GITHUB_ACTOR` and event `sender` are exactly `mojtaba-repository-automation[bot]` (App bot ID 365439602).
3. The event repository is `mojtaba-arvin/agent-native`, ref is `refs/heads/main`, and workflow ref is `mojtaba-arvin/agent-native/.github/workflows/m3-evaluator.yml@refs/heads/main`.
4. The injected request ID, positive Gateway source issue number, maintainer actor ID/login, mode, and execution flag match the event inputs exactly.
5. The run ID is positive and the run attempt is exactly one.
6. For hidden-oracle preflight, target Issue #564 is checked locally with the target repository's read-only token, `execution_authorized=false`, and no cohort/tier/cell inputs are present.

The Gateway App validates the private owner-authored source request before dispatch. The App identity on the target workflow run is the cross-repository trust proof; the Gateway result comment remains the audit record on the private source issue. No PAT, shared secret, or owner setup is needed.

## Execution limits

This request only authorizes the hidden-oracle preflight. It must report `execution_allowed: false`, `model_or_cohort_dispatched: false`, and `no_apply: true`. It does not authorize a real cohort, model run, or apply action. Real-cohort dispatch separately requires `execution_authorized=true`, a frozen preregistration, exact tier/cell/sequence bindings, and the full run-lock contract.

## Evidence and regression coverage

- Gateway request #18187 / target run #52171966563: failed closed on the retired result-comment format.
- Gateway request #18222 / target run #52174876160: passed the generic guard and exact POST/GET read-back, then failed closed because the validator expected the App login as the comment author rather than the current workflow-token publisher.
- Gateway request #18231 / target run #52176885786: the target run's actor and triggering actor were confirmed as `mojtaba-repository-automation[bot]` (ID 365439602), but authorization failed because the validator attempted to read the private Gateway source issue with the target repository token.
- Gateway request #18235 / target run #52179064158: same-run App authorization passed and the run reached hidden-oracle-preflight, but the job failed at GHCR private-package bootstrap before storing an evaluator key or encrypted evidence. No model/cohort execution occurred.
- PR #1221 fixed v1 JSON result parsing; PR #1224 corrected source-comment publisher identity; PR #1226 replaces the cross-repository lookup with same-run App-event validation; PR #1230 corrects private package bootstrap using dedicated names and anonymous-pull verification.
- `tests/test_m3_hidden_oracle_authorization.py` covers the result-envelope compatibility parser and the same-run App event, wrong actor/sender, wrong repository/ref/workflow, mismatched correlation inputs, reruns, non-executing hidden preflight, and explicit real-cohort authorization.

The fresh preflight after PR #1230 must use a new request ID and idempotency key. No model or cohort execution has occurred in the attempts recorded here.
