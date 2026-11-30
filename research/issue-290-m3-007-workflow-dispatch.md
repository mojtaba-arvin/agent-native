# M3-007 workflow dispatch path-context correction

## Observed failure

On 2026-11-30, GitHub rejected manual dispatch of
`.github/workflows/m3-007-alternative-models.yml` with HTTP 422 before any
runner started. The parser reported that `runner.temp` was an unrecognized
named value on the three job-level `env` assignments for the model, details,
and output directories.

## Root cause and correction

The Actions `runner` context is not available in job-level `env`. The
workflow now derives those three directories from `github.workspace`, which
is available in that context, under a private `.runner-temp/` directory.
Artifact upload paths use the same output directory. The prior-verification
download remains at step scope and may continue using `runner.temp`.

## Preserved constraints

This change does not alter model candidates, immutable image pins, model-lock
requirements, verification-before-trial, network isolation during inference,
token/tool/time budgets, or no-apply behavior. It repairs workflow parsing and
path consistency only. No bootstrap, model verification, or inference run is
claimed by this change.

## Operator command

After this fix merges, dispatch from any directory with repository selection:

```sh
gh workflow run m3-007-alternative-models.yml \
  --repo mojtaba-arvin/agent-native \
  --ref research/reboot-core \
  -f phase=bootstrap
```

The `--repo` form avoids requiring a local Git checkout. Dispatch success
only means GitHub accepted the workflow; inspect the resulting run and
artifacts before recording bootstrap evidence.
