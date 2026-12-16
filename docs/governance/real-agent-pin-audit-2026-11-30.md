# Real-agent pin reconciliation after squash history

Audit date: 2026-11-30
Repository: `mojtaba-arvin/agent-native`
Audit issue: [#321](https://github.com/mojtaba-arvin/agent-native/issues/321)

## Historical branch and squash lineage

The legacy branch `chore/refresh-real-agent-pins-after-squash` ended at
`4180894efa2d651a8a10f0b8da86c3b96da636c1`. Its four-commit delta from
`research/reboot-core` changed exactly these four paths:

- `experiments/e007/dispatch.json`
- `experiments/e007/run_second_light.sh`
- `experiments/e010/dispatch.json`
- `experiments/e010/run_demo.sh`

Historical PR [#32](https://github.com/mojtaba-arvin/agent-native/pull/32)
followed squash merge PR #31. It correctly replaced the unavailable feature
commit `1f5450d...` with the reachable squash commit
`b85fda8a7a96f0a09ab80607f73e1829177a1213` in the E-007/E-010 one-shot
real-agent entry points and dispatch records. This was a source-revision
reachability correction, not a model or container image digest refresh.

## Current E-007 contract

The old one-cell Second Light runner and manifest on the legacy branch are
superseded. On the current base:

- `experiments/e007/run_second_light.sh` is a compatibility entry point that
  delegates to `run_factorial_pilot.sh`.
- `run_factorial_pilot.sh` binds execution to the checked-out
  `GITHUB_SHA` (or local HEAD), requires `research/reboot-core`, validates
  the complete matched A-D manifest before the first model request, and
  preserves the no-apply policy.
- `experiments/e007/dispatch.json` is the current schema-v2 matched factorial
  manifest, marked `ready_for_manual_dispatch`. It is not the legacy
  single-cell Second Light manifest.
- Issue [#61](https://github.com/mojtaba-arvin/agent-native/issues/61) tracks
  the matched factorial cohort and its evidence. Do not replay historical
  dispatch markers or launch a model run as part of this pin audit.

## Current E-010 source pin

The current `experiments/e010/run_demo.sh` and
`experiments/e010/dispatch.json` both pin
`a972418e5795a863a1435bf69cc6592e782c6abd`. The commit exists and contains
the deterministic regression test that stops repeated service inspection
without an operation. The pin and manifest agree; no update is justified by
the historical `b85fda8...` correction alone.

The E-010 pin is deliberately distinct from model identity and OCI image
digests. Keep its explicit exact-commit check.

## Model and runtime lock audit

The current E-007 Granite 4.0 candidate manifest and model lock are separate,
evidence-backed records:

- `experiments/e007/model_candidates.json` blob:
  `b1135b64dad3d81a1ad0eacf1561bcc32c76ccbf`
- `experiments/e007/model-lock.json` blob:
  `6abf31612ccf668fa49ca0dfa6c89f25fe9456d3`
- Both identify the three Granite 4.0 candidate tags and corresponding
  manifest SHA-256, config digest, quantization and model-size values.
- The model lock additionally records immutable layer digests and sizes,
  bootstrap run/artifact provenance, and a separate verification run/artifact.
- Both records remain explicitly provisional and not qualified.

The locked runtime references are:

- Ollama `0.40.15`, image
  `ollama/ollama@sha256:a717bfc1c56acfc2e85d3109bd40a7646258ec9062c40cea83b9ed0927eb4223`
- Python runtime
  `python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b`
- Platform `linux/amd64`

The M3 feasibility workflow compares freshly observed model manifest,
config, quantization, size and layer values against the committed lock and
compares the lock's runtime images/version/platform against workflow inputs.
The deterministic `tests/test_m3_model_feasibility.py` checks candidate/lock
agreement and the workflow's fail-closed behavior. Preserve these values;
refresh only from a new authorized bootstrap plus independent locked
verification, never from mutable tags or assumptions.

Other locks are separate scopes. `container/base-image.lock` pins the
Dockerfile's Python 3.11.18 build/runtime base image; its digest is not the
Python 3.12 model-feasibility image. `container/build-requirements.lock`
hash-pins build-only Python wheels. Neither should be rewritten as part of
the historical E-007/E-010 source-revision repair.

Issue [#290](https://github.com/mojtaba-arvin/agent-native/issues/290)
owns the separately versioned zero-cost alternative-model feasibility cohort.
Issue [#298](https://github.com/mojtaba-arvin/agent-native/issues/298)
records the project-control checkpoint. Neither scope is modified here.

## Decision and validation boundary

No source pin, model digest, OCI digest, or lockfile change is warranted by
this audit. The legacy four-file delta is retained as historical evidence;
the current default-branch contracts are already more specific and
consistent. No model dispatch, image pull, paid request, lock regeneration,
or evidence rewrite is authorized or performed by this audit.

Validation must run against the exact PR head. Existing evidence is not
substituted for new exact-head CI. The PR links this audit through the required
`Research issue: #321` metadata line so repository task-gate and acceptance
automation evaluate the correct issue rather than an unrelated E-007/E-010 task.
