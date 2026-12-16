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



## 11. Direct local execution on the owner-controlled Linux host (no runner, no checkout)

The controlled host is an execution boundary, not a repository workspace. No GitHub Actions runner (hosted or self-hosted) is installed, registered, or required on it. The host must not clone, checkout, pull, or create a Git worktree.

The reviewed launcher, host probe, and evidence publisher are packaged as a checksum-verified bundle by
`.github/workflows/t02-host-launcher.yml` into one deterministic bundle. The
workflow publishes the archive and its SHA-256 sidecar to a GitHub Release named
`t02-host-launcher-<reviewed-merge-commit-sha>`. This bundle contains only the
three required host-side files; it is not a repository source archive.

The host command is authorized only after PR #892 merges and the matching
launcher Release and SHA-256 sidecar are verified. Replace the placeholder with
the exact merge commit SHA associated with that Release:

```bash
(
  set -euo pipefail
  umask 077
  LAUNCHER_SHA="<reviewed-merge-commit-sha>"
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  base="https://github.com/mojtaba-arvin/agent-native/releases/download/t02-host-launcher-$LAUNCHER_SHA"
  archive="t02-host-preflight-$LAUNCHER_SHA.tar.gz"
  curl -fsSL "$base/$archive" -o "$work/$archive"
  curl -fsSL "$base/$archive.sha256" -o "$work/$archive.sha256"
  (cd "$work" && sha256sum -c "$archive.sha256")
  mkdir "$work/payload"
  tar -xzf "$work/$archive" -C "$work/payload"
  bash "$work/payload/run-t02-local-preflight.sh"
)
```

The command downloads only the exact launcher bundle, verifies its checksum
before extraction, runs it from a temporary directory, and removes that
directory on exit. The launcher uses paths relative to the extracted bundle,
validates the immutable T02 image lock and SBOM, checks host/cgroup/disk/port
prerequisites, isolates Docker credentials in a temporary Docker config, runs
the pinned host probe, creates the frozen preregistration, and publishes only
the public-safe allow-listed evidence. It does not dispatch the measured cohort.

The evidence repository and per-run GitHub Releases are public. The publisher
rejects unknown files and credential-like fields, verifies the uploaded asset
by authenticated read-back size and SHA-256, and reports the release URL and
preregistration digest only after verification. Never upload DSNs, PostgreSQL
credentials, Docker auth, private keys, or raw host fingerprint files.

The launcher prompts for GHCR credentials only if the anonymous pull fails.
It never uses the default Docker credential store: authentication is isolated
to a private temporary DOCKER_CONFIG and removed on exit. After successful
preflight publication, temporary evidence and launcher workspaces are removed.
Only protected PostgreSQL runtime state needed for the later measured cohort
remains outside the temporary workspace, with mode 0700/0600 permissions.
On publication failure the command exits nonzero, dispatches no cohort, and
prints the recovery-evidence and protected-state locations needed for a safe
retry.

The preliminary host inventory (2026-12-08; Linux amd64, cgroup v2, 8 logical
CPUs, 15.50 GiB RAM, Docker 24.0.5) is operator-reported context, not acceptance
evidence. The launcher independently verifies CPU, RAM, available memory,
Docker cgroup v2, free disk, required utilities, ports, PostgreSQL equivalence,
candidate cgroup limits, and generator calibration. No new paid host or managed
database is provisioned.

## 10. Next execution sequence

1. Merge PR #892 through the normal PR path after its launcher and repository CI checks pass.
2. Verify the generated `t02-host-launcher-<merge-sha>` Release, archive, and SHA-256 sidecar.
3. Run the single bundle-based command above on the owner-controlled Linux amd64 host. Do not register any runner and do not clone or checkout the repository.
4. Verify the published preflight Release, asset read-back receipt, preregistration SHA-256, exact image digest, and source SHA. Keep DSNs and private PostgreSQL credentials out of the public evidence.
5. Preserve the existing #484 gate: no measured cohort until the immutable preregistration, host acceptance, PostgreSQL equivalence, and external generator calibration are accepted.
6. Apply D-0015/D-0016 only to the complete preregistered evidence. Until then, runtime selection remains **No Selection**.
