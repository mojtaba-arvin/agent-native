# v0.1 audit-failure observation contract

## Normative behavior

The Protocol Owner's v0.1 lifecycle decision requires a durable final audit before any successful HTTP response. If the audit commit fails, the service fails closed: it must not return a success response, and it returns HTTP 500 with `AUDIT_UNAVAILABLE`. No audit row or `audit_written_at` timestamp may be claimed durable.

For a request that passed validation, the failed-audit state remains `admission_outcome=admitted` and becomes `execution_outcome=failed`. The final-audit stage was attempted, but the successful `response` lifecycle stage is not emitted. A process crash before writing the 500 error is also a valid fail-closed observation.

For an idempotent request whose transaction fails to commit, the reservation owner/replay/conflict result is not durable evidence. The observation must leave `idempotency_outcome` unknown rather than infer a winner from an uncommitted transaction. A 500 `AUDIT_UNAVAILABLE` response is permitted; a successful replay/owner response is not.

## Harness change

The observation validator now distinguishes:
- committed audit + one durable record + commit timestamp, which permits the normal response stage;
- uncommitted audit + no durable record/timestamp + no response; and
- uncommitted audit + no durable record/timestamp + only HTTP 500 `AUDIT_UNAVAILABLE`, with no successful response stage.

Regression fixtures cover the valid 500 error, rejection of a success response, process failure before response, and unknown idempotency outcome on failed commit.

## Scope

This corrects the Gate 5 observation validator to match the existing v0.1 protocol decision. It does not change the workload mix, candidate cohort, attempt accounting, or any acceptance gate; it does not claim candidate conformance or runtime selection.
