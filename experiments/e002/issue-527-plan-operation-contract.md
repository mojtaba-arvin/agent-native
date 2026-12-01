# Issue #527 — registered plan_operation contract

## Canonical request

`POST /control/validate-plan` accepts exactly `operation_name` and `base_revision`. The legacy `operation` / `resource_id` pair is not accepted. The operation name is checked against the registered mutation operations; the revision is a bounded non-empty string echoed as the plan revision.

## Canonical response

The response is exactly the registered `PlanResult` shape:

- `valid`
- `will_mutate`
- `will_deploy`
- `operation`
- `revision`

For the currently allowlisted `items.create`, `jobs.submit`, and `jobs.cancel` operations, `will_mutate=true` and `will_deploy=false`. Planning is non-mutating: it returns no durable effect and does not create item, job, or outbox rows. The final audit is still committed before HTTP 200.

## Evidence

Rust unit tests cover the exact request fields, reject legacy/unknown fields, validate the operation allowlist, and assert the exact PlanResult shape. A PostgreSQL-backed HTTP test proves the response and verifies that the request creates no item, job, outbox, or idempotency records while persisting its final audit.

## Scope boundary

This is a Gate 5 contract-conformance slice. It does not change the registered JSON contract, workload percentages, candidate cohort, benchmark weights, or D-0016. No candidate conformance or runtime selection is claimed.
