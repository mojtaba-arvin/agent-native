# T02 controlled-host cohort preregistration template

> **Status: DRAFT TEMPLATE — NOT A PREREGISTRATION, NOT EXECUTABLE, AND NOT AUTHORIZATION TO RUN THE COHORT.**
>
> This file is preparatory work for #571. Do not replace placeholders with estimates. Do not freeze or dispatch until #483 and #514 are accepted and merged, both exact candidate source/image SHAs are known, and every host/database/generator field below has been independently verified.

## 1. Eligibility and immutable inputs

| Field | Required value |
|---|---|
| Preregistration ID | `T02-YYYYMMDD-<unique-id>` |
| Prepared by / timestamp (UTC) | `<operator>` / `<timestamp>` |
| Protocol version | `docs/T02_SLO_AND_RUNTIME.md` at commit `<sha>` |
| D-0015 / D-0016 | unchanged; current outcome remains No Selection |
| #483 acceptance PR / merge SHA | `<must be accepted and merged>` |
| #514 completion PR / merge SHA | `<must be complete and merged>` |
| Rust candidate source SHA | `<exact accepted SHA>` |
| Go candidate source SHA | `<exact accepted SHA>` |
| T02 runner image (Rust + Go binaries) immutable digest | `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:<digest>` |
| Image lock / SBOM / provenance digests | `<immutable release assets>` |
| Host preflight JSON SHA-256 | `<host-probe.json sha256>` |
| Host fingerprint SHA-256 | `<host-fingerprint.txt sha256>` |
| Benchmark token HMAC key SHA-256 | `<deterministic fixture key hash; key is benchmark-only>` |
| Fixture corpus SHA-256 | `<digest>` |
| Request schedule SHA-256 | `<digest>` |
| Storage configuration SHA-256 | `<digest>` |
| Bootstrap seed | `<required unsigned 64-bit integer; distinct from randomization_seed>` |
| D-0015 failure assertion set SHA-256 | `<digest of failure-assertions.json>` |
| Preregistration artifact SHA-256 | `<computed after finalization>` |

The same immutable T02 image digest contains both accepted candidate binaries and the runner; candidate source SHAs remain separately recorded and verified. No measured run may begin while any required field is unknown or mutable.

The bootstrap seed is a required integer in `[0, 2^64 - 1]`, distinct from the 128-bit hexadecimal `randomization_seed`. It is used only by the registered 10,000-resample paired bootstrap. The preregistration artifact must include both values before any candidate container starts; a missing seed cannot be supplied after measurement.

## 2. Controlled service host

Record observed values, not intended configuration.

| Field | Verified value / evidence |
|---|---|
| Provider / instance identifier | `<value>` |
| Physical/virtual CPU model | `<value>` |
| Architecture | `x86_64` |
| Kernel and distribution | `<exact versions>` |
| cgroup mode | `v2` (attach evidence) |
| CPU quota | `1 vCPU; cpu.max=<exact value>` |
| Memory limit | `1073741824 bytes; memory.max=<exact value>` |
| Swap limit | `memory.swap.max=0` (attach evidence) |
| Swap limit | `<exact memory.swap.max>` |
| CPU governor / frequency policy | `<observed value>` |
| Filesystem / mount options | `<observed values>` |
| Container/runtime version | `<exact version>` |
| Competing workloads / isolation proof | `<evidence>` |
| Clock synchronization / UTC offset | `<evidence>` |
| Host fingerprint artifact | `<immutable artifact reference + digest>` |

The service process and all descendants must remain in the measured service cgroup. The load generator and PostgreSQL must not be charged to that cgroup.

## 3. PostgreSQL dependency (separately measured)

Record both candidate database instances independently and prove equivalence.

| Field | Rust DB | Go DB |
|---|---|---|
| PostgreSQL exact version | `<value>` | `<value>` |
| CPU / memory allocation | `<value>` | `<value>` |
| Storage class / filesystem | `<value>` | `<value>` |
| Durability settings (fsync, synchronous_commit, WAL) | `<value>` | `<value>` |
| Connection/pool limits | `<value>` | `<value>` |
| PostgreSQL cgroup | `2 vCPU / 4 GiB; exact cpu.max and memory.max` | `2 vCPU / 4 GiB; exact cpu.max and memory.max` |
| Schema/migration SHA | `<digest>` | `<digest>` |
| Configuration SHA-256 | `<digest>` | `<digest>` |
| Resource and I/O evidence | `<artifact>` | `<artifact>` |

Any difference that can affect latency, durability, CPU, memory, or I/O invalidates the pair until corrected and re-verified.

## 4. Load-generator calibration

