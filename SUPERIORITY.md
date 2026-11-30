# Agent Native Product Superiority Evaluation

**Status:** evaluation contract proposal; no superiority claim has been demonstrated  
**Product boundary:** independent, agent-first backend framework  
**Primary metric:** total cost per accepted backend task

## 1. Product identity and falsifiable claim

Agent Native is an independent backend framework whose programming model, service representation, language/tooling, runtime, and operational semantics are designed around AI agents as the primary builders and operators. It is not an autonomous-agent orchestration framework, a wrapper around an existing backend framework, or a management layer for one.

The falsifiable product hypothesis is:

> For a preregistered set of backend engineering tasks, constrained, general, and advanced agents can produce and safely evolve an accepted production-grade service with lower total cost per accepted task using Agent Native than with representative established backend frameworks, without reducing correctness, security, reliability, compatibility, or operational quality.

This is a hypothesis, not a result. It must be rejected or narrowed if matched experiments do not support it.

## 2. Baseline taxonomy

Do not combine unlike products into one leaderboard.

### 2.1 Primary backend-framework baselines

Use the external backend-framework comparison in [Issue #3](https://github.com/mojtaba-arvin/agent-native/issues/3) as the primary baseline pool. Select a justified, maintainable subset that can implement the same tasks idiomatically. The initial minimum should cover at least three ecosystems; candidates may include:

- Django
- FastAPI
- Go net/http (standard-library baseline) and, where useful, a representative Go framework
- Rails, Laravel, NestJS, Spring Boot, or ASP.NET Core when the task and environment can be matched

The final subset, versions, dependency locks, and rationale must be frozen before agent trials. A framework must not be excluded because its result is inconvenient.

### 2.2 Adjacent capability baselines

Temporal and LangGraph are useful but are not direct substitutes for the whole Agent Native backend framework:

| Baseline | Comparable capability | Comparison boundary |
|---|---|---|
| Temporal | Durable workflow execution, retries, recovery, workflow state | Compare only the durable job/workflow subproblem, including the native persistence and operational services Temporal requires |
| LangGraph | Agent orchestration, graph state, checkpointing, human-in-the-loop control | Compare only the agent orchestration/state subproblem; do not score it as a complete backend service framework |

Use maintained, idiomatic versions and enable each baseline's native capabilities. Include required databases, workers, brokers, control services, and operational components in the resource and cost boundary. If the semantics cannot be matched, mark that scenario non-comparable rather than inventing a proxy score.

## 3. Shared workload

The primary workload must come from the repository's existing evaluation contracts rather than a new, parallel benchmark:

- [EVALUATION.md](EVALUATION.md) is authoritative for agent cohorts, task design, metrics, baseline fairness, reproducibility, and G0-G6.
- [Issue #2](https://github.com/mojtaba-arvin/agent-native/issues/2) and the E-007 ten-task corpus provide the end-to-end backend task subset and trace contract.
- [Issue #15](https://github.com/mojtaba-arvin/agent-native/issues/15) governs evaluator isolation, trace completeness, and cohort validity.
- The E-002 authenticated control-plane workload and T02 envelope are used for runtime capacity comparisons, not as a substitute for the broader agent-productivity corpus.

Use the same task statement, hidden acceptance oracle, environment, tool policy, model/provider revision, context limit, token/time budget, dependency versions, and setup/teardown for every candidate. Randomize candidate order and retain all attempts, including failures and timeouts. Keep hidden acceptance-oracle code outside the agent-visible workspace.

At minimum, the shared task set should exercise typed service/API changes, persistence and safe schema evolution, tenant isolation, idempotent event processing, deadlines/retries, durable recovery, capability security, regression repair, and safe change planning.

## 4. Primary metric and guardrails

### Primary metric

`total cost per accepted task` is the total measured cost of all attempts divided by the number of accepted tasks, with unsuccessful and timed-out attempts retained in the numerator and excluded from the accepted-task count.

The cost boundary must include, where applicable:

- model input/output tokens and actual inference charges;
- tool calls and external service charges;
- agent wall time and compute allocation;
- compilation, tests, retries, and repair loops;
- human interventions;
- runtime CPU, peak memory, storage, database, network, and worker resources;
- deployment, observability, and required supporting infrastructure.

If a cost field is unavailable, record it as unknown. Do not silently substitute zero or omit a cost incurred by only one candidate.

### Required secondary metrics

- accepted-task rate and failure classifications;
- time to first correct implementation;
- tokens, tool calls, repair loops, failed edits, and human interventions;
- regression rate after follow-up changes;
- p50/p95/p99 latency, throughput, CPU, peak memory, startup, and artifact size where applicable;
- security violations, data-integrity failures, recovery outcomes, compatibility, and observability completeness.

### Non-compensable quality gates

A candidate that violates security, tenant isolation, data integrity, or a mandatory failure/recovery contract is ineligible for a superiority claim. A lower average cost cannot compensate for a catastrophic correctness or security failure.

## 5. Experimental protocol

Before execution, freeze:

1. Candidate names, maintained versions, dependency lockfiles, and baseline implementation revisions.
2. Task corpus revision and hashes, hidden-oracle version, and evaluator custody.
3. Agent/model identifiers, settings, tool catalog/policy, context limits, and budgets.
4. Machine image, hardware, operating system, database/broker configuration, and resource limits.
5. Candidate order randomization, seeds, repetition count, failure taxonomy, and analysis code.
6. Primary metric, guardrails, confidence-interval method, and decision rule.

Use the constrained, general, and advanced agent cohorts defined in EVALUATION.md. Repeat randomized trials enough to estimate variance; report raw measurements, distributions, confidence intervals, missing telemetry, and all failed/ineligible trials. Do not pool results from different hardware, workload revisions, model revisions, or measurement boundaries.

For Temporal and LangGraph, compare only matched sub-capabilities and report their setup/operational cost separately. Do not claim whole-product superiority from a narrow durable-workflow or orchestration result.

## 6. Baseline adapter contract

Design adapters against one provider-neutral harness before implementing them. The adapter boundary must expose:

- `prepare(task, environment, pinned_config)`: create an isolated candidate workspace and provision only declared dependencies.
- `execute(task, agent_config, budget)`: run the same agent task and tool policy without changing the task statement or acceptance oracle.
- `collect_trace(run_id)`: return raw provider-neutral tool, token, retry, repair, intervention, timing, and failure events.
- `collect_resources(run_id)`: report candidate and supporting-service CPU, memory, storage, network, and lifecycle costs.
- `teardown(run_id)`: destroy the disposable environment and retain only declared evidence artifacts.

Every adapter must emit the same versioned trace/result schema and preserve source, image, model, task, oracle, and configuration digests. Missing telemetry remains unknown. The evaluator/oracle must be isolated from the agent-visible workspace; adapters must never copy hidden acceptance details into prompts, logs exposed to the agent, or tool outputs.

### Temporal adapter design

Use Temporal's native workflow/activity model, durable history, retry, timeout, and recovery semantics. Include the Temporal service, persistence, workers, task queues, and required operational dependencies in the cost/resource boundary. Do not reimplement durability outside Temporal merely to simplify the comparison.

### LangGraph adapter design

Use LangGraph's native graph/state/checkpointing and interrupt/human-in-the-loop capabilities where relevant. Include its checkpointer, persistence, model/tool integrations, and required supporting services. Do not score it as a complete backend service framework when the task measures backend service lifecycle.

Adapter implementation and execution remain gated on the fresh matched workload (#483), evaluator custody, and a separate preregistration. This document defines the adapter interface only; it does not dispatch a cohort or claim that either adapter exists.

## 7. Claim policy

- Before G0-G6: report hypotheses and feasibility observations only.
- After matched controlled experiments: make only workload- and envelope-specific claims supported by reproducible evidence.
- If Agent Native wins one scenario but not others, name that scenario and its limits.
- If evidence is incomplete, report no conclusion.
- Production readiness requires the full G0-G6 evidence; a green unit-test suite or a single benchmark is insufficient.

## 8. Explicit non-claims

This document does not claim that Agent Native is faster, cheaper, safer, more reliable, or more productive than any baseline. It does not select Rust or Go, alter T02/D-0015/D-0016, authorize model spending, or authorize production apply/deploy. It defines what evidence would be required to support a future, bounded product claim.
