# T02 Rust/Go cohort preparation

Preparation tooling is tracked independently in Research issue #508; the decision-grade cohort remains blocked under #484 until #483 is accepted.

This directory contains the D-0015 analysis stage for Issue #484. It does **not**
dispatch a benchmark, start containers, generate candidate traffic, calculate a
score from historical evidence, or modify D-0016.

## Gate before any cohort

Issue #484 remains blocked until Issue #483 is accepted and merged. The actual
runner/load-generator must be bound to the exact accepted Rust/Go workload,
trusted token fixtures, and immutable candidate image digests. Do not use the
legacy E-002 toy HTTP matrix or the T16 product load generator as a substitute.

Before an operator starts a cohort, commit a separate preregistration artifact
that records:

- accepted #483 source SHA and both candidate image digests;
- exact pinned toolchains and lockfile digests;
- controlled host/kernel fingerprint and one-vCPU/one-GiB cgroup settings;
- PostgreSQL version, configuration, durability and resource boundary;
- fixture, request-schedule and storage-configuration digests;
- a preregistered bootstrap seed;
- the frozen 10 repetitions × 5,000 measured requests, 250 warm-up requests,
  100 completed requests/s, concurrency 32, and all T02 hard gates.

The analyzer rejects a cohort with missing candidate records, unmatched pair IDs
or seeds, absent raw-trace/ledger references, incomplete metrics, or changed
D-0015 weights. It never turns missing evidence into zero.

## Evidence input

analyze_cohort.py accepts one JSON object with:

- schema_version: 1;
- preregistration: bootstrap_seed, bootstrap_resamples: 10000, the frozen
  weights, repetitions_per_candidate: 10,
  measured_requests_per_repetition: 5000,
  warmup_requests_per_repetition: 250, concurrency: 32, target_rps: 100,
  plus host_fingerprint, storage_config_digest, fixture_digest, and
  request_schedule_digest;
- candidates: exactly Rust/Tokio + Hyper and Go/net/http.

Each candidate record must include source_sha, immutable image_digest,
toolchain_version, artifact_size_bytes, the complete Linux amd64 deployable
payload scope and evidence reference, ecosystem_score (0–5) with five
evidence entries, and ten runs.

Each run records run_id, pair_id, seed, the latency distribution summaries
(p50_ms, p95_ms, p99_ms, max_ms), and the other run-level quantitative
metrics (completed_rps, peak_memory_bytes, cpu_seconds, startup_ms). Each run
also records exactly 5,000 completed requests, functional conformance,
integrity-violation count, failure-assertion pass/total, OOM count, raw trace
SHA-256, ledger reference, and the same host/storage/fixture/schedule identities
as the preregistration.

Expected denials count as completed requests, as specified by T02. Candidate
pairs must share their pair ID and seed. Both candidates must use the same host,
database, storage durability, fixture and schedule identities.

## Analyze only after the cohort has completed

    python3 experiments/e002/t02/analyze_cohort.py \
      /secure/evidence/t02-cohort.json \
      --output /secure/evidence/t02-decision-report.json

The tool is analysis-only. It validates monotonic p50/p95/p99/max values, retains every run-level metric, and reports between-repetition median, min/max, sample standard deviation, and coefficient of variation for stability. It:

1. evaluates every hard gate for every repetition;
2. refuses incomplete evidence and refuses to score a candidate that has not
   passed all hard gates;
3. calculates weighted scores only when both candidates pass;
4. computes the paired 95% bootstrap interval from the ten matched score
   differences using exactly 10,000 resamples and the preregistered seed;
5. checks all 256 combinations of each frozen weight varied by ±20%, with
   weights renormalized to 100;
6. selects only when the ≥5-point margin, bootstrap interval excluding zero,
   and sensitivity ordering all pass. Otherwise it reports no selection.

If both candidates have complete evidence and exactly one passes every hard gate,
it is reported as the sole eligible candidate without calculating a weighted score.
If neither passes, it reports select_neither. If either candidate's evidence is
incomplete, the analyzer reports no_selection. A candidate with missing evidence
is never treated as a demonstrated hard-gate failure.

No analysis has been run against cohort data. No cohort has been dispatched.

## Per-run candidate provenance

