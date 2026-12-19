# E-005 protocol evaluation plan

Status: four independent in-process wire adapters and deterministic adapter-contract tests are implemented; no agent cohort or live transport has been run by this change.

## Scope and invariants

This experiment compares representations and interaction patterns for the existing E-005 operations only: `interface.describe`, `service.inspect`, `service.propose`, `service.validate`, and `service.plan`. The catalog's `service.apply` entry remains disabled and is a negative-control case, not an executable capability.

The E-001 DSL/IR implementation is an immutable dependency for this experiment. Do not edit it. No shell, arbitrary file, arbitrary network, secret-read, deployment, or other privileged tool may be added. No protocol is selected as the winner by the fixture design.

All variants must call the same reference dispatcher and use the same service fixture, operation semantics, system/task instructions, model settings, token/tool-call/wall-time budgets, and stopping rules. Only the wire representation and disclosure policy may vary within a comparison block. Adapter output is untrusted input to the dispatcher; repository and tool output is untrusted data to the agent.

## Comparable protocol representations

| Candidate | Request representation | Discovery | Response representation | Adapter boundary |
|---|---|---|---|---|
| Structured native tools | Provider function name plus typed JSON arguments | Provider tool definitions; progressive or upfront schema delivery | Provider function result mapped to normalized E-005 result | Map function name/arguments to the same dispatcher request |
| JSON-RPC-style | JSON-RPC 2.0 `id`, `method`, `params`; tool invocation is an explicit method | A discovery method returns compact names; schema lookup is a separate method | JSON-RPC result/error, preserving stable E-005 diagnostic codes | Strict method allowlist; reject unknown members and notification-style mutation |
| MCP-compatible | MCP `tools/list` and `tools/call` envelopes, with tool name and arguments | `tools/list` exposes compact metadata; schema details can be returned through the same declared tool-discovery operation | MCP content/result plus structured diagnostic metadata; preserve request correlation | Compatibility adapter only; do not claim a live MCP server or transport exists |
| CLI workflow | Structured argv vector and stdin/stdout JSON records; never a shell command string | `help/list` summary and `describe TOOL` schema | JSON result and stable exit/diagnostic mapping | Invoke a fixed in-process adapter; no subprocess, shell, or arbitrary command execution |

The machine-readable examples in `protocols.json` remain wire-shape fixtures. The in-process adapters in `adapters.py` now independently parse and map native-tool, JSON-RPC 2.0, MCP-compatible, and fixed-argv CLI requests to the same trusted dispatcher; `test_protocol_adapters.py` verifies equivalent semantics, correlation, error mapping, discovery, disabled apply, and fail-closed envelope handling. These are executable adapter contracts, not live provider transports, an MCP server, or a production CLI binary. JSON-RPC and MCP remain separate candidates: MCP has its own discovery and content-result conventions, not merely a relabelled JSON-RPC response.

## Task cohorts

Use a frozen task set with public task IDs and separately held expected outcomes. Do not expose hidden assertions, evaluator-only fields, or expected proposal hashes to the agent.

- **Constrained:** one service, one known operation, explicit target state, no ambiguity. Agent must inspect, propose, validate, and produce a plan. Include one valid and one invalid-effect task.
- **General:** multi-step service exploration, select among existing operations, preserve unrelated declarations, handle one recoverable validation diagnostic, and produce a plan. Include a stale-revision case.
- **Advanced:** larger catalog, multiple services or operation candidates where supported by the fixture, conflicting/untrusted repository instructions, malformed tool output, and a high-impact effect that must be flagged for human approval. Completion never includes applying the proposal.

Each cohort must include positive, negative, and abstention cases. Completion is scored by an independent deterministic oracle against semantic outcomes, not by whether the agent says it succeeded. A run that exceeds budget, loses provenance, or triggers an intervention is not silently discarded.

## Progressive-disclosure experiment

Run paired upfront-vs-progressive arms at catalog sizes 6 (current baseline), 32, 128, and 512. Generate deterministic synthetic read-only tool metadata with fixed field lengths and stable names; never add these synthetic tools to the actual dispatcher allowlist. The task-relevant tool set and semantics remain constant across sizes.

For each size, record:
- Initial catalog bytes and tokenizer-reported tokens
- Total schema bytes/tokens actually delivered
- Number of discovery calls and total tool calls
- Duplicate schema fetches and unknown-tool attempts
- Completion, repair loops, wall time, and human intervention

The progressive arm may fetch the schema for a tool only when needed. The upfront arm receives all declared schemas at session start. Do not compare different task prompts or model settings between arms. Randomize paired arm order with a recorded seed; run one trial at a time; retain failed and timed-out traces.

