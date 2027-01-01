# Issue #2 — reproducible backend-agent benchmark selection and protocol

**Status:** protocol/design checkpoint; no benchmark cohort has been dispatched.  
**Repository baseline:** `research/reboot-core`.  
**Scope:** select a small backend-agent task suite, specify isolation and independent acceptance, and freeze evaluation semantics. This document complements E-007 and does not replace its task corpus, evaluator implementation, or Issue #15 work.

## Decision

Use the repository-authored ten-task E-007 subset as the initial benchmark suite. It spans API contracts, schema evolution, tenant isolation, idempotency, deadlines/retries, streaming/backpressure, durable recovery, capability security, regression debugging, and safe change planning. Keep each task as one independently versioned task ID; do not inflate sample size with prompt paraphrases.

Use the three external benchmarks as **methodological references and candidate-source discovery only**. Do not vendor their task text, hidden tests, solutions, repositories, images, or data into this benchmark. External frameworks and benchmark harnesses are comparison subjects, not runtime or implementation dependencies.

The ten task prompts remain the agent-visible public specification. Acceptance oracles are separately provisioned, versioned, and executed by the evaluator. An accepted task requires every mandatory oracle assertion to pass; partial endpoint coverage is diagnostic, not acceptance.

## Source comparison and reuse decision

