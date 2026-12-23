BEGIN;

CREATE TABLE IF NOT EXISTS e012_schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS e012_items (
    id uuid PRIMARY KEY,
    tenant_id text NOT NULL,
    title text NOT NULL CHECK (length(btrim(title)) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS e012_items_tenant_created_idx
    ON e012_items (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS e012_idempotency (
    tenant_id text NOT NULL,
    scope text NOT NULL,
    idempotency_key text NOT NULL,
    request_sha256 char(64) NOT NULL,
    response_kind text NOT NULL CHECK (response_kind IN ('item', 'job')),
    response_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, scope, idempotency_key)
);

CREATE TABLE IF NOT EXISTS e012_jobs (
    id uuid PRIMARY KEY,
    tenant_id text NOT NULL,
    item_id uuid NOT NULL,
    scope text NOT NULL,
    idempotency_key text NOT NULL,
    status text NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, scope, idempotency_key),
    FOREIGN KEY (tenant_id, item_id)
        REFERENCES e012_items (tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS e012_jobs_status_created_idx
    ON e012_jobs (status, created_at);

CREATE TABLE IF NOT EXISTS e012_outbox_events (
    id uuid PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES e012_jobs (id) ON DELETE CASCADE,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    UNIQUE (job_id, event_type)
);

CREATE INDEX IF NOT EXISTS e012_outbox_pending_idx
    ON e012_outbox_events (created_at)
    WHERE published_at IS NULL;

INSERT INTO e012_schema_migrations (version)
VALUES ('001_reference_contract')
ON CONFLICT (version) DO NOTHING;

COMMIT;
