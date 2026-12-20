# T02 Controlled-Host External Acceptance Plan

Status: **HOST ACCEPTANCE AND MEASURED COHORT COMPLETE; EVIDENCE PUBLISHED; D-0016 NO SELECTION. NO RERUN AUTHORIZED.**

Tracking: [#571](https://github.com/mojtaba-arvin/agent-native/issues/571) (completed), parent [#484](https://github.com/mojtaba-arvin/agent-native/issues/484), evidence adapter [#1066](https://github.com/mojtaba-arvin/agent-native/issues/1066) / [PR #1071](https://github.com/mojtaba-arvin/agent-native/pull/1071) (merged), payload/ecosystem evidence [#1067](https://github.com/mojtaba-arvin/agent-native/issues/1067) (completed), image/launcher implementation [#719](https://github.com/mojtaba-arvin/agent-native/issues/719) (merged via [#736](https://github.com/mojtaba-arvin/agent-native/pull/736)), release repair [#739](https://github.com/mojtaba-arvin/agent-native/issues/739) (merged via [#740](https://github.com/mojtaba-arvin/agent-native/pull/740)).

## 1. Experiment identity and current prerequisites

- Repository: `mojtaba-arvin/agent-native`
- Experiment: T02 Rust-versus-Go authenticated product control-plane workload
- Integration branch: `main`
- Host acceptance owner: repository maintainer / designated host operator
- #483: accepted. The issue records paired equivalence acceptance on integration source SHA `1c6d3734eebed800ce95b023a512923ba6281e2e`; its Gate 5/6/7 and paired evidence must still be bound to the exact candidate artifacts used by the final preregistration.
- #514: complete; all ten canonical children merged. The parent records final lifecycle acceptance at `680d03b4b7a02443a86ef689f839278de2e7c17a`.
- #719/#736: T02 runner, digest-pinned image, exact-image CI path, and commit-pinned launcher implementation merged.
- #739/#740: publish-job checkout defect fixed; the exact-head push run created the immutable image release and uploaded its lock and SBOM.
- D-0015 and D-0016 remain unchanged. D-0016 remains **No Selection** until #484 completes.
- T02 candidate set is only Rust/Tokio + Hyper and Go/net/http. Do not substitute T16, the legacy E-002 toy HTTP matrix, WASI, or BEAM.

The owner-controlled preflight and measured cohort are complete. The [preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517) and [measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209) publish authenticated, read-back-verified evidence for attempt `20261219T190520Z-f1be6c850209`. The measured archive SHA-256 is `c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc`. This establishes the registered controlled-host measurement, but not a runtime winner: D-0016 remains **No Selection** until the complete D-0015 evidence and decision rule are available.

## 2. Why a separate external host is required

CI can validate source-level tests, candidate conformance, image construction, exact final-image execution in the CI environment, launcher behavior under mocked Docker, and build provenance.

The external host must independently establish that the published immutable T02 artifact can run under a separately administered Linux host with the registered cgroup-v2 resource envelope; that the candidate service is actually constrained to one CPU and 1 GiB; that PostgreSQL and the load generator are separately accounted; and that the calibrated open-loop arrival schedule can be sustained without coordinated omission.

GitHub-hosted runners are not the controlled host and must not be used as capacity evidence. External execution does not establish production readiness, multi-host scalability, or a runtime winner beyond the registered D-0015/D-0016 decision rule.

## 3. Host contract

The following host contract was independently verified for the completed measured attempt:

- OS: dedicated Linux host, `linux/amd64` (x86_64).
- cgroup: unified cgroup v2.
- Candidate service cgroup: exactly one CPU (`cpu.max=100000 100000`) and 1 GiB (`memory.max=1073741824`); record effective CPU set, swap limit, throttling counters, `memory.peak`, and `memory.events`.
- Record CPU model/topology, kernel/distribution, CPU frequency policy, filesystem/mount options, Docker Engine/CLI, host clock synchronization, and isolation from competing workloads.
- PostgreSQL and load generator must be outside the candidate service cgroup and separately measured. No shared resource accounting may be represented as independent.
- Required host tools and minimum versions are fixed by the merged #719 launcher/runner contract. Do not assume that T16 host prerequisites apply.
- No Docker socket mount into the runner by default. If a design requires Docker control, document and review the trust boundary before acceptance.
- No host-side language package installation, source checkout, compilation, or secondary image pull.

**Provisioning decision:** no paid cloud instance, database service, or other billable resource has been created. Provider, region, duration, and spend ceiling require explicit operator authorization. Do not silently provision paid infrastructure.

## 4. PostgreSQL equivalence contract

Provision two separately measured PostgreSQL instances (one for each candidate) with identical:

- exact PostgreSQL version and server build;
- CPU/memory allocation and isolation boundary;
- storage class/filesystem and durability settings (`fsync`, `synchronous_commit`, WAL configuration);
- connection/pool limits and server configuration;
- schema/migration revision and seeded fixture state.

Capture configuration hashes, migration/schema hashes, CPU, memory, I/O, WAL, connection and storage evidence for each instance. Any material difference invalidates the pair until corrected. The database must not be charged to the candidate cgroup.

Two equivalent separately measured PostgreSQL instances were verified for the completed attempt. Their configuration/resource hashes are bound into the frozen preregistration and per-run evidence; private instance identifiers and credentials remain withheld.

## 5. T02 workload and load-generator contract

Frozen workload values from #484 and the T02 preregistration template:

- Request mix: 60% authorized reads, 20% validate/plan, 10% durable job admission, 10% expected denial.
- Rate-controlled open-loop arrival model; target 100 completed requests/s.
- Concurrency: 32.
- Warm-up: 250 requests per repetition.
- Measured workload: 5,000 requests per repetition.
- Repetitions: 10 per candidate, paired by seed and schedule.
- Candidate service envelope: 1 vCPU / 1 GiB.
- Hard gates: p99 at most 100 ms; CPU at most 25 cgroup CPU-seconds per 5,000 completed requests; peak memory at most 1 GiB; zero OOM/OOM-kill; all functional, security and integrity gates pass.

The dedicated Go load generator must use a deterministic, preregistered request schedule and seed. It must explicitly record offered, admitted, completed, expected-denial, rejected, late, dropped and timed-out arrivals. It must not replace open-loop scheduling with a closed-loop worker pool or infer missing arrivals after the fact.

Calibration is a separate acceptance artifact. It must show offered/admitted/completed rates, late/drop/timeout counts, generator CPU/memory utilization and that the generator itself is not saturated. The exact calibration duration/repetitions and acceptance tolerances must be committed before calibration begins; they must not be tuned after observing candidate results.

The existing `experiments/e002/t16` generator and `experiments/e002/loadgen` constant-concurrency `/work?ms=0` harness are explicitly not substitutes.

## 6. Immutable image and launcher contract (#719, #739)

Required deliverable:

- Dedicated digest-pinned Linux amd64 T02 image containing the accepted Rust and Go candidates, a non-Python Go open-loop generator, trusted T02 fixtures, migrations, runner, and all runtime dependencies.
- All dependency installation occurs during image build. Runtime package installation, source checkout, compilation, and secondary image pulls are forbidden.
- CI executes the exact final image and the real experiment path before publication.
- Lock metadata records full source SHA, image digest, base-image digests, platform, workflow run, SBOM and provenance/attestation.
- Standalone, checksum-verified launcher bundle validates an immutable digest, securely handles any registry/evidence credentials, preserves exit status, and cleans up credentials.
- Launcher bundle workflow: `.github/workflows/t02-host-launcher.yml`.
- Bundle tag: `t02-host-launcher-<reviewed-merge-commit-sha>`.
- Mocked-Docker tests cover exact digest propagation, omitted/mutable digest rejection before side effects, empty token/no TTY, login/pull/run failures, logout/cleanup, and absence of secrets in arguments/logs.

**Published CI artifact — not capacity evidence:**

- Source commit: `c29572fc6e9588feed6fb6085d39a548a88e5938`
- Host probe source: included in the checksum-verified launcher bundle at the reviewed merge commit SHA.
- Release tag: `t02-image-c29572fc6e9588feed6fb6085d39a548a88e5938`
- Platform: `linux/amd64`
- Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`
- Release lock asset SHA-256: `8209df2a5a5e997e53f50253d87d23fc35d6a31b798570718b847c11dde6c3aa`
- SBOM asset SHA-256: `646ca41fcca791dc3bc789c81634d95ba40bb5cdc735c3fe287fe133ec6e994d`
- Exact-image acceptance and publish run: [#49283208337](https://github.com/mojtaba-arvin/agent-native/actions/runs/49283208337)
- Provenance attestation: [repository attestation #80968597](https://github.com/mojtaba-arvin/agent-native/attestations/80968597)
- GitHub Releases API read-back confirms both lock and SBOM assets and their SHA-256 digests.

The exact image ran through the CI acceptance path for both accepted candidates in run #49283208337: 5,000/5,000 requests per candidate at the registered 100 RPS / concurrency 32 with 250 warm-ups, no drops/rejections/timeouts, and no recorded functional failures. The manifests classify these as `ci-functional-smoke`, with `controlled_host=false` and `capacity_evidence_authorized=false`. These GitHub-hosted CI results are **not capacity evidence**. The owner-controlled preflight and measured cohort are now published in the Releases linked above. The CI smoke remains a separate functional check and is not substituted for the controlled-host measurements.

## 7. Preregistration and evidence

The existing `experiments/e002/t02/PREREGISTRATION_TEMPLATE.md` remains a draft template for future cohorts. The completed attempt used a separately frozen preregistration whose raw SHA-256 is `f728a775f018c4b9f4385964e3fe7233e9b9d6e18febc77c65878d1ca901ffb2`; its public redacted projection is bound by the preflight receipt. The frozen record contains `randomization_seed` but no distinct `bootstrap_seed`, which is one of the analysis gaps and must not be filled post hoc.

Before first measured run, commit an immutable preregistration containing exact source/image pins, toolchain and lockfile hashes, fixture/schedule/storage configuration hashes, host fingerprint, PostgreSQL equivalence evidence, generator calibration, bootstrap seed, randomized paired candidate order, exact commands, warm-up/repetition counts, thresholds, stop rules and D-0015 decision rule.

Every repetition must retain raw per-request traces, cgroup CPU/memory/OOM evidence, PostgreSQL resource evidence, generator offered/admitted/completed/drop/late data, command and exit status, logs, exact source/image/host/config identity, run ledger, manifest and SHA-256 checksums. Retain failed, invalid, interrupted and stopped runs. Upload the complete bundle to the approved versioned GitHub Release asset and independently verify the uploaded asset and checksums.

Evidence must exclude tokens, authorization headers, private DSNs, signed URLs, and unrelated personal data.

## 8. Current status and gates

The host, image, PostgreSQL equivalence, external generator, preregistration, and measured cohort gates were completed for the published attempt. The cohort is evidence, not an automatic runtime selection.

| Work item | Status |
|---|---|
| #483 Rust/Go workload and paired equivalence | Accepted |
| #514 lifecycle readiness | Complete |
| Draft preregistration template | Remains a template; separate frozen preregistration was used for the completed attempt |
| Dedicated controlled Linux host | Preflight passed and measured execution completed |
| Equivalent separately measured PostgreSQL instances | Verified for the completed attempt |
| T02 Go open-loop generator and calibration | External calibration passed; ten matched pairs executed |
| Dedicated T02 image, final-image CI execution and launcher | Digest-pinned release and exact-image CI accepted; host launcher execution completed |
| Immutable preregistration | Frozen; raw SHA-256 `f728a775f018c4b9f4385964e3fe7233e9b9d6e18febc77c65878d1ca901ffb2`; redacted projection published |
| External-host execution and durable evidence | Complete; ten matched pairs / twenty measured runs published with authenticated receipts |
| Candidate payload and ecosystem evidence | Complete via [PR #1069](https://github.com/mojtaba-arvin/agent-native/pull/1069); Rust payload 12,434,928 B, Go payload 14,801,200 B; provisional ecosystem score 3.0/5 each |
| D-0015 evidence adapter | Complete; merged via [PR #1071](https://github.com/mojtaba-arvin/agent-native/pull/1071) at main SHA `19515a6db89390a199e3aacd834f97eca620be5b` |
| D-0015 completeness | Incomplete: `startup_ms`, per-run `failure_assertions_passed/total`, and preregistered `bootstrap_seed` are absent |
| D-0016 runtime decision | **No Selection**; no runtime selected |

## 9. Additional-dispatch prohibition

The ten-pair cohort for attempt `20261219T190520Z-f1be6c850209` has already been executed and published. **Do not rerun the installer, measured launcher, or benchmark for this cohort.** The missing `startup_ms`, per-run failure-assertion counts, and preregistered `bootstrap_seed` cannot be reconstructed or added after the fact. Candidate-level Gate 5/6 CI artifacts are supplemental only and are not substitutes for the full registered assertion set per measured pair.

Any future cohort requires a new preregistration, new immutable attempt identity, and separate explicit authorization. Do not change D-0015 thresholds, weights, candidate set, or decision rule to obtain a pass.

## 10. Remaining decision sequence

1. The immutable-release adapter and analyzer are complete and merged through [Issue #1066](https://github.com/mojtaba-arvin/agent-native/issues/1066) / [PR #1071](https://github.com/mojtaba-arvin/agent-native/pull/1071). Do not rerun this cohort.
2. The retained analysis artifact [#17353936055](https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377/artifacts/17353936055) was verified: it preserves all twenty measured runs, observed hard gates, per-run metrics, medians, stability, archive checksums, raw and redacted preregistration digests, and the three explicit evidence gaps.
3. D-0016 has been updated with the immutable T02 follow-up evidence and remains **No Selection**. Go passes the throughput gate in all ten runs; Rust fails it in pair-03 at 99.99948461065628 req/s. Do not calculate weighted scores, paired bootstrap, or sensitivity results while the three registered inputs remain missing.
4. Keep [Issue #484](https://github.com/mojtaba-arvin/agent-native/issues/484) blocked and open. A future cohort requires a new preregistration, new immutable attempt identity, and separate explicit authorization. No runtime is selected by payload size or provisional ecosystem score alone.

## 11. Historical owner-host execution record (completed)

The one-command owner-host acceptance procedure was executed for attempt `20261219T190520Z-f1be6c850209`.

The historical checksum-verified bundle contained `run-t02-local-preflight.sh`; this filename is retained for audit only and is not an instruction to rerun the installer or measured cohort. The preflight and measured evidence are published here:

- [Preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517)
- [Measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209)
- Raw preregistration SHA-256: `f728a775f018c4b9f4385964e3fe7233e9b9d6e18febc77c65878d1ca901ffb2`
- Measured archive SHA-256: `c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc`
- Source SHA: `c29572fc6e9588feed6fb6085d39a548a88e5938`
- Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`

The launcher validated the host/image/volume state, froze the preregistration, executed the ten matched pairs in one invocation, published both evidence records, verified uploaded assets by authenticated read-back, and performed ownership-checked cleanup. The public evidence excludes raw host fingerprints, credentials, DSNs, Docker auth, and private keys. The old command and bundle details are retained in [Issue #571](https://github.com/mojtaba-arvin/agent-native/issues/571) for audit only; they are not instructions to rerun the cohort.
