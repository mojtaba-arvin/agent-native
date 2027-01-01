# T02 Rust/Go cohort analysis

The historical 2026-12-19 T02 measured cohort is complete and immutable; it is not decision-grade for the current runtime-selection decision. D-0016 remains **No Selection**. This directory contains the D-0015 analysis stage and the current host-run contract for Issue #484; documentation and CI rehearsal do **not** dispatch a real dedicated-host benchmark or modify D-0016.

## Historical measured cohort — 20 December 2026

- Attempt: `20261219T190520Z-f1be6c850209`; source SHA: `c29572fc6e9588feed6fb6085d39a548a88e5938`.
- Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`.
- [Preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517); [measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209).
- The measured archive is 14,313,775 bytes with SHA-256 `c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc`; its receipt and the preflight receipt bind the same frozen preregistration SHA-256.
- The cohort contains ten matched pairs and twenty measured runs (5,000 completed requests per candidate run, plus 250 warm-up requests).
- [PR #1069](https://github.com/mojtaba-arvin/agent-native/pull/1069) merged the candidate payload and ecosystem evidence. The post-merge measurement workflow passed: [run 50590468388](https://github.com/mojtaba-arvin/agent-native/actions/runs/50590468388). The original artifact JSON is preserved as `payload-evidence-source.json` (file SHA-256 `23db21629b632e09643e41cdf0797a580cd376ba8609d734ad6bca894949511b`); artifact ID `17351885661`, digest `sha256:0844a215d41b625d66916f1841832f12566a40f6f60096f2e5829cf5316e8f3e`.
- Complete candidate-attributable payload: Rust **12,434,928 B**; Go **14,801,200 B**. Rust is 2,366,272 B (15.99%) smaller under the registered payload boundary. Provisional ecosystem scores are **3.0/5 for each**. These are inputs to D-0015, not a runtime selection.

**D-0016 remains No Selection.** Issue [#1066](https://github.com/mojtaba-arvin/agent-native/issues/1066) implements the immutable-evidence adapter. The published cohort does not contain three preregistered inputs required for a decision: `startup_ms`, per-run `failure_assertions_passed/total`, and `bootstrap_seed`. The adapter must preserve these as missing evidence, not invent values or treat missing data as zero. Gate 5/6 CI results are supplemental candidate-level evidence and are not substitutes for the full per-pair D-0015 assertion set. No benchmark rerun is authorized.

## Historical launcher references (do not rerun this cohort)

The complete `run-t02-complete.sh` launcher executes the measured ten-pair cohort in one invocation after validating the exact preregistration SHA; it is not a preflight-only script. The installer and complete launcher are pinned here for audit and provenance only:

- `install-t02-host.sh`: https://raw.githubusercontent.com/mojtaba-arvin/agent-native/621c22a1a552203d4505f57dbb7269aec975ee82/experiments/e002/t02/install-t02-host.sh

Historical source references, not execution instructions; they are provided for audit and provenance only. The measured ten-pair cohort is already complete; do not rerun the installer or launcher for it.

## Frozen protocol and future-cohort boundary

The accepted Rust/Go candidate sources and immutable image are frozen for this completed cohort. Do not dispatch another cohort to fill missing fields; no benchmark rerun is authorized. Any future cohort requires a fresh preregistration and an operator-initiated one-command run. Once the preflight and publication checks pass, the launcher continues automatically; it must not ask for a second approval. A frozen preregistration is globally single-use and may never be replayed after a measured attempt starts. The actual runner/load-generator must remain bound to the exact accepted Rust/Go workload, trusted token fixtures, and immutable candidate image digests. Do not use the legacy E-002 toy HTTP matrix or the T16 product load generator as a substitute.

The complete launcher resolves the latest published, non-draft `t02-image-<source-sha>` Release and verifies its image-lock checksum sidecar and SBOM digest. It may reuse only a protected, unconsumed preflight state bound to that exact image source and digest; stale-image or already-claimed states are rejected. If no compatible state exists, it creates a fresh preflight and preregistration. The launcher then reserves the preregistration globally before dispatching the first candidate.

Before an operator starts a cohort, commit a separate preregistration artifact
that records:

- accepted #483 source SHA and both candidate image digests;
- exact pinned toolchains and lockfile digests;
- controlled host/kernel fingerprint and one-vCPU/one-GiB cgroup settings;
- PostgreSQL version, configuration, durability and resource boundary;
- fixture, request-schedule and storage-configuration digests;
- a preregistered bootstrap seed;
  The preparation tool generates an unsigned 64-bit bootstrap seed and freezes it before any candidate run; an operator may optionally provide `T02_BOOTSTRAP_SEED` to the local preflight launcher. The seed is stored in the schema-v2 preregistration and may not be added after measurement.

The exact D-0015/T02 failure assertion set is frozen in `failure-assertions.json`; its SHA-256 is recorded in schema-v2 preregistration and each run. The fail-closed result contract represents an unexecuted suite as `0` passed, `0` failed, and `9` unmeasured with status `unmeasured`; this is not a pass. Candidate-level Gate 5/6 CI is not copied into per-run results.

The source-level executor readiness gate is now **true on `main`**. PR [#1113](https://github.com/mojtaba-arvin/agent-native/pull/1113) merged the candidate-neutral executor, and PR [#1116](https://github.com/mojtaba-arvin/agent-native/pull/1116) enabled `SUITE_EXECUTOR_READY` only after exact-image verification. T02 image acceptance [run #51311261878](https://github.com/mojtaba-arvin/agent-native/actions/runs/51311261878) passed all nine registered assertions for both Rust and Go on executor source `b023cfce6271aefd085d6624a0920460dd3b1241`; artifact #17654312223 contains the per-candidate evidence. This is CI functional-smoke evidence only (`controlled_host=false`, `capacity_evidence_authorized=false`), not a new capacity cohort or a D-0016 decision.

The historical image above remains immutable and must not be reused for a new cohort. A separate disposable CI image and matching host launcher were published for source `2b3b38fe449c152270b7c9961baffe09254792d2`, image digest `sha256:fa1ca8e9717d3239c047ce2207a2c08bf5dd1c11c63f575577466fe7361b62e0`, and launcher Release `t02-host-launcher-2b3b38fe449c152270b7c9961baffe09254792d2`. Full-path run [#53119851984 attempt 2](https://github.com/mojtaba-arvin/agent-native/actions/runs/53119851984/attempts/2) exercised the one-curl installer and published read-back-verified preflight, claim, and measured evidence. It is not a decision-grade or controlled-host cohort: pair-02 Go measured load recorded 4,950/5,000 completed requests and 50 HTTP 503 rejections (`host_service_not_ready`, service `t02-open-loop-generator`), with no drops or timeouts. PR [#1327](https://github.com/mojtaba-arvin/agent-native/pull/1327) subsequently hardened the release-pair gate to require fully uploaded, digest-verified assets. The next host-launcher revision adds an authenticated Go worker token and an explicit worker-readiness gate before load; it is tracked by Issue #1254.

The executor implementation and source-level gate are complete, but any future cohort still requires a separately reviewed image build/release, a fresh immutable preregistration, and an operator-initiated one-command run. The historical measured cohort remains unchanged and D-0016 remains `no_selection`. No new host preflight, measured cohort, or product release was dispatched by PRs #1113/#1116.
- the frozen 10 repetitions × 5,000 measured requests, 250 warm-up requests,
  100 completed requests/s, concurrency 32, and all T02 hard gates.

The analyzer rejects a cohort with missing candidate records, unmatched pair IDs
or seeds, absent raw-trace/ledger references, incomplete metrics, or changed
D-0015 weights. It never turns missing evidence into zero.

## Full decision-grade input (schema_version 1)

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

In a complete decision-grade input, each run must record run_id, pair_id, seed,
the latency distribution summaries (p50_ms, p95_ms, p99_ms, max_ms), and the
other run-level quantitative metrics (completed_rps, peak_memory_bytes,
cpu_seconds, startup_ms). Each run must also record exactly 5,000 completed
requests, functional conformance, integrity-violation count, failure-assertion
pass/total, OOM count, raw trace SHA-256, ledger reference, and the same
host/storage/fixture/schedule identities as the preregistration.

This is the full schema required to calculate a decision. It is not a claim that
the published cohort contains every field: the current adapter reports the
missing startup and per-run failure-assertion fields explicitly under schema
version 2 and refuses to synthesize them.

Expected denials count as completed requests, as specified by T02. Candidate
pairs must share their pair ID and seed. Both candidates must use the same host,
database, storage durability, fixture and schedule identities.

## Full decision analysis (only when schema_version 1 is complete)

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

## Current adapter output (schema_version 2)

The cohort has been dispatched and published. `adapt_t02_evidence.py` verifies the preflight and measured receipts, archive checksums, redacted preregistration projection, the original payload artifact SHA and its normalized projection, the exact Runner and workload-spec files at the measured source SHA, exact pair/candidate membership, fixture and schedule digests reconstructed with the pinned Runner's canonical JSON serialization, run-manifest hashes, raw traces, candidate/PostgreSQL cgroup evidence, and the committed ecosystem records. It emits ten run-level records per candidate, observed hard-gate states, medians, and stability summaries.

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

The single-command host acceptance run publishes three authenticated, read-back-verified records as internal steps of the same invocation: a redacted host/preregistration receipt, a global one-time preregistration claim, and the measured-run evidence. The claim is reserved under the unique Release tag `t02-cohort-claim-<preregistration-sha256>` before any candidate is dispatched; its metadata asset is downloaded again and byte/SHA-256 verified. A claim belonging to another attempt rejects the run. Neither the claim nor the CI rehearsal is capacity evidence, and no operator has to return later to start a second command.

This repository is public; every GitHub Release and attached asset is public, not private storage. The host/preregistration publisher allows only:
- `image-source.json`
- `image-lock.json` (immutable image digest, build run ID, SBOM digest, and attestation type)
- `host-probe/host-probe.json`
- `preregistration.json`
- `preregistration.sha256`

It rejects unknown files and credential-like fields, builds a checksum-manifested archive, uploads it to a unique per-run Release, downloads it again, and verifies exact byte size and SHA-256. The separate claim Release contains only the attempt ID, source SHA, immutable image reference, preregistration SHA-256, and non-authorization flags; it does not contain host fingerprints, database identifiers, credentials, or raw host inventory. The public preregistration is a redacted projection: host/database identifiers, instance addresses, stable host fingerprints, and token-key fingerprints are removed. The receipt binds the private frozen preregistration digest and separately records the redacted projection digest. The raw preregistration, raw host probe, DSNs, PostgreSQL credentials, Docker auth, private keys, and raw host inventory remain only in protected local runtime state and are never uploaded.

A GitHub token with repository Contents: write permission is required for Release creation and asset upload. The launcher uses an existing `gh auth` session when available; otherwise it prompts for `GH_TOKEN` without echoing it. Never put the token in command arguments, shell history, logs, or chat.

After successful measured-evidence read-back, the publisher verifies the one-time claim receipt and removes the evidence workspace, private preregistration/host evidence, the two T02 PostgreSQL containers and their dedicated volumes, and protected credential/state files. If exact ownership checks fail or publication/read-back/cleanup fails, the command exits nonzero and preserves the minimum recovery material. Once the global claim is reserved, that preregistration is consumed even if the attempt fails or is interrupted; recovery requires a fresh host preflight and a new preregistration, never replay. No raw or secret-bearing evidence is published.

## Controlled-host execution record (completed)

The one-command acceptance procedure was executed for attempt `20261219T190520Z-f1be6c850209`. The [preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517) and [measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209) contain the authenticated, read-back-verified evidence. The measured archive SHA-256 is `c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc`.

The host launcher performed host/image/volume validation, froze the preregistration, executed the ten matched pairs in the same invocation, published both evidence records, verified asset read-back, and performed ownership-checked cleanup. Raw host fingerprints, credentials, DSNs, Docker auth, private keys, and raw host inventory were not published.

**Do not rerun the installer or measured launcher for this cohort.** The previous launcher source, bundle digest, and host execution details are retained in [Issue #571](https://github.com/mojtaba-arvin/agent-native/issues/571) as historical evidence. No new benchmark dispatch is authorized. D-0016 remains **No Selection** until the complete registered analysis can be supported by immutable evidence.

## Gateway evidence-release handoff for CI rehearsal

A publish-enabled `.github/workflows/t02-image.yml` run is eligible only on `main` and only when dispatched by the Gateway App with its request ID, source Issue number, and authenticated actor metadata. The run publishes the exact tested image and immutable lock, then remains active for a bounded 10-minute window while it waits for both Gateway-precreated evidence Releases:

- `t02-ci-<run-id>-<attempt>-preflight`
- `t02-ci-<run-id>-<attempt>-measured`

Each Release body must contain the exact `gateway-evidence-release:v1` and `t02-gateway-precreated:v1` markers, plus matching `role`, `tag_name`, `source_sha`, `workflow_path`, `workflow_run_id`, and `workflow_run_attempt` lines. The image workflow fails closed if either Release is absent or mismatched when the bounded wait expires; a completed image run cannot be retroactively given a new evidence Release.

The `.github/workflows/t02-end-to-end-ci-rehearsal.yml` workflow inspects the upstream run metadata and starts the full host-path rehearsal only for a successful, Gateway-dispatched, publish-enabled T02 image run on `main`. Ordinary pull-request, push, and `publish_image=false` image CI runs do not start the full host-path rehearsal. A direct workflow-dispatch of the full-path workflow also requires Gateway-injected request and actor metadata.

This remains disposable GitHub Actions CI evidence only: `controlled_host=false`, `capacity_evidence_authorized=false`, and `selection_authorized=false`. It is not a dedicated-host capacity benchmark, production deployment, or runtime-selection decision.

The 2027-01-01 full-path attempt is a failed non-capacity rehearsal, not a capacity result. Its measured receipt is `status=verified` with `attempt_status=failed` and `diagnostic_code=command_failed`; the archive and receipt were read back and SHA-256 verified. The one-time claim records `capacity_evidence_authorized=false`, `selection_authorized=false`, and `decision=not_selected`. Do not promote the 4,950/5,000 result into D-0015 or D-0016. Issue #1254 tracks the Go worker readiness correction and the next exact-source CI rehearsal.
