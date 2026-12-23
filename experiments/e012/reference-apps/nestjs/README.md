# NestJS reference adapter

This adapter uses Node.js 26.13.0 and NestJS 12.7.6. NestJS supplies the API
lifecycle, routing, DTO validation, and HTTP exception handling. The PostgreSQL
schema, tenant identity mapping, idempotency, and transactional job/outbox
admission are held constant with the other candidate arms. This clean-room
contract smoke does not rank ORMs or production queue products.
