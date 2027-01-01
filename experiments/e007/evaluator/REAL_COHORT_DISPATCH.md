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
- `real-cohort-preflight`: runs in the protected `m3-evaluator` Environment and verifies the ephemeral PostgreSQL service, job-local internal-network policy, read-only evaluator role, qualification-dataset digest, and blocked public egress. It must report `execution_allowed: true`.
- `real-agent`: runs outside the protected Environment, with no evaluator secrets. Its host-side orchestration uses a read-only GitHub token only to verify prior run IDs; the token is not passed into Docker. The agent container has no network route and consumes only public task data and the pinned, anonymously pullable agent image. It emits candidate/trace artifacts.
- `real-evaluator`: runs in the protected Environment on a separate runner. It consumes the candidate/trace artifact, uses the pinned evaluator image and private PostgreSQL reference store, and publishes only validated public score summaries. Private reference rows and raw evaluator logs are never uploaded.

The agent and evaluator jobs do not share a runner, filesystem, process namespace, or writable volume. The evaluator's private logs stay in runner-temporary storage and are deleted at job end.

## Current state — 2027-01-01

The protected `m3-evaluator` Environment is configured for `main` only, with administrator bypass disabled and no required-reviewer or wait-timer gate. PostgreSQL is provisioned ephemerally by the protected evaluator job on the isolated Docker internal network. No owner-provisioned database, DSN secret, WireGuard peer, or paid managed PostgreSQL service is required.

The qualification-eligible dataset read-back is now verified: Gateway-dispatched protected run [#53162315677](https://github.com/mojtaba-arvin/agent-native/actions/runs/53162315677) produced artifact [#18411181612](https://github.com/mojtaba-arvin/agent-native/actions/runs/53162315677/artifacts/18411181612). PR [#1342](https://github.com/mojtaba-arvin/agent-native/pull/1342) recorded the exact dataset/store digests, counts, read-only status, and blocked-egress evidence and merged at `cf8d360534d59768a4367f2fbd9e214218454477`. This is protected data-custody preflight evidence, not a model/cohort result.

The synthetic `m3_reference` fixture used by topology-smoke remains non-qualifying and separate from the qualification-eligible `m3_qualification` dataset. It must never be substituted for that dataset or used to claim M3 cohort eligibility.

The unregistered planning draft `experiments/e007/m3-cohort-draft-postgres.json` remains `status: draft`, `preregistered: false`, `execution_allowed: false`, and `no_apply: true`. The real cohort is not dispatchable yet. Remaining gates are:

- exact strong/medium/weak model and runtime revisions, plus agent/evaluator image digests;
- three immutable per-tier run locks bound to the exact PostgreSQL dataset/store identity, task corpus, trace schema, tool policy, and execution limits;
- frozen randomized cell order, repetitions, sampling parameters, failure/missing-data treatment, and zero-paid-spend resource/cost budgets;
- an append-only preregistration record with `no_apply: true` and `execution_allowed: true`;
- the separate owner-authored Gateway dispatch carrying `execution_authorized: true`, followed by exact run/result read-back for each cell.

These are remaining engineering, research-design, and explicit execution-authorization gates—not owner-side database provisioning. Do not dispatch, infer model selection, or claim runtime qualification until every gate above is satisfied.
