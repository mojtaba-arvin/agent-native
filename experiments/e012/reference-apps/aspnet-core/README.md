# ASP.NET Core reference adapter

- Runtime: .NET 10.0.16
- Framework: ASP.NET Core 10.0.16
- Database driver: Npgsql 10.0.1
- Database: shared PostgreSQL contract, migrations 001 and 002
- Application credential: `E012_DATABASE_DSN` only

The adapter implements the same black-box routes, tenant trust boundary,
idempotency digest, and atomic job/outbox admission as the other reference
arms. It is an external benchmark fixture, not an Agent Native runtime
dependency.
