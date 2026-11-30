# Product Superiority Evaluation Research Plan

**Classification:** research artifact, not an executed benchmark  
**Status:** hypothesis and evaluation design only

## Question

Can Agent Native reduce total cost per accepted backend task for constrained, general, and advanced agents while preserving correctness, security, reliability, compatibility, and operational quality?

## Product boundary

Agent Native is an independent agent-first backend framework. It is not an autonomous-agent orchestration framework and is not implemented as a wrapper around existing backend frameworks.

## Baseline groups

### Primary backend-framework baselines

Use the candidate pool and source-backed comparison from Issue #3. Freeze a representative set of at least three ecosystems and exact versions before trials. Baselines must use idiomatic implementations and native framework capabilities.

### Adjacent capability baselines

- Temporal: durable workflow/job execution, retries, recovery, and workflow state only.
- LangGraph: agent orchestration, graph state, checkpointing, and human-in-the-loop behavior only.

Temporal and LangGraph are not scored as whole-product replacements for Agent Native. Include all required supporting services and operational resources in the relevant sub-capability comparison. Mark a scenario non-comparable if equivalent semantics cannot be implemented.

## Shared task and evaluator inputs

Reuse the existing E-007 task corpus, trace schema, and evaluator-isolation requirements where applicable. EVALUATION.md remains authoritative for cohort design, hidden-oracle custody, task fairness, metrics, and G0-G6. The E-002/T02 control-plane workload is a runtime-capacity workload and must not be presented as a substitute for end-to-end agent task evaluation.

## Primary metric

Total cost per accepted task includes all attempts and all relevant model, tool, human, compute, runtime, storage, database, network, deployment, and observability costs. Unknown telemetry stays unknown; it is never converted to zero. Failed and timed-out attempts remain in the cost numerator and are not counted as accepted tasks.

Security, authorization, tenant isolation, data integrity, and mandatory failure/recovery semantics are hard eligibility gates. A low cost score cannot offset a critical correctness or security failure.

## Preregistration required before execution

Freeze candidate versions, task/oracle hashes, model/provider settings, tool policies, machine image, resource limits, candidate order randomization, seeds, repetition count, failure taxonomy, confidence-interval method, and decision rule. Retain raw traces and every failed/ineligible attempt. Do not start a cohort from this research note.

## Evidence boundary

This plan records no benchmark execution, no runtime winner, no product superiority, and no production-readiness conclusion. Any future claim must be scoped to the tasks and environment measured and supported by reproducible raw evidence.
