# First Light evidence — 2026-11-18

**Conclusion: negative for the compaction hypothesis.** The preserved First Light failure is a repeated invalid operation-selection/tool call, not a next-turn prefill or context-window failure. Keep the optional E-009 prompt-history compaction disabled by default; do not merge the deferred PR #367 candidate on the basis of this run.

## Immutable source

- Workflow run: https://github.com/mojtaba-arvin/agent-native/actions/runs/44245011817
- Original artifact: https://github.com/mojtaba-arvin/agent-native/actions/runs/44245011817/artifacts/14401855931
- Artifact ID: `14401855931`
- Original ZIP SHA-256: `d2cc114dc764c863bf858d4c01d9f09b2562eaaab0add3a9c78a68769156bc02`
- Source revision: `e0facbd737876e1f648303ea5e448cb4994cfd89`
- Artifact expires on 2026-12-02; the core raw prompt-state, provider-response metadata, run record and tool trace are copied byte-for-byte into this directory. Their SHA-256 values are in `SHA256SUMS`.

## Observed failure

The Gateway first inspected the `catalog` service successfully. The model then called `service.inspect` for `get_item_by_normalized_name`, which was not present in the service's operation list. The Gateway returned `OPERATION_NOT_FOUND`. The same invalid operation request was repeated, and the runner stopped with `repeated_invalid_tool_call`.

There were three provider responses and three Gateway tool calls: one successful service inspection and two identical unknown-operation failures. No proposal, validation, plan, or apply occurred.

## Prefill and context evidence

- First prompt: 2,690 prompt tokens; 229.52371 seconds prefill (11.72 tokens/s).
- Second and third prompt totals: 2,993 and 3,052 tokens; only 309 and 107 tokens were uncached, respectively.
- Total input: 8,735 tokens against a 120,000-token budget.
- Context limit: 16,384 tokens.
- Output: 159 tokens against a 6,000-token budget.
- Run duration: 330.583 seconds against a 3,000-second wall budget.
- The prompt-state artifact contains a Gateway-derived compact state ledger. Compaction/state summarization was already active in this run.

The initial prefill was slow, but it completed. The subsequent failure was a repeated request for an operation that did not exist. There is no context-window exhaustion, next-turn prefill failure, or prompt-size budget failure in the preserved trace. The evidence therefore does not justify compaction as a remedy for this failure, and it does not demonstrate a compaction benefit.

## Runtime provenance

Ollama server version 0.40.16; llama-server build `6c01da627`; Qwen3 8B tag short ID `500a1f067a9f`; model blob SHA-256 `a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f`; CPU inference on AMD EPYC 7763, 15.6 GiB host memory, four process-visible logical CPUs and two llama threads.

## Decision

Issue #425's negative-conclusion acceptance is met:
- immutable source artifact and provenance are independently verifiable;
- deterministic raw trace identifies the actual failure class;
- the failure is not a prefill/context-window failure;
- compaction remains disabled by default and the deferred candidate PR #367 remains unmerged.

Close Issue #425. Any future compaction work requires a distinct, preregistered paired comparison with prompt hashes, cached/uncached token counts, prefill timings and lifecycle outcomes. No model run was dispatched for this audit. `service.apply` remains disabled.
