# Rails reference adapter

This adapter uses Ruby 4.0.10, Rails 8.1.4.1, and the shared PostgreSQL
reference schema. Rails provides the API-only controller/router lifecycle;
the reference contract uses the PostgreSQL driver directly to keep the
database schema and transaction boundary identical across candidate arms.
The public smoke measures contract behavior, not an ORM or queue ranking.
