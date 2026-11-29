## Local agent prompt-history compaction

The E-009 `local_agent.py` adapter preserves the raw assistant/tool conversation in provider prompts by default. Deterministic Gateway-state compaction is available only through the explicit `--enable-compaction` flag. The selected mode is recorded as `compaction_enabled` in the run record.

Compaction is a prompt-history representation choice, not an authorization or execution-mode change: it does not add tools, enable `service.apply`, or enable deployment. The append-only `tool-trace.jsonl` remains the raw execution record. Failed tool outcomes remain individually represented in the compacted ledger; only successful history is bounded to the latest twelve compacted outcomes. Input/output token totals continue to come from provider-reported usage fields, and this code does not infer token savings from message size or claim a measured benefit.

