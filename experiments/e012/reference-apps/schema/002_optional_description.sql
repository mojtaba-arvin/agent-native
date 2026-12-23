BEGIN;

ALTER TABLE e012_items
    ADD COLUMN IF NOT EXISTS description TEXT;

INSERT INTO e012_schema_migrations (version)
VALUES ('002_optional_description')
ON CONFLICT (version) DO NOTHING;

COMMIT;
