# E-003 external backend-framework baseline matrix

**Evidence class:** `supported` for documented capabilities; `not measured` for agent usability, implementation effort, reliability, and performance.

**Research boundary:** These are external comparison baselines only. Agent Native remains an independently designed backend framework. This matrix does not select an implementation language, framework, ORM, task queue, or product architecture.

**Source review date:** 2026-12-22.

## Scope and comparison rules

The first comparison slice covers three deliberately different ecosystems:

1. Django 6.0 — batteries-included Python web framework.
2. FastAPI — typed, OpenAPI-first Python API framework, built on Starlette and Pydantic.
3. Go `net/http` — standard-library HTTP server and router, not a third-party framework.

Django and FastAPI share a language but not the same application model; Go `net/http` is a standard-library baseline rather than a full-stack framework. This is a capability comparison, not a controlled performance ranking. The later experimental slice must pin exact toolchains, dependency locks, database image, task prompt, agent/model, tool policy, and budgets before any agent run.

## Source-backed feature matrix

| Dimension | Django 6.0 | FastAPI | Go `net/http` |
|---|---|---|---|
| Project bootstrap | `django-admin startproject` and `startapp` management commands | Application object and ASGI server are composed by the project; no first-party full project generator is asserted here | `go mod init` plus explicit package and server composition; no framework project generator |
| Typed request/response contracts | Python model/form/view conventions; schema validation depends on selected components | Python type annotations and Pydantic models drive validation and JSON Schema/OpenAPI | Explicit Go structs and handler code; JSON decoding/validation are application responsibilities |
| API description | No framework-wide OpenAPI contract is claimed by this matrix | OpenAPI and JSON Schema are first-class; interactive Swagger UI and ReDoc are included by default | No built-in OpenAPI generator in `net/http` |
| Data model / ORM | Built-in ORM and model layer | No built-in ORM; integrates with external ORM/ODM packages | `database/sql` is a low-level database interface; a driver is required; ORM libraries are external |
| Schema migrations | Built-in migration framework (`makemigrations`, `migrate`, `sqlmigrate`) | External migration tooling required | External migration tooling required |
| Authentication / authorization | Built-in users, groups, permissions, sessions, configurable auth backends | Security primitives and dependency injection support authentication/authorization composition; application policy remains developer-owned | Middleware and handler composition are explicit; no built-in application auth system |
| Background work | Django 6.0 Tasks defines task/queue plumbing, but does not supply the worker execution engine; production backend/worker infrastructure is external | Starlette-backed `BackgroundTasks` runs after the response in-process; heavy/distributed work is delegated to systems such as Celery | Goroutines and channels are primitives, not a durable queue or worker system; durable execution is application/external infrastructure |
| Diagnostics / API docs | Management-command output, framework checks, and admin affordances; no uniform OpenAPI contract assumed | Structured validation errors and generated OpenAPI docs | Standard HTTP behavior and application-defined errors; no opinionated diagnostic schema |
| Test support | Built-in test framework and test client | Starlette/HTTPX TestClient and standard Python test tooling | Standard `testing` package and `net/http/httptest` |
| Deployment model | WSGI/ASGI deployment and operational configuration are application/deployment choices | ASGI application served by an ASGI server such as Uvicorn | HTTP server is in the standard library; process, TLS, reverse proxy, health, and deployment policy remain operator choices |

### Interpretation

- **Django** minimizes assembly for conventional database-backed applications: models, migrations, auth, sessions, admin, and a management-command surface are integrated. The Tasks API in Django 6.0 must not be misreported as a bundled production worker.
- **FastAPI** makes API contracts and validation highly visible through Python types, Pydantic, OpenAPI, and dependency injection. Persistence, schema migrations, and durable distributed work remain integration choices. Its built-in background task facility is in-process and is not equivalent to a durable queue.
- **Go `net/http`** supplies a small, composable HTTP foundation with routing and server primitives. It intentionally leaves application conventions, typed validation, persistence abstractions, migrations, authentication, durable jobs, and diagnostics to the application or external packages.
- These documented differences describe feature availability and composition boundaries. They do **not** show which ecosystem an agent can use more successfully or cheaply.

## Experimental protocol to implement

### Matched task

Build the same small catalog API in each ecosystem:

- `POST /items`: create an item with a required non-empty name and a stable validation error for invalid input.
- `GET /items/{id}`: retrieve one item or return a stable not-found error.
- Persist items in PostgreSQL with one versioned schema migration.
- Protect writes with a deterministic test identity and an explicit `catalog.write` permission; reads require `catalog.read`.
- Enqueue one durable background operation with an idempotency key and expose its terminal status.
- Include positive, negative, authorization, migration-from-empty, migration-upgrade, and worker-restart tests.
- Provide a one-command local test entrypoint and a containerized deployment artifact.

### Fairness controls

- Pin the exact framework/runtime versions, transitive dependency lockfiles, PostgreSQL image digest, base image digest, and test harness revision.
- Give every candidate the same task statement, acceptance tests, API semantics, database schema, fixtures, and resource limits.
- Keep acceptance tests and expected outcomes outside the agent-visible workspace.
- Use clean, isolated checkouts and databases for each run; randomize candidate order.
- Record raw agent/tool traces, generated files, test output, repairs, wall time, token counts, interventions, and infrastructure failures.
- Classify framework/tooling failure separately from agent reasoning failure and evaluator failure.
- Preserve all failed attempts; never turn missing telemetry into zero.
- Do not publish performance or agent-productivity claims until repeated runs and comparable evidence exist.

### Current execution status

| Candidate | Source review | Executable matched baseline | Agent trials | Comparative result |
|---|---|---|---|---|
| Django 6.0 | Complete | Not implemented | Not run | Not measured |
| FastAPI | Complete | Not implemented | Not run | Not measured |
| Go `net/http` | Complete | Not implemented | Not run | Not measured |

The first implementation slice is this source-backed matrix and the common task contract. The experimental acceptance gate in Issue #3 remains open until at least three executable candidates are built and tested under the same harness. No model cohort or paid execution is authorized by this document.

## Primary sources

### Django

- [Django 6.0 migrations](https://docs.djangoproject.com/en/6.0/topics/migrations/) — model-to-schema migration workflow and migration commands.
- [Django 6.0 authentication](https://docs.djangoproject.com/en/6.0/topics/auth/default/) — users, sessions, permissions, and authentication APIs.
- [Django 6.0 Tasks](https://docs.djangoproject.com/en/6.0/topics/tasks/) — task definition and queue plumbing; external execution backend/worker required.
- [Django 6.0 overview](https://docs.djangoproject.com/en/6.0/intro/overview/) — built-in ORM and model layer.

### FastAPI

- [Features](https://fastapi.tiangolo.com/features/) — OpenAPI, JSON Schema, validation, security integration, and Starlette features.
- [Dependencies](https://fastapi.tiangolo.com/tutorial/dependencies/) — dependency injection and reusable authentication/database dependencies.
- [Background Tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/) — in-process post-response tasks and the recommendation to use larger external systems for heavy distributed work.

### Go

- [`net/http` package](https://pkg.go.dev/net/http) — HTTP server, handlers, and `ServeMux` routing.
- [Go database access](https://go.dev/doc/database/) — `database/sql`, drivers, and external ORM options.
- [Go `httptest`](https://pkg.go.dev/net/http/httptest) — HTTP handler and server testing utilities.
- [Go `testing`](https://pkg.go.dev/testing) — standard test package and `go test` conventions.
