# M3 research execution preflight

**Status:** preparation only; no real qualification cohort dispatched.  
**Current architecture:** evaluator-owned PostgreSQL reads and scoring inside a digest-pinned container on a per-job Docker internal network.  
**Cost boundary:** zero paid spend; no paid API/GPU workload is authorized.

## Historical topology evidence

The earlier synthetic M3-000 smoke runs established separate agent and evaluator jobs, candidate/trace artifact handoff, and baseline runtime restrictions. Those runs are historical evidence for the earlier topology; they do not validate the current PostgreSQL-owning evaluator container.

The current PR CI path is designed to exercise the complete flow:

1. The agent runs in a networkless container with only the public `experiments/e007/agent_smoke/` source mount. It writes `candidate.json` and `trace.jsonl`.
2. The host passes those artifacts read-only to a separate evaluator container.
3. The evaluator container joins only a per-job Docker internal network with an ephemeral PostgreSQL service at `172.30.0.2:5432`; the service has no host-published port.
4. The host passes an ephemeral admin password but no DSN. The evaluator container creates the admin/evaluator DSNs in process, provisions the read-only role, verifies the fixture digest and blocked egress, and removes the admin password before scoring.
5. The evaluator runs inside the same digest-pinned container without nested Docker. Raw logs remain on private tmpfs; only sanitized score and custody attestations reach the host.

A passing synthetic run demonstrates infrastructure custody only. Its fixture is explicitly marked `qualification_eligible=false` and cannot authorize a cohort.

## Current implementation state

| Area | Current state | M3 consequence |
|---|---|---|
| Agent isolation | Separate agent job/container; network `none`; non-root, read-only root, noexec tmpfs, no-new-privileges, zero capabilities, bounded CPU/RAM/PIDs | Agent has no database service, DSN, evaluator code, reference fixtures, or oracle mount |
| Agent artifact | Public contract plus `candidate.json` and `trace.jsonl`; evaluator receives artifact read-only | Artifact is untrusted input; no shared writable volume or runner |
| Evaluator isolation | Digest-pinned evaluator container on a dedicated Docker internal network; no Docker socket or nested Docker | PostgreSQL reads and scoring occur inside evaluator container |
| PostgreSQL custody | Ephemeral PostgreSQL 16.16 service; internal subnet `172.30.0.0/28`; service `172.30.0.2`; no host port mapping | Host runner never receives a DSN or database route |
| Database privileges | Random evaluator role; SELECT only on pinned manifest and reference-case relations; no write/schema/role privileges | Preflight checks effective grants and canonical dataset digest |

The ephemeral PostgreSQL provisioner is repeatable within one service lifetime: before recreating `m3_evaluator`, it drops the prior schema and revokes any surviving database-level grants (including `CONNECT`/`TEMP`) from the old role. This lets the network-isolation smoke and the artifact-broker smoke run sequentially against the same disposable PostgreSQL service without leaving stale role privileges.
| Host broker | Validates run-lock/image metadata, uses short-lived packages:read auth to pull GHCR images, starts the container, discards container stdout/stderr, and accepts only public JSON outputs | No database client, DSN, query results, or raw evaluator logs; registry token is host-only and never enters a runtime |
| Real-cohort path | Authorization validates frozen metadata and run history; preflight and scoring are routed through the digest-pinned evaluator container | Fail-closed until a qualifying dataset, immutable model/image pins, complete run locks, and preregistration exist |
| Model coverage | Exact strong/medium/weak model identities and immutable revisions are not selected | No decision-grade comparison |
| Cost telemetry | Prices and cost ceilings remain unknown/null until pinned | Unknown cost must never be treated as zero |
| Qualification dataset | UCI Online Retail dataset 352 is pinned and reviewed with explicit limitations; the separate ephemeral `m3_qualification` schema (`m3-qualification-postgres-v1`) is loaded and read back inside the protected evaluator container; the synthetic `m3_reference` fixture remains `qualification_eligible=false` | Dataset eligibility and protected-store read-back passed in Gateway-dispatched run #53162315677; no model/cohort was dispatched and no cohort result is claimed |

## Qualification dataset decision and limitations

The pinned source is UCI's historical single-retailer *Online Retail* dataset. The derived tenant labels are synthetic benchmark partitions based on source `CustomerID` groupings, not actual organizational tenants. It supports item lookup, backward-compatible descriptive fields, and synthetic cross-partition isolation checks only; it does not support broad retail generalization, real multi-organization tenancy, demand forecasting, seasonality, or supply-chain claims. See `research/M3_QUALIFICATION_DATASET_REVIEW.md` for provenance, CC BY 4.0 attribution, privacy exclusions, pinned digests, and the task-specific qualification decision.

The qualification dataset is separate from the per-run synthetic hidden-oracle fixture: `m3_reference` remains non-qualifying, while `m3_qualification` is the read-only, ephemeral dataset store. No model or cohort is authorized by the dataset review.

## Required before M3 is decision-grade

