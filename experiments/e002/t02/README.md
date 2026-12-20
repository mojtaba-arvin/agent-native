# T02 Rust/Go cohort preparation

Preparation tooling is tracked independently in Research issue #508; the decision-grade cohort remains blocked under #484 until #483 is accepted.

This directory contains the D-0015 analysis stage for Issue #484. It does **not**
dispatch a benchmark, start containers, generate candidate traffic, calculate a
score from historical evidence, or modify D-0016.

## Frozen protocol and future-cohort boundary

The accepted Rust/Go candidate sources and immutable image are frozen for this completed cohort. Do not dispatch another cohort to fill missing fields; no benchmark rerun is authorized. Any future cohort requires a new preregistration and a separate explicit authorization. The actual runner/load-generator must remain bound to the exact accepted Rust/Go workload, trusted token fixtures, and immutable candidate image digests. Do not use the legacy E-002 toy HTTP matrix or the T16 product load generator as a substitute.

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

The cohort has been dispatched and published. `adapt_t02_evidence.py` verifies the preflight and measured receipts, archive checksums, redacted preregistration projection, exact pair/candidate membership, fixture and schedule digests, run-manifest hashes, raw traces, candidate/PostgreSQL cgroup evidence, and the committed payload/ecosystem records. It emits ten run-level records per candidate, observed hard-gate states, medians, and stability summaries.

The adapter intentionally leaves the following fields absent:
- `startup_ms`: the recorded run start occurs after readiness; container-start-to-ready time was not persisted.
- `failure_assertions_passed/total`: no per-run assertion counts were published. Separate Gate 5/6 CI artifacts do not cover the complete registered D-0015 set per measured pair.
- `bootstrap_seed`: the frozen preregistration records `randomization_seed` but no preregistered bootstrap seed. No post-hoc seed is introduced.

The analyzer emits **no_selection**, retains observed metrics and hard-gate states, and does not calculate weighted scores, the 10,000-resample paired bootstrap, or the 256-case weight-sensitivity analysis while required evidence is missing.

## Per-run candidate provenance

Every one of the ten measured run records must repeat the exact candidate-level
`source_sha`, immutable OCI `image_digest`, and `toolchain_version`. The
analysis-only evaluator rejects any missing or mismatched value before hard-gate
evaluation or scoring. Its output retains these three values alongside each
run's metrics, so an auditor can trace every measurement to the candidate build
that produced it. Candidate-level pins alone are not sufficient evidence for a
cohort run.


## PostgreSQL network isolation

The two protected PostgreSQL containers use Docker bridge networking and publish only their assigned ports on `127.0.0.1` (Rust `5433`, Go `5434`). Candidate and host-probe processes may use host networking to reach those loopback endpoints, but the database containers do not share the host network namespace. Readiness is accepted only when the system identifier returned by the connected PostgreSQL server matches the control-file identifier in that exact container's protected volume. Legacy stopped host-network containers are checked for an occupied host port before restart and are rejected without changing their container or volume when a collision is found.

## Evidence publication and visibility

The single-command host acceptance run publishes two authenticated, read-back-verified evidence records as internal steps of the same invocation: a redacted host/preregistration receipt before measured execution, and the complete measured-run evidence after the cohort. Neither record is a standalone acceptance result, and no operator has to return later to start a second command.

This repository is public; every GitHub Release and attached asset is public, not private storage. The host/preregistration publisher allows only:
- `image-source.json`
- `image-lock.json` (immutable image digest, build run ID, SBOM digest, and attestation type)
- `host-probe/host-probe.json`
- `preregistration.json`
- `preregistration.sha256`

It rejects unknown files and credential-like fields, builds a checksum-manifested archive, uploads it to a unique per-run Release, downloads it again, and verifies exact byte size and SHA-256. The public preregistration is a redacted projection: host/database identifiers, instance addresses, stable host fingerprints, and token-key fingerprints are removed. The receipt binds the private frozen preregistration digest and separately records the redacted projection digest. The raw preregistration, raw host probe, DSNs, PostgreSQL credentials, Docker auth, private keys, and raw host inventory remain only in protected local runtime state and are never uploaded.

