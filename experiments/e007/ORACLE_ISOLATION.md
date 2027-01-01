# PostgreSQL-backed acceptance reference isolation contract

This document defines the E-007 real-agent cohort isolation boundary.

**Storage decision:** PostgreSQL is the authoritative private reference-data store for evaluator-only expected outcomes, fixtures, and scoring inputs. The word *oracle* in benchmark terminology means the acceptance criteria and expected outcomes; it does not mean Oracle Database.

No Oracle Database, separate Oracle service, or separately mounted oracle package is used. The protected evaluator provisions an ephemeral PostgreSQL service for the run, loads the exact preregistered reference data, and exposes it only to the evaluator role. The agent receives neither a PostgreSQL route nor credentials.

The repository has a protected evaluator-container path and a successful E-007 synthetic hidden-fixture custody preflight. That infrastructure rehearsal is not a completed E-007 agent cohort or acceptance evaluation. `prepare_workspace.py` remains only a workspace materializer, not a sandbox.

## Trust zones

1. **Public task corpus:** task statements, task IDs, difficulty, and required capability labels. Safe to expose to an agent.
2. **Agent workspace:** one task prompt plus its generated workspace manifest. It must not contain reference IDs, hidden tests, expected outputs, scoring rules, evaluator credentials, or other tasks' prompts.
3. **Agent execution environment:** disposable and untrusted. It receives only the workspace and explicitly approved tool/model interfaces. It has no PostgreSQL route, evaluator filesystem, process environment, credentials, or shared writable caches/volumes.
4. **PostgreSQL reference store:** private, ephemeral, and evaluator-only. It contains the pinned dataset manifest and expected reference records. The agent job cannot connect to, enumerate, or mount it.
5. **Evaluator environment:** a distinct digest-pinned container. It receives the candidate artifact read-only and the minimum read-only PostgreSQL credential. It emits integrity-protected results and preserves raw traces without exposing private reference rows.

## Required execution order

- Resolve the task ID against the public corpus and validate the immutable corpus revision.
- Materialize exactly one task prompt using `prepare_workspace.py`; hash the agent-visible workspace.
- Provision a fresh ephemeral PostgreSQL service and load the exact per-run reference fixture from the frozen source/transform revision. Verify schema, dataset, and manifest digests.
- Create a least-privileged evaluator role. It may read only the required manifest and reference tables; it cannot write, alter schema, create objects, create roles/databases, or grant privileges.
- Run the agent in a disposable sandbox with explicit CPU, memory, process, disk, and wall-clock limits. Network access is denied by default except an explicitly allowlisted model/tool gateway. The agent has no database route or credential.
- Export only the declared candidate artifact and raw telemetry. Enforce artifact size, type, and path limits, then destroy the agent sandbox.
- Start the separate evaluator container on the restricted evaluator network. Mount the candidate artifact read-only and connect to PostgreSQL using the evaluator-only credential.
- Run hidden acceptance checks against the PostgreSQL reference records. Emit only stable public failure classes and integrity-protected summaries; never copy reference rows, hidden assertions, or private logs into agent-visible artifacts.
- Preserve source revisions, image digests, model IDs, tool policy, limits, reference-store manifest digest, raw traces, and evaluator output hashes.
- Destroy the ephemeral PostgreSQL service and evaluator network after evidence read-back and ownership-checked cleanup.

## Non-negotiable controls

- PostgreSQL is the only private reference-data store in this design; do not introduce Oracle Database or a second oracle service/package.
- Never mount the PostgreSQL data directory, database socket, credentials, or evaluator workspace into the agent container.
- Never pass reference IDs, hidden test names, expected values, evaluator environment variables, or scoring logic to the agent.
- Never run untrusted candidate code in the evaluator process or in the same filesystem/process namespace as private reference data.
- Do not rely on prompt instructions, hidden filenames, or obscurity as a security boundary.
- Use separate OS/container isolation with a documented threat model; a Python subprocess or separate directory alone is not a sandbox.
- Treat candidate artifacts and agent-produced metadata as untrusted input. Evaluator parsers must enforce size, type, path, and resource limits.
- Keep reference-store contents and evaluator failure details private; return only stable public failure classes after the run has ended.
- Missing or incomplete telemetry remains unknown, never zero. Evaluator failures remain distinct from agent failures.

## Current implementation status

- `experiments/e007/evaluator/adapter.py` is a fail-closed PostgreSQL-backed OCI evaluator adapter. Its run-lock contract pins the PostgreSQL reference, digest-pinned images, model revision, corpus hash, trace schema, seed, repetitions, and execution budgets.
- The evaluator-container implementation and PostgreSQL custody path are merged. The public image and per-run synthetic hidden-fixture custody preflight passed in run #52267978922; the preflight verified PostgreSQL read-only custody and blocked egress and exported only schema-valid redacted evidence.
- The preflight used synthetic cases and did not execute an agent task or establish a qualification-eligible E-007 cohort. It is not a real task result, productivity study, or model-selection result.
- The M3 qualification dataset in the separate `m3_qualification` schema is a distinct M3 dataset. It must not be conflated with E-007 task-corpus acceptance or used to claim E-007 cohort completion.
- Remaining E-007 work is the exact real-cohort preregistration, final model/runtime and tool-policy pins, raw-trace custody review, and a separately authorized cohort execution. Keep execution fail-closed until these gates are satisfied.

`prepare_workspace.py` remains a workspace materializer only. It is not a process, filesystem, network, OS, container, or VM sandbox.