1. **Qualification dataset:** the UCI Online Retail source is pinned and reviewed with explicit limitations in `research/M3_QUALIFICATION_DATASET_REVIEW.md`. The protected evaluator container loads it into `m3_qualification`; the host broker downloads the public archive, checks its pinned SHA-256, and mounts it read-only. The container recomputes the database content digest and verifies SELECT-only privileges. Keep raw/derived rows outside the agent workspace and public artifacts. Operational validation passed in Gateway-dispatched hidden-oracle preflight run #53162315677; bind dataset revision/digest/schema/counts and the protected-store content digest into every future run lock.
2. **Cohort design:** preregister exact strong/medium/weak model IDs and immutable revisions, provider, sampling parameters, repetitions, randomized order, per-run and cohort-level token/tool/time budgets, abort rules, and exclusion rules. Keep each tier separately scored.
3. **Cost accounting:** pin input/output tariffs or declare a self-hosted run with measured hardware/energy cost. Unknown prices remain null, never zero. Establish per-run and total spend ceilings before credentials are used.
4. **Immutable runtimes:** publish and pin digest-pinned agent and evaluator images in GHCR, scoring revision, tool catalog/version, runtime dependencies, and corpus/task prompt hashes. Keep evaluator images containing hidden reference data private. The host pulls with short-lived `packages:read` authentication that is never passed into either runtime. The run lock must bind the evaluator image to the container-owned scoring code.
5. **Run locks and preregistration:** complete all per-tier run locks, reference-store contracts, randomization seed, task/case manifest hashes, runner limits, and raw-evidence retention policy. Register only after every field is frozen.
6. **Evidence integrity:** preserve candidate-hash continuity across proposal, validation, and safe plan. Keep failures, timeouts, infrastructure-invalid trials, and missing telemetry distinguishable; evaluator failure means unknown acceptance, not rejection.
7. **Final verification:** run the complete container CI, protected preflight, isolation negative tests, output allowlist validation, and independent artifact review before any model request.

## Protected workflow and authorization

The `m3-evaluator` GitHub Environment is restricted to `main`; no required reviewer or wait timer is configured, and administrator bypass is disabled. Its branch policy accepts only `main`. The job-local internal-network design requires no owner-provisioned database, WireGuard peer, persistent DSN secret, or paid managed service.

The host authorization job validates the frozen preregistration, append-only registry, exact run-lock hashes, and prior completed-cell history. It passes a metadata-only contract to the protected container jobs. The evaluator container repeats local contract/run-lock validation without a GitHub token, performs database preflight, and scores the agent artifact directly. The host runner process receives only sanitized output and does not open a database connection. It holds a temporary copy of the public source archive only long enough to verify and mount it read-only; the derived dataset and per-run hidden fixture remain in evaluator-owned PostgreSQL. The host runner and Docker daemon remain part of the trusted computing base; this design does not protect data from a compromised host.

The checked-in planning file `experiments/e007/m3-cohort-draft-postgres.json` remains unregistered, `status=draft`, `preregistered=false`, `execution_allowed=false`, and `no_apply=true`. The earlier `experiments/e007/m3-cohort-draft.json` is an immutable historical snapshot pinned by `research/registry/preregistrations.json`; do not edit it. The nine-case synthetic hidden-oracle custody preflight in run #52267978922 remains infrastructure-only. The later Gateway-dispatched hidden-oracle preflight #53162315677 separately loaded and read back the qualification-eligible UCI dataset inside the protected evaluator container; see `research/M3_QUALIFICATION_DATASET_PREFLIGHT.md`. This is a no-model preflight, not a cohort result or execution authorization.

## Current blockers and next engineering work

- The qualification dataset source/review and protected-container read-back are complete; future per-tier run locks must bind the exact dataset revision/digest/schema/counts and protected-store content digest.
- Strong/medium/weak model identities, immutable revisions, provider, and sampling parameters remain unset.
- Per-tier run locks and immutable agent/evaluator image digests are incomplete.
- Randomized trial order, repetitions, resource/cost budgets, and raw-evidence retention policy are not frozen.
- The container-owned evaluator implementation is merged and passed main-branch CI; protected qualification-dataset read-back and sanitized artifact verification passed in run #53162315677.

These are engineering/research prerequisites, not requests for owner-side database provisioning. The workflow must remain fail-closed while they are missing.

## Historical implementation notes

- The original `experiments/e007/m3-cohort-draft.json` is preserved byte-for-byte as a historical registered snapshot.
- The separate PostgreSQL draft was introduced to avoid mutating that registered snapshot.
- Earlier iterations used a loopback-only host-side PostgreSQL path and a remote WireGuard option. The current active policy supersedes the loopback host path with the per-job Docker internal network and container-owned DSNs. Remote WireGuard remains only a possible future policy for an independently operated remote endpoint; it is not required for the current design.
- The manual `postgres-preflight` mode is preflight-only. It does not dispatch a model or execute a cohort.
- No paid API/GPU workload is authorized. Do not weaken acceptance gates or treat the synthetic CI fixture as a model result.
