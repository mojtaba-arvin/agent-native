# T02 Controlled-Host External Acceptance Plan

Status: **PREPARATION ONLY — NOT HOST ACCEPTANCE, NOT A FROZEN PREREGISTRATION, AND NOT AUTHORIZATION TO DISPATCH THE COHORT.**

Tracking: [#571](https://github.com/mojtaba-arvin/agent-native/issues/571), parent [#484](https://github.com/mojtaba-arvin/agent-native/issues/484), image/launcher implementation [#719](https://github.com/mojtaba-arvin/agent-native/issues/719) (merged via [#736](https://github.com/mojtaba-arvin/agent-native/pull/736)), release repair [#739](https://github.com/mojtaba-arvin/agent-native/issues/739) (merged via [#740](https://github.com/mojtaba-arvin/agent-native/pull/740)).

## 1. Experiment identity and current prerequisites

- Repository: `mojtaba-arvin/agent-native`
- Experiment: T02 Rust-versus-Go authenticated product control-plane workload
- Active development branch: `research/reboot-core`
- Host acceptance owner: repository maintainer / designated host operator
- #483: accepted. The issue records paired equivalence acceptance on integration source SHA `1c6d3734eebed800ce95b023a512923ba6281e2e`; its Gate 5/6/7 and paired evidence must still be bound to the exact candidate artifacts used by the final preregistration.
- #514: complete; all ten canonical children merged. The parent records final lifecycle acceptance at `680d03b4b7a02443a86ef689f839278de2e7c17a`.
- #719/#736: T02 runner, digest-pinned image, exact-image CI path, and commit-pinned launcher implementation merged.
- #739/#740: publish-job checkout defect fixed; the exact-head push run created the immutable image release and uploaded its lock and SBOM.
- D-0015 and D-0016 remain unchanged. D-0016 remains **No Selection** until #484 completes.
- T02 candidate set is only Rust/Tokio + Hyper and Go/net/http. Do not substitute T16, the legacy E-002 toy HTTP matrix, WASI, or BEAM.

The accepted candidate workload now has a published digest-pinned CI image. That release is build/launcher acceptance only; it does not establish controlled-host acceptance, capacity evidence, or permission to dispatch the measured cohort. The exact release identity is recorded in Section 6.

## 2. Why a separate external host is required

CI can validate source-level tests, candidate conformance, image construction, exact final-image execution in the CI environment, launcher behavior under mocked Docker, and build provenance.

The external host must independently establish that the published immutable T02 artifact can run under a separately administered Linux host with the registered cgroup-v2 resource envelope; that the candidate service is actually constrained to one CPU and 1 GiB; that PostgreSQL and the load generator are separately accounted; and that the calibrated open-loop arrival schedule can be sustained without coordinated omission.

GitHub-hosted runners are not the controlled host and must not be used as capacity evidence. External execution does not establish production readiness, multi-host scalability, or a runtime winner beyond the registered D-0015/D-0016 decision rule.

## 3. Host contract

Required, but not yet independently provisioned or verified:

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

No database endpoint, instance identifier, version, resource allocation, or configuration is currently asserted as provisioned.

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
- Commit-pinned one-command launcher validates an immutable digest, securely handles any registry/evidence credentials, preserves exit status, and cleans up credentials.
- Mocked-Docker tests cover exact digest propagation, omitted/mutable digest rejection before side effects, empty token/no TTY, login/pull/run failures, logout/cleanup, and absence of secrets in arguments/logs.

**Published CI artifact — not capacity evidence:**

- Source commit: `4b862276c9103a46bfcfcdaeb47c5d60c5748d52`
- Release tag: `t02-image-4b862276c9103a46bfcfcdaeb47c5d60c5748d52`
- Platform: `linux/amd64`
- Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:c8d64f4e5af54aa4be36df0007b17430d1f3b38d0cb3a69a5566a861993b8a7b`
- Release lock asset SHA-256: `f888904a4d3794c8670d7c3ba47a2563109995a67b930f4103e883ee9d8c8c5f`
- SBOM asset SHA-256: `6dd92655ea344a1ff5b783d28a68c09cbe934e1a1dfe7536e70e7e651aa4a19a`
- Exact-image acceptance and publish run: [#48328845129](https://github.com/mojtaba-arvin/agent-native/actions/runs/48328845129)
- Provenance attestation: [repository attestation #78711824](https://github.com/mojtaba-arvin/agent-native/attestations/78711824)
- GitHub Releases API read-back confirms both lock and SBOM assets and their SHA-256 digests.

The exact image ran through the CI acceptance path for both accepted candidates; the Go generator's 2x-rate CI calibration and mocked-Docker launcher tests passed. These GitHub-hosted CI results are **not capacity evidence**. No external-host launch command should be generated until the host, separate databases, external calibration, and immutable preregistration gates are satisfied.

## 7. Preregistration and evidence

The existing `experiments/e002/t02/PREREGISTRATION_TEMPLATE.md` is a draft template only. It must remain non-executable until all fields are observed and frozen.

Before first measured run, commit an immutable preregistration containing exact source/image pins, toolchain and lockfile hashes, fixture/schedule/storage configuration hashes, host fingerprint, PostgreSQL equivalence evidence, generator calibration, bootstrap seed, randomized paired candidate order, exact commands, warm-up/repetition counts, thresholds, stop rules and D-0015 decision rule.

Every repetition must retain raw per-request traces, cgroup CPU/memory/OOM evidence, PostgreSQL resource evidence, generator offered/admitted/completed/drop/late data, command and exit status, logs, exact source/image/host/config identity, run ledger, manifest and SHA-256 checksums. Retain failed, invalid, interrupted and stopped runs. Upload the complete bundle to the approved versioned GitHub Release asset and independently verify the uploaded asset and checksums.

Evidence must exclude tokens, authorization headers, private DSNs, signed URLs, and unrelated personal data.

## 8. Current status and gates

CI image publication does not change the controlled-host gate: the final T02 cohort remains prohibited.

| Work item | Status |
|---|---|
| #483 Rust/Go workload and paired equivalence | Accepted |
| #514 lifecycle readiness | Complete |
| Draft preregistration template | Merged; draft only |
| Dedicated controlled Linux host | Preliminary inventory available; full controlled-host probe, disk/available-memory gates, and runner execution still pending |
| Equivalent separately measured PostgreSQL instances | Not provisioned / not verified |
| T02 Go open-loop generator and calibration | Generator tests and 2x-rate CI calibration passed; external controlled-host calibration not run |
| Dedicated T02 image, final-image CI execution and launcher | Digest-pinned release and exact-image CI accepted; mocked-Docker launcher tests passed; external-host launch not run |
| Immutable preregistration | Not frozen |
| External-host execution and durable evidence | Not run |
| T02 cohort dispatch | Forbidden until every prerequisite above is accepted |

## 9. Dispatch prohibition

Do not dispatch the ten-run cohort until #483 and #514 remain accepted on the exact candidate source identities; the #719/#739 image and launcher release remains digest-pinned and verified; the dedicated host and both equivalent PostgreSQL instances are independently verified; generator calibration passes on that host; and the immutable preregistration is committed and hashed. Do not change thresholds, weights, candidate set, or decision rule to obtain a pass.



## 11. GitHub Actions orchestration on the dedicated host

The controlled-host path is orchestrated by `.github/workflows/t02-controlled-host.yml` using a repository-scoped **self-hosted** GitHub Actions runner with labels `self-hosted, linux, x64, t02-controlled-host`. This is still GitHub Actions, but the compute is the already available dedicated Linux host; a GitHub-hosted `ubuntu-24.04` runner is never treated as the controlled host or as capacity evidence.

The workflow requires both the exact immutable `image_ref` digest and its 40-character `source_sha` from the published `t02-image-<source_sha>` release. It verifies the release's `t02-image-lock.json` before pulling or executing the image, then confirms the pulled image's embedded source manifest matches that lock. The digest is not hardcoded into the workflow, so a newly published accepted image can be used without editing workflow code.

The workflow has two separately dispatched modes:

1. `preflight`: runs `probe-t02-host.sh`, creates two separate PostgreSQL containers/volumes, verifies candidate cgroup limits, calibrates the Go generator, and creates a frozen preregistration draft. It does **not** dispatch the measured cohort. The workflow artifact excludes `pg-credentials.env`; the DSNs remain only in the runner's private state directory. Review the artifact and commit the exact `preregistration.json` under `research/evidence/t02/` in a PR before cohort execution.
2. `cohort`: requires the committed preregistration path and its exact SHA-256, rechecks #483 and #514 remain accepted, verifies the prior host-probe state and separate PostgreSQL containers, then invokes `run-t02-external.sh`. It uploads the full evidence bundle to the versioned T02 GitHub Release and retains a workflow artifact. After the evidence upload, it stops/removes the two PostgreSQL containers and volumes and deletes the private DSN file while retaining the safe preflight/evidence directory. It is never chained automatically from `preflight`.

Both modes require the Gateway-injected `gateway_request_id` and reject dispatches whose `GITHUB_ACTOR` is not `mojtaba-repository-automation[bot]`; the Actions run name is correlated to that ID. The cohort job uses the short-lived workflow `GITHUB_TOKEN` for GHCR read and release-asset upload; no PAT, App private key, repository secret, or committed credential is required. The runner label must be assigned only to one dedicated host and must not be used by pull-request workflows. Keep the runner repository-scoped and run its service as a dedicated non-root user with Docker access.

Only one successful preflight state may be retained on the host at a time. The workflow refuses a second `preflight` while `current-preflight-dir` exists; complete the cohort (which cleans PostgreSQL state after evidence upload) before preparing another one.

One-time operator setup is still required: in **Settings → Actions → Runners → New self-hosted runner**, register the existing dedicated Linux host to this repository and add the custom label `t02-controlled-host`. Do not paste the one-time registration token into the repository, workflow, issue, or chat. Until that runner is registered, the workflow is prepared but cannot execute on the host.

**Preliminary host inventory (2026-12-08; not acceptance evidence):** the operator-reported host has Linux amd64, cgroup v2, 8 logical CPUs, 15.50 GiB RAM and Docker 24.0.5. The full probe must still independently verify at least 8 GiB available memory, at least 10 GiB free Docker storage (and 1 GiB evidence space), required utilities, cgroup-v2 limits, PostgreSQL equivalence and generator calibration. No new paid host or managed database is provisioned by this workflow.

## 10. Next execution sequence

1. Register the existing dedicated Linux host as the repository-scoped `t02-controlled-host` self-hosted runner; run `preflight` and let it provision the two isolated PostgreSQL containers on that host. Do not provision a new paid host or managed database unless the existing host fails and provider, region, duration, and spend ceiling are explicitly approved.
2. Run and retain the registered Go open-loop generator calibration on that host, with separate resource accounting.
3. Bind the exact accepted candidate source identities and the published image digest, fixture/schedule/storage hashes, host fingerprint, PostgreSQL equivalence evidence, and calibration into an immutable preregistration.
4. Independently review every dispatch gate and the D-0015/D-0016 decision rule before any T02 measured cohort is started.
