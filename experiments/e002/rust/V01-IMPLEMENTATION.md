# Rust v0.1 control-plane implementation — Attempt 1

Status: implementation in progress; this document does not claim #483 acceptance or runtime conformance.

## Implemented slice

The new `v01` Rust module introduces a candidate-neutral request lifecycle core with these normative stages:

`bounded_parse → principal_resolution → authorization → validation → handler_execution → single_durable_audit → response`

The implementation currently covers:

- bounded request-body parsing (1 MiB), top-level object enforcement, JSON validity, nesting bound, and duplicate-key rejection after JSON string escape decoding;
- an HTTP/1.1 route table for all seven v0.1 operations, path-parameter extraction, strict content-length/content-type framing, transfer-encoding rejection, trace-ID validation, JSON response envelopes, and lifecycle-core dispatch through dependency injection;
- trusted principal resolution from signed AN-CAP-V1 bearer credentials, with signing-key configuration supplied by `AGENT_NATIVE_TOKEN_HMAC_KEY_HEX`, fail-closed handling for malformed/expired/tampered tokens, and retention of tenant and capability-grant claims for authorization;
- explicit request state fields for principal, tenant, route, authorization, validation, admission, execution, and audit timestamp;
- principal-resolution failure and default-deny authorization outcomes;
- validation only after authorization returns allow;
- handler execution only after validation passes;
- one final audit commit attempt after the handler outcome and before a response;
- fail-closed `AUDIT_UNAVAILABLE` behavior with no response stage or audit timestamp when durable commit fails;
- a durable-effect handoff that requires job admission and its final audit to be committed atomically by the storage adapter.

## Not yet implemented

This is a lifecycle core, not the complete Rust candidate. The HTTP route table and bounded HTTP/1.1 transport adapter are implemented in `src/v01_http.rs`; they map all seven registered operations, enforce body/header framing limits, validate trace IDs, and dispatch through the lifecycle core using injected dependencies. The trusted principal/token slice is now implemented in `src/v01_identity.rs`: it reads the deployment-provided `AGENT_NATIVE_TOKEN_HMAC_KEY_HEX`, verifies the existing AN-CAP-V1 HMAC-SHA256 bearer contract, and resolves authenticated principal, tenant, expiry, and capability grants. The HTTP router is not yet mounted into the executable because policy wiring, business handlers, and the v0.1 PostgreSQL adapter remain separate slices. PostgreSQL implementation of the v0.1 audit schema and item operations, end-to-end conformance, cancellation/crash-restart tests, and matched raw workload traces remain outstanding. The existing T16 product path is not treated as the v0.1 implementation.

## Evidence boundary

No benchmark, candidate comparison, weighted score, winner selection, capacity claim, or D-0016 change is made by this work. The Rust implementation must pass the registered workload and continuous E-004/E-007 gates before #483 can be accepted. Attempt 1 is the active Rust implementation attempt; failed evidence will be retained rather than overwritten.
