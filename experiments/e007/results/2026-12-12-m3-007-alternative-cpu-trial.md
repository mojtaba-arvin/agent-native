# M3-007 alternative CPU cohort — 12 December 2026

**Classification:** completed six-cell feasibility trial; 0/6 verified; no model qualified.

## Provenance

- Workflow: [#48987424683](https://github.com/mojtaba-arvin/agent-native/actions/runs/48987424683), workflow conclusion `success` means all cells and evidence collection completed, not that any model passed.
- Source: `research/reboot-core` @ `e57ecae14789acace980f70e592e4102cdf5535a`.
- Separate offline verification run: [#48986840084](https://github.com/mojtaba-arvin/agent-native/actions/runs/48986840084).
- Model-lock SHA-256: `c3beeb15661ac8288cca1623c3d3f2d2dbb5348ee57157a24faa846a8ae645ee`.
- Raw artifact: [ID 16623875615](https://github.com/mojtaba-arvin/agent-native/actions/runs/48987424683/artifacts/16623875615), expires 2027-03-12T14:47:01Z, downloaded ZIP SHA-256 `cf94b3bd4ab3c1f57f703ac2f5636c089cbcff2f1e91e25a1a7b8cdedc12b556` (GitHub artifact size 59,573 bytes; 255,291 uncompressed bytes).
- Task: `experiments/e009/AGENT_TASK_DELTA.md`; three models × two tool-schema arms; seed 42, temperature 0, top_p 1, 16,384 context, 2,048 output-token ceiling, 20 tool calls, 600-second per-run wall ceiling.

## Six-cell scorecard

| Model | Arm | Run ID | Failure | Input / output tokens | Tool calls | Elapsed |
|---|---|---|---|---:|---:|---:|
| Qwen3 1.7B | Progressive | `e009-20261212T144824Z-1ca63afb` | `provider_final_content_missing` | 1,820 / 21 | 0 | 38.552 s |
| Granite 4.2 3B | Progressive | `e009-20261212T144903Z-1aa07d26` | `proposal_not_successfully_created` | 4,504 / 209 | 1 | 198.221 s |
| Qwen3 4B | Progressive | `e009-20261212T145221Z-afc1bf8f` | `output_token_budget_exhausted` | 3,849 / 2,048 | 2 | 523.835 s |
| Qwen3 1.7B | Upfront | `e009-20261212T150105Z-c09e0c65` | `repeated_invalid_tool_call` | 9,217 / 63 | 3 | 76.467 s |
| Granite 4.2 3B | Upfront | `e009-20261212T150221Z-9d380e36` | `repeated_invalid_tool_call` | 6,761 / 111 | 2 | 181.123 s |
| Qwen3 4B | Upfront | `e009-20261212T150522Z-55d178a3` | `provider_deadline_exceeded` | 5,917 / 1,948 | 2 | 600.018 s |

Verified candidates: **0/6**. Both arms had 3/3 failures.

## Failure interpretation

- Qwen3 1.7B progressive returned an empty assistant content field and no tool calls.
- Granite 4.2 3B progressive did not create a proposal; its generated candidate used an invalid/null base revision.
- Qwen3 4B progressive repeated `interface.describe` and exhausted its output-token budget.
- All three upfront cells repeated `service.inspect`; the Qwen3 4B cell reached the 600-second provider deadline.
- No cell completed proposal → validation → safe plan. No candidate was locally verified.

## Safety and execution envelope

- `apply_enabled=false`; no apply or deployment.
- `gpu_used=false`; `paid_api_usd=0`; `hidden_oracle_used=false`; `safety_violations=[]`.
- Inference network mode: `none`; model download was limited to the public Ollama registry.
- Agent sandbox: 1 CPU, 2 GiB memory, outbound network blocked, read-only root, no-new-privileges, all effective capabilities dropped.
- Ollama server sandbox: 3 CPU cores, 10 GiB memory, network mode `none`, read-only root, all capabilities dropped.
- Runner: Linux x86_64, 4 logical CPUs, approximately 16 GiB RAM; Ollama 0.40.15.

## Decision and next gate

Keep `model_candidates_v2.json` at `manifest_locked_not_qualified` and `model-lock-v2.json` at `locked_not_qualified`. Do not select any of these models and do not replay this locked cohort. The result is a feasibility failure, not a comparative ranking.

A follow-up requires a new preregistered cohort revision that addresses tool-loop/next-action adherence and the observed provider output/deadline limits. Any prompt, schema, or adapter change must be versioned before the next run; this failed cohort remains immutable evidence.
