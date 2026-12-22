# Existing backend frameworks — source-backed baseline audit

**Tracking:** Issue [#3](https://github.com/mojtaba-arvin/agent-native/issues/3)  
**Snapshot:** 2026-12-22  
**Status:** source audit started; experimental agent comparison **not yet run**. This document is not a framework ranking or technology decision.

## Boundary

These candidates are external baselines. They are not Agent Native implementation dependencies, extension points, compatibility targets, or parent frameworks. Agent Native retains ownership of its service model, request lifecycle, data contract, concurrency/failure semantics, capability model, and agent interface. See `AGENTS.md` and decision D-0006.

This audit deliberately separates:
- **Documented capability:** a capability described by the framework's own documentation. It says nothing about agent success, implementation effort, quality under our workload, or production suitability.
- **Experimental observation:** a result produced by the matched protocol in [`experiments/frameworks/README.md`](../experiments/frameworks/README.md). No such observations are recorded yet.
- **Hypothesis:** an expected trade-off to test, not a result.

## Candidate set and primary-source index

| Candidate | Official source set | Documented strengths / baseline shape | Important qualification to measure |
|---|---|---|---|
| Django | [Django 6.0 documentation](https://docs.djangoproject.com/en/6.0/), [models and migrations](https://docs.djangoproject.com/en/6.0/topics/migrations/), [auth](https://docs.djangoproject.com/en/6.0/topics/auth/), [testing](https://docs.djangoproject.com/en/6.0/topics/testing/), [Tasks](https://docs.djangoproject.com/en/6.0/topics/tasks/), [deployment checklist](https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/) | Integrated project/app commands, ORM and migration system, authentication, middleware, forms/validation, test client, deployment guidance, and the Django 6.0 Tasks API. | Python annotations are not by themselves a complete API contract. The Tasks API does not provide worker execution; production backends/workers are external. Compare idiomatic typed API patterns, schema generation, async boundaries, and task durability rather than crediting optional third-party packages. |
| FastAPI | [Tutorial](https://fastapi.tiangolo.com/tutorial/), [dependencies](https://fastapi.tiangolo.com/tutorial/dependencies/), [security](https://fastapi.tiangolo.com/tutorial/security/), [background tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/), [testing](https://fastapi.tiangolo.com/tutorial/testing/), [deployment](https://fastapi.tiangolo.com/deployment/) | Python type-annotation-driven request/response validation and OpenAPI, dependency injection, security helpers, in-process background tasks, and ASGI testing/deployment patterns. | Persistence, migrations, durable queues, and many auth flows are integrations, not a single built-in end-to-end stack. Distinguish in-process background callbacks from durable jobs. |
| Go `net/http` | [`net/http` package](https://pkg.go.dev/net/http), [`database/sql`](https://pkg.go.dev/database/sql), [`testing`](https://pkg.go.dev/testing), [`httptest`](https://pkg.go.dev/net/http/httptest), [diagnostics](https://go.dev/doc/diagnostics) | Standard-library HTTP server, method-aware ServeMux patterns, explicit handler composition, SQL interfaces, testing and profiling primitives. | This is a standard-library baseline, not a full-stack framework. Project generation, migrations, typed API schemas, auth policy, durable jobs, and structured diagnostics require application code or separately selected libraries. |
| Gin (representative Go framework) | [Gin documentation](https://gin-gonic.com/docs/), [middleware](https://gin-gonic.com/docs/middleware/), [testing](https://gin-gonic.com/docs/testing/) | Routing, middleware, request binding/validation integration, and testable HTTP handlers on Go. | ORM, migrations, durable queue, auth policy and production operations remain separately composed. Record every extra library and its version; do not compare a bare `net/http` app against a fully provisioned Gin stack. |
| Ruby on Rails | [Rails Guides](https://guides.rubyonrails.org/), [Active Record migrations](https://guides.rubyonrails.org/active_record_migrations.html), [Active Job](https://guides.rubyonrails.org/active_job_basics.html), [API-only applications](https://guides.rubyonrails.org/api_app.html), [testing](https://guides.rubyonrails.org/testing.html), [security](https://guides.rubyonrails.org/security.html) | Integrated generators, Active Record models/migrations, validations, Active Job abstraction, API-only mode, testing, security and production guides. | Queue backend and delivery semantics are adapter-dependent. Model-level validation is not a substitute for database constraints. Measure generated conventions and follow-up edit burden. |
| Laravel | [Laravel documentation](https://laravel.com/docs/13.x), [migrations](https://laravel.com/docs/13.x/migrations), [authorization](https://laravel.com/docs/13.x/authorization), [queues](https://laravel.com/docs/13.x/queues), [testing](https://laravel.com/docs/13.x/testing), [deployment](https://laravel.com/docs/13.x/deployment) | Artisan project/code generation, Eloquent migrations, gates/policies, queue abstraction, logging, testing and deployment guidance. | Queue driver and infrastructure affect durability and operations. Separate framework primitives from optional starter kits, database drivers and external workers. |
| NestJS | [Fundamentals](https://docs.nestjs.com/fundamentals), [validation](https://docs.nestjs.com/techniques/validation), [guards](https://docs.nestjs.com/guards), [queues](https://docs.nestjs.com/techniques/queues), [testing](https://docs.nestjs.com/fundamentals/testing), [deployment](https://docs.nestjs.com/deployment) | CLI-oriented project/module scaffolding, TypeScript controllers/providers, dependency injection, guards, validation pipes, queue integrations and test utilities. | Persistence and migrations are adapter integrations. Queue support depends on Bull/BullMQ and external Redis; record integration versions and operational prerequisites. |
| Spring Boot | [Reference documentation](https://docs.spring.io/spring-boot/reference/), [Spring MVC](https://docs.spring.io/spring-framework/reference/web/webmvc.html), [Spring Data JPA](https://docs.spring.io/spring-data/jpa/reference/), [Spring Security](https://docs.spring.io/spring-security/reference/), [Actuator](https://docs.spring.io/spring-boot/reference/actuator/index.html), [testing](https://docs.spring.io/spring-boot/reference/testing/index.html) | Initializr/project starters, convention-based application bootstrapping, validation and Spring MVC, Spring Data persistence, Spring Security, Actuator diagnostics and integrated test support. | Starter composition, dependency injection and auto-configuration add concepts and configuration surface. Migrations and durable jobs require explicit components/configuration. Measure startup and agent navigation cost as well as implementation. |
| ASP.NET Core | [Overview](https://learn.microsoft.com/en-us/aspnet/core/overview), [Minimal APIs](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/minimal-apis), [authentication and authorization](https://learn.microsoft.com/en-us/aspnet/core/security/), [hosted services](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/host/hosted-services), [integration tests](https://learn.microsoft.com/en-us/aspnet/core/test/integration-tests), [diagnostics](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/diagnostics/) | `dotnet` project templates, typed Minimal APIs, middleware/endpoint filters, authentication/authorization, hosted background services, integration testing and diagnostics. | EF Core migrations and external queue systems are distinct components. Hosted services are not automatically durable job queues. Compare Minimal APIs and controller style only as separately declared arms. |

The source set above is an index, not a claim that every optional feature ships in the framework core. Before each experiment, resolve every URL to the selected release's versioned documentation and record the retrieval date, release tag, package lock, container digest, and relevant source section in the run manifest.

## Capability interpretation

The following distinctions must survive any scoring:
1. **Typed contracts:** language types, runtime validation, and published API schemas are different properties. Record all three independently.
2. **Data lifecycle:** ORM/model support, schema migration, transaction semantics, database constraints, and rollback safety are separate properties.
3. **Authorization:** authentication, authorization policy evaluation, tenant/resource scoping, and trusted identity propagation are separate properties.
4. **Background work:** in-process callback, process-local worker, durable queue, retry/dead-letter, idempotency, and crash recovery are not interchangeable.
5. **Diagnostics:** framework logging, structured request traces, health/readiness, metrics, profiling, and actionable error diagnostics are separate properties.
6. **Testing:** unit tests, framework test clients, real database integration tests, fault injection, and independent hidden acceptance are distinct.
7. **Deployment:** development server, production HTTP host, container recipe, process supervision, TLS/ingress, and operational hardening must not be conflated.
8. **Agent integration:** official CLI/MCP/editor integrations and community extensions are recorded separately from framework capability. Integration availability is not evidence that agents complete tasks better.

## Initial supported observations (not experimental findings)

- Full-stack frameworks expose more of the project lifecycle through documented conventions and generators than the Go standard library. That is a difference in baseline scope, not evidence of lower total agent cost.
- FastAPI makes type annotations central to request/response validation and schema generation; it does not, by itself, settle durable persistence or background-work guarantees.
- Rails and Laravel document integrated model/migration and background-job abstractions, but queue delivery guarantees still depend on adapters and configuration.
- NestJS and Spring Boot use explicit dependency-injection/module or starter composition. That can improve discoverability for familiar agents and increase the number of concepts/configuration surfaces an agent must navigate; both are hypotheses.
- ASP.NET Core offers both Minimal APIs and controller-based application styles. A fair comparison must choose and pin one style per arm.
- Go `net/http` is a deliberately low-level control arm. A representative framework such as Gin is a separate arm; do not collapse standard-library and framework capabilities into one row.

## What this audit does not establish

No agent-generated application has yet been run through the matched framework task in this repository. There are no Issue #3 measurements for task completion, tokens, tool calls, artifacts, errors, repair loops, wall time, cost per accepted task, runtime latency, throughput, memory, or failure recovery. The source matrix cannot satisfy Issue #3's experimental acceptance criterion. No candidate is ranked or selected, and no existing-framework dependency is added to Agent Native.


## Release-sensitive clarifications — 2026-12-22

The source audit is refreshed against the current Django 6.0 and Go 1.27 documentation. These clarifications refine capability boundaries; they are not experimental findings.

- **Django 6.0 Tasks:** Django now documents a first-party Tasks API for task definition, validation, queueing, and result handling. It explicitly does not provide the worker mechanism that executes tasks. Its built-in backends are for development/testing; production execution requires separately configured infrastructure. This is a task API, not a bundled durable production queue or worker. [Django 6.0 Tasks documentation](https://docs.djangoproject.com/en/6.0/topics/tasks/)
- **FastAPI background work:** `BackgroundTasks` schedules work after the response in the application process. The official guide recommends larger external tools such as Celery when heavy work need not run in the same process or must be distributed across processes/servers. Do not score this as equivalent to a durable distributed queue. [FastAPI Background Tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/)
- **Go standard library:** `net/http.ServeMux` provides method-aware and wildcard path patterns, while `database/sql` remains a generic SQL interface that requires a separately supplied driver. These primitives do not supply an ORM, schema migration engine, or durable job queue. [Go net/http](https://pkg.go.dev/net/http) · [Go database/sql](https://pkg.go.dev/database/sql)

The existing candidate set remains unchanged. Versioned documentation, exact dependency locks, and image digests still need to be recorded in each executable run manifest.
