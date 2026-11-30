# Temporal and LangGraph orchestration adapter design

Status: proposed design; no framework dependency or executable integration is introduced.

## 1. Shared boundary

Temporal and LangGraph are optional orchestration clients. Neither is an authorization server, policy engine, durable job database, or audit authority. Both call the same authenticated Agent Native HTTP control plane.

The trusted request path remains:

`bounded parse → principal resolution → authorization → validation → handler → one durable final audit → response`

The control plane alone resolves the principal and tenant, evaluates default-deny capabilities, validates request contracts, applies idempotency, commits job/outbox/audit state, and emits the final audit record. Framework metadata, graph state, workflow input, checkpoint data, and model-generated tool arguments are untrusted.

Adapter responsibilities:
- Translate orchestration intent into the stable control-plane request/response contract
- Carry opaque correlation identifiers and an idempotency key
- Preserve stable error codes and distinguish retryable transport failures from terminal contract/security failures
- Request durable cancellation through the control plane
- Avoid direct database, queue, audit-store, or policy-store access

Adapters must not mint principals, add capabilities, rewrite tenant identity, skip validation, create a second audit trail that claims to be authoritative, or call internal handlers directly.

## 2. Framework-neutral contract

Conceptual operations:

| Operation | Control-plane interaction | Adapter rule |
| --- | --- | --- |
| submit | `POST /items/rebuild` | Send a stable idempotency key; accept only a durable ticket response |
| inspect | `GET /jobs/{id}` | Treat returned state as authoritative |
| cancel | `POST /jobs/{id}/cancel` | Do not equate local workflow cancellation with durable job cancellation |
| validate plan | `POST /control/validate-plan` | Read-only preflight; does not grant later execution authority |
| timeout | Pinned request deadline and control-plane error | Do not silently extend or invent candidate-specific deadlines |
| retry | Repeat the same operation with the same idempotency key | Retry only explicitly transient failures; never retry authorization or validation failures as a way to bypass them |

The adapter may keep local orchestration events for debugging, but they are not substitutes for the single final request audit record committed by Agent Native before the HTTP response.

## 3. Temporal mapping

### Workflow code

Workflow code is deterministic orchestration only:
- Validate the shape of workflow input without treating it as authorization.
- Record an opaque request correlation ID, idempotency key, and eventual control-plane job ID.
- Schedule activities; do not perform HTTP, database, queue, clock, random, or filesystem side effects directly in workflow code.
- Use deterministic workflow timers and explicit retry policies.
- Preserve the original idempotency key across workflow replay and activity retry.

### Activities

Activities are the only boundary for network effects:
- `SubmitJob` calls the authenticated submit endpoint and persists the returned opaque job ID in workflow state.
- `InspectJob` polls the authoritative job endpoint; local activity output never overrides server state.
- `CancelJob` calls the durable cancellation endpoint and waits for its authoritative state transition.
- Each activity sends the same idempotency key for the same logical submission. A new key means a new logical request and must be an explicit caller decision.

Transient network errors may be retried under a pinned policy. `UNAUTHENTICATED`, `FORBIDDEN`, `INVALID_INPUT`, `CONFLICT`, and `AUDIT_UNAVAILABLE` are not blind-retry signals. In particular, audit unavailability must not cause the workflow to report success.

### Cancellation and recovery

A Temporal cancellation request first invokes the control-plane cancellation operation for an admitted job. Workflow cancellation is acknowledged only after the control plane reports the durable cancellation outcome or an explicit terminal error. If the client disconnects after durable admission, the job remains durable and inspectable. Replay must not create a second job.

## 4. LangGraph mapping

### Graph state

Graph state is orchestration data, not authority. Allowed examples:
- opaque request and job IDs
- tenant/principal references used only for correlation, never as self-authenticating claims
- validated plan output returned by the control plane
- current node, retry counter, deadline, and human-approval correlation

Forbidden authority-bearing assumptions:
- a state field such as `is_admin`, `authorized`, or `tenant_id` cannot grant permission
- a checkpoint cannot prove that a capability remains valid
- model-produced tool arguments cannot select a principal, tenant, secret, or privileged effect
- graph checkpoint persistence is not the final audit store

### Nodes and interrupts

Nodes are thin API clients:
- planning nodes call the validate-plan endpoint and preserve its non-mutating result
- submission nodes call the durable submit endpoint with an idempotency key
- observation nodes query job state
- cancellation nodes request durable cancellation

Human approval is represented as an explicit graph interrupt/resume boundary. Approval data is bound to the exact proposed operation and trusted human identity outside model-controlled graph state. Resuming a graph does not bypass fresh control-plane authorization.

### Checkpoints and retries

Checkpoint writes support graph recovery only. They do not create or complete a job. On resume, nodes re-read authoritative job state. Retries reuse the same idempotency key for the same logical operation and preserve stable error classification. No node accesses the database, queue, audit table, or internal runtime objects directly.

## 5. Error and security contract

- `UNAUTHENTICATED` and `FORBIDDEN`: terminal for the current request; do not retry with altered identity claims.
- `INVALID_INPUT`: terminal until the caller explicitly changes the input.
- `CONFLICT`: surface the conflict; do not silently mint a new idempotency key.
- `AUDIT_UNAVAILABLE`: no success may be reported; retain failure and reconcile by inspecting authoritative state.
- timeout/connection loss after submit: inspect using the same idempotency key or returned job ID before deciding whether to resubmit.
- tenant isolation is enforced by the control plane, not by graph/workflow filters.
- secrets are obtained only through a separately trusted credential mechanism; never store raw credentials in workflow history, graph checkpoints, traces, or model-visible state.

## 6. Out of scope

This design does not select Temporal or LangGraph, compare their performance, add a runtime dependency, enable mutation/apply, change D-0016, change the official Rust/Go candidate set, or reopen WASI/BEAM. It is an optional integration design and is not a v0.1 runtime acceptance gate.
