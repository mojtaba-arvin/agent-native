# Gateway evidence-release compatibility contract

Contract version: 1

This repository pins the central Gateway skill to version `0.8.4` at immutable source commit `5f989d8dd7aa830d145619d69f40afe2d7bfd515`. The commit is part of `mojtaba-arvin/github-agent-gateway`; the version file at that exact commit reports `0.8.4`.

## Authorized run-bound evidence operation

The only authorized mutation for the T02 preflight/measured evidence Releases is:

`rest.releases.create_evidence`

This operation is present in the pinned Gateway API contract at the exact source commit above. It is not present in the previous consumer pin `1adf15e1a814099b07c9430b4a83ce0162de8e26` / skill version `0.4.0`.

Required Gateway App permissions:

- `actions:read`
- `contents:write`

Required parameters:

- `tag_name`: `t02-ci-<workflow_run_id>-<workflow_run_attempt>-<role>`
- `target_sha`: exact head SHA of the successful, active T02 image workflow run
- `workflow_path`: `.github/workflows/t02-image.yml`
- `workflow_run_id`: exact originating workflow run ID
- `workflow_run_attempt`: exact originating attempt
- `role`: exactly `preflight` or `measured`
- `body`: must contain `gateway-evidence-release:v1` and the matching role, tag, source SHA, workflow path, run ID, and attempt
- `idempotency_key`: stable and unique for the exact run, attempt, and role

Optional parameter: `preregistration_sha256`, only when the evidence release is explicitly bound to a preregistration digest.

The operation creates or verifies the run-bound tag and Release as one Gateway-governed evidence action. Do not substitute `rest.releases.create`: that generic release operation requires a matching root `CHANGELOG.md` section and is not the T02 evidence-release contract.

## Safety boundary

The evidence Releases prove only CI image-build and workflow handoff provenance. They do not authorize dedicated-host capacity measurement, production deployment, or model/cohort execution. The full-path CI rehearsal must still verify the exact image/launcher source pair, one-curl installer path, redacted receipt, and disposable-resource cleanup.
