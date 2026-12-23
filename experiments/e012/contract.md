# E-012 public HTTP contract v1

This is the public interoperability contract used by `conformance.py`. It is not the hidden acceptance oracle and does not establish that a framework arm has passed.

## Trusted test identities

The harness receives three opaque bearer tokens through environment variables:
- `E012_TOKEN_TENANT_A`: tenant A, read and rebuild permission;
- `E012_TOKEN_TENANT_B`: tenant B, read and rebuild permission;
- `E012_TOKEN_READ_ONLY`: tenant A, read permission only.

The application maps these tokens to server-side test principals. Never accept principal, tenant, role, or capabilities from client-controlled headers or request JSON. Tokens are never written to probe output.

## Endpoints

| Request | Expected status | Required behavior |
|---|---:|---|
| `GET /healthz` | 200 | JSON health response |
| unauthenticated `GET /v1/items/{id}` | 401 | No data access |
| `POST /v1/items` with required `title`, optional `description`, and `Idempotency-Key` | 201 | Return non-empty string `id`, exact `title`, and nullable `description` |
| repeat same create key and payload | 201 | Same item ID; no duplicate row |
| repeat same create key with different title or description | 409 | Conflict; no second mutation |
| tenant A reads its item | 200 | Exact title and description |
| tenant B reads tenant A item | 404 | Cross-tenant existence is not disclosed |
| read-only tenant A submits rebuild | 403 | No job/outbox mutation |
| authorized rebuild | 202 | Return non-empty string `job_id` |
| repeat rebuild key and payload | 202 | Same job ID; no duplicate admission |
| create without title | 400 | Stable validation error |
| create with unknown field | 400 | Unknown input rejected |

Migration `002_optional_description.sql` adds nullable `description` to the item table. Existing clients that send only `title` remain valid; omitted or whitespace-only descriptions normalize to JSON `null`. Non-string descriptions and values longer than 2,000 characters are rejected. The field is additive in create/read responses, and the idempotency digest includes the normalized description so reuse of a key with a changed description conflicts.

All successful and error responses are JSON objects and must be no larger than 1 MiB. The public probe validates legacy payload compatibility, optional-field persistence, idempotency, and selected identity/content fields. Hidden evaluator assertions must additionally verify database state, migration behavior, transaction atomicity, and absence of unauthorized effects.

## Probe limitations

- The probe is a sequential contract check, not a load benchmark.
- It does not measure framework setup time, agent tokens, repair loops, cost, throughput, latency distributions, or production readiness.
- A successful run only means the reachable service passed this public HTTP slice. It does not certify the framework or its integration stack.
- Store raw output outside the candidate workspace. Preserve failed output and the exact candidate revision/configuration.
