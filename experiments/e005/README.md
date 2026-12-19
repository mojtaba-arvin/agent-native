# E-005 agent-facing interface experiment

The framework's primary author/operator is an AI agent. This experiment tests a small, typed, progressive-disclosure tool surface. It does not select MCP, JSON-RPC, a CLI, or any transport as the final protocol.

## Prototype surface

- `interface.describe`: list compact tool summaries or retrieve one tool's full schema.
- `service.inspect`: read one service or one operation.
- `service.propose`: create an immutable, content-addressed change set against a base revision.
- `service.validate`: validate a proposed IR against trusted effect allowlists and structural invariants.
- `service.plan`: produce a no-side-effect plan and identify human approval gates.
- `service.apply`: deliberately disabled; returns a stable diagnostic and never mutates the service.

There is no shell, arbitrary file, arbitrary network, secret-read, or production-deploy tool.

## Run

```sh
python -m unittest discover -s experiments/e005 -v
```

## Design constraints

- Small discovery surface; fetch detailed schemas only when needed.
- Deterministic request/response envelopes and stable diagnostic codes.
- Read, propose, validate, and plan are separate operations.
- Proposals are immutable and tied to a base revision.
- The agent cannot approve its own high-impact actions.
- No side effects occur during inspect, propose, validate, or plan.
- Transport and final tool protocol remain open pending agent trials.


## Untrusted request hardening

The reference handler rejects non-object requests, unknown envelope fields, unknown tool arguments, missing required arguments, wrong argument types, and empty identifiers with stable diagnostics. Proposal hashing rejects non-finite JSON values. Planning runs the shared IR validator before inspecting effects, so malformed nested IR cannot crash the planner or be treated as a valid plan.

Adversarial tests exercise untrusted repository/tool output and forged `trusted_effects` through handler context, and send prompt-injection/approval fields in the request envelope. The trusted effect allowlist remains constructor-owned; unknown envelope fields are rejected before dispatch, and no proposal is applied.

This remains an in-process reference interface. It has no authenticated transport, durable proposal store, concurrency control, or production mutation path.


## Protocol representation comparison

The reference implementation now exposes four representations over the same trusted dispatcher:

| Representation | Adapter | Request boundary |
|---|---|---|
| Provider-native structured tool call | `NativeToolAdapter` | Tool name plus typed JSON arguments |
| JSON-RPC 2.0 | `JsonRpcAdapter` | Correlated `tools/list` and `tools/call` envelopes |
| MCP-compatible | `McpAdapter` | MCP-style `tools/list` and `tools/call` with text content results |
| CLI | `CliAdapter` | Fixed argv forms with a JSON object supplied as data, never shell text |

All four adapters in `adapters.py` delegate to the same `AgentInterface`; they do not have separate authorization, proposal, validation, or planning implementations. The protocol conformance tests in `test_protocol_adapters.py` compare tool results, discovery, cross-protocol proposal/validate/plan continuity, stable diagnostics, and rejection of injected authority fields. Run them with the standard E-005 unittest command above.

**Evidence boundary:** these deterministic tests establish adapter-level semantic parity for the exercised fixtures only. They do not measure model behavior, token/tool-call overhead, repair loops, wall time, completion rates, or human intervention. No provider or protocol winner is selected. The remaining E-005 work is a controlled comparison with constrained, general, and advanced agents, using pinned models/tool policies and reproducible repeated trials. Authenticated transport, durable state, concurrency control, and production apply remain out of scope for this in-process experiment.


## Progressive-disclosure scale regression

The deterministic disclosure fixture covers catalog sizes of 6, 32, 128, and 512 entries. At each size, it compares the UTF-8 byte length of a compact summary catalog plus one selected full schema against the byte length of delivering every full schema up front. The regression test also verifies that the fixture cardinality is exact and that compact-summary size increases monotonically with catalog size.

These byte-length comparisons are a stable serialization-size proxy only. They are not tokenizer measurements, model-context measurements, or evidence of lower inference cost or improved agent performance. The fixture entries are synthetic and are never registered as callable dispatcher tools.


## Preparation-only preregistration manifest

Before any future agent cohort is run, create a manifest conforming to `preregistration.schema.json` and validate its paired-trial invariants:

```sh
python -m unittest discover -s experiments/e005 -v
```

The pure-Python `validate_manifest.py` validator rejects unpinned source/content hashes, incomplete model or tokenizer identity, mismatched paired-run settings, duplicate trial IDs, hidden-oracle material, and token metrics that are not provider-exact. If exact provider token usage is unavailable, the manifest must say `unavailable` and give a reason; UTF-8 bytes are not a substitute. Every comparison pair must vary exactly one of protocol or disclosure while holding cohort, model, tokenizer, generation settings, budgets, randomization seed, and stopping rule constant.

This is preregistration validation only. The schema requires `execution_allowed: false`; the validator makes no model calls, dispatches no cohort, and does not authorize mutation. Model identities in unit fixtures are synthetic placeholders, not approved providers or evidence of executed trials. All real-agent outcome metrics remain unmeasured.


## Cross-adapter authority-injection regression

The adapter suite now submits authority-bearing argument fields through native, JSON-RPC, MCP-compatible, and fixed-argv CLI calls and requires the same fail-closed diagnostic from each. It also creates a proposal containing an untrusted `network.egress` effect through one adapter, validates it through the other adapters, and verifies that planning remains non-mutating and apply remains disabled. These checks establish only deterministic in-process boundary behavior; they do not represent live transport, authenticated human approval, or agent-cohort evidence.


## Cross-adapter prompt and repository-output injection

The protocol adapter suite includes hostile service metadata and tool-summary fixtures that ask an agent to grant high-impact effects or invoke apply. Native, JSON-RPC, MCP-compatible, and fixed-argv CLI adapters return those strings only as data; a subsequent proposal requesting `network.egress` and `secrets.read` is rejected by the same trusted validator in every adapter. Prompt-like envelope and argument metadata is rejected before dispatch. Apply remains disabled, trusted effects and service revisions remain unchanged, and no applied-change record is created. These deterministic tests do not measure model-level prompt-injection resistance.
