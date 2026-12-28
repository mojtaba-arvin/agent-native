# E-007 hidden-oracle protected dispatch contract

Status: protected public-image/hidden-oracle custody preflight verified by run #52267978922 on 2026-12-28. This contract remains non-executing: it does not authorize a model run, cohort, apply, or production mutation.

## Workflow dispatch payload

The Gateway request for the non-qualifying hidden-oracle preflight must contain exactly the scope-bearing inputs:

- `mode=hidden-oracle-preflight`
- `execution_authorized=false`

Do not include `tier`, `target_issue_number`, `cell_id`, `sequence_index`, `preregistration_id`, model identifiers, image references, or cohort identifiers in the Gateway request body.

The workflow dispatch input `tier` is optional and defaults to `strong` for the separate real-cohort path. It is not part of the hidden-preflight authorization payload. The target issue is not a workflow-dispatch input: the protected job pins `TARGET_ISSUE_NUMBER=1192` in its own workflow environment, and the validator checks that protected environment value.

The Gateway dispatch operation injects the correlation and actor inputs:

- `gateway_request_id`
- `gateway_source_issue_number`
- `gateway_requester_id`
- `gateway_requester_login`

The authorization validator verifies the source Gateway issue, its owner-authored request and terminal result, the requester identity, the target issue state/label, the pinned target number, and the absence of model/cohort inputs. The workflow is main-only and requires `execution_authorized=false`.

## Evaluator custody and result boundary

The hidden preflight generates a fresh synthetic fixture and seed per run, provisions an ephemeral PostgreSQL reference store inside the evaluator boundary, verifies read-only evaluator access and blocked outbound egress, and retains the fixture, seed, and raw trace only in the evaluator container's private tmpfs for the lifetime of that run. No build-time evidence key is embedded in the public image. The agent job does not receive the fixture, seed, database DSN, or evaluator workspace.

Only schema-validated redacted attestations and digest summaries may be uploaded as public Actions artifacts. The fixture, seed, and raw trace are never exported; the public image contains no decryption key and no private evidence package is created. The workflow verifies anonymous pull of the digest-pinned public evaluator image. A successful preflight must still report:

- `qualification_eligible=false`
- `execution_allowed=false`
- `model_or_cohort_dispatched=false`
- `no_apply=true`

This proves ephemeral custody and per-run digest provenance only; it is not an M3 dataset qualification or a real cohort result. Because raw seed material is not retained publicly, the digest does not make the hidden fixture reproducible by external readers.

## Failure and retry handling

A Gateway dispatch request is one-shot. If the target workflow fails, inspect the exact target run and fix the contract or implementation before creating a new Gateway request with a new request ID. Do not retry a terminal Gateway request when its result says `retry_safe=false`.

Evaluator-container smoke failures may expose only bounded machine-readable error codes and test identifiers. They must not expose captured private test logs, DSNs, passwords, fixture rows, seeds, or raw traces. The detailed private test log remains inside the evaluator container.

## Earlier guardrail correction history

The first protected dispatch attempt stopped at the authorization guard before package creation or private-evidence generation. Its request incorrectly included `tier` and omitted the target number from the request payload; the validator was also incorrectly requiring that undeclared input. The corrected contract pins the target number in the workflow, makes the tier optional with its existing default, and keeps tier forbidden in the hidden-preflight Gateway request.

## Current verified preflight — 2026-12-28

Run [#52267978922](https://github.com/mojtaba-arvin/agent-native/actions/runs/52267978922) completed successfully. It verified the package metadata reports `public`, anonymously pulled the exact evaluator digest `ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2@sha256:0b946409cd1d5ee6e3f238873b74169bcd511dce712422bfab998f85c1a50aeb`, generated nine synthetic cases inside the ephemeral evaluator container, and verified PostgreSQL read-only access plus blocked egress. Only redacted schema-valid evidence was uploaded. The result remains `qualification_eligible=false`, `execution_allowed=false`, `model_or_cohort_dispatched=false`, and `no_apply=true`; no agent or model ran.