Every one of the ten measured run records must repeat the exact candidate-level
`source_sha`, immutable OCI `image_digest`, and `toolchain_version`. The
analysis-only evaluator rejects any missing or mismatched value before hard-gate
evaluation or scoring. Its output retains these three values alongside each
run's metrics, so an auditor can trace every measurement to the candidate build
that produced it. Candidate-level pins alone are not sufficient evidence for a
cohort run.


## Preflight evidence publication and visibility

The controlled-host preflight publishes its evidence automatically to a per-run
GitHub Release in this repository. This repository is public; therefore every
Release and attached asset is public. These assets are **not private storage**.

The publisher accepts only the following files:
- `image-source.json`
- `image-lock.json` (immutable image digest, build run ID, SBOM digest, and attestation type)
- `host-probe/host-probe.json`
- `preregistration.json`
- `preregistration.sha256`

It rejects unknown files and credential-like fields, builds a checksum-manifested
archive, uploads it under a unique `t02-preflight-<run-id>` Release, downloads the
asset again, and verifies its exact byte size and SHA-256 before reporting success.
The public preregistration is a redacted projection: host/database identifiers,
instance addresses, stable host fingerprints, and token-key fingerprints are
removed before archiving. Each preflight Release publishes both the evidence
archive and a separate receipt JSON asset. The receipt and evidence manifest
retain the SHA-256 of the exact private frozen preregistration, and separately
record the SHA-256 of the published redacted projection. The Release body also
records the archive and receipt SHA-256 values. The original preregistration and raw host
probe remain only in the protected runtime-state directory for the measured
launcher. The measured ten-pair cohort is never dispatched by preflight.

A GitHub token with repository Contents: write permission is required for Release
creation and asset upload. Supply it as `GH_TOKEN` through a protected environment
or the hidden terminal prompt. Never put it in a command argument, shell history,
or log. The helper does not upload DSNs, PostgreSQL credentials, Docker auth,
private keys, or the host's raw inventory/fingerprint files.

After successful read-back verification, the temporary evidence directory
and publication staging files are removed from the host. The PostgreSQL
credential/container-state files, raw host-probe/fingerprint/cgroup files, and
original frozen preregistration are moved to a separate mode-0700 runtime-state
directory under the user's home directory. This directory is not part of the
evidence archive and must not be shared. If publication fails, the command
exits nonzero and preserves the local evidence/runtime state for a safe retry.
No cohort may proceed until a verified publication receipt exists.

The measured-run publisher must follow the same public-safe allow-list,
per-run Release naming, authenticated read-back verification, and post-verification
cleanup rules before any measured cohort is authorized.


## One-command controlled-host preflight

The dedicated Linux amd64 host is an execution boundary, not a repository workspace.
Do not clone, checkout, pull, or create a worktree on it. The launcher and every
host-side helper are distributed as a versioned, checksum-verified bundle built
by GitHub Actions and attached to a GitHub Release. The complete bundle contains
the preflight launcher, measured-run launcher, host probe, and both evidence
publishers; it is not a source archive.

### Published complete two-phase launcher — verified

- Merged source SHA: `604a5146bce484f5d0a9ff700d09067d1c0d91a7`
- Release: https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-host-launcher-604a5146bce484f5d0a9ff700d09067d1c0d91a7
- Archive: https://github.com/mojtaba-arvin/agent-native/releases/download/t02-host-launcher-604a5146bce484f5d0a9ff700d09067d1c0d91a7/t02-host-launcher-604a5146bce484f5d0a9ff700d09067d1c0d91a7.tar.gz
- Archive SHA-256 (GitHub asset digest): `bedd4160f05f265a2adac824c5e5dc75275f065c20c2d6544e09bbe97fb91193`
- SHA-256 sidecar: https://github.com/mojtaba-arvin/agent-native/releases/download/t02-host-launcher-604a5146bce484f5d0a9ff700d09067d1c0d91a7/t02-host-launcher-604a5146bce484f5d0a9ff700d09067d1c0d91a7.tar.gz.sha256
- The five runtime files are `run-t02-local-preflight.sh`, `probe-t02-host.sh`, `publish-preflight-evidence.py`, `run-t02-external.sh`, and `publish-measured-evidence.py`.

Use this exact merged source SHA for both host commands below:

