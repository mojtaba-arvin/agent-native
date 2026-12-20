# Agent Native

**A new backend framework built for AI agents, not human programmers.**

Agent Native is intended to be the framework itself: its own programming model, language or syntax, runtime, service lifecycle, standard library, and distributed-systems semantics. It is not a wrapper around FastAPI, Django, Go frameworks, or any existing backend framework.

The central question is not how to make today's frameworks easier for agents to use. It is:

> If AI agents are the primary authors and operators of backend systems, what should a backend framework become when designed from first principles for them?

## Developer CLI

After installation, the `agent-native` command exposes eight subcommands:

```sh
agent-native check --service ./path/to/service.an
agent-native inspect --service ./path/to/service.an
agent-native run --service ./path/to/service.an --method GET --path /items/42 --dry-run
agent-native worker --service-id catalog --queue ./jobs.jsonl
agent-native audit --events ./audit.jsonl
agent-native diagnose --service ./path/to/service.an
agent-native schema --list
agent-native serve --services-root ./services --host 127.0.0.1 --port 8080
```

Data paths are explicit; the server service root defaults to `/opt/agent-native/services` and can be overridden with `--services-root`. The CLI does not discover production credentials or execute deployment/apply operations. In this M1 stage, `run` only resolves and reports a route in dry-run mode; it refuses execution until trusted handlers are registered. `worker` only inspects a supplied JSONL queue and never claims work. `audit` is read-only. `serve` is the production HTTP entrypoint: it composes the registered service manifests, trusted built-in handlers, capability-token authentication, bounded HTTP ingress, and the PostgreSQL resource/audit repository. It requires `AGENT_NATIVE_POSTGRES_DSN` and a 32-byte-or-longer `AGENT_NATIVE_TOKEN_SIGNING_KEY_HEX`; secrets are environment-only. Loopback binding is the default, and non-loopback binding requires the explicit `--allow-non-loopback` flag. Errors are emitted as machine-readable JSON on stderr with stable exit codes.

## Python package status

The supported import namespace is `agent_native`, installed from this repository with:

```sh
python -m pip install .
python -c "from agent_native import Parser, ServiceRuntime"
```

The package exposes the canonical service IR parser, default-deny security contracts, contract-driven runtime, PostgreSQL persistence adapter, and the operational server entrypoint. Its PostgreSQL runtime dependency is pinned to psycopg 3.2.12 with the binary extra. T18 validates the containerized PostgreSQL path; it does not select a winner among the Go, Rust, WASI, or BEAM runtime experiments.

Code under `experiments/` is research/demo material, not part of the installed package API. In particular, the E-009 `serve.py`, `kernel.py`, and `agent_gateway.py` entry points and E-010 sandbox-apply demo retain their historical experiment imports; do not import them as supported `agent_native` modules. Their migration or compatibility replacement is tracked separately from the stable package namespace.

## Product objective

Enable agents from weak to strong to build and operate reliable, secure, high-performance microservice systems while minimizing:
- agent reasoning and tool-call burden;
- generated code volume and ambiguity;
- debugging and repair loops;
- runtime, infrastructure, and operational cost;
- security and correctness failures;
- long-term change and maintenance cost.

## Design freedom

The project may create a purpose-built language, DSL, compiler, virtual machine, native runtime, service protocol, or a hybrid. No implementation language or existing framework is preselected.

## Current status

Active first-principles experiments E-001 through E-010, plus an E-011 inter-service research plan. The experiments are evidence instruments, not a preselected implementation stack.

- **E-001–E-004:** executable contract/IR prototypes, runtime-substrate baselines, task execution semantics, and a default-deny capability reference model.
- **E-005–E-006:** agent-facing inspect/propose/validate/plan interface and durable execution semantics, including idempotency, leases, fencing, and cancellation boundaries.
- **E-007:** real-agent evaluation infrastructure plus a corrected 2×2 proposal-surface factorial. Snapshot/delta representation is crossed with per-operation/upfront-full contract delivery; minimal-disclosure delta is a separate exploratory treatment. Gateway, local-agent adapter, independent trusted-base evaluator, A–E case manifests, and a fail-closed manual-only dispatch path are implemented. Deterministic CI passes. The new factorial has **not** been run against a real model. Historical Qwen3 trials include validation failures, contract-preservation drift, an accepted proposal without completed validation/plan, and an ineligible Second Light run; none establishes end-to-end task acceptance.
- **E-008:** transactional outbox/inbox reference model demonstrating at-least-once delivery with idempotent consumer processing; no arbitrary external API exactly-once guarantee.
- **E-009:** integrated framework-kernel vertical slice composing the service IR/parser, capability checks, tenant-scoped storage, bounded HTTP host, durable jobs, outbox/inbox delivery, audit, and Agent Gateway. The default Gateway supports inspect/propose/validate/plan and keeps apply disabled.
- **E-010:** isolated sandbox-apply demonstration using a private temporary SQLite store and an explicitly injected coordinator. It is not a production mutation or deployment path.
- **E-011:** [research plan](research/e011-interservice-communication-plan.md) for inter-service invocation and distributed failure semantics. It distinguishes service RPC, agent-tool protocols, agent-to-agent collaboration, event delivery, and orchestration layers. It is gated on E-007 real-agent acceptance and E-010 sandbox-apply review; no transport is selected.

