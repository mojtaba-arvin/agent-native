# E-002 runtime substrate comparison readiness audit

**Research issue:** #8  
**Audit date:** 2026-11-30  
**Classification:** source-backed readiness audit; no new performance run  
**Decision:** retain Go, Rust, WASI P2, and BEAM; select no runtime.

## Executive finding

The repository contains four executable transport probes, pinned toolchains, a shared HTTP black-box check, a randomized repeated-run harness, and historical raw benchmark artifacts. That is useful substrate feasibility evidence, but it is not yet a complete equivalent comparison of Agent Native's runtime semantics.

The existing ten-repetition cohorts measured the small in-memory `/health`, `/work`, and `/stream` surface. They did not measure the authenticated control-plane lifecycle, durable admission, or a common injected-failure workload. The 2026-11-17 reports explicitly classify the runs as shared GitHub-hosted diagnostics. No product runtime is selected.

This audit deliberately does not rerun or rewrite historical measurements. It also does not change preregistered thresholds or reinterpret a shared-host result as controlled-host evidence.

## Candidate inventory and current evidence

| Candidate | Implementation / pinned environment | Evidence present | Comparison limitation |
|---|---|---|---|
| Go | Go 1.23.12; standard-library `net/http` | HTTP probe, query validation, deadline handling, request-context cancellation path, streaming | No common client-disconnect/fault matrix or product-path adapter parity established here |
| Rust | Rust 1.100.0; Tokio + Hyper; committed Cargo lockfile | HTTP probe, bounded connection admission, header timeout, bounded connection lifetime, task-based server | No complete common disconnect/shutdown/fault matrix or product-path adapter parity established here |
| WASI P2 | `wstd` 0.6.8; Wasmtime 50.0.1; locked guest dependencies | Component builds and passes the historical shared HTTP checks | Listener and admission are host-owned; guest-level admission/cancellation equivalence is not established; Wasmtime CLI is a development/test host |
| BEAM | Elixir 1.20.5 / OTP 29.1.2; raw `:gen_tcp` | HTTP probe, BEAM process-per-connection, atomic active-connection counter | One request per connection; work continues through client disconnect; graceful draining is absent |

WASI Preview 3 is not a fifth measured arm. Its bindings/host maturity remain feasibility research and must not be silently substituted for the pinned Preview 2 candidate.

## Semantic comparison gates

The existing `experiments/e002/conformance.py` checks health, successful work, deadline response, malformed query variants, and the final concatenated streaming body. Those assertions do not establish all the semantics named in Issue #8.

| Contract dimension | Current evidence | Required before claiming four-way equivalence |
|---|---|---|
| HTTP status/body and malformed input | Historical shared black-box checks | Preserve and expand exact response/header assertions |
| Bounded admission and overload | Native implementations have different admission boundaries; WASI host owns admission | One explicit end-to-end admission policy, including queueing/rejection behavior and host accounting |
| Absolute deadlines | Simple `/work` deadline probe | Same deadline start point, propagation, expiry classification, and no budget renewal |
| Client disconnect cancellation | Go request context and Rust connection/task lifetime provide partial mechanisms; BEAM does not cancel sleeping work on disconnect; WASI behavior is not established | Deterministic disconnect-before-completion test, cancellation observation, bounded cleanup, and no post-cancel side effect for every arm |
| Streaming | Three body frames are checked after full-body collection | Verify ordered incremental delivery, flush/first-byte behavior, disconnect cancellation, and terminal framing |
| Graceful shutdown/draining | Not common across the four probes | Signal-driven stop-accepting, bounded drain, forced termination, and in-flight accounting |
| Failure behavior | No common fault-injection suite for the four transport arms | Same injected failures and expected classifications for all arms |
| Product lifecycle and durability | Separate E-002 control-plane/storage work exists; these transport probes do not implement it uniformly | Keep product workload and durable adapter conformance as separate prerequisites; do not mix toy HTTP results into product capacity claims |

A candidate that cannot implement a dimension with the same observable contract must be reported as non-equivalent for that dimension. A host-owned WASI facility is part of the measured deployment boundary, not free guest functionality.

## Historical performance evidence retained unchanged

The existing reports record two ten-repetition, four-candidate diagnostic cohorts:

- [2026-11-17 ten-run diagnostic](results/2026-11-17-ten-run-diagnostic.md), workflow [44087449181](https://github.com/mojtaba-arvin/agent-native/actions/runs/44087449181).
- [Second ten-run and artifact-size diagnostic](results/2026-11-17-second-ten-run-artifact-diagnostic.md), workflow [44124537511](https://github.com/mojtaba-arvin/agent-native/actions/runs/44124537511), raw artifact [14347795200](https://github.com/mojtaba-arvin/agent-native/actions/runs/44124537511/artifacts/14347795200).

Both used the pinned Go/Rust/WASI/BEAM toolchains, randomized candidate order, 5,000 measured requests per repetition, concurrency 32, and 250 warm-up requests. All four candidates completed their historical toy HTTP repetitions. These are shared-host diagnostics only. Their process-tree `/proc` CPU/RSS sampling is not cgroup-v2 accounting and can miss short-lived or reparented descendants.

The reports' raw artifacts and run summaries remain the canonical evidence. This audit makes no new throughput, latency, CPU, RSS, startup, artifact-size, or failure-tail claim.

## Reproducibility requirements for the next valid comparison

1. Bind every run to an immutable source SHA and the committed dependency lockfiles/toolchain versions.
2. Record host kernel, CPU model, effective CPU quota, memory limit, filesystem, runtime/host version, and candidate launch command.
3. Prove the same semantic contract before starting performance trials. A conformance failure makes that candidate/run ineligible; it is not a slow observation.
4. Use a fixed workload/request sequence and the same open-loop or rate-controlled arrival model for every candidate. Record offered, admitted, completed, rejected, and timed-out work separately.
5. Randomize candidate order with a recorded seed; retain every repetition, including failures, raw request-level records, and per-run summaries.
6. For controlled capacity claims, isolate the candidate and descendants in a dedicated cgroup v2; record `cpu.max`, `cpu.stat`, throttling, and memory peak. Keep the load generator outside the candidate cgroup.
7. Report p50/p95/p99/max, throughput, CPU, peak RSS, startup, artifact-size methodology, and failure-tail outcomes independently. Missing metrics remain `not measured`.
8. Keep transport-only probes, product control-plane workload, and durable storage adapter comparisons as distinct evidence tiers. Do not select a runtime from the toy HTTP matrix.

The existing randomized runner and historical outputs remain useful pipeline evidence, but the next performance run must wait until the compared contract is actually equivalent. Running another ten-repetition toy matrix would add little decision value and would not close the semantic gaps above.

## Decision and next gates

- **Runtime selection:** none.
- **Historical raw evidence:** preserved; no files under prior result directories are modified by this audit.
- **Go/Rust/WASI P2/BEAM:** retained as candidates, not ranked for the product runtime.
- **WASI P3:** feasibility-only; not part of the four-arm comparison.
- **Next implementation gate:** complete the common disconnect/cancellation, overload/admission, streaming, shutdown, and fault-injection contract across the four probes.
- **Next measurement gate:** rerun the randomized matrix only after that contract passes on the exact candidate revisions and the environment can provide the registered resource isolation.
- **Product-performance gate:** requires the separate product workload and durable adapter conformance to pass for each candidate; this audit does not claim either.

Issue #8 remains open. This audit is an evidence/readiness checkpoint, not acceptance or a runtime decision.