```bash
(
  set -euo pipefail
  umask 077
  LAUNCHER_SHA="<reviewed-merge-commit-sha>"
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  base="https://github.com/mojtaba-arvin/agent-native/releases/download/t02-host-launcher-$LAUNCHER_SHA"
  archive="t02-host-launcher-$LAUNCHER_SHA.tar.gz"
  curl -fsSL "$base/$archive" -o "$work/$archive"
  curl -fsSL "$base/$archive.sha256" -o "$work/$archive.sha256"
  (cd "$work" && sha256sum -c "$archive.sha256")
  mkdir "$work/payload"
  tar -xzf "$work/$archive" -C "$work/payload"
  bash "$work/payload/run-t02-local-preflight.sh"
)
```

This command downloads only the exact launcher bundle from a full-SHA release,
verifies the bundle checksum before extraction, executes it from a temporary
directory, and removes that directory on exit. It never fetches or retains a
repository checkout. The launcher separately verifies the immutable T02 image
lock and SBOM, probes the host, creates the frozen preregistration, and publishes
the public-safe allow-listed evidence. It does not dispatch the measured cohort.

A GitHub token with repository Contents: write permission is required for
evidence Release creation. The launcher uses an existing `gh auth` session when
available; otherwise it prompts for `GH_TOKEN` without echoing it. Never put
the token in command arguments, shell history, logs, or chat.

After successful authenticated read-back and exact size/SHA-256 verification,
the evidence workspace and temporary bundle are removed. Only protected
PostgreSQL runtime state needed for a later measured run remains, outside the
temporary workspace with mode 0700/0600 permissions. A failed publication exits
nonzero and preserves only the minimum recovery state needed for a safe retry.


## One-command end-to-end T02 execution

The complete host command runs the preparation-only preflight, validates its protected frozen preregistration and authenticated publication receipt, and then asks the operator to approve the exact preregistration SHA before dispatching the measured ten-pair cohort. The preflight script itself never dispatches a cohort. A wrong or declined approval, any preflight error, or any state-validation error exits without dispatch and retains protected recovery state.

The command uses the same checksum-verified bundle for both phases. It does not require manually exporting `T02_RUNTIME_STATE_DIR`, `T02_HOST_PROBE_DIR`, `T02_PREREGISTRATION`, or `IMAGE_REF`, and it obtains `GH_TOKEN` once from `gh auth token` or a hidden prompt:

```bash
(
  set -euo pipefail
  umask 077
  LAUNCHER_SHA="<exact-reviewed-merge-commit-sha>"
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  base="https://github.com/mojtaba-arvin/agent-native/releases/download/t02-host-launcher-$LAUNCHER_SHA"
  archive="t02-host-launcher-$LAUNCHER_SHA.tar.gz"
  curl -fsSL "$base/$archive" -o "$work/$archive"
  curl -fsSL "$base/$archive.sha256" -o "$work/$archive.sha256"
  (cd "$work" && sha256sum -c "$archive.sha256")
  mkdir "$work/payload"
  tar -xzf "$work/$archive" -C "$work/payload"
  bash "$work/payload/run-t02-complete.sh"
)
```

The operator must type `RUN-T02:<exact-preregistration-sha256>` shown by the command to approve that exact frozen preregistration and start the measured cohort. No measured work starts before that confirmation. If the operator declines, the preflight state remains available for a later measured-only retry.

The bundle also includes `run-t02-measured.sh` for a standalone retry after a previously successful preflight. It automatically discovers exactly one valid protected state directory; if more than one exists, set `T02_RUNTIME_STATE_DIR` to the intended exact directory. It verifies ownership/modes, preregistration checksum, host/image/source pins, immutable image lock, and the durable authenticated preflight publication receipt before dispatch. It loads DSNs only inside its own process and invokes the existing measured launcher with the immutable preregistered digest.

The measured launcher independently rechecks the release lock, exact host evidence, accepted integration pin, and candidate prerequisites before running the preregistered ten matched pairs. It publishes sanitized attempt evidence and a separate receipt to a unique public Release, verifies authenticated asset read-back by exact byte size and SHA-256, and preserves recovery material if publication fails.

After verified measured-evidence publication, the launcher removes the evidence workspace, private preflight evidence/preregistration copy, the two T02 PostgreSQL containers and their dedicated volumes, and protected credential/state files. If exact container/volume identity cannot be verified or cleanup fails, remaining state is retained and the command exits nonzero. No candidate is selected and D-0016 remains **No Selection**.
