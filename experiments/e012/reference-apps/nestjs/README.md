# NestJS reference adapter

This adapter uses Node.js 26.13.0 and NestJS 12.7.6, with `@nestjs/cli` 12.0.15, `@nestjs/schematics` 12.1.0, and TypeScript 6.0.3. NestJS supplies the API
lifecycle, routing, DTO validation, and HTTP exception handling. The PostgreSQL
schema, tenant identity mapping, idempotency, and transactional job/outbox
admission are held constant with the other candidate arms. This clean-room
contract smoke does not rank ORMs or production queue products.


The E-012 lock-generation workflow uses the pinned Node toolchain to canonicalize `package-lock.json`. If npm removes stale `extraneous` nested entries, the generated lock artifact is the source of truth; an owner-approved same-repository PR may materialize the generated lock set before clean-room smoke.
