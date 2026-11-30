# E-012 source-backed feature matrix

**Evidence date:** 2026-11-30  
**Status:** initial documentary inventory; version-specific audit and experimental verification remain open.

Legend: **Core** = documented in framework core; **First-party** = official framework package/integration, often separately installed; **External** = separately selected third-party infrastructure; **Not core** = not supplied as a core facility. This table describes documented availability, not measured usability.

| Candidate | Typed contracts / validation | Data model / migrations | Authorization | Background work | Diagnostics / testing | Deployment |
|---|---|---|---|---|---|---|
| Django | Python model/forms and validation; API schemas commonly use DRF or another package (**External**) | ORM + migrations (**Core**) | Authentication/permissions primitives (**Core**; API policy composition varies) | Django 6.0 Tasks API defines task contract; execution backend is configured separately (**Core contract + external backend**) | System checks, logging, test framework (**Core**) | WSGI/ASGI deployment guides; server/static assets configured separately |
| FastAPI | Type hints + Pydantic request/response validation and OpenAPI (**Core integration**) | No bundled ORM/migration system; choose SQLAlchemy/SQLModel/etc. and Alembic (**External**) | Dependency injection supports auth composition; identity/policy model is application-defined | In-process BackgroundTasks; durable jobs require separate infrastructure (**Core + external for durable**) | OpenAPI, exception handlers, TestClient; production telemetry/instrumentation configured as needed | ASGI server (commonly Uvicorn) and deployment topology configured separately |
| Go `net/http` | Handler/request types from Go; validation and API schema are application/library choices | No ORM/migration system in standard library (**External**) | Middleware/policy implementation is application-owned | No durable task queue in standard library (**External**) | `httptest`, standard diagnostics/logging primitives; observability composition is application-owned | Compile binary; service manager/container/proxy are deployment choices |
| Go chi | Go types + `net/http`; router does not define a schema/validation system | No ORM/migrations in router (**External**) | Middleware composition; authorization policy remains application/library-owned | No durable queue in router (**External**) | Router middleware and docgen; Go testing toolchain | Compile/deploy as Go service; infrastructure selected separately |
| Ruby on Rails | Ruby conventions, Active Model validations; static typing is not a core contract | Active Record ORM + migration DSL (**Core**) | Authentication/authorization policy commonly application code or gems; not a single universal built-in policy system | Active Job abstraction; queue adapter/backing service selected separately | Rails testing conventions, logs, error/reporting integrations | Rails deployment guides; app server, assets, DB/cache/queue topology configured |
| Laravel | PHP types plus request validation; API contract generation often package-based | Eloquent ORM + migrations (**Core**) | Gates and policies (**Core**) | Queue abstraction and workers; driver/backend configuration required | Artisan, logging, exception handling, test facilities (**Core**) | Official deployment guidance; PHP runtime/web server/process topology configured |
| NestJS | TypeScript DTOs and pipes; validation library such as class-validator or Standard Schema adapter is configured | No single ORM mandated; official integrations include TypeORM/Prisma; migrations belong to selected data integration | Guards and decorators (**Core**) | Scheduling module and queue integrations; durable queue requires selected adapter/backend | Testing utilities, exception filters, interceptors, logging; adapter-specific tooling | Node runtime and deployment configuration; framework CLI/build tooling |
| Spring Boot | Java/Kotlin type system; Bean Validation integration via starter (**First-party**) | Spring Data JPA + Flyway/Liquibase integrations (**First-party / separately selected**) | Spring Security (**First-party ecosystem**) | Scheduling and Spring Batch / messaging integrations; durable semantics depend on chosen subsystem | Actuator, Micrometer, test support (**First-party**) | Executable JAR/container and production packaging; deployment infrastructure external |
| ASP.NET Core | C# types, binding and validation (API model varies by controller/minimal API) | EF Core + migrations (**First-party ecosystem**) | Authorization policies, ASP.NET Core Identity (**First-party**) | Hosted services; durable queues require separate infrastructure | Logging, diagnostics, health checks, test host (**Core / first-party**) | Kestrel, IIS/container/cloud deployment guidance |

## Counter-evidence and limitations

- **Django is not simply “batteries included” for every API concern.** Its built-in task API describes and queues work but intentionally delegates execution to a configured backend. API schema conventions are often supplied by an additional package.
- **FastAPI's concise typed API surface does not imply an integrated data/operations stack.** ORM, migrations, durable job processing, and production identity/policy remain explicit composition decisions. Its BackgroundTasks facility is not a durable queue.
- **Go's standard library and chi are intentionally composable rather than full-stack.** Counting each absent integrated feature as a defect would bias the comparison against a minimal HTTP layer; count the selected dependency and its configuration burden instead.
- **Rails Active Record validations are not a substitute for database constraints.** The Rails migration guide explicitly discusses referential integrity and database-level constraints.
- **NestJS is modular.** Validation, persistence and queue capabilities may come from separately selected integrations; module availability is not proof of correct end-to-end durability.
- **Spring Boot and ASP.NET Core have rich first-party ecosystems, but their setup surface spans multiple packages and configuration conventions.** Feature presence must not be equated with lower agent effort.
- All frameworks support extension and custom code. “Not core” means not supplied as a framework-core primitive, not impossible.

## Primary sources

Use the version selector or pinned release docs matching the actual experiment lockfiles. The URLs below are source entry points; do not cite moving `dev` or `main` documentation as the version actually tested.

- Django 5.2 documentation: https://docs.djangoproject.com/en/5.2/ ; topics and model/task/deployment/testing indexes: https://docs.djangoproject.com/en/6.1/topics/ and https://docs.djangoproject.com/en/6.0/
- FastAPI official docs: https://fastapi.tiangolo.com/ ; features: https://fastapi.tiangolo.com/features/ ; dependencies: https://fastapi.tiangolo.com/tutorial/dependencies/ ; background-task caveats: https://fastapi.tiangolo.com/tutorial/background-tasks/
- Go standard library: https://pkg.go.dev/net/http ; chi first-party project docs: https://github.com/go-chi/chi
- Rails Guides: https://guides.rubyonrails.org/ ; Active Record migrations: https://guides.rubyonrails.org/active_record_migrations.html ; Active Job: https://guides.rubyonrails.org/active_job_basics.html
- Laravel docs: https://laravel.com/docs ; installation and overview: https://laravel.com/framework/docs
- NestJS docs: https://docs.nestjs.com/ ; fundamentals: https://docs.nestjs.com/fundamentals ; TypeORM integration/migrations: https://docs.nestjs.com/techniques/database
- Spring Boot reference: https://docs.spring.io/spring-boot/reference/ ; Spring Security: https://docs.spring.io/spring-security/reference/
- ASP.NET Core docs: https://learn.microsoft.com/aspnet/core/ ; EF Core migrations: https://learn.microsoft.com/ef/core/managing-schemas/migrations/

## Audit work still required

For each candidate, record exact framework/runtime/package versions and archive the version-specific documentation URLs or source commit. Confirm every matrix cell against the pinned version, especially:
- Django Tasks API/backend availability by release;
- FastAPI BackgroundTasks versus durable queue semantics;
- Rails Active Job adapter behavior;
- Laravel queue driver behavior;
- NestJS validation and queue adapter versioning;
- Spring Boot starter and Spring Security compatibility;
- ASP.NET Core minimal-API validation behavior for the selected target framework.

No cell should be upgraded to measured evidence until the corresponding black-box task passes.
