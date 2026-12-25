# M3 real-cohort dispatch contract

The `real-cohort` mode is an owner-authorized, one-cell-at-a-time path. Existing `topology-smoke` and `postgres-preflight` modes remain separate; `topology-smoke` remains the default.

## Authorization

A real-cohort dispatch must satisfy all of the following:

1. It is a `workflow_dispatch` against `main`, routed through the Gateway `workflow.dispatch` operation. Direct/manual dispatch is rejected.
2. The Gateway source Issue is authored by `mojtaba-arvin` (GitHub actor ID `6056661`), targets this repository and `m3-evaluator.yml`, and carries the exact mode, preregistration ID, tier, cell ID, sequence index, and `execution_authorized: true` inputs.
3. The Gateway result comment confirms a successful workflow dispatch for that exact request.
4. The preregistration manifest exists at the canonical path, is frozen and registered in `research/registry/preregistrations.json`, has `no_apply: true`, and explicitly has `execution_allowed: true`.
5. All three tier run locks exist, are immutable, and match the manifest's SHA-256 pins. Model revisions, agent/evaluator image digests, corpus, trace schema, budgets, and PostgreSQL reference-store identity must validate.
6. The selected `cell_id` must equal `randomized_order[sequence_index]`. The registry record's `run_ids` must contain exactly the successful first-attempt target workflow run IDs for all earlier cells, in order. Each prior run is read back from GitHub and verified as a completed successful `m3-evaluator` run with matching preregistration, cell, and sequence in its run title. The owner appends a run ID only after the previous cell completes successfully, then issues the next Gateway request. This prevents out-of-order cells and replay.

Missing or mismatched evidence fails closed before candidate generation. The workflow run title records the preregistration ID, cell ID, and sequence index so the append-only run ledger can be independently reconciled.

## Job boundary

- `real-cohort-authorization`: public metadata only; validates Gateway provenance and frozen manifest/run-locks. No Environment or secrets.
- `real-cohort-preflight`: runs in the protected `m3-evaluator` Environment and verifies PostgreSQL custody, read-only role, dataset digest, TLS, and the restricted WireGuard route. It must report `execution_allowed: true`.
- `real-agent`: runs outside the protected Environment, with no evaluator secrets. Its host-side orchestration uses a read-only GitHub token only to verify prior run IDs; the token is not passed into Docker. The agent container has no network route and consumes only public task data and the pinned, anonymously pullable agent image. It emits candidate/trace artifacts.
- `real-evaluator`: runs in the protected Environment on a separate runner. It consumes the candidate/trace artifact, uses the pinned evaluator image and private reference store, and publishes only validated public score summaries. Private oracle rows and raw evaluator logs are never uploaded.

The agent and evaluator jobs do not share a runner, filesystem, process namespace, or writable volume. The evaluator's private logs stay in runner-temporary storage and are deleted at job end.

## Current state

The current PostgreSQL draft remains `status: draft`, `preregistered: false`, and `execution_allowed: false`. There is no registered M3 PostgreSQL preregistration, no tier run-lock set, no pinned M3 agent image, and no owner-provisioned evaluator environment. This implementation therefore cannot dispatch a real cohort now. Owner provisioning, preregistration, and independent sign-off remain tracked by #15, #564, and #484.
