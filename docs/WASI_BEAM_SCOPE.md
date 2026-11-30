# WASI and BEAM: Post-v0.1 Evaluation Scope

**Status:** deferred research; neither is a v0.1 T02 runtime candidate  
**Decision boundary:** [v0.1 runtime scope](decisions/v0.1-runtime-scope.md)  
**Canonical v1 rule:** [V1_PLAN.md](V1_PLAN.md)

## Why these are deferred

T02 compares two implementations of the same v0.1 service runtime contract: Rust/Tokio + Hyper and Go/net/http. WASI P2 and BEAM are not equivalent peer candidates for that score:

- WASI P2 is a component/sandbox execution substrate whose security and resource boundary depends on a trusted host. The host's authentication, listener, network, storage, filesystem, and resource-control work must be included in any end-to-end evaluation.
- BEAM/OTP is a VM and supervision/concurrency environment. Its value proposition is fault isolation and supervision, not a like-for-like replacement for the Rust/Go request runtime under the T02 score.

The repository's V1_PLAN places both outside the v0.1 scope. Their existing E-002 issues remain open; this document defers them rather than deleting their research value or changing their acceptance criteria.

## WASI P2 re-entry conditions

Start a new WASI evaluation only when all of the following are true:

1. A concrete product or customer requirement calls for untrusted component execution, tenant isolation, or portable sandboxed extensions that cannot be met adequately by the selected v0.1 runtime and its existing trusted boundaries.
2. A versioned host/guest contract identifies exactly which operations execute in the guest and which authority remains host-owned.
3. The host owns authentication, principal/tenant resolution, capability enforcement, listener/TLS, network egress policy, storage credentials, filesystem preopens, resource limits, cancellation, and lifecycle.
4. Adversarial tests prove guest-controlled inputs and component output cannot grant host authority or escape declared resource/network/filesystem limits.
5. The benchmark accounts for the complete host + guest + storage path, including CPU, memory, I/O, startup, and tail latency.
6. A separate preregistration defines the workload, thresholds, toolchain/component/host versions, repetitions, and decision rule before measurement.

A command-component compile/run smoke or guest-only benchmark is not sufficient evidence for production host support.

## BEAM/OTP re-entry conditions

Start a BEAM evaluation only when all of the following are true:

1. A concrete product requirement needs actor-style supervision, process isolation, or distributed fault containment beyond the selected v0.1 runtime's demonstrated recovery model.
2. The proposed boundary is explicit: whether BEAM is a separate supervised service, a worker subsystem, or a reference implementation. Do not mix these roles into a single runtime score.
3. The adapter preserves the same durable job, outbox, inbox, idempotency, audit, tenant-isolation, and fencing semantics as the shared contract.
4. Failure tests cover process/node termination, supervision restart, duplicate delivery, stale-worker fencing, cancellation, and durable recovery.
5. Operational evidence includes VM/OTP version, scheduler behavior, memory/CPU, deployment/upgrade/rollback, observability, and total operational complexity.
6. A separate preregistration fixes the matched workload, host envelope, repetitions, thresholds, and decision rule before any performance claim.

Supervision semantics must not be presented as proof of exactly-once external side effects.

## Shared entry gate

For either candidate, require:

- v0.1 has shipped or the product owner has recorded a specific exception backed by a blocking product requirement;
- a new issue states the user problem, expected benefit, threat model, and why the existing Rust/Go implementation is insufficient;
- the host/adapter boundary and failure semantics are specified;
- conformance and adversarial tests pass before performance testing;
- full end-to-end resource accounting and reproducible raw evidence exist;
- the candidate is evaluated in its own preregistered experiment, not inserted retroactively into T02 or used to change D-0015 weights.

## Existing work

- [Issue #8](https://github.com/mojtaba-arvin/agent-native/issues/8): four-substrate runtime exploration; deferred from v0.1 T02.
- [Issue #478](https://github.com/mojtaba-arvin/agent-native/issues/478): WASI P2 durable adapter.
- [Issue #479](https://github.com/mojtaba-arvin/agent-native/issues/479): BEAM/OTP durable adapter.
- [Issue #480](https://github.com/mojtaba-arvin/agent-native/issues/480): shared four-candidate trace conformance runner.
- [Issue #471](https://github.com/mojtaba-arvin/agent-native/issues/471): WASI P3 host compatibility, separately gated on upstream stabilization.

These issues remain open and retain their original acceptance criteria. Their blocked/post-v0.1 status does not mean their implementation or performance has been proven.
