# FastAPI reference adapter

This adapter uses FastAPI 0.168.4 and the shared Python/PostgreSQL contract
implementation in `../python_shared`. FastAPI provides request validation and
OpenAPI generation; database schema, tenant identity mapping, idempotency, and
transactional job/outbox admission are held constant with the other reference
arms. This is a contract-control fixture, not a framework ranking.
