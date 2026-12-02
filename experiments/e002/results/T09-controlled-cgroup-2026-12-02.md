# T09 controlled-cgroup matrix — 2026-12-02

**Result: PASS — 40/40 candidate runs**

- Workflow run: https://github.com/mojtaba-arvin/agent-native/actions/runs/46965243604
- Workflow job: Layer 1 · native, container, and database validation — success
- Matrix source SHA: `e9890632b62bc92e3202c1381d633931406101b8`
- Artifact: https://github.com/mojtaba-arvin/agent-native/actions/runs/46965243604/artifacts/15653175866
- Artifact ID: `15653175866`
- Downloaded ZIP size: 1,628,035 bytes
- ZIP SHA-256: `b373595bc91385af484d663852e841cde5e0b2cf35af3d3e29979e7575816af7`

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
- Host and toolchain metadata, per-run summaries, cgroup CPU/RSS counters, raw JSONL traces, aggregate JSON, and report are retained in the artifact.

## Descriptive results

| Candidate | Throughput req/s (mean ± SD) | p99 ms (mean ± SD) | CPU seconds / 5k (mean ± SD) | Peak cgroup memory MiB (median) |
|---|---:|---:|---:|---:|
| Go/net-http | 9,137.04 ± 517.72 | 5.616 ± 0.387 | 0.3485 ± 0.0214 | 7.71 |
| Rust/Tokio+Hyper | 9,162.22 ± 709.76 | 5.865 ± 1.031 | 0.3214 ± 0.0258 | 4.16 |
| WASI P2/Wasmtime | 5,791.82 ± 330.46 | 9.207 ± 0.663 | 0.8628 ± 0.0516 | 21.51 |
| Elixir/OTP BEAM | 8,617.14 ± 429.94 | 6.137 ± 0.778 | 0.5602 ± 0.0309 | 46.90 |

## Evidence boundary

This is a successful controlled-cgroup diagnostic for the registered in-memory HTTP probe. It is not a dedicated bare-metal benchmark: the runner is an ephemeral GitHub-hosted VM and exclusive physical-host tenancy is not established. The workload does not exercise authentication, authorization, durable audit, PostgreSQL, outbox/idempotency, or the product control-plane request mix.

**No runtime winner is selected.** These figures must not be used as a production SLO, general framework/runtime superiority claim, or substitute for matched agent-authored task cohorts. The controlled matrix closes only the T09 execution requirement for this probe; BEAM graceful-drain and client-cancellation acceptance, plus #15's independent oracle/evaluator gates for #2/#3/#7, remain separate requirements.
