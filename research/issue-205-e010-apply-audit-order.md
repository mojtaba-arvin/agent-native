# E-010 apply-audit ordering evidence

**Issue:** #205  
**Implementation:** [PR #429](https://github.com/mojtaba-arvin/agent-native/pull/429)  
**Regression assertion:** [PR #447](https://github.com/mojtaba-arvin/agent-native/pull/447)

## Ordering contract

The candidate is first smoke-tested with the audit sink disabled. The publishable runtime is constructed but not dispatched. The coordinator then appends the durable `service.apply` audit event. Only after that append succeeds is the runtime published and made available for subsequent operations.

The E-010 regression now asserts that `service.apply` is index zero in the durable runtime event sequence, followed by the first runtime operation event. This makes the no-prior-runtime-audit invariant explicit rather than inferring it from relative ordering alone.

## Failure and restart evidence

- If the apply audit append fails, the previously published runtime and revision remain unchanged.
- A candidate that fails the audit-disabled smoke is not published.
- Restart recovery accepts only the exact allowlisted revision after the fresh audit-disabled smoke.
- The lost-ack regression commits the apply audit event and then simulates a lost callback acknowledgement. The E-005 Gateway's in-memory receipt remains empty; restart recovery is derived from the durable audit record, not from a persisted in-memory acknowledgement.

## Boundary

This demonstrates the single-host prototype's audit-before-publication and exact-revision recovery contract. It does not provide a cross-process lock, production OS sandbox, general durable publication protocol, or production identity/authorization mechanism. Those remain separate hardening work, including Issue #205's broader concurrency scope and the already-separated Issue #338 restart-recovery scope.