Historical E-002 Go/Rust/WASI/BEAM probes remain diagnostic. The newer controlled T02 Rust/Go cohort is published, but D-0015 analysis is incomplete because the frozen evidence lacks startup duration, per-run registered failure-assertion counts, and a preregistered bootstrap seed. No runtime has been selected. No product language, syntax, runtime, service protocol, or persistence substrate has been selected. The next E-007 step is a manually dispatched, no-apply matched pilot using unchanged Qwen3 settings; branch pushes cannot start that model workflow.

### Project execution sequence and non-negotiable decisions (20 December 2026)

The project advances through evidence gates, not a calendar deadline or a presumed runtime winner. The canonical task state remains in GitHub Issues; this section records ordering and invariants, not a duplicate task-status board.

1. **Keep the accepted Rust/Go control-plane workload gate (#483) complete.** Rust Attempt 1 and Go Attempt 2 each passed all seven candidate-local gates. The final paired push-only semantic/trace run #47875636969 and artifact #16085027352 passed on the same registered source; both candidate manifests and traces were digest-verified, each candidate completed 5,000 requests / 5,006 trace records, and the comparator reported `semantic_equivalence=true` with `blocking_mismatch_count=0`. This is functional conformance evidence only: `capacity_score=null`, `performance_claim=false`, and `runtime_selection=No Selection`. Issue #483 is closed; do not reopen its exhausted task attempts or reinterpret this evidence as a capacity benchmark.
2. **Preserve one idempotency contract for Rust and Go.** The Protocol Owner selected the atomic callback design: reserve the tenant/operation/key in PostgreSQL and execute the handler callback inside the same transaction that commits the business effects, outbox (where applicable), stored result, and final audit. A replay returns the stored result without invoking the handler; a different request digest returns 409. A process-local lock or a check in a transaction that ends before handler execution is insufficient. Handler callbacks may perform only transaction-bound effects; non-transactional external side effects are outside this callback contract. The machine-readable source is [the v0.1 control-plane spec](experiments/e002/v01-rust-go-control-plane.json).
3. **Keep the v0.1 execution lifecycle/readiness gate (#514) complete.** All ten canonical children are closed and merged, including Rust/Go supervisors (#556/#565), authenticated cancellation/readiness, and equivalent health/readiness/lifecycle observability and redaction (#566). This satisfies the independent product-lifecycle prerequisite only; it is not a runtime score, vote, or performance result. Do not reopen completed slices or count design notes as missing implementation.
4. **Preserve the completed owner-controlled T02 host operation (#571).** The self-contained T02 image/runner (#719) is complete and merged. Issue [#571](https://github.com/mojtaba-arvin/agent-native/issues/571) is closed: the preflight and measured Releases were published with authenticated receipt/read-back verification. Attempt `20261219T190520Z-f1be6c850209` used source `c29572fc6e9588feed6fb6085d39a548a88e5938` and immutable image `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45`. Ten matched pairs and twenty measured runs were published. The complete candidate payloads are Rust 12,434,928 B and Go 14,801,200 B; provisional ecosystem scores are 3.0/5 each. These are evidence inputs, not a runtime decision. Do not rerun the installer or measured launcher for this cohort.
5. **Complete the D-0015 analysis under #484; do not dispatch another cohort.** [The published measured Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-measured-20261219T190520Z-f1be6c850209) is bound to the [preflight Release](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-20261219T184602Z-d13a328da517). The evidence audit found three omissions in the frozen protocol output: `startup_ms` from container start to readiness, per-run `failure_assertions_passed/total` for the complete registered D-0015 failure suite, and a preregistered `bootstrap_seed`. Candidate-level Gate 5/6 CI evidence is supplemental and cannot be copied into every measured run. [PR #1071](https://github.com/mojtaba-arvin/agent-native/pull/1071) is merged at main SHA `19515a6db89390a199e3aacd834f97eca620be5b` and implements the immutable-evidence adapter and fail-closed analyzer. Missing evidence is not converted to zero or filled post hoc; weighted scores, paired bootstrap, and weight sensitivity are not run while the required inputs are absent. D-0016 remains **No Selection**; no runtime is selected.
6. **Keep the supporting research tracks in their own evidence boundaries.**
   - #565/#566: Go supervisor implementation and equivalent Rust/Go observability/redaction are complete and merged through PRs #658/#690; all ten #514 lifecycle children are closed.
   - #476: scheduled acceptance remains unresolved. The latest recorded scheduled Agent Native CI run #49376125957 (2026-12-14, SHA `8395da5...`) ended in `startup_failure` with zero jobs; no later nightly-acceptance schedule event was present after #49008041600 (2026-12-12). The seven-night streak remains 0. Manual/PR/push runs are not substitutes for scheduled acceptance.
   - #58 remains the broader four-candidate durable-adapter/conformance research. #478 (WASI P2), #479 (BEAM), and #480 (shared trace conformance) remain separate from the v0.1 Rust/Go decision. #471 (WASI P3) stays blocked until the upstream host API is stable.
   - #13 (agent-facing protocol) and #15/#2 (agent evaluation corpus, trace and oracle) inform the Agent Native product claim; #3 remains an external-framework baseline, not an implementation foundation.
   - #290 and #61 remain separate zero-paid-spend local-model feasibility/evaluation work. They must not alter runtime benchmark evidence or authorize paid inference.
   - #572 tracks the final evidence-based cleanup of superseded migration branches and the managed Gateway skill-pin refresh. `main` is the verified default and integration branch. The former E-007 dependency on `research/reboot-core` has been migrated; its retirement remains subject to a separate exact-SHA Gateway GH-005 lifecycle preflight.
   - E-011 remains gated on accepted E-007 real-agent evidence and the E-010 sandbox-apply review.
7. **Preserve scope and claim discipline.** WASI/BEAM are outside v0.1 runtime selection; Attempt Budget stays at three; all six Gate 4 proofs remain mandatory; #483 forbids scoring; failed/ineligible runs remain visible; missing evidence is recorded as not measured, never a pass or zero. Production-readiness claims require EVALUATION.md G0–G6 evidence.

This sequence does not select Rust or Go, does not reduce the wider #58 contract, and does not authorize skipping a gate to meet a date.

## Canonical project contract

- `AGENTS.md` — agent execution and evidence rules.
- `VISION.md` — product mission and non-goals.
- `DESIGN_SPACE.md` — design dimensions and hypotheses.
- `EVALUATION.md` — benchmark protocol and decision gates.
- `DECISIONS.json` — machine-readable decision register.

All implementation work must satisfy these contracts. Research must converge into executable comparative experiments.


## Research report

See [REPORT.md](REPORT.md), [EVALUATION.md](EVALUATION.md), the RPI [research audit](research/research.md) and [execution plan](research/plan.md), plus the [peer-review checklist](research/peer-review-checklist.md). The [evidence index](research/evidence-index.md) links the E-002/E-007/E-009 artifacts; [design decisions](research/design-decisions.md) records key reversals and limitations. [E-009](experiments/e009/README.md) documents the integrated kernel and [IR contract](experiments/e009/ir-contract.md); [E-007](experiments/e007/README.md) documents the real-agent eval runner and failed Qwen3 cohort; [E-002](experiments/e002/decision-matrix.md) and its [CPU gate analysis](experiments/e002/cpu-gate-analysis.md) document the runtime diagnostic. The [future E-007 evaluation plan](research/e007-future-evaluation-plan.md) is proposed future work, not current evidence. The [17 November expanded-budget trace analysis](experiments/e007/results/2026-11-17-expanded-budget-proposal-accepted-timeout.md) records an earlier real-model partial proposal acceptance without validation/plan; the [18 November Second Light trace analysis](experiments/e007/results/2026-11-18-second-light-trace-analysis.md) records the subsequent ineligible retry. The [agent-interface pilot guide](experiments/pilot/README.md) documents the separate progressive-disclosure experiment.

Evidence and current decisions are indexed in [research/evidence-index.md](research/evidence-index.md) and [research/design-decisions.md](research/design-decisions.md). The second-pass E-002 payload results are [documented here](experiments/e002/results/2026-11-17-second-ten-run-artifact-diagnostic.md).


## Branch naming for contributors and agents

Create or reuse a real repository Issue before creating a task branch. New human-authored branches must use `<type>/issue-<number>-<lowercase-kebab-slug>` with one of `feat`, `fix`, `test`, `docs`, `refactor`, `perf`, `ci`, `build`, `chore`, `audit`, or `quality`. Example: `feat/issue-123-add-audio-ingestion`. Validate locally with `python3 scripts/validate_branch_name.py "$(git branch --show-current)"`. See [the canonical policy](docs/governance/branch-naming.md) and [legacy inventory](docs/governance/branch-naming-legacy-audit.md). The CI check runs at PR time; it does not prevent branch creation.

## Runtime and branch-lifecycle references

- [v0.1 runtime-selection completion gates](docs/V01_RUNTIME_COMPLETION.md) — shared lifecycle contract, remaining T02 prerequisites, and decision boundaries.
- [Branch hygiene and safe cleanup](docs/BRANCH_HYGIENE.md) — three-way integrate/complete/discard policy and exact-SHA Gateway safeguards.