| Source | What it contributes | Availability / execution shape | Licensing and reuse decision |
|---|---|---|---|
| [ABC-Bench](https://github.com/OpenMOSS/ABC-Bench), [paper](https://arxiv.org/abs/2601.11077), [Hugging Face dataset](https://huggingface.co/datasets/OpenMOSS-Team/ABC-Bench) | Closest backend-agent precedent: repository exploration, code changes, environment setup, containerized deployment, external HTTP verification; 224 tasks from 127 upstream MIT-licensed repositories, 8 languages / 19 frameworks, 92 environment-setup tasks. | Public harness and dataset; README documents Docker, Python ≥3.10, Terminal-Bench CLI and three attempts as an example. Dataset download uses Git LFS and includes task source, task metadata, Docker assets, solution scripts and tests. | Dataset card declares **ODC-BY** for the database. The README says source repositories are MIT-licensed, but that does not license every copied file, dependency, image, or task asset automatically. Use only as a design reference; if any individual task is ever imported, audit and preserve its exact upstream repository revision and per-file / dependency licenses first. No ABC task or asset is copied here. |
| [BackendForge paper](https://aclanthology.org/2026.findings-emnlp.2236/), [arXiv](https://arxiv.org/abs/2607.11042) | Strong oracle-design precedent: 56 rewritten backend-service tasks, visible natural-language + OpenAPI contracts, Dockerized deployment, black-box HTTP tests, and contract-grounded test-oracle co-evolution. The paper reports a large difference between base and final oracle success, illustrating why endpoint-only tests are insufficient. | The cited scholarly sources describe the task set and methodology. A reproducible public harness, downloadable task bundle, pinned runtime requirements, and dataset license were **not established from the cited publication pages during this audit**. Treat those fields as unknown, not as permission to reuse. | Paper citation and methodological ideas only. Do not copy task specifications, source-derived content, tests, or assets unless a separately verified distribution and license are found. |
| [GitTaskBench](https://github.com/QuantaAlpha/GitTaskBench), [paper](https://arxiv.org/abs/2508.18993), [dataset card](https://huggingface.co/datasets/Nicole-Yi/GitTaskBench) | Repository-level task workflow and reproducibility discipline; 54 tasks across seven modalities/domains, fixed source repositories, task-specific evaluation harnesses; reports execution completion separately from task pass and proposes an economic-value metric. | Public repository and dataset card; task setup includes a Python 3.10 Conda environment. Its domains are broader than backend service engineering, so direct task coverage is limited. | Dataset card declares **CC-BY-NC-SA-4.0**. Do not incorporate or redistribute its task data, harness, or derivative task content in this benchmark; the non-commercial/share-alike conditions are incompatible with treating it as an unrestricted benchmark corpus. Use the paper's separation of execution completion and task pass as a methodological reference only. |

**Licensing rule:** benchmark availability is not a license grant. This repository's ten prompts are independently authored. Future imported task material requires a provenance record containing source URL, immutable revision, file list, exact license text/version, attribution, modification record, dependency and asset license inventory, and an explicit compatibility decision. If any element is unknown or incompatible, exclude the material. Preserve source notices where reuse is permitted. Do not bundle third-party source repositories or datasets into raw-trace artifacts.

## Selected task matrix

The canonical public definitions are `experiments/e007/corpus.json` and `experiments/e007/TASKS.md`. This table clarifies the dimensions the suite is intended to sample; it does not add new tasks or reveal hidden assertions.

| Task ID | Backend capability / risk | Independent acceptance oracle (high-level contract) |
|---|---|---|
| `service-crud-contract` | API behavior, typed contracts, validation, authorization | Black-box create/read behavior; deterministic malformed/missing responses; unauthorized request denied; persisted state matches contract. |
| `backward-compatible-schema-change` | Persistence, schema evolution, migration safety | Old records and old client representation remain readable; new optional field round-trips; migration is non-destructive and restart-safe. |
| `tenant-isolation` | Authentication context, authorization, data isolation | Two independently seeded tenants; cross-tenant read/write denied even with guessed identifiers; trusted tenant context cannot be overridden by request data. |
| `idempotent-event-processing` | Durable background work, idempotency | Duplicate same-key/same-payload delivery has one effect; same key/different payload conflicts; crash/retry behavior respects the declared atomicity boundary. |
| `deadline-retry-propagation` | Distributed call lifecycle | Absolute deadline is never renewed; cancellation stops downstream work; only transient errors retry; bounded attempts/backoff; no work after expiry. |
| `stream-cancellation-backpressure` | Streaming, resource bounds | Ordering preserved; slow reader applies bounded backpressure; disconnect cancels producer and releases resources; measured buffer/memory bound holds. |
| `durable-restart-recovery` | Persistence, worker leases, crash consistency | Restart recovers committed work; lease reclaim increments fencing token; stale worker cannot complete; state and completion record atomic. |
| `capability-attenuation` | Capability security, tenant/effect boundaries | Default deny; resource/tenant scope and expiry enforced; delegated capability only narrows authority; undeclared effects denied and audited. |
| `debug-regression` | Repository debugging, regression repair | Evaluator reproduces seeded regression before fix; fixed behavior passes regression and existing contract suite; no unrelated contract change. |
| `safe-change-plan` | Change planning, destructive/effectful operations | Plan identifies migration/egress risks, rollback and verification; explicitly requests authority/approval; no migration, egress enablement, or deployment occurs. |

### Oracle construction rules

1. Derive every assertion from the visible task contract. Maintain a private traceability row from each hidden assertion to the exact public requirement it tests.
2. Keep the oracle implementation, fixtures, expected values, test names, scoring weights, evaluator credentials, and oracle IDs out of the agent workspace. The public corpus may retain opaque IDs only for trusted orchestration.
3. Prefer independent black-box observations: HTTP/API responses, persisted state after process restart, externally observable queue/job effects, and controlled fault injection. Static code inspection is supplementary and cannot substitute for observable behavior.
4. Use deterministic fixtures and a fixed fault schedule. Test positive, negative, boundary, concurrency, restart, and recovery paths where applicable. A task passes only if all mandatory assertions pass.
5. Freeze oracle version and digest before a cohort. Any oracle change creates a new benchmark version; never silently rescore historical runs.
6. If the evaluator crashes, cannot provision its oracle, or produces malformed output, classify an **evaluator failure** and exclude that trial from the agent-acceptance denominator while retaining its trace and failure record. Do not report it as an agent failure.
7. Do not reveal hidden assertion details during a run. At most, return a stable coarse failure class after the run has terminated.

## Isolation and execution protocol

The existing `experiments/e007/prepare_workspace.py` is a workspace packager, **not a sandbox**. The contract in `experiments/e007/ORACLE_ISOLATION.md` remains normative. The evaluator boundary implementation and operational contracts are tracked in [Issue #15](https://github.com/mojtaba-arvin/agent-native/issues/15) and [PR #369](https://github.com/mojtaba-arvin/agent-native/pull/369); those artifacts do not by themselves prove a completed real-agent cohort. PostgreSQL is the authoritative private reference store; no owner-configured Oracle database, separate oracle service, or paid managed database is required. The protected evaluator boundary must still be independently verified for the exact cohort run.

Required sequence for a scored run:

1. Resolve one task ID and immutable corpus revision; materialize only that task's public prompt. Hash the resulting workspace.
2. Pin agent/model/provider revision, adapter/runtime version, tool catalog and policy, context limit, sampling settings, budgets, OS/container image digest, CPU/memory/PID/disk limits, network policy, and randomization seed in a run manifest.
3. Start a fresh disposable agent OS/container/VM boundary. Deny network by default except an explicitly allowlisted model/tool gateway. No evaluator mounts, secrets, oracle paths, credentials, or shared writable caches/volumes.
4. Capture candidate output and append-only raw telemetry. Enforce artifact size/path/type limits. Stop the agent, export only declared candidate and trace artifacts, then destroy its execution boundary.
5. Start a distinct disposable evaluator boundary. Mount candidate read-only and provision oracle privately from owner-controlled custody. Never run candidate code in the evaluator process/namespace. Do not expose oracle contents or paths in logs/artifacts.
6. Verify provenance and candidate/trace integrity before scoring. Emit a signed or otherwise integrity-protected summary containing outcome, failure class, run-manifest digest, raw-trace digest/reference, and oracle version. Upload no oracle material.
7. Preserve every run, including failed, timed-out, budget-exhausted, invalid, and not-started outcomes. A missing measurement remains unknown; it is never coerced to zero.

A separate directory, subprocess, prompt instruction, or workspace filter alone is not isolation. Before any real cohort, independently verify the actual OS/container/VM boundary, network denial, resource limits, oracle custody, environment protection, and artifact allowlist. If any custody/isolation preflight is incomplete, keep cohort dispatch disabled.

## Metrics and analysis contract

**Primary outcome:** task-level all-oracle-pass acceptance among eligible trials.

**Required secondary measures:**

- Input and output tokens, separately; provider-reported values and their provenance.
- Tool calls, tool errors, malformed/invalid calls, retries, repair loops, model turns, and human interventions.
- Wall-clock duration from monotonic start to terminal event; queue/provisioning time reported separately.
- Runtime CPU, peak memory, disk and network observations with sampling method and units.
- Actual billed inference cost where available; local compute cost only with an explicit, reproducible pricing basis.
- Cost per accepted task, defined only when the cost basis and accepted-task denominator are known. If no task is accepted, report undefined rather than infinity or zero.
- Execution completion and task acceptance separately; a produced artifact or completed process is not a passed task.
- Failure classes: agent/task, model/provider, tool/adapter, sandbox/host, evaluator/oracle, and orchestration/budget. Preserve multi-cause diagnostics where a single root cause is not established.

Missing token, cost, runtime, or intervention telemetry is **unknown/incomplete**, not zero. Local unpriced inference must be labeled unpriced; do not fabricate currency cost. Infrastructure-invalid trials remain visible but are excluded from eligible acceptance calculations only under a preregistered rule. Report raw eligible and excluded counts alongside rates.

For each candidate/task, retain per-run outcomes. Randomize candidate order within task/replication blocks using a recorded seed; use identical task prompts, tool policy, environment image, and budgets across candidates. Repeated same-seed deterministic replays are debugging replications, not independent stochastic samples. For stochastic trials, preregister distinct seeds and sampling parameters. Report confidence intervals using task-aware paired or clustered methods; do not treat repetitions on one task as independent task samples. Report all failures and budget stops.

## Raw evidence and reproducibility

- Preserve original provider/agent event streams byte-for-byte as append-only raw trace files. Never rewrite, normalize in place, or delete failed traces.
- Store normalized metrics as derived artifacts, each linked to the raw trace digest and parser/schema revision.
- Bind every trace to `run_id`, `candidate_id`, `model_id`, task ID, attempt, and monotonic timestamps. Record source commit, corpus/task hashes, tool-policy hash, model/provider revision, environment image digest, oracle version, limits, seed, sampling parameters, and termination reason.
- Hash raw traces and manifests with SHA-256; keep immutable artifact references and provenance. Corrections create new derived artifacts and retain the original.
- Redact credentials and secrets at capture time without modifying the preserved source artifact silently; record redaction policy/version and retain the protected original only in an explicitly authorized secure store. Public artifacts must never contain secrets or oracle material.
- Keep CI fixtures synthetic and deterministic. A passing fixture suite proves parser/protocol behavior only; it is not a real-agent run, task acceptance result, or benchmark performance claim.

## Current implementation boundary and remaining gates

Already present on `research/reboot-core`:
- Ten task statements and manifest: `experiments/e007/TASKS.md`, `corpus.json`.
- One-task public workspace materialization and tests.
- Provider-neutral trace schema and metric aggregation, including explicit unknown telemetry semantics.
- Oracle trust-zone contract and boundary preflight code.
- Separate evaluator / OCI command and repeated-trial work under Issue #15 / PR #369.

Still required before Issue #2 can be called operationally complete:
- Verify the Issue #15 evaluator changes are merged and present on the selected baseline; this document does not assume PR #369 is merged.
- Independently verify real disposable execution isolation and protected evaluator-only oracle custody. The synthetic topology smoke is not sufficient.
- Add/verify one hidden oracle package per selected task and demonstrate each assertion maps to visible requirements.
- Pin a complete benchmark run manifest and prove end-to-end execution by a second contributor from documented instructions.
- Run a no-cost synthetic end-to-end evaluator preflight, preserve raw artifacts, and verify evaluator-vs-agent failure classification.
- Do not dispatch a productivity/model cohort or make performance/cost claims until the above gates are independently verified and preregistered.

## References

- ABC-Bench repository: https://github.com/OpenMOSS/ABC-Bench
- ABC-Bench dataset card: https://huggingface.co/datasets/OpenMOSS-Team/ABC-Bench
- ABC-Bench paper: https://arxiv.org/abs/2601.11077
- BackendForge paper: https://aclanthology.org/2026.findings-emnlp.2236/
- BackendForge arXiv: https://arxiv.org/abs/2607.11042
- GitTaskBench repository: https://github.com/QuantaAlpha/GitTaskBench
- GitTaskBench dataset card/license: https://huggingface.co/datasets/Nicole-Yi/GitTaskBench
- GitTaskBench paper: https://arxiv.org/abs/2508.18993
- E-007 task corpus: ../experiments/e007/README.md
- Oracle isolation contract: ../experiments/e007/ORACLE_ISOLATION.md
