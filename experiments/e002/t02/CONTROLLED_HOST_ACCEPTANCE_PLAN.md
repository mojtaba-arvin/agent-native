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

- Source commit: `c29572fc6e9588feed6fb6085d39a548a88e5938`
- Host probe commit: `c29572fc6e9588feed6fb6085d39a548a88e5938`
- Release tag: `t02-image-c29572fc6e9588feed6fb6085d39a548a88e5938`
- Platform: `linux/amd64`
- Immutable image: `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`
- Release lock asset SHA-256: `8209df2a5a5e997e53f50253d87d23fc35d6a31b798570718b847c11dde6c3aa`
- SBOM asset SHA-256: `646ca41fcca791dc3bc789c81634d95ba40bb5cdc735c3fe287fe133ec6e994d`
- Exact-image acceptance and publish run: [#49283208337](https://github.com/mojtaba-arvin/agent-native/actions/runs/49283208337)
- Provenance attestation: [repository attestation #80968597](https://github.com/mojtaba-arvin/agent-native/attestations/80968597)
- GitHub Releases API read-back confirms both lock and SBOM assets and their SHA-256 digests.

The exact image ran through the CI acceptance path for both accepted candidates in run #49283208337: 5,000/5,000 requests per candidate at the registered 100 RPS / concurrency 32 with 250 warm-ups, no drops/rejections/timeouts, and no recorded functional failures. The manifests classify these as `ci-functional-smoke`, with `controlled_host=false` and `capacity_evidence_authorized=false`. These GitHub-hosted CI results are **not capacity evidence**. The direct host preflight remains a separate owner-controlled step.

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
| Dedicated controlled Linux host | Preliminary inventory only; full direct local preflight, PostgreSQL equivalence probe, and external generator calibration remain pending (no GitHub Actions runner is required) |
| Equivalent separately measured PostgreSQL instances | Not provisioned / not verified |
| T02 Go open-loop generator and calibration | Generator tests and 2x-rate CI calibration passed; external controlled-host calibration not run |
| Dedicated T02 image, final-image CI execution and launcher | Digest-pinned release and exact-image CI accepted; mocked-Docker launcher tests passed; external-host launch not run |
| Immutable preregistration | Not frozen |
| External-host execution and durable evidence | Not run |
| T02 cohort dispatch | Forbidden until every prerequisite above is accepted |

## 9. Dispatch prohibition

Do not dispatch the ten-run cohort until #483 and #514 remain accepted on the exact candidate source identities; the #719/#739 image and launcher release remains digest-pinned and verified; the dedicated host and both equivalent PostgreSQL instances are independently verified; generator calibration passes on that host; and the immutable preregistration is committed and hashed. Do not change thresholds, weights, candidate set, or decision rule to obtain a pass.



## 11. Direct local execution on the owner-controlled Linux host (no runner)

The controlled host is used directly from an interactive shell. No GitHub Actions runner (hosted or self-hosted) is installed, registered, or required. The former self-hosted-runner workflow has been removed; GitHub Actions is used only to build and publish the immutable prebuilt image.

The local preflight launcher is pinned to reviewed commit `1b9fc9a6169712f5ddedce61a0ab4f44e5717959`. It validates the host before image execution, verifies the published release lock and SBOM, creates a private temporary Docker config, downloads the pinned host probe, runs it with the exact image digest, and then generates the frozen preregistration from the host evidence. It does **not** dispatch the measured cohort.

Copy/paste command for the owner-controlled Linux amd64 host:

```bash
(
  set -euo pipefail
  umask 077
  launcher="$(mktemp)"
  trap 'rm -f "$launcher"' EXIT
  curl -fsSL 'https://raw.githubusercontent.com/mojtaba-arvin/agent-native/1b9fc9a6169712f5ddedce61a0ab4f44e5717959/experiments/e002/t02/run-t02-local-preflight.sh' -o "$launcher"
  IMAGE_REF='ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45'
  bash "$launcher" "$IMAGE_REF"
)
```

The launcher prompts for GHCR credentials only if the anonymous pull fails. It never uses the default Docker credential store: authentication is isolated to a private temporary DOCKER_CONFIG and removed on exit. The successful preflight intentionally retains the two PostgreSQL containers/volumes and the private `pg-credentials.env` file for the later measured cohort. **Never upload or share that credentials file or either DSN.** Share only the preregistration, host-probe JSON, host fingerprint, cgroup evidence, and calibration outputs.

The preliminary host inventory (2026-12-08; Linux amd64, cgroup v2, 8 logical CPUs, 15.50 GiB RAM, Docker 24.0.5) is operator-reported context, not acceptance evidence. The local launcher independently verifies CPU, RAM, available memory, Docker cgroup v2, free disk, required utilities, ports, PostgreSQL equivalence, candidate cgroup limits, and generator calibration. No new paid host or managed database is provisioned.

## 10. Next execution sequence

1. Run the single local command above on the owner-controlled Linux amd64 host. Do not register any runner.
2. Inspect the frozen preregistration and safe host evidence. Keep the DSNs and private credentials file local; provide only the sanitized evidence needed for verification.
3. Commit the exact preregistration and its SHA-256 through a normal PR. No separate reviewer approval is required; the owner must preserve the exact frozen inputs and thresholds.
4. After the preregistration and accepted source identities are verified, run the measured ten-pair cohort directly on the same host with `run-t02-external.sh` and the same immutable image digest. The measured launcher uploads raw evidence and summaries to the T02 release and cleans up the PostgreSQL containers/volumes after the cohort attempt. It uses a private temporary Docker credential store (never the host's default Docker config), assigns each attempt a unique external run ID, checks the uploaded asset's reported byte size, downloads the asset back from GitHub, and verifies its SHA-256 before reporting publication success. The exit finalizer also packages and uploads partial or failed-run evidence (status, exit code, logs, traces, and checksums) whenever the release uploader has been initialized; it does not silently discard a failed attempt. If upload or read-back verification fails, the local archive is retained and the command exits nonzero. The preflight command remains preparation-only and does not upload a cohort bundle; automatic durable publication is part of the measured external run.
5. Apply D-0015/D-0016 only to the complete preregistered evidence. Until then, runtime selection remains **No Selection**.
