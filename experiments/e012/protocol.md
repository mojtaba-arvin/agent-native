# E-012 matched framework comparison protocol

**Protocol status:** proposed and preregistered before framework runs. Changes after the first run require a versioned amendment; preserve the original protocol and all prior raw outputs.

## Research questions

1. What capabilities are integrated, official add-ons, or delegated to external packages/services?
2. Can an agent create, validate, secure, evolve, debug, test, and package the same service in each ecosystem?
3. Which failures arise from the framework, selected integration, agent workflow, or experiment infrastructure?
4. What is the total effort/cost per independently accepted task?

## Matched service task

Build the same small multi-tenant work-item API in each candidate:
- `POST /v1/items`: validated create request; deterministic 201/400/401/403/409 responses.
- `GET /v1/items/{id}`: tenant-scoped read; stable 404 for absent or cross-tenant records.
- `POST /v1/items/{id}/rebuild`: authorized idempotent job admission; no synchronous side effect.
- typed request/response contract and generated/discoverable API schema where supported;
- relational model with a unique idempotency key and explicit migration;
- authenticated principal and tenant scope supplied by a trusted test adapter, never accepted from client-controlled headers;
- durable job/outbox semantics only when every candidate uses the same backing database and equivalent transaction boundaries;
- structured diagnostics, automated positive/negative tests, and a production-oriented container/deployment manifest;
- follow-up change: add an optional field and migration without breaking the existing API contract.

Do not silently substitute in-memory persistence, an in-process background callback, or a mock authorization check for durable/security requirements. If a candidate cannot satisfy a requirement within the fixed budget, record the failure and partial artifact rather than relaxing the task.

## Candidate arms

Initial tranche: Django, FastAPI, Rails, NestJS, ASP.NET Core. Secondary source-only arms: Go `net/http`, chi, Laravel, Spring Boot. Promote a secondary candidate to experimental status only after its complete version/runtime/dependency lock is committed.

Each arm must include:
- framework and runtime version pins;
- dependency lockfile and immutable container base image digest;
- documented generator/scaffold command;
- source tree and exact build/test/run commands;
- database engine/version and migration state;
- auth/test-identity adapter with identical trust boundary;
- queue adapter or explicitly classified unsupported capability;
- deployment artifact and container configuration;
- raw setup/build/test logs.

## Agent trial controls (not yet executed)

A future real-agent cohort must reuse the isolated E-007 evaluator only after independent verification of oracle custody and disposable execution isolation. Keep hidden acceptance assertions outside the agent-visible workspace. Freeze before dispatch:
- exact model/provider revision, decoding settings, context and output limits;
- agent system/task prompt and tool catalog/policy;
- candidate source templates and framework CLI versions;
- machine image/container digests, CPU/memory limits, database and queue versions;
- per-task token, tool-call, wall-time and repair budgets;
- randomized candidate order and recorded seed;
- repetition count and analysis plan.

Use the same agent capability tier and same information budget in every arm. No candidate-specific hints or undocumented manual fixes. Any human intervention is recorded and counts against the arm.

## Measurements

Preserve per-trial raw events and aggregate:
- task accepted / rejected / incomplete / infrastructure-invalid;
- prompt/completion tokens and provider-reported cost (unknown stays unknown);
- tool calls by category, command failures, edits, retries and repair loops;
- wall time, active execution time, human interventions;
- generated source/config/test/deployment artifact sizes;
- build, migration, test, security, and runtime outcomes;
- defects by severity and failure class;
- total cost per accepted task, only when cost telemetry is complete.

Report raw distributions, medians, spread and confidence intervals. Never replace missing telemetry with zero. Same-seed deterministic replays are debugging evidence, not independent samples.

## Black-box acceptance gates

- Positive create/read/update contract behavior.
- Malformed, missing, oversized and unknown fields rejected consistently.
- Authentication, tenant isolation, and authorization negative cases.
- Idempotent duplicate request accepted once; conflicting same-key payload rejected.
- Database migration from empty schema and from previous schema.
- Worker/job admission and recovery semantics at the stated durability tier.
- No unauthorized mutation on denied requests.
- Follow-up schema/API change preserves backward compatibility.
- Clean checkout build/test and reproducible container startup.

An arm that fails a hard security, tenant-isolation, data-integrity or migration gate cannot be rescued by a lower token count or faster build.

## Failure taxonomy

Use one primary class and optional secondary labels:
- `agent_reasoning`: wrong design or incorrect tool selection;
- `framework_semantics`: misunderstood/unsupported framework behavior;
- `integration_gap`: missing ORM, queue, auth, schema or telemetry package;
- `configuration`: invalid configuration, environment or scaffold;
- `dependency`: resolver, lockfile, compatibility or supply-chain issue;
- `build_test`: compile/build/test failure;
- `security_correctness`: auth, tenant, validation, integrity or unauthorized effect;
- `migration_data`: schema/data migration failure;
- `deployment_runtime`: image/startup/health/shutdown failure;
- `resource_budget`: preregistered token/time/tool/resource budget exhausted;
- `infrastructure_invalid`: runner/network/provider/evaluator failure independent of candidate.

Keep failed attempts and artifacts. Infrastructure-invalid trials are excluded from agent-success denominators but remain in the audit log and are rerun only under the preregistered retry policy.

## Analysis rules

- No ranking from source feature counts.
- No winner if any required hard gate or telemetry field is missing.
- Report framework-core and integration-stack results separately.
- Compare total effort including dependency discovery/configuration, not only code generation.
- Publish per-candidate counter-evidence and failure examples.
- Require at least 10 valid randomized repetitions per candidate/model/task before inferential agent-productivity claims; determine power/sample size before a larger cohort.
- Keep the current result `no_selection` until the above gates and evidence are complete.

## Current execution ledger

As of 2026-11-30: protocol authored; no E-012 reference app, framework conformance run, or agent cohort has been completed. Do not claim experimental acceptance from the existence of this protocol.