| Field | Verified value / evidence |
|---|---|
| Generator source SHA and version | `<exact pin>` |
| Runtime/toolchain | `<exact pin>` |
| Open-loop mode | `rate-controlled` (no closed-loop substitution) |
| Target arrival rate | `100 requests/second` |
| Concurrency | `32` |
| Late threshold | `one inter-arrival interval (10 ms at 100 RPS)` |
| Scheduler drop threshold | `250 ms` |
| Calibration envelope | `250 warm-up + 5,000 measured at 200 requests/second (2x target)` |
| Calibration duration and repetitions | `one complete 5,000-request run; repeat only if preregistered` |
| Calibration evidence | `loadgen cgroup cpu.stat, memory.peak, memory.events and latency percentiles` |
| Achieved offered/admitted/completed rates | `<raw measurements>` |
| Dropped, late, queued, and timed-out arrivals | `<raw counts>` |
| Late definition | `arrival lateness > one inter-arrival interval (10 ms at 100 RPS)` |
| Drop definition | `scheduler lateness > 250 ms or no available concurrency slot` |
| Coordinated-omission controls | `<evidence>` |
| Generator cgroup | `2 vCPU / 2 GiB; separate from candidate and PostgreSQL` |
| Generator saturation | `CPU utilization < 80%; throttled periods < 10%; memory peak < 80% of limit; zero OOM` |
| Generator CPU/memory saturation | `<cgroup cpu.stat, throttling, memory.peak and memory.events>` |
| Calibration artifact SHA-256 | `<digest>` |

Calibration must demonstrate that the generator can sustain the registered schedule without becoming the bottleneck. A nominal command or target rate is not calibration evidence.

## 5. Frozen workload and decision protocol

The following values are copied from the registered T02 contract and must not be tuned to candidate results.

| Parameter | Frozen value |
|---|---:|
| Candidate set | Rust/Tokio + Hyper; Go/net/http |
| Warm-up requests per repetition | 250 |
| Measured requests per repetition | 5,000 |
| Repetitions per candidate | 10 |
| Pairing | 10 matched Rust/Go pairs |
| Arrival model | rate-controlled open-loop |
| Target completed rate | 100 requests/second |
| Concurrency | 32 |
| Service CPU | 1 vCPU |
| Service memory | 1 GiB |
| p99 hard limit | 100 ms |
| CPU hard limit | 25 cgroup CPU-seconds / 5,000 completed requests |
| Memory hard limit | peak ≤ 1 GiB; zero OOM/OOM-kill events |
| Bootstrap | paired 95% CI; 10,000 resamples; preregistered seed |
| Weight sensitivity | all 256 combinations, each registered weight varied ±20%, renormalized |
| Minimum score margin | 5 points, only if both candidates pass every hard gate |

The request mix is fixed: 60% authorized reads, 20% validate/plan, 10% durable job admission, and 10% expected denial. Expected 4xx denials count as completed requests. Unexpected 5xx, timeouts, malformed responses, transport failures, authorization/integrity violations, duplicate effects, missing audit, or missing raw evidence stop the cohort.

## 6. Randomization and run ledger

Before execution, commit the exact seeded request sequence and candidate order for every pair. Do not regenerate or selectively omit failed runs.

| Pair | Seed | First candidate | Schedule SHA-256 | Fixture SHA-256 | Rust run ID | Go run ID | Status |
|---:|---|---|---|---|---|
| 1 | `<seed>` | `<Rust or Go>` | `<64-hex digest>` | `<64-hex digest>` | `<pending>` | `<pending>` | not run |
| 2 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 3 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 4 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 5 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 6 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 7 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 8 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 9 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |
| 10 | `<seed>` | `<Rust or Go>` | `<pending>` | `<pending>` | not run |

## 7. Required raw evidence per repetition

Retain immutable, content-addressed artifacts for:

- per-request trace with request ID, sequence, seed, operation, request/response digest, authorization and validation outcomes, execution outcome, HTTP status, latency, and audit commit timestamp;
- source SHA, image digest, config digest, fixture and schedule digests, database version/configuration, toolchain versions, run ID, host/kernel fingerprint;
- cgroup `cpu.stat`, `cpu.max`, throttling counters, `memory.peak`, `memory.events`;
- PostgreSQL CPU, memory, I/O, WAL/durability and connection metrics;
- offered, admitted, completed, expected-denial, rejected, late, dropped and timed-out request counts;
- every failed, invalid, interrupted, or stopped run with its failure classification.

Record artifact URI and SHA-256 in the immutable run ledger. A missing artifact invalidates the repetition; do not infer or reconstruct it from summary output.

## 8. Freeze and dispatch authorization checklist

Dispatch is forbidden until every item is checked with exact evidence.

- [ ] #483 accepted and merged; Rust Attempt 1 and Go Attempt 2 each 7/7 plus paired semantic/trace parity.
- [ ] #514 complete and merged; all ten children accepted, including #556, #565, and #566.
- [ ] #571 host, PostgreSQL, and load-generator acceptance evidence complete.
- [ ] Both candidate source SHAs and the unified immutable T02 image digest are final.
- [ ] All fixture, schedule, database-config, host, toolchain, and artifact digests are frozen.
- [ ] Candidate order and paired seeds are committed before first measured request.
- [ ] D-0015 and D-0016 are unchanged.
- [ ] Final preregistration is committed and its SHA-256 recorded before dispatch.

Until all checks are satisfied, this template remains a draft and the cohort remains **not dispatched**. No GitHub-hosted runner or shared host may be represented as the controlled decision host.