A GitHub token with repository Contents: write permission is required for Release creation and asset upload. The launcher uses an existing `gh auth` session when available; otherwise it prompts for `GH_TOKEN` without echoing it. Never put the token in command arguments, shell history, logs, or chat.

After successful measured-evidence read-back, the publisher removes the evidence workspace, private preregistration/host evidence, the two T02 PostgreSQL containers and their dedicated volumes, and protected credential/state files. If exact ownership checks fail or publication/read-back/cleanup fails, the command exits nonzero and preserves the minimum recovery material needed for a safe retry. No raw or secret-bearing evidence is published.

## Controlled-host execution record (completed)

The dedicated Linux amd64 host is an execution boundary, not a repository workspace. Do not clone, checkout, pull, or create a worktree on it. The launcher and every host-side helper are distributed as a versioned, checksum-verified bundle built by GitHub Actions and attached to a GitHub Release.

The bundle contains `run-t02-complete.sh`, `run-t02-local-preflight.sh` (internal validation helper only), `run-t02-measured.sh`, `run-t02-external.sh`, `probe-t02-host.sh`, `compare_volume_mounts.py`, `publish-preflight-evidence.py`, and `publish-measured-evidence.py`, plus the associated cleanup logic. The internal validation is not a separate user-facing stage or acceptance result. Once every host, immutable-image, frozen-preregistration, checksum, and authenticated-publication check passes, the command automatically continues into the measured ten-pair cohort in the same invocation. No second confirmation phrase or interactive approval prompt is required.

The latest verified source SHA, Release URL, archive digest, and execution details are maintained in [Issue #571](https://github.com/mojtaba-arvin/agent-native/issues/571). Use the current complete full-SHA release, not older launcher bundles.

The one-command controlled-host acceptance procedure was executed for the attempt above. Its preflight and measured evidence are published in the two Releases linked above, and the publisher verified authenticated asset read-back. **Do not rerun the installer or measured launcher for this cohort.** The previous installer bundle and host execution details are retained in [Issue #571](https://github.com/mojtaba-arvin/agent-native/issues/571) as historical execution evidence.

The launcher used a versioned, checksum-verified bundle, validated host/image/volume state, froze the preregistration, executed the ten matched pairs in the same invocation, published both evidence records, verified asset read-back, and performed ownership-checked cleanup. No host credential, raw fingerprint, DSN, PostgreSQL credential, Docker auth, private key, or raw host inventory is included in the public evidence. The orchestrator reuses the single existing protected host-state record when one is present (including a previously published host/preregistration receipt), avoiding duplicate PostgreSQL containers and occupied host ports. If no state exists, it performs the required host/image/volume validation inside this same invocation. When multiple existing run-state directories are present, the orchestrator automatically selects the newest record whose frozen preregistration, checksum sidecar, immutable image reference, and authenticated publication receipt verify; incomplete or invalid historical records are ignored. The measured launcher independently performs its full host-state validation on the selected record before dispatch. An explicit `T02_RUNTIME_STATE_DIR` remains available for deliberate recovery, but is not required for normal single-command execution. It then verifies the frozen preregistration and authenticated receipt. If every check passes, it automatically runs the measured cohort, publishes its complete evidence, verifies authenticated asset read-back, and performs ownership-checked cleanup. Any failed check stops execution before cohort dispatch. All of this occurs in the same command invocation.

The measured cohort does not require a second interactive approval or an exact-SHA phrase. The frozen preregistration SHA is still verified (the exact preregistration SHA) against the protected file, checksum sidecar, and authenticated publication receipt before dispatch. A GitHub token is requested without echo only when no existing authenticated `gh` session or `GH_TOKEN` is available; this is credential authentication, not a second run-approval step.

There is no second run-approval prompt. Failed validation, workload failure, publication failure, or cleanup failure exits nonzero; no success or runtime selection is claimed. The exact benchmark contract, candidates, thresholds, ten matched repetitions, and D-0015/D-0016 decision rule remain unchanged. D-0016 remains **No Selection** until the complete registered analysis passes.

The host command does not install a GitHub Actions runner, provision paid infrastructure, or use a managed database. The controlled host must satisfy the registered Linux amd64, cgroup-v2, CPU, memory, disk, Docker, and PostgreSQL requirements. macOS/Docker Desktop and GitHub-hosted runners are not substitutes.
