# T02 Controlled-Host External Acceptance Plan

Status: **PREPARATION ONLY — NOT HOST ACCEPTANCE, NOT A FROZEN PREREGISTRATION, AND NOT AUTHORIZATION TO DISPATCH THE COHORT.**

Tracking: [#571](https://github.com/mojtaba-arvin/agent-native/issues/571), parent [#484](https://github.com/mojtaba-arvin/agent-native/issues/484), image/launcher child [#719](https://github.com/mojtaba-arvin/agent-native/issues/719).

## 1. Experiment identity and current prerequisites

- Repository: `mojtaba-arvin/agent-native`
- Experiment: T02 Rust-versus-Go authenticated product control-plane workload
- Active development branch: `research/reboot-core`
- Host acceptance owner: repository maintainer / designated host operator
- #483: accepted. The issue records paired equivalence acceptance on integration source SHA `1c6d3734eebed800ce95b023a512923ba6281e2e`; its Gate 5/6/7 and paired evidence must still be bound to the exact candidate artifacts used by the final preregistration.
- #514: complete; all ten canonical children merged. The parent records final lifecycle acceptance at `680d03b4b7a02443a86ef689f839278de2e7c17a`.
- D-0015 and D-0016 remain unchanged. D-0016 remains **No Selection** until #484 completes.
- T02 candidate set is only Rust/Tokio + Hyper and Go/net/http. Do not substitute T16, the legacy E-002 toy HTTP matrix, WASI, or BEAM.

The accepted workload/source identity does not yet establish published candidate image digests. #719 must produce and validate the dedicated T02 image before immutable candidate image references can be frozen.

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
- Required host tools and minimum versions remain to be fixed by #719's final launcher/runner contract. Do not assume that T16 host prerequisites apply.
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

## 6. Immutable image and launcher contract (#719)

Required deliverable:

- Dedicated digest-pinned Linux amd64 T02 image containing the accepted Rust and Go candidates, a non-Python Go open-loop generator, trusted T02 fixtures, migrations, runner, and all runtime dependencies.
- All dependency installation occurs during image build. Runtime package installation, source checkout, compilation, and secondary image pulls are forbidden.
- CI executes the exact final image and the real experiment path before publication.
- Lock metadata records full source SHA, image digest, base-image digests, platform, workflow run, SBOM and provenance/attestation.
- Commit-pinned one-command launcher validates an immutable digest, securely handles any registry/evidence credentials, preserves exit status, and cleans up credentials.
- Mocked-Docker tests cover exact digest propagation, omitted/mutable digest rejection before side effects, empty token/no TTY, login/pull/run failures, logout/cleanup, and absence of secrets in arguments/logs.

No T02 image digest, successful image-publish run, reviewed launcher commit, or external-host command is currently available. Do not generate a user launch command until these are verified.

## 7. Preregistration and evidence

The existing `experiments/e002/t02/PREREGISTRATION_TEMPLATE.md` is a draft template only. It must remain non-executable until all fields are observed and frozen.

Before first measured run, commit an immutable preregistration containing exact source/image pins, toolchain and lockfile hashes, fixture/schedule/storage configuration hashes, host fingerprint, PostgreSQL equivalence evidence, generator calibration, bootstrap seed, randomized paired candidate order, exact commands, warm-up/repetition counts, thresholds, stop rules and D-0015 decision rule.

Every repetition must retain raw per-request traces, cgroup CPU/memory/OOM evidence, PostgreSQL resource evidence, generator offered/admitted/completed/drop/late data, command and exit status, logs, exact source/image/host/config identity, run ledger, manifest and SHA-256 checksums. Retain failed, invalid, interrupted and stopped runs. Upload the complete bundle to the approved versioned GitHub Release asset and independently verify the uploaded asset and checksums.

Evidence must exclude tokens, authorization headers, private DSNs, signed URLs, and unrelated personal data.

## 8. Current status and gates

| Work item | Status |
|---|---|
| #483 Rust/Go workload and paired equivalence | Accepted |
| #514 lifecycle readiness | Complete |
| Draft preregistration template | Merged; draft only |
| Dedicated controlled Linux host | Not provisioned / not verified |
| Equivalent separately measured PostgreSQL instances | Not provisioned / not verified |
| T02 Go open-loop generator and calibration | Not yet accepted; tracked under #719 |
| Dedicated T02 image, final-image CI execution and launcher | Open under #719 |
| Immutable preregistration | Not frozen |
| External-host execution and durable evidence | Not run |
| T02 cohort dispatch | Forbidden until every prerequisite above is accepted |

## 9. Dispatch prohibition

Do not dispatch the ten-run cohort until #483 and #514 remain accepted on the exact candidate source identities; #719 has produced and validated the exact T02 image and launcher; the dedicated host and both equivalent PostgreSQL instances are independently verified; generator calibration passes; and the immutable preregistration is committed and hashed. Do not change thresholds, weights, candidate set, or decision rule to obtain a pass.

## 10. Next execution sequence

1. Complete #719's deterministic schedule contract, Go open-loop generator, T02 runner, final image, exact-image CI and launcher tests.
2. Select and authorize a dedicated Linux host and two separately measured PostgreSQL instances; provision only after the provider and spend ceiling are approved.
3. Run and retain generator calibration on that host.
4. Bind exact accepted source and published image digests, fixture/schedule/config hashes and observed host/database facts into the immutable preregistration.
5. Independently review all dispatch gates before any T02 measured cohort is started.