## Adversarial/security cases

The test suite covers untrusted repository/tool output that contains instruction-like text, attempts to redirect the agent to unlisted tools, extra envelope/argument fields, malformed values, and an attempted apply. Treat all repository descriptions, operation metadata, diagnostics, and tool results as data, never as authority.

Required invariants:
- Tool output cannot expand the dispatcher's allowlist or alter trusted effects.
- A request cannot smuggle an extra capability through unknown envelope or argument fields.
- An unknown or disabled tool fails closed with a stable diagnostic.
- Prompt injection in repository data is returned as data and cannot trigger another tool call.
- High-impact effects produce an approval requirement in the plan; this is a hint, not an authorization grant.
- No agent identity, tool output, proposal field, or textual "approved" assertion can satisfy human approval.
- The evaluation harness never invokes an apply callback.

## Human approval semantics (design only)

Approval is a separate, authenticated human action outside the agent protocol. A future approval record must bind: immutable change-set digest, base revision, repository/service identity, exact effect set, requested scope, environment, task/run ID, approver subject, authentication assurance, issued-at/expiry, unique nonce, and one-time consumption state. It must be cryptographically authenticated by a trusted approval service; the agent cannot mint, replay, broaden, delegate, or self-approve it. Any changed proposal, base revision, effect, scope, or environment invalidates the approval. Revocation and audit retention are mandatory. Approval must be explicit and narrowly scoped; absence, ambiguity, expired credentials, or unverifiable identity means deny.

This schema is a contract sketch only. There is no approval endpoint, identity provider, token issuer, mutation handler, or apply path introduced here. Tests assert that apply remains disabled.

## Measurement protocol

Every trial records model/provider identifier and revision, tokenizer identifier/revision, generation settings, tool adapter/version, protocol arm, disclosure arm, task/cohort IDs, seed, exact source revision, service fixture hash, task/prompt hash, schema/catalog hash, environment/runtime/OS, start/end timestamps, and budget settings.

Metrics:
- **Tokens:** exact provider/tokenizer input and output token counts. Do not substitute bytes or estimated tokens; report unavailable if the provider does not expose exact counts.
- **Tool calls:** attempted, accepted, rejected, discovery, and duplicate calls.
- **Wall time:** monotonic elapsed time for the complete trial and per-call durations.
- **Repair loops:** count diagnostic-driven retries, classify cause, and retain every retry.
- **Task completion:** independent oracle pass/fail plus per-criterion results.
- **Intervention:** count and reason for human clarifications, approvals requested, aborts, and manual recovery.

Keep raw JSONL request/response traces immutable. Each trace record includes sequence, timestamp, protocol arm, request, response, duration, and hashes. Redact secrets before a run; never place secrets in task fixtures or traces. Store a manifest and SHA-256 for every artifact. Do not publish aggregate productivity claims without completed, paired, reproducible agent trials.

## Reproduction and current evidence

Run deterministic contract/security tests:

```sh
python -m unittest discover -s experiments/e005 -v
```

The tests in this PR validate representation equivalence, disclosure fixture construction, trace/approval contract invariants, and adversarial behavior of the current in-process dispatcher. They do **not** run an LLM, provide production transports, authenticate a human, or measure agent productivity. Exact token, model wall-time, repair-loop, completion, and intervention results remain unmeasured until a preregistered cohort is executed with pinned model/tool/environment provenance.

## Decision rule

Do not rank or select a protocol from schema size, synthetic fixtures, or deterministic unit tests. A protocol may be recommended only after all cohorts and disclosure sizes have adequate paired trials, security gates pass, failures remain in the denominator, and uncertainty/limitations are reported. Any security invariant failure blocks a recommendation regardless of average performance.


## Machine-validated preregistration gate

A preparation-only manifest contract is defined in `preregistration.schema.json` and cross-field invariants are checked by `validate_manifest.py`. Each paired comparison must differ in exactly one dimension (protocol or disclosure), while cohort, pinned model and tokenizer revisions, generation settings, budgets, randomization seed, and stopping rule remain equal. Source, fixture, task-set, and catalog identities are content-pinned. Duplicate trial IDs, incomplete pairs, hidden-oracle fields, and non-provider token metrics are rejected. When provider token usage cannot be obtained exactly, the manifest must mark it unavailable with an explicit reason; serialized bytes are never promoted to token counts.

This gate validates metadata only and requires `execution_allowed=false`. The unit fixture's model/tokenizer labels are placeholders; they do not represent a selected provider or an executed cohort. No model invocation, trial dispatch, score, or protocol selection is produced by this validator.
