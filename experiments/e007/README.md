# E-007 agent task corpus and trace metrics

## Current status — 1 January 2027

The public E-007 corpus contains ten agent-visible backend task statements, and the provider-neutral trace schema and metrics aggregator are implemented. The protected public-image/hidden-fixture custody preflight completed successfully in run [#52267978922](https://github.com/mojtaba-arvin/agent-native/actions/runs/52267978922) on main SHA `8aead88fce2853b46fd0185471e8bacfda7abab8`.

The code-only evaluator image was anonymously pulled at `ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2@sha256:0b946409cd1d5ee6e3f238873b74169bcd511dce712422bfab998f85c1a50aeb`. The preflight generated nine synthetic hidden cases inside the ephemeral evaluator container, verified PostgreSQL read-only custody and blocked egress, and exported only schema-valid redacted evidence. Its result explicitly records `qualification_eligible=false`, `execution_allowed=false`, `model_or_cohort_dispatched=false`, and `no_apply=true`; no agent task or model was executed by this preflight, and no private fixture, seed, or raw trace was exported. Issue #1192 is closed after this infrastructure acceptance.

This is not a completed E-007 agent productivity cohort, an M3 qualification dataset, or runtime-selection evidence. The failed historical v1 traces remain immutable; the separate v2 factorial and any real-agent cohort still require their own frozen preregistration and explicit Gateway authorization. M3 qualification remains separately gated by #564.

The separate M3-007 v3 candidate bootstrap/seal/verify implementation is tracked by research issue #1319. Its Gateway target issue is #1319, not protected M3 qualification issue #564. The canonical issue branch is `test/issue-1319-m3-007-v3`. The v3 workflow does not modify `m3-cohort-draft-postgres.json`; bootstrap, seal, and verify are non-inference phases. The `v3` suffix names the workflow/evidence revision, not a new trial cohort: the cohort identity intentionally remains `m3-007-alternative-cpu-v2` because the same three candidate identities are being re-observed. The original v2 manifest and lock remain unchanged. The six-cell v3 trial remains separately gated and is not authorized by this implementation issue or its CI.

## Historical status — 12 December 2026

The first matched Qwen3 cohort (`e007-matched-factorial-pilot-qwen3-20261118-v1`) ran on workflow [#48975560856](https://github.com/mojtaba-arvin/agent-native/actions/runs/48975560856) and was a failed diagnostic cohort: accepted runs 0/4. The raw artifact is preserved and its audit is in [the cell-level report](results/2026-12-12-e007-qwen3-factorial-audit.md). The raw traces exposed a contradictory instruction boundary in the local-agent prompt. [PR #817](https://github.com/mojtaba-arvin/agent-native/pull/817) corrected the handling of Gateway-generated `next_actions` as bounded navigation hints without granting authority or auto-executing tools; the merged protocol is `e009-next-actions-advisory-v1`.

The new `dispatch-v2.json` is a versioned v2 cohort, with the same Qwen3 model, task, A–D factorial cells, tool-schema arm, settings, budgets, and no-apply policy. Its execution order is A-D-B-C. The original `dispatch.json` remains byte-identical to the failed v1 manifest and its registry pin is not overwritten. The v2 manifest is staged for a separate Task T29 append-only preregistration event; it is **not dispatchable** until that governance PR merges. No E-007 Qwen3 v2 factorial model dispatch has occurred.

The separate M3-007 alternative CPU model cohort is not this Qwen3 factorial. Its v2 candidate and lock records remain frozen and preregistered by governance pin [#879](https://github.com/mojtaba-arvin/agent-native/issues/879), with decision event `DECISION-PREREG-M3-007-ALTERNATE-CPU-2026-12-14-V1`. Two fresh-runner offline verification runs (#53104376590 and #53104596793) matched the exact lock. The Gateway-authorized six-cell E-009 trial #53104768215 completed with **0/6 cells verified**; all three models failed both tool-schema arms. No model is selected or qualified. Keep the v2 lock immutable and `locked_not_qualified`, leave M3 draft model tiers unset, and do not dispatch the protected M3/hidden-oracle cohort. The trial used CPU only, no paid API, no GPU, no network during inference, no hidden oracle, and no apply. Further candidate exploration must use a separate v3 manifest/lock and new verification; do not rewrite v2 evidence.

Ten public task statements cover service contracts, schema evolution, tenant isolation, idempotency, deadlines/retries, streaming/backpressure, durable recovery, capability security, regression repair, and safe change planning.

**PostgreSQL reference isolation:** PostgreSQL is the authoritative private store for evaluator-only expected outcomes and reference records; the agent has no database route or credential. “Oracle” means acceptance criteria, not Oracle Database or a separate service/package. The public corpus contains task prompts and non-sensitive reference identifiers only. See [ORACLE_ISOLATION.md](ORACLE_ISOLATION.md) for the required trust boundaries.

`prepare_workspace.py` materializes exactly one public task into a minimal agent-visible workspace and excludes oracle identifiers and other task prompts. It does not run an agent or provide a sandbox.

`trace.schema.json` defines a provider-neutral trace event envelope. For comparative trials, events should include a stable `run_id`, `candidate_id`, and `model_id`. All events for one candidate/task execution share the same `run_id`; the aggregator groups by `run_id`, `task_id`, and `attempt`. This prevents repeated runs or different candidate arms from being merged into one result. These identity fields remain optional for older traces; legacy traces are grouped by task and attempt.

`metrics.py` aggregates input/output tokens, tool calls, repair events, human interventions, inference cost, wall time, acceptance, runtime metrics, and cost per accepted task. Run it with:

```sh
python experiments/e007/metrics.py --input trace.jsonl --output summary.json
```

Provider adapters must preserve raw traces and must not invent missing token or cost values. Missing telemetry is reported as incomplete, not silently converted to zero. Trusted terminal events may carry `eligible_for_acceptance`; when omitted by legacy traces it defaults to true. Infrastructure-invalid trials can be retained with `eligible_for_acceptance: false`, allowing `task_count` and raw traces to include them while `acceptance_rate` uses only `eligible_task_count`. Accepted events cannot be marked ineligible. The trusted finalizer, not the agent, sets this flag from the coarse evaluator result. Candidate and model labels are carried into each per-run task result; compare candidates using those labels rather than pooling all runs. A failed tool invocation is recorded as a `tool_call` event with its stable diagnostic code in `failure_class`; arguments and response bodies are not required in traces. The aggregator reports `tool_errors`, `invalid_tool_calls`, `schema_argument_errors`, `schema_lookup_calls` (events explicitly marked as named-schema retrievals; listing compact discovery metadata is not counted), and per-class counts. It also reports `eligible_task_count` and `excluded_task_count` separately from `task_count`; excluded infrastructure failures remain visible and are not treated as agent task failures. `UNKNOWN_TOOL`, malformed request envelopes, invalid request IDs, invalid JSON/UTF-8, oversized messages, duplicate JSON keys, non-finite values, and schema/argument rejections are counted as invalid calls; business-level rejections such as a stale revision remain tool errors but are not classified as malformed calls. Successful `service.propose`, `service.validate`, and `service.plan` tool-call events may carry only the same 64-character `change_set_id` hash (never the proposal body); this lets a trusted evaluator correlate the final candidate with the exact proposal that was validated and planned by the gateway.

## First executable real-agent eval case

`evals/e009-readonly-proposal.eval.json` defines one structured complete-IR proposal task using the integrated E-009 Agent Gateway. `eval_runner.py` invokes the real `local_agent.py` Ollama adapter, preserves per-run traces/candidates, applies three deterministic scorers (candidate contract, proposal/validation/plan hash continuity, and behavioral safety), emits E-007 telemetry, and returns non-zero if a required scorer fails.

The case pins per-run input/output/token/tool/wall ceilings and an aggregate token/time budget. Before any model call, the runner now reserves the configured worst-case input-token allowance for *all* repetitions. If `repetitions × max_input_tokens` exceeds `budget.max_total_input_tokens`, it emits `status=preflight_failed` with exact required, available, and shortfall values; no repetition starts and no `not_started` task rows are created. The aggregate budget is owner-controlled in the pinned `experiments/e007/evals/*.eval.json` case under `budget.max_total_input_tokens`; raise it through a reviewed change without lowering repetitions or per-run limits. Once preflight passes, the runner continues to reserve remaining output, wall-time, and cost budgets from actual usage before each subsequent repetition. Unknown provider usage fails closed before another repetition. Monetary cost is estimated only when explicit token tariffs are configured. Local Ollama is marked `unpriced_local`; currency cost is unknown, not zero. A mock integration test proves an insufficient aggregate input budget causes zero agent invocations.

## Proposal-representation factorial — implementation complete; see current cohort status above

The manual pilot validates the complete cohort before model provisioning. During execution it continues after an agent/task failure so all matched cells remain comparable, but aborts before the next cell on shared provider/transport/adapter/runner failures or missing/unreadable result evidence. This prevents spending the remaining three cell budgets on a cohort already invalidated by infrastructure. The policy is covered by `test_pilot_guard.py`; per-cell ceilings and Qwen3 settings are unchanged. Resource-ceiling failures are retained as treatment outcomes rather than automatically classified as infrastructure aborts.\n\nThe corrected E-007 factorial is now implemented end-to-end:

- **A:** snapshot + per-operation contract inspection.
- **B:** delta + per-operation contract inspection.
- **C:** snapshot + complete contracts in one service-level inspection.
- **D:** delta + complete contracts in one service-level inspection.
- **E (exploratory only):** delta + minimal disclosure. E is not part of the 2×2 factorial.

The five case manifests are under `evals/e007-factorial-*.eval.json`. The Gateway, local-agent adapter, and independent evaluator consume the same pinned `proposal_mode` and `base_disclosure` values. The evaluator independently rebuilds delta proposals from the trusted `catalog.an` base, verifies the materialized change-set hash, and requires the exact same hash for successful validation and safe planning. The agent never receives the evaluator's trusted base as a hidden oracle in minimal mode. Seeded generated-base tests cover 12 valid base-service variants and verify exact preservation under shuffled operation order; formal mutation testing remains a gate before broadening the change language or enabling apply.

Deterministic implementation checks passed:
- E-009 integrated Gateway/local-agent suite: [workflow 44282349404](https://github.com/mojtaba-arvin/agent-native/actions/runs/44280943921).
- E-007 scorer and factorial tests: [workflow 44282651696](https://github.com/mojtaba-arvin/agent-native/actions/runs/44281034211).

These historical protocol and evaluator tests were followed by the failed v1 real-model cohort recorded above. The version-2 manifest separates dispatch_id from case eval_id and binds exact case paths. The fail-closed validator now also binds the exact agent protocol version to the checked-out local-agent source, checks equal model settings/budgets and no-apply policy, and verifies the seeded A-D-B-C order before any model request. The real-agent workflow is manual-dispatch-only; ordinary research-branch pushes cannot launch Qwen3. The active factorial source manifest is `dispatch-v2.json`; `dispatch.json` is the immutable v1 manifest, and `dispatch-request.json` is a historical request record that still names the superseded `e007-real-agent-eval.yml` workflow and is not consumed by `run_factorial_pilot.sh`. Existing Qwen3 settings and ceilings remain unchanged.

## First three-run Qwen3 result — not accepted

The corrected real-model workflow [44087982547](https://github.com/mojtaba-arvin/agent-native/actions/runs/44087982547), artifact [14332334550](https://github.com/mojtaba-arvin/agent-native/actions/runs/44087982547/artifacts/14332334550), ran `qwen3:8b` via Ollama three times. All three attempts failed at `service.validate` with `AN021`:

| Attempt | Result | Input tokens | Output tokens | Duration |
|---|---|---:|---:|---:|
| 1 | Failed — AN021 | 35,984 | 1,602 | 894.95 s |
| 2 | Failed — AN021 | 35,984 | 1,602 | 843.78 s |
| 3 | Failed — AN021 | 35,984 | 1,602 | 844.69 s |

The input declaration was already the correct array containing `name`, `source`, and `type`. The submitted IR was incomplete: it omitted top-level `ir_version=1` and included only the new operation rather than all existing operations plus the requested one. The validator therefore rejected the top-level shape with AN021. The semantic response had outer `ok=true` but `result.valid=false`; the model then called plan rather than repairing the IR. The successful-proposal repair limit was not exhausted, although the runs approached the 900-second wall ceiling.

All attempts used temperature 0 and seed 42 and generated matching token counts/tool paths. The Ollama server log confirms prompt/KV prefix-cache reuse; it does not show response-cache replay. These are three deterministic reproductions of one failure path, not independent statistical observations. Currency inference cost was not priced for local Ollama. The earlier standalone E-009 trial [44081733833](https://github.com/mojtaba-arvin/agent-native/actions/runs/44081733833) is a separate older failure in which the operation input was an object; this later artifact had a correct input array but an incomplete top-level IR.

## One stochastic post-fix probe — still not accepted

Workflow [44105440141](https://github.com/mojtaba-arvin/agent-native/actions/runs/44105440141), artifact [14337879630](https://github.com/mojtaba-arvin/agent-native/actions/runs/44105440141/artifacts/14337879630), used `temperature=0.7` and seed `20261117` for one exploratory attempt. It consumed 44,377 input and 1,399 output tokens and reached the 900-second wall ceiling; Ollama cancelled the active request and returned HTTP 500 at the boundary. This is a wall-time cancellation/provider HTTP symptom, not evidence of an arbitrary network disconnect or OOM. Currency cost is unpriced for local Ollama.

The model generated the full top-level IR shape (`ir_version=1`, service, types, seven operation entries) and the new operation's array input correctly. However, it changed five existing operation declarations rather than preserving the inspected versions. Its first proposal was rejected by the Gateway with `INSPECTION_INCOMPLETE`; after inspecting all six existing operations, it did not submit a second proposal before the wall budget expired. No successful proposal, validation, or plan occurred. The proposal payload and six inspection results are preserved in the raw trace. See the [stochastic probe analysis](results/2026-11-17-stochastic-qwen3-probe.md).

This one run establishes a different failure path under non-zero temperature; it does not establish improvement, statistical reliability, or model superiority. The later candidate-preservation code was committed after this workflow, so this particular run did not save a separate final candidate JSON.

## Post-Gateway deterministic probe — input-budget exhaustion

Workflow [44144939813](https://github.com/mojtaba-arvin/agent-native/actions/runs/44144939813), artifact [14357367813](https://github.com/mojtaba-arvin/agent-native/actions/runs/44144939813/artifacts/14357367813), used Qwen3 with `temperature=0`, `seed=42`, and a 1,200-second wall cap. It consumed 48,307 input tokens against a 48,000 cap, 1,373 output tokens, and 1,020.139 seconds. The model inspected five of six existing operations; its first proposal was rejected with `INSPECTION_INCOMPLETE`; the input-token cap stopped the run before a second proposal, validation, or plan. No `AN021`, provider error, or observed OOM occurred. See the [raw-trace analysis](results/2026-11-17-deterministic-postfix-budget-exhaustion.md).

The artifact's original `eligible_for_acceptance=true` was incorrect: per-run token-budget exhaustion must be ineligible for the agent-acceptance denominator. The runner now excludes per-run input/output/tool/wall/model-turn/candidate-size budget stops, with regression coverage. The raw artifact remains unchanged. One bounded follow-up is running as [workflow 44149712970](https://github.com/mojtaba-arvin/agent-native/actions/runs/44149712970) with a 96,000-input-token and 1,800-second wall budget; no IR or safety gate is relaxed.

## Expanded-budget deterministic probe — Gateway accepted proposal, lifecycle incomplete

Workflow [44149712970](https://github.com/mojtaba-arvin/agent-native/actions/runs/44149712970), artifact [14360782135](https://github.com/mojtaba-arvin/agent-native/actions/runs/44149712970/artifacts/14360782135), used `temperature=0`, seed `42`, a 96,000 input-token cap and a 1,800-second wall cap. The model inspected all six existing operations. Its first proposal was rejected with `INSPECTION_INCOMPLETE`; the second was rejected with `IR_PRESERVATION_MISMATCH` because it changed `submit_rebuild`; the third was accepted by the Gateway. The accepted IR included `ir_version=1`, the correct array-shaped input, unchanged service/types, the six exact existing operation objects in original order, and exactly the requested new operation. Independent canonical SHA-256 recomputation matched the Gateway change-set ID. No `AN021` occurred.

After Gateway acceptance, the model did not produce its next assistant response before the 1,800-second deadline. The Ollama daemon log records cancellation at the wall boundary and an HTTP 500 symptom; no OOM or earlier independent provider outage was observed. No validation, plan, or apply call occurred, and no final candidate wrapper was emitted. This is one deterministic partial success at proposal construction, not a completed E-007 task or statistical evidence. See the [raw trace analysis](results/2026-11-17-expanded-budget-proposal-accepted-timeout.md).

The scorer now falls back to a Gateway-accepted proposal in the raw trace for the candidate-contract scorer when the final wrapper is absent. This does not satisfy lifecycle or behavioral-safety scoring: those still require same-hash successful validation and safe plan, complete inspection, and no apply. A regression test ensures proposal-only evidence cannot be marked as an accepted task.

## Corrective changes and remaining limits

The E-005 tool schema now publishes the full canonical IR object; `AN021` adds an actionable fix hint; the E-009 task and system prompt require a complete snapshot, not a patch; and the local runner blocks `service.plan` until the current proposal hash has `result.valid=true`. These changes pass deterministic tests, but a post-fix real-model run is still required.

The 1,200-second deterministic probe [44144939813](https://github.com/mojtaba-arvin/agent-native/actions/runs/44144939813) is complete; it stopped at the input-token ceiling after five of six inspections and did not reach validation or plan. The expanded-budget follow-up is recorded above. Neither run is a completed task acceptance.

This is the first executable single-case eval loop, not the full ten-task benchmark. It does not execute arbitrary agent-generated code and is not a general-purpose sandbox or private oracle service. The task manifest, workspace preparation, trace schema, metric aggregation, and first eval case are executable. The general isolated evaluator and hidden E-007 oracle package remain unimplemented. The proposed multi-tier/model cohort and expanded task design are future work only: [E-007 future evaluation plan](../../research/e007-future-evaluation-plan.md).


## Second Light retry — 18 November 2026

The pinned retry [44270509877](https://github.com/mojtaba-arvin/agent-native/actions/runs/44270509877), artifact [14412839094](https://github.com/mojtaba-arvin/agent-native/actions/runs/44270509877/artifacts/14412839094), completed but was not eligible for acceptance. The raw trace shows only four of six existing operations inspected, seven proposal calls, no accepted proposal, and no validation or plan. Four calls occurred after the proposal-repair allowance had already been exhausted. The final Ollama request returned HTTP 500; the daemon log does not establish an OOM or a definitive provider root cause. See the [full trace analysis](results/2026-11-18-second-light-trace-analysis.md).

Two runner/measurement issues were separated into reviewable changes: [PR #42](https://github.com/mojtaba-arvin/agent-native/pull/42) makes repair-budget exhaustion terminal before another model turn; [PR #43](https://github.com/mojtaba-arvin/agent-native/pull/43) preserves actual monotonic start, tool-call, and finish timestamps. The historical artifact is immutable, and the old aggregate `wall_clock_seconds` value is not valid; use the run record's `duration_ms` (1,416.776 seconds) until corrected telemetry is merged and verified.


## E-007 proposal representation prototype

The 2×2 proposal-representation/base-disclosure protocol is documented in [the factorial study](../../research/e007-proposal-surface-factorial.md). An isolated, non-default trusted materializer now exists in `delta_materializer.py`. It accepts exactly one `add_operation` change against the exact current trusted base, materializes a full canonical IR snapshot, verifies that service/types/existing operations are unchanged, and returns the canonical change-set hash plus a separate normalized-intent digest. Its 12 deterministic adversarial tests pass as part of the 75-test E-007 suite ([CI 44277104454](https://github.com/mojtaba-arvin/agent-native/actions/runs/44277104454)).

The opt-in Gateway delta mode is now integrated behind `proposal_mode="delta"` ([PR #48](https://github.com/mojtaba-arvin/agent-native/pull/48)); it replaces the model-visible snapshot tool with `service.propose_delta`, materializes from trusted current service state, binds the exact base revision, and re-checks freshness at validation and planning. It is limited to one read-only `GET` operation with `repository.read` / `items.read`, and rejects any apply callback. The E-009 Gateway suite passes 99 tests ([CI 44278230158](https://github.com/mojtaba-arvin/agent-native/actions/runs/44278230158)).

This mode is not yet wired into `local_agent.py` or the E-007 runner, and no real model has used it. Full-snapshot remains the default. The v1 four-cell factorial (snapshot/delta × per-operation/upfront-full delivery) has run and failed acceptance; v2 is a separately versioned protocol rerun pending its registry event and Gateway dispatch. Minimal-disclosure delta remains exploratory treatment E.
