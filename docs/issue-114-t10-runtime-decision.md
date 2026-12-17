# Issue #114 — T10 runtime decision audit

**Audit date:** 30 November 2026  
**Task:** T10  
**Issue:** [#114 — Runtime decision record per the T02 rule](https://github.com/mojtaba-arvin/agent-native/issues/114)  
**Issue state:** closed as completed on 20 November 2026  
**Canonical decision:** [D-0016 in DECISIONS.json](../DECISIONS.json)  
**Canonical decision report:** [T10 runtime decision](T10_RUNTIME_DECISION.md)  
**Outcome:** **NO RUNTIME SELECTED**

This is an audit and traceability follow-up to the completed T10 decision, not a second decision, a reopening of #114, or a new benchmark. It preserves the original conclusion and records why the available observations cannot select a runtime.

## 1. Decision authority and scope

T02 / D-0015 is the controlling, preregistered rule. Its formal comparison is limited to **Rust/Tokio + Hyper** and **Go/net/http**, implementing the same authenticated Agent/tool-execution control-plane lifecycle and durable storage contract.

The registered product boundary includes authentication and trusted tenant resolution, contract validation, default-deny capability authorization, durable audit before response, and atomic job/outbox/audit/idempotency admission. The workload mix is 60% authorized reads, 20% validate/plan, 10% job admission, and 10% expected denials. Expected 4xx denials count as completed requests; security, data-integrity, unexpected 5xx, timeout, and failure-semantics violations do not pass.

The registered capacity hypothesis is one vCPU, one GiB service memory, 100 completed requests/second at concurrency 32, p99 no more than 100 ms, sustained CPU no more than 50% of one vCPU, and no more than 25 cgroup CPU-seconds per 5,000 completed requests. The comparison requires ten randomized, paired repetitions per candidate, 5,000 measured requests and 250 warm-up requests per repetition, open-loop rate control, identical PostgreSQL/storage semantics, controlled-host isolation, and all registered hard gates.

The registered weights are p99 25, throughput 20, peak service-cgroup memory 15, CPU 10, ecosystem/operability 10, failure semantics 10, startup 5, and deployable artifact size 5. A score is forbidden when any required comparable evidence or hard gate is missing. If both candidates pass, selection additionally requires at least a five-point score margin, a paired 95% bootstrap interval excluding zero (10,000 resamples), and no rank reversal under ±20% weight sensitivity.

This audit does not change T02's thresholds, weights, candidate boundary, workload, or decision procedure.

## 2. Evidence provenance and measurement boundary

The T09 cohort is pinned to source revision `acfd8d0f775d46b4f0dea39ade423e445efc8fd5`, workflow [44741277036](https://github.com/mojtaba-arvin/agent-native/actions/runs/44741277036), and retained artifact [14630464028](https://github.com/mojtaba-arvin/agent-native/actions/runs/44741277036/artifacts/14630464028).

The retained [T09 evidence record](../experiments/e002/T09-evidence.md) documents the probe protocol and its limitations.

It contains four candidates × ten randomized repetitions, 5,000 measured requests per repetition (200,000 total), concurrency 32, and 250 warm-up requests. The measured operation was only in-memory `GET /work?ms=0`, accepted when it returned HTTP 200 and exact body `completed:0`. The generator was closed-loop, with keep-alive disabled. Each candidate ran in a one-vCPU cgroup with a **2 GiB** memory ceiling; the load generator was outside that cgroup on a separate pinned CPU. Candidate CPU was measured using cgroup-v2 `cpu.stat`.

The runner was an ephemeral shared GitHub-hosted Ubuntu 26.04.1 x86_64 VM. Cgroup isolation between candidate and generator is evidenced, but exclusive physical-host tenancy and freedom from hypervisor or neighboring workload noise are not established. Therefore this is reproducible diagnostic evidence for the narrow probe, not controlled-host capacity evidence.

All 40 repetitions passed that narrow HTTP functional check. This does not imply product-contract conformance or any T02 hard-gate pass.

## 3. Observed diagnostic trade-offs

The following are recorded T09 means ± sample standard deviation; peak cgroup memory is the median. They are descriptive only for the endpoint and environment above.

| Candidate | Throughput mean ± SD (req/s) | p99 mean ± SD (ms) | CPU mean ± SD (s / 5,000) | Peak cgroup memory median (MiB) | Probe functional runs |
|---|---:|---:|---:|---:|---:|
| Go/net-http | 10,514.85 ± 367.04 | 4.575 ± 0.330 | 0.2935 ± 0.0095 | 7.24 | 10/10 |
| Rust/Tokio + Hyper | 10,371.60 ± 376.13 | 4.609 ± 0.197 | 0.2628 ± 0.0054 | 4.15 | 10/10 |
| WASI P2 / Wasmtime | 6,428.70 ± 115.64 | 7.672 ± 0.260 | 0.7744 ± 0.0122 | 21.50 | 10/10 |
| Elixir/BEAM | 9,795.92 ± 429.49 | 5.014 ± 0.237 | 0.4874 ± 0.0165 | 46.83 | 10/10 |

Within this diagnostic probe, Go recorded the highest mean and median throughput and marginally lower mean p99 than Rust. Rust recorded lower measured CPU and peak cgroup memory than Go, while its throughput was slightly lower and p99 close. WASI P2 and BEAM completed their ten probe repetitions, with lower throughput and higher measured CPU/memory than the Rust/Go runs in this probe.

These are not product-level rankings. The probe's throughput exceeding 100 req/s, p99 below 100 ms, and small observed CPU/memory values cannot be treated as passing T02: the request path, offered-load model, memory ceiling, and host boundary differ from the preregistered comparison.

## 4. Eligibility audit

| T02 requirement | Evidence available from T09 | Decision-grade assessment |
|---|---|---|
| Authenticated control-plane request mix and shared lifecycle | In-memory GET only | Not measured |
| Authentication, tenant resolution, contract validation, default-deny authorization | Not exercised | Not measured |
| Durable audit, PostgreSQL and atomic job/outbox/idempotency | No storage or durable side effects | Not measured |
| Registered 60/20/10/10 request mix and expected denials | Not present | Not measured |
| Rate-controlled open-loop 100 completed req/s | Closed-loop concurrency 32 | Not measured |
| One-vCPU / one-GiB service envelope | One vCPU; 2 GiB memory ceiling | Incomplete |
| Shared black-box, security/integrity and failure-semantics hard gates | Only narrow HTTP status/body check | Not measured |
| Controlled-host capacity evidence | Shared hosted VM; exclusive tenancy not established | Not established |
| Complete comparable score inputs and statistical decision | No complete product cohort, paired bootstrap or weight-sensitivity analysis | Not measured |

Missing evidence remains **not measured**, never zero and never a pass. No T02 weighted score is calculated.

## 5. Architecture trade-offs and unresolved questions

- **Rust/Tokio + Hyper and Go/net/http** remain the only formal T02 runtime candidates. T09 gives narrow observations about HTTP probe throughput, latency, CPU, and cgroup memory, but it does not resolve product-path performance, correctness, persistence cost, operational burden, or failure behavior.
- **WASI Preview 2 / Wasmtime** and **Elixir/BEAM** are exploratory T09 candidates, not members of the formal T02 Rust-versus-Go decision pair. Their probe results do not authorize promoting them into that decision rule or excluding them from future architectural research.
- The runtime choice is distinct from the open decisions about implementation language, service syntax/representation, execution substrate, and production concurrency/failure semantics (including D-0003, D-0005, D-0007, D-0008, and D-0009). D-0016 does not settle those decisions.
- The project still needs comparable product-path implementations, shared PostgreSQL durability, the registered positive/negative/fault-injection suite, open-loop measurement at the registered envelope, controlled-host isolation, comparable startup and complete deployable artifacts, and evidence-backed ecosystem/operability scoring.
- T09's 2-GiB ceiling and closed-loop request model cannot be retroactively normalized into the one-GiB open-loop T02 cohort. The raw traces remain diagnostic and must not be rewritten, rescored, or represented as a product benchmark.

The architecture-level trade-offs above are hypotheses and scope distinctions, not findings that one architecture is generally superior.

## 6. Decision and reopening criteria

**Decision remains: no v0.1 runtime selected.** This is an evidence-based deferral, not selection of a "none" runtime and not rejection of Rust, Go, WASI, or BEAM as architectures.

Reopen selection only with a new, preregistered, comparable Rust/Go cohort that satisfies the T02 product contract, identical storage and measurement boundaries, all functional/security/integrity/failure hard gates, the one-vCPU/one-GiB resource envelope, controlled-host open-loop protocol, ten paired repetitions, complete score inputs, paired bootstrap analysis, and weight-sensitivity analysis. Preserve source SHA, toolchains, fixtures, random seeds, raw request traces, per-run summaries, cgroup metrics, and database metrics.

Until then, retain D-0016's `no_selection` outcome and leave the runtime substrate unselected.

## 7. Existing work and branch reconciliation

The original T10 implementation is already merged by [PR #159](https://github.com/mojtaba-arvin/agent-native/pull/159), which closed Issue #114. PR #156 supplied the acceptance gate and PR #158 corrected its metadata contract. At the audit date, the canonical report and machine-readable D-0016 were on `research/reboot-core`; PR #934 subsequently preserved that history on the current default branch `main`.

The still-existing branch `task/T10-runtime-decision` points to `f25d948ba9c1627c90ff27061747ea03ed282390`. Compared with `research/reboot-core` at `8b106a402d454140b45ad1d021307f26c1c84a94` (30 November 2026), it is four commits ahead and 234 behind. Its unique additions are a T09 result report at `experiments/e002/results/2026-11-20-t09-runtime-decision.md` and a short follow-up in `experiments/e002/decision-matrix.md`. The result report duplicates the canonical T10 report's measurements and conclusion. Its matrix note links to the result-report path, which is absent from the current base branch. Merging this stale branch wholesale would introduce substantial unrelated history and a duplicate decision report.

The audit report links the frozen [E-002 decision matrix](../experiments/e002/decision-matrix.md), the [canonical T10 runtime decision](T10_RUNTIME_DECISION.md), the [retained T09 evidence](../experiments/e002/T09-evidence.md), and the exact workflow and raw artifact above. The matrix itself remains byte-for-byte pinned by its historical preregistration. The old branch is left untouched; no evidence or branch history is rewritten or deleted.

## 8. Validation and limitations

- Issue #114 is confirmed closed as completed; no duplicate Issue was created and no closed Issue was reopened.
- PR #159 is confirmed merged into `research/reboot-core` at merge commit `2f64728d53fe0d51f0cfaf8444f267d9f308d40a`.
- PR #159's exact head `d0a2ec5e409bbe554d1f7618e4e50e8e97809a16` has recorded successful `gate`, `acceptance`, and Layer 0 fast checks. The extended Layer 1/performance lanes were skipped for that head; no benchmark or extended validation is claimed by those skipped jobs.
- The current `research/reboot-core` ruleset requires PR review flow, resolved review threads, and status contexts `gate` and `acceptance`; bypass is disabled. Branch protection API inspection was denied to this connection, so no additional protection claims are made.
- No new benchmark was run and no raw observation was modified. The new audit document and matrix cross-reference are documentation-only; exact-head CI on their PR is the remaining merge gate.

**Audit disposition:** existing no-selection decision upheld; no runtime winner; stale branch not merged; raw evidence retained.


## Current branch note — 2026-12-17

The current default/integration branch is `main`. GitHub compare reports the former `research/reboot-core` ref 114 commits behind and zero ahead; all of its history is reachable from `main`. The branch name in the historical audit sections above describes the base used when the audit was written, not the current integration target.
