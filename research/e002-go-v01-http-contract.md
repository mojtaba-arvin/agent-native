# E-002 T02 Go v0.1 HTTP contract implementation note

Research issue: #548
Parent: #514
Candidate: Go
Scope: registered v0.1 product routes only; this artifact does not alter T02 scoring, benchmark weights, cohort membership, or D-0016.

## Route and persistence contract

| Method | Route | Capability | Durable behavior |
|---|---|---|---|
| GET | `/items/{id}` | `items.read` | Tenant-scoped PostgreSQL read and one final audit |
| GET | `/items/by-name/{name}` | `items.read` | Tenant-scoped PostgreSQL read and one final audit |
| POST | `/items` | `items.create` | Atomic item + idempotency result + audit |
| POST | `/items/rebuild` | `jobs.submit` | Atomic job + outbox + idempotency result + audit |
| GET | `/jobs/{id}` | `jobs.read` | Tenant-scoped PostgreSQL read and one final audit |
| POST | `/jobs/{id}/cancel` | `jobs.cancel` | Durable cancellation generation and stop/cancel command before response |
| POST | `/control/validate-plan` | `contracts.plan` | Read-only plan result and one final audit |

## Request ordering and failure behavior

1. Bound and parse the HTTP envelope and JSON object; reject duplicate JSON keys, malformed headers, query strings, and oversized bodies.
2. Resolve the principal only from the verified AN-CAP-V1 HMAC bearer token. No caller-supplied tenant or principal header is trusted.
3. Enforce capability and resource-prefix authorization, then tenant ownership for resource-addressed routes.
4. Validate the route-specific payload and idempotency key.
5. Execute the PostgreSQL operation and commit the final audit in the same transaction for mutations; reads commit exactly one final audit before the response.
6. Fail closed when identity, authorization, read models, or durable audit are unavailable.

## Idempotency and job boundary

Item creation is scoped by tenant and idempotency key; identical replays return the original item and changed payloads conflict. Rebuild admission is scoped by tenant, operation, and key; the job, outbox event, idempotency result, and audit are committed atomically. Job payloads are data, never executable instructions. The execution supervisor is separately tracked by #556 and is responsible for allowlisted job execution and generation-bound handle registration.

## Non-goals

No arbitrary code execution, external side-effect exactly-once claim, benchmark score, performance ranking, runtime selection, or change to D-0016 is introduced by this HTTP contract.
