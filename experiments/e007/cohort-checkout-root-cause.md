# M3-007 cohort checkout failure analysis

Date: 2026-11-30

## Observed failure

Workflow run: [46475967144](https://github.com/mojtaba-arvin/agent-native/actions/runs/46475967144)

The `cohort` job completed the private model-store setup, pinned image pulls, and temporary registry-connected puller startup. It then failed in **Download the three preregistered public models**:

```
FileNotFoundError: [Errno 2] No such file or directory: 'experiments/e007/model_candidates_v2.json'
```

The `static-validation` job had its own successful checkout. GitHub Actions jobs use isolated workspaces, so that checkout does not populate the `cohort` job workspace.

## Root cause

The `cohort` job referenced repository-relative candidate and lock paths but did not run `actions/checkout`. The missing workspace checkout is a deterministic workflow defect, not a network or model-registry failure.

## Corrective change

PR #500 adds the same pinned checkout action used by `static-validation` as the first step of `cohort`, before any candidate or lock manifest access. A deterministic workflow contract test asserts that the checkout action exists in the cohort job and precedes manifest reads.

## Execution boundary

Do not rerun bootstrap until PR #500 is merged. This analysis and fix do not dispatch a workflow, pull models, run inference, alter candidate or lock manifests, or change the registered cohort settings.
