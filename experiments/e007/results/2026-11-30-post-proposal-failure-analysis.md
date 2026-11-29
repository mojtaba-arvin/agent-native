# E-007 post-proposal failure analysis

**Tracking:** [Issue #61](https://github.com/mojtaba-arvin/agent-native/issues/61)  
**Historical source branch:** `research/e007-post-proposal-failure-analysis`  
**Integration base:** `research/reboot-core`  
**Scope:** forensic analysis of three immutable GitHub Actions artifacts. This is diagnostic evidence, not an E-007 acceptance result.

## Executive finding

The evidence shows three distinct failure modes. They must not be collapsed into a generic timeout or provider failure:

1. **Run 44149712970:** the Gateway accepted an exact-preserving proposal, but the next model turn did not finish prompt prefill before the global 1,800-second deadline. No validate call was emitted.
2. **Run 44189163401:** the model repeated the same empty `service.inspect` arguments; the runner stopped after the second `ARGUMENTS_REQUIRED`. The run ended after 267.785 seconds, far below its 3,000-second wall ceiling.
3. **Run 44354856148:** the provider produced malformed/incomplete `agent.invoke` arguments at exactly the 2,048-token per-request generation limit. This is consistent with output truncation, but does not establish OOM or prove that every cohort cell would fail identically.

No run completed propose → valid validate → safe matching plan. None called apply. No further resource-budget increase is justified by these artifacts.

## Evidence and provenance

| Run / artifact | Pinned source | Artifact ZIP SHA-256 | Observed classification |
|---|---|---|---|
| [44149712970](https://github.com/mojtaba-arvin/agent-native/actions/runs/44149712970) / [14360782135](https://github.com/mojtaba-arvin/agent-native/actions/runs/44149712970/artifacts/14360782135) | `cb640a2db1fe35ff9f5065abff8399ed5a3422ba` | `06fd832de2b27283f4b9855dd249e4c6eaed0ed6471441415480ed3fd146cfe6` | Proposal accepted; post-proposal prefill incomplete at wall deadline |
| [44189163401](https://github.com/mojtaba-arvin/agent-native/actions/runs/44189163401) / [14376970288](https://github.com/mojtaba-arvin/agent-native/actions/runs/44189163401/artifacts/14376970288) | `32ede5a7f63584784143851b7c4f9c5a72d30084` | `6682af0eea49729d7f398dc4b102ddb9da68932438ba7e7def5537c276222aad` | Repeated invalid tool arguments |
| [44354856148](https://github.com/mojtaba-arvin/agent-native/actions/runs/44354856148) / [14454630854](https://github.com/mojtaba-arvin/agent-native/actions/runs/44354856148/artifacts/14454630854) | `f5194abecb62c7773d5b66de742f3a75284d4956` | `27171aba4946400e21ffe58741319d86d309877739772806cc58ebb3674003f0` | Malformed provider tool-call arguments at output cap |

The ZIP digests above identify the exact downloaded artifact bytes used for this analysis. The original artifacts are not modified. Re-run the analyzer against the downloaded ZIPs to independently reproduce the structured counts and selected log observations.

## Run 44149712970 — proposal accepted, continuation did not complete

**Observed facts**

- Model/configuration: `qwen3:8b`, Ollama, temperature 0, seed 42, top-p 1, context 8,192, per-request `num_predict=2048`.
- One attempt; 1,800.116 seconds; 65,692 input tokens; 3,171 output tokens; 15 completed tool calls.
- Six of six existing operations were inspected.
- Proposal 1 was rejected with `INSPECTION_INCOMPLETE`.
- Proposal 2 was rejected with `IR_PRESERVATION_MISMATCH`.
- Proposal 3 was accepted. Its change-set ID was `0f3c1ffab2fd1aa73e311513879ff305858cc8b1bce3942462450f0d5f4a4def`.
- The accepted proposal preserved the existing service/type declarations and all six operation objects in original order, and added the requested seventh operation.
- The accepted Gateway response's next action was `service.validate with the change_set_id`.
- The tool trace contains no `service.validate`, `service.plan`, or `service.apply` request. The final candidate wrapper was not emitted.
- Ollama logged a subsequent prompt of 7,734 tokens. The final recorded prefill checkpoints were 1,024, 2,048, 3,072, and 4,096 processed prompt tokens, with rates declining from 20.09 to 17.04 tokens/second. The cache log then reported 4,860 tokens retained/processed; the request was cancelled and the HTTP endpoint logged 500 at the global wall boundary.
- The provider-response JSONL contains 15 completed responses; it has no completed response for that post-proposal continuation turn.
- The run result records `provider_transport_failure`, but that raw label alone does not identify the cause. The Ollama log correlates the terminal HTTP 500 with runner cancellation at the wall deadline.

**Interpretation**

The evidence supports `prefill_not_completed_at_wall_deadline`. It does not show the model decoding and refusing the validate instruction, forgetting the proposal, or choosing not to validate. It also cannot prove that the model would have validated if the request had completed.

The reported 2.38 tokens/second in the daemon log is generation/decode throughput from the preceding completed request, not the prefill rate for the final request. The final request's logged prefill checkpoints are approximately 17–20 tokens/second. The two measurements must not be conflated.

## Run 44189163401 — repeated malformed tool arguments

**Observed facts**

- Model/configuration: `qwen3:8b`, context 16,384, wall ceiling 3,000 seconds.
- One attempt; 267.785 seconds; 5,418 input tokens; 78 output tokens; two tool calls.
- Both tool calls were `service.inspect` with empty `arguments: {}`.
- Both Gateway responses returned `ARGUMENTS_REQUIRED`.
- The runner terminated on `repeated_invalid_tool_call`.
- No successful inspection, proposal, validation, plan, or apply occurred.
- The result records complete token telemetry and no budget exhaustion.

**Interpretation**

This is an observed repeated agent/tool-contract failure, not a deadline timeout, provider transport failure, or resource-budget stop. Increasing the wall budget would not address the observed repeated invalid arguments.

## Run 44354856148 — per-request output boundary diagnostic

**Observed facts**

- The one-cell diagnostic used the same frozen `num_predict=2048` per-request generation cap as the A–D manifest.
- The tool trace contains seven calls: initial discovery/inspection, one runner prevalidation rejection for an unknown catalog operation, a `service.propose` call rejected with `ARGUMENTS_REQUIRED`, then another proposal rejected with `INSPECTION_INCOMPLETE`.
- No candidate, validation, safe plan, or apply was produced.
- The result records 19,781 input tokens, 1,625 reported output tokens, 1,828.776 seconds, and `provider_http_500` with the detail `unexpected end of JSON input` for `agent.invoke` tool-call arguments.
- The Ollama log records `n_gen = 2048` and an HTTP 500 for the final request.
- The server log does not show an OOM marker.

**Interpretation**

The exact per-request generation ceiling and malformed/incomplete JSON are consistent with truncation at the provider generation boundary. This is a supported hypothesis, not proof of the internal cause of the HTTP 500. The evidence does not establish OOM, a generic network outage, or a deterministic outcome for every factorial cell.

## Deadlines, retries, and tool outcomes

- The 1,800-second run had three proposal attempts: two Gateway rejections followed by one accepted proposal. The proposal repair budget was not exhausted; the run ended during the next model turn.
- The 3,000-second run did not consume its wall allowance. It stopped after the same invalid tool call repeated.
- The 1,800-second raw `provider_transport_failure` must be preserved verbatim while the derived phase classification records deadline cancellation. Do not rewrite the historical result artifact.
- The 44354856148 `provider_http_500` detail is retained. The `num_predict` boundary is a plausible explanation, not a proven server root cause.
- No automatic runner-invoked validation should be introduced into the same experimental arm: it would measure orchestrator-driven continuation, not autonomous model tool selection.
- A later control arm may test automatic validation, but it must be labelled separately and cannot count as model-invoked validation.

## Hypotheses and discriminating tests

| Hypothesis | Current status | Discriminating test |
|---|---|---|
| Repeated conversation-prefix growth made the post-proposal turn too expensive to prefill | Plausible; one run shows a 7,734-token prompt and incomplete prefill | Compare bounded prompt-state representations using identical task/model settings and exact prompt hashes |
| The 2,048-token per-request output cap caused malformed tool arguments | Supported by cap coincidence and incomplete JSON, not proven | A short, preregistered provider diagnostic that varies only the per-request generation cap while preserving total budgets |
| Empty-argument repetition reflects schema/prompt adherence failure | Directly observed in one run | Deterministic provider-double tests for missing required args, identical repeat, and structured repair |
| A transient provider outage caused either HTTP 500 | Not established | Preserve exact response body, daemon logs, and timing; distinguish server error from runner cancellation |

## Reproducibility

The standard-library analyzer reads the immutable workflow ZIPs directly; it does not rewrite or reclassify their contents.

```bash
python experiments/e007/analyze_post_proposal_failures.py \
  --artifact 14360782135=/path/to/github-actions-artifact-14360782135.zip \
  --artifact 14376970288=/path/to/github-actions-artifact-14376970288.zip \
  --artifact 14454630854=/path/to/github-actions-artifact-14454630854.zip \
  --output /tmp/e007-post-proposal-analysis.json

python -m unittest discover -s experiments/e007 -p 'test_post_proposal_analysis.py'
```

The analyzer reports source values and trace/log observations. It intentionally does not infer a provider root cause, task acceptance, or model capability from an HTTP status or an incomplete run.

## Decision

Keep the existing Qwen3 budgets and A–D manifest frozen. Do not dispatch another unchanged cohort or increase wall/context/token budgets on the strength of these traces. First validate prompt-state compaction and tool-schema agreement deterministically, and preregister any changed provider-boundary diagnostic separately. E-007 Issue #61 remains open until the required matched cohort is manually dispatched and independently audited through same-hash propose → valid validate → safe plan with no apply.
