# T09 controlled-cgroup matrix — 2026-12-02

**Result: PASS — 40/40 candidate runs; 200,000/200,000 raw requests validated.**

- Workflow run: https://github.com/mojtaba-arvin/agent-native/actions/runs/46967105218
- Workflow job: Layer 1 · native, container, and database validation — success
- Matrix source SHA: `6b708d9b910bc2d6aa6c2fd7a55640b67a10ea1f`
- Artifact: https://github.com/mojtaba-arvin/agent-native/actions/runs/46967105218/artifacts/15653631923
- Artifact ID: `15653631923`
- ZIP size: 1,554,602 bytes
- ZIP SHA-256: `8b69149cd098cfc3cd2abf530c116634aba1fa75ad261ba476b8bf6f2b5b588c`

## Registered protocol and integrity checks

- Four candidates: Go/net-http, Rust/Tokio+Hyper, WASI P2/Wasmtime, Elixir/OTP BEAM.
- 10 randomized repetitions per candidate; 40 candidate runs total.
- 5,000 measured requests per run; concurrency 32; 250 warm-up requests.
- Seed: `20261120`; candidate order randomized independently per repetition.
- Candidate cgroup: one CPU (`cpu.max=100000 100000`), one pinned CPU, 2 GiB memory.
- Go load generator pinned to a different host CPU, outside candidate cgroup.
- All candidates ran the same in-memory `GET /work?ms=0` workload.
- Artifact inspection confirmed `all_functional_runs_passed=true`, exactly 40 runs, 10 successful repetitions for each candidate, and 5,000 raw request observations per run.
- All 200,000 raw observations had HTTP 200, exact body `completed:0`, and no transport errors or failed expectations.
- Host/toolchain metadata, per-run summaries, cgroup CPU/RSS counters, raw JSONL traces, aggregate JSON, and report are retained in the artifact.

## Descriptive results

Host: Intel Xeon 6975P-C; Ubuntu 26.04.1; kernel `7.0.0-1018-aws`; Docker 29.4.2; cgroup v2. Candidate CPU 0; load-generator CPU 1.

| Candidate | Throughput req/s (mean ± SD) | p99 ms (mean ± SD) | CPU seconds / 5k (mean ± SD) | Peak cgroup memory MiB (median) |
|---|---:|---:|---:|---:|
| Go/net-http | 21,403.48 ± 242.63 | 2.259 ± 0.082 | 0.1313 ± 0.0018 | 7.83 |
| Rust/Tokio+Hyper | 15,960.18 ± 234.24 | 3.444 ± 0.154 | 0.1341 ± 0.0019 | 4.15 |
| WASI P2/Wasmtime | 16,437.94 ± 381.37 | 3.095 ± 0.330 | 0.3024 ± 0.0073 | 21.50 |
| Elixir/OTP BEAM | 22,396.16 ± 196.62 | 2.258 ± 0.052 | 0.2064 ± 0.0014 | 46.87 |

## Evidence boundary and interpretation

Each candidate was placed in its own one-vCPU/two-GiB cgroup-v2 container. The runner is an ephemeral GitHub-hosted VM. Exclusive physical-host tenancy is not established, so this is not dedicated bare-metal evidence or production-capacity certification.

A prior successful run on source SHA `e9890632b62bc92e3202c1381d633931406101b8` used an AMD EPYC 9V45 host and produced materially different throughput (roughly 5.8k–9.2k req/s). This second run used an Intel Xeon 6975P-C host and produced roughly 16.0k–22.4k req/s. These are separate host samples and must not be pooled or treated as a stable ranking. The variance is direct evidence that shared-host noise materially affects absolute measurements.

The workload is the in-memory HTTP probe. It does not exercise authentication, authorization, durable audit, PostgreSQL, outbox/idempotency, or the product control-plane request mix. No runtime winner is selected. These results do not establish framework/runtime superiority or production SLOs.

The matrix closes only the registered T09 execution requirement for this probe. Fault-injection coverage beyond the lifecycle/conformance tests, dedicated-host repetition, and the independent oracle/evaluator gates for #2/#3/#7 remain separate work.
