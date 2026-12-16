# Issue #3 — external framework experiment protocol

**Status:** protocol/design checkpoint; no experimental run is claimed.  
**Tracking:** [Issue #3](https://github.com/mojtaba-arvin/agent-native/issues/3)  
**Source audit:** [framework baseline evidence](../../research/framework-baseline-evidence.md)

## 1. Experimental question

For equivalent backend tasks, how do established frameworks affect an agent's probability of producing a correct, secure, maintainable service and the total effort required to reach independently verified acceptance?

This is not a framework popularity or raw HTTP throughput contest. Existing frameworks are benchmark arms only. None may become an Agent Native implementation dependency or own Agent Native semantics.

## 2. Candidate arms

Required first experimental tranche (at least three distinct ecosystems):
- Django (Python, full-stack)
- FastAPI (Python, API-focused)
- Rails (Ruby, full-stack)
- NestJS (TypeScript/Node.js)
- ASP.NET Core (C#)

The source audit additionally covers Go `net/http`, Gin, Laravel and Spring Boot. Add them as later arms only when their environment and lockfile can be pinned with the same acceptance contract. Django and FastAPI share a language but are distinct framework arms; the tranche still includes Ruby, TypeScript and .NET ecosystems.

For Go, preserve two separate arms: standard-library `net/http` and Gin. For ASP.NET Core, select either Minimal APIs or controllers before preregistration. Never silently change style mid-cohort.

## 3. Matched task

Use one independently testable Catalog API task as the first tranche:
- create a project from a clean workspace using the documented framework workflow;
- implement create/read/update/list operations for a typed Catalog item;
- validate request and response contracts, including malformed and unknown fields;
- persist to PostgreSQL and provide a forward migration plus a safe compatibility note;
- enforce authenticated tenant-scoped access (caller-provided tenant IDs are not trusted);
- enqueue a durable idempotent background operation with explicit retry and duplicate-delivery behavior;
- expose structured errors, health/readiness, and useful diagnostics;
- add unit and real-PostgreSQL integration tests;
- provide a production-oriented container/deployment recipe and exact local run/test commands.

The same hidden acceptance suite, database version, seeded data, auth fixture, task statement, tool permissions, and resource limits apply to every arm. Framework-specific idiomatic code and the minimum necessary official ecosystem integrations are allowed and must be recorded. Do not handicap a candidate by forcing an unnatural abstraction or grant it unbounded extra packages.

## 4. Controlled agent protocol

- Use the same model build, sampling settings, system prompt policy, coding-agent version, context limit, tool definitions, per-trial wall/token/tool budgets and hardware class.
- Randomize arm order with a recorded seed; use paired task instances and separate clean workspaces.
- Run at least 10 independent trials per arm for a screening cohort. Use varied recorded sampling seeds; temperature-zero same-seed replays are debugging reproductions, not independent samples.
- Keep the agent-visible task statement and public docs access equivalent. Hidden acceptance tests, oracle identifiers, expected answers and test fixtures must not be mounted in the agent workspace.
- Preserve all eligible, failed, timed-out, invalid, and interrupted trials. Exclude only predeclared infrastructure-invalid runs, with raw reason evidence.
- No human intervention except a preregistered rescue rule. Any intervention is counted and the trial remains in the denominator.
- Record whether framework docs/CLI/MCP/editor integrations were used; do not attribute an integration's value to framework semantics.

## 5. Measurements

### Agent effort and delivery
Input/output tokens, provider cost (unknown when unpriced, never zero), wall time, tool calls, file reads/writes, dependency additions, generated artifact count/size, build/test invocations, failed edits, repair cycles, human interventions, acceptance outcome, security/data-integrity violations, and cost per accepted task.

### Runtime and operations
Startup time, image and resolved dependency size, p50/p95/p99 latency, throughput, CPU time, peak RSS, DB connections/queries, queue lag, retry/dead-letter counts, and behavior under process termination/restart and duplicate delivery.

### Evidence integrity
Every run records source SHA, manifest hash, task hash, agent/model/version/settings, random seed, OS/architecture, CPU/memory limits, container image digests, framework/runtime/dependency lock hashes, database image digest, command transcript, timestamps, raw agent trace, generated workspace archive hash, test output, runtime metrics, and failure classification.

Raw event records are append-only JSONL. A summary is derived from raw events and must be reproducible. Missing telemetry is `unknown`, not zero. Preserve the full generated artifact and lockfiles for every trial, including failures.

## 6. Acceptance and analysis

The independent evaluator checks identical observable semantics, tenant isolation, auth rejection, malformed input, migration from the prior schema, durable job behavior, idempotency/conflict behavior, crash/restart recovery, health/diagnostics, and tests. Framework-specific implementation is acceptable; weakening the contract is not.

Report per-arm counts and raw distributions before any composite. Primary outcome: independently accepted task rate and total cost per accepted task. Report paired uncertainty intervals and exact failure counts. Security, data integrity, migration safety, and durable-job correctness are hard gates; never average them away. Publish negative/counter-evidence and every excluded trial.

Do not infer a framework winner from one task or one model. Expand to schema evolution, authorization changes, failure diagnosis/repair and versioning before any broad claim.

## 7. Execution gate and current evidence

The repository currently has the E-007 runner for a narrow Agent Gateway task, not a generic code-writing runner that can safely execute the Catalog API task across external frameworks. E-007 traces are not Issue #3 framework evidence. The Issue #3 cohort therefore remains **not run** until:
1. a generic isolated workspace runner and independent hidden evaluator exist;
2. candidate images and all transitive dependencies are pinned by digest/lockfile;
3. a clean-room smoke build proves each arm uses the same contract;
4. the exact dispatch manifest and resource budgets are frozen;
5. the full raw trace/artifact retention path is tested.

Do not dispatch the existing Qwen3 E-007 workflow as a substitute. Do not enable apply or reuse its proposal-only acceptance semantics as a framework benchmark.

## 8. Decision boundary

Results may inform requirements and external benchmark baselines only. They do not select a framework for Agent Native's implementation, change D-0006, or turn Agent Native into a wrapper/framework manager.
