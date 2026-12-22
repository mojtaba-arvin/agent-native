package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/stdlib"
)

type PostgresAdapter struct {
	db        *sql.DB
	schema    string
	faultHook func(string) error
}

func NewPostgresAdapter(ctx context.Context, dsn string, options ...Option) (*PostgresAdapter, error) {
	if err := validateText(dsn, "postgres_dsn"); err != nil {
		return nil, err
	}
	cfg := config{schema: "e002_go"}
	for _, option := range options {
		if option != nil {
			option(&cfg)
		}
	}
	if err := validateIdentifier(cfg.schema); err != nil {
		return nil, err
	}

	pgxConfig, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, fmt.Errorf("parse_postgres_dsn: %w", err)
	}
	db := stdlib.OpenDB(*pgxConfig)
	db.SetMaxOpenConns(64)
	db.SetMaxIdleConns(32)
	db.SetConnMaxIdleTime(2 * time.Minute)
	db.SetConnMaxLifetime(15 * time.Minute)

	adapter := &PostgresAdapter{db: db, schema: cfg.schema, faultHook: cfg.faultHook}
	if err := db.PingContext(ctx); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("ping_postgres: %w", err)
	}
	if err := adapter.initialize(ctx); err != nil {
		_ = db.Close()
		return nil, err
	}
	if err := adapter.ensureJobExecutionSchema(ctx); err != nil {
		_ = db.Close()
		return nil, err
	}
	metadata, err := adapter.Metadata(ctx)
	if err != nil {
		_ = db.Close()
		return nil, err
	}
	if metadata.Fsync != "on" || metadata.SynchronousCommit != "on" {
		_ = db.Close()
		return nil, fmt.Errorf(
			"postgres_durability_profile_required: fsync=%s synchronous_commit=%s",
			metadata.Fsync, metadata.SynchronousCommit,
		)
	}
	return adapter, nil
}

func (adapter *PostgresAdapter) table(name string) string {
	return quoteIdentifier(adapter.schema) + "." + quoteIdentifier(name)
}

func quoteIdentifier(value string) string {
	return "\"" + strings.ReplaceAll(value, "\"", "\"\"") + "\""
}

func (adapter *PostgresAdapter) initialize(ctx context.Context) error {
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return fmt.Errorf("begin_e002_schema_init: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx,
		"SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
		"e002-go-schema:"+adapter.schema,
	); err != nil {
		return fmt.Errorf("lock_e002_schema_init: %w", err)
	}
	if _, err := tx.ExecContext(ctx, "CREATE SCHEMA IF NOT EXISTS "+quoteIdentifier(adapter.schema)); err != nil {
		return fmt.Errorf("create_e002_schema: %w", err)
	}
	statements := []string{
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			job_id UUID PRIMARY KEY,
			tenant_id TEXT NOT NULL,
			operation_id TEXT NOT NULL,
			payload_json TEXT NOT NULL,
			state TEXT NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled','cancellation_requested','expired')),
			cancellation_generation BIGINT NOT NULL DEFAULT 0 CHECK (cancellation_generation >= 0),
			created_at BIGINT NOT NULL,
			deadline_at BIGINT NOT NULL DEFAULT 0
		)`, adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			item_id UUID PRIMARY KEY,
			tenant_id TEXT NOT NULL,
			name TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			UNIQUE (tenant_id, name)
		)`, adapter.table("e002_v01_items")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			idempotency_key TEXT NOT NULL,
			request_hash TEXT NOT NULL,
			item_id UUID NOT NULL REFERENCES %s(item_id),
			outcome_json TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			PRIMARY KEY (tenant_id, idempotency_key)
		)`, adapter.table("e002_v01_item_idempotency"), adapter.table("e002_v01_items")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			operation_id TEXT NOT NULL,
			idempotency_key TEXT NOT NULL,
			request_hash TEXT NOT NULL,
			job_id UUID NOT NULL REFERENCES %s(job_id),
			outcome_json TEXT NOT NULL,
			PRIMARY KEY (tenant_id, operation_id, idempotency_key)
		)`, adapter.table("e002_idempotency_records"), adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			operation_id TEXT NOT NULL,
			idempotency_key TEXT NOT NULL,
			request_hash TEXT NOT NULL,
			PRIMARY KEY (tenant_id, operation_id, idempotency_key)
		)`, adapter.table("e002_idempotency_reservations")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			operation_id TEXT NOT NULL,
			idempotency_key TEXT NOT NULL,
			request_hash TEXT NOT NULL,
			response_status INTEGER NOT NULL CHECK(response_status BETWEEN 100 AND 599),
			response_body_json TEXT NOT NULL,
			created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
			PRIMARY KEY (tenant_id, operation_id, idempotency_key)
		)`, adapter.table("e002_v01_idempotency_results")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			event_id UUID PRIMARY KEY,
			tenant_id TEXT NOT NULL,
			operation_id TEXT NOT NULL,
			job_id UUID NOT NULL UNIQUE REFERENCES %s(job_id),
			payload_json TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			lease_owner TEXT,
			lease_token BIGINT NOT NULL DEFAULT 0,
			lease_until BIGINT,
			delivered_at BIGINT
		)`, adapter.table("e002_outbox"), adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			event_id UUID PRIMARY KEY,
			tenant_id TEXT NOT NULL,
			job_id UUID NOT NULL REFERENCES %s(job_id),
			cancellation_generation BIGINT NOT NULL CHECK (cancellation_generation > 0),
			payload_json TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			lease_owner TEXT,
			lease_token BIGINT NOT NULL DEFAULT 0,
			lease_until BIGINT,
			delivered_at BIGINT,
			UNIQUE (tenant_id,job_id,cancellation_generation)
		)`, adapter.table("e002_v01_stop_outbox"), adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			ack_id UUID PRIMARY KEY,
			event_id UUID NOT NULL UNIQUE REFERENCES %s(event_id),
			tenant_id TEXT NOT NULL,
			job_id UUID NOT NULL REFERENCES %s(job_id),
			cancellation_generation BIGINT NOT NULL CHECK (cancellation_generation > 0),
			worker_id TEXT NOT NULL,
			outcome_json TEXT NOT NULL,
			acknowledged_at BIGINT NOT NULL,
			UNIQUE (tenant_id,job_id,cancellation_generation)
		)`, adapter.table("e002_v01_stop_acks"), adapter.table("e002_v01_stop_outbox"), adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			job_id UUID NOT NULL REFERENCES %s(job_id),
			idempotency_key TEXT NOT NULL,
			request_hash TEXT NOT NULL,
			result_json TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			PRIMARY KEY (tenant_id,job_id,idempotency_key)
		)`, adapter.table("e002_v01_cancellation_idempotency"), adapter.table("e002_jobs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			sequence BIGSERIAL PRIMARY KEY,
			event_id UUID NOT NULL UNIQUE,
			request_id TEXT NOT NULL,
			tenant_id TEXT,
			operation_id TEXT NOT NULL,
			decision TEXT NOT NULL CHECK (decision IN ('allow','deny')),
			reason_code TEXT NOT NULL,
			outcome_json TEXT NOT NULL,
			created_at BIGINT NOT NULL
		)`, adapter.table("e002_audit")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			sequence BIGSERIAL PRIMARY KEY,
			schema_version SMALLINT NOT NULL DEFAULT 1 CHECK (schema_version = 1),
			request_id UUID NOT NULL UNIQUE,
			principal_id TEXT NULL,
			tenant_id TEXT NULL,
			route TEXT NULL,
			method TEXT NULL,
			authz_decision TEXT NOT NULL CHECK (authz_decision IN ('allow','deny','error','not_evaluated')),
			authz_reason_code TEXT NULL,
			validation_result TEXT NOT NULL CHECK (validation_result IN ('pass','fail','skipped')),
			validation_error_code TEXT NULL,
			admission_outcome TEXT NOT NULL CHECK (admission_outcome IN ('admitted','replayed','rejected_parse','rejected_principal','rejected_authz','rejected_validation','rejected_idempotency_conflict','rejected_capacity')),
			execution_outcome TEXT NOT NULL CHECK (execution_outcome IN ('not_executed','completed','failed')),
			execution_error_code TEXT NULL,
			http_status INTEGER NOT NULL CHECK (http_status BETWEEN 100 AND 599),
			audit_written_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
		)`, adapter.table("e002_v01_audit")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			consumer TEXT NOT NULL,
			event_id UUID NOT NULL REFERENCES %s(event_id),
			consumed_at BIGINT NOT NULL,
			PRIMARY KEY (consumer, event_id)
		)`, adapter.table("e002_consumed_events"), adapter.table("e002_outbox")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			consumer TEXT NOT NULL,
			event_id UUID NOT NULL,
			effect_json TEXT NOT NULL,
			PRIMARY KEY (consumer, event_id),
			FOREIGN KEY (consumer, event_id)
				REFERENCES %s(consumer, event_id)
		)`, adapter.table("e002_consumer_effects"), adapter.table("e002_consumed_events")),
		fmt.Sprintf(`CREATE OR REPLACE FUNCTION %s()
			RETURNS trigger LANGUAGE plpgsql AS $$
			BEGIN
				RAISE EXCEPTION 'audit_append_only';
			END;
			$$`, adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_audit_no_update ON %s", adapter.table("e002_audit")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_audit_no_delete ON %s", adapter.table("e002_audit")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_audit_no_truncate ON %s", adapter.table("e002_audit")),
		fmt.Sprintf(`CREATE TRIGGER e002_audit_no_update BEFORE UPDATE ON %s
			FOR EACH ROW EXECUTE FUNCTION %s()`,
			adapter.table("e002_audit"), adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf(`CREATE TRIGGER e002_audit_no_delete BEFORE DELETE ON %s
			FOR EACH ROW EXECUTE FUNCTION %s()`,
			adapter.table("e002_audit"), adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf(`CREATE TRIGGER e002_audit_no_truncate BEFORE TRUNCATE ON %s
			FOR EACH STATEMENT EXECUTE FUNCTION %s()`,
			adapter.table("e002_audit"), adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_v01_audit_no_update ON %s", adapter.table("e002_v01_audit")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_v01_audit_no_delete ON %s", adapter.table("e002_v01_audit")),
		fmt.Sprintf("DROP TRIGGER IF EXISTS e002_v01_audit_no_truncate ON %s", adapter.table("e002_v01_audit")),
		fmt.Sprintf(`CREATE TRIGGER e002_v01_audit_no_update BEFORE UPDATE ON %s
			FOR EACH ROW EXECUTE FUNCTION %s()`,
			adapter.table("e002_v01_audit"), adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf(`CREATE TRIGGER e002_v01_audit_no_delete BEFORE DELETE ON %s
			FOR EACH ROW EXECUTE FUNCTION %s()`,
			adapter.table("e002_v01_audit"), adapter.table("e002_reject_audit_mutation")),
		fmt.Sprintf(`CREATE TRIGGER e002_v01_audit_no_truncate BEFORE TRUNCATE ON %s
			FOR EACH STATEMENT EXECUTE FUNCTION %s()`,
			adapter.table("e002_v01_audit"), adapter.table("e002_reject_audit_mutation")),
	}
	for _, statement := range statements {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("initialize_e002_storage: %w", err)
		}
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS cancellation_generation BIGINT NOT NULL DEFAULT 0 CHECK (cancellation_generation >= 0)", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_cancellation_generation: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS execution_generation BIGINT NOT NULL DEFAULT 0 CHECK (execution_generation >= 0)", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_execution_generation: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS deadline_at BIGINT NOT NULL DEFAULT 0", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_deadline: %w", err)
	}
	for _, column := range []string{"execution_host_id TEXT","execution_boot_id TEXT","execution_pid_namespace TEXT","execution_pid BIGINT","execution_process_start_token TEXT"} {
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s", adapter.table("e002_jobs"), column)); err != nil {
			return fmt.Errorf("migrate_e002_job_process_identity: %w", err)
		}
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
		event_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, job_id UUID NOT NULL REFERENCES %s(job_id),
		execution_generation BIGINT NOT NULL CHECK (execution_generation >= 0),
		cancellation_generation BIGINT NOT NULL CHECK (cancellation_generation >= 0),
		terminal_state TEXT NOT NULL CHECK (terminal_state IN ('completed','failed','cancelled','expired')),
		terminal_reason TEXT NOT NULL, payload_json TEXT NOT NULL, created_at BIGINT NOT NULL,
		lease_owner TEXT, lease_token BIGINT NOT NULL DEFAULT 0, lease_until BIGINT, delivered_at BIGINT,
		UNIQUE (tenant_id,job_id)
	)`, adapter.table("e002_v01_terminal_outbox"), adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_terminal_outbox: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s DROP CONSTRAINT IF EXISTS e002_v01_audit_admission_outcome_check", adapter.table("e002_v01_audit"))); err != nil {
		return fmt.Errorf("migrate_e002_v01_audit_admission_outcome_drop: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD CONSTRAINT e002_v01_audit_admission_outcome_check CHECK (admission_outcome IN ('admitted','replayed','rejected_parse','rejected_principal','rejected_authz','rejected_validation','rejected_idempotency_conflict','rejected_capacity'))", adapter.table("e002_v01_audit"))); err != nil {
		return fmt.Errorf("migrate_e002_v01_audit_admission_outcome_add: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS attempt_count BIGINT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0)", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_attempt_count: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s DROP CONSTRAINT IF EXISTS e002_jobs_state_check", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_state_constraint_drop: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD CONSTRAINT e002_jobs_state_check CHECK (state IN ('queued','running','completed','failed','cancelled','cancellation_requested','expired'))", adapter.table("e002_jobs"))); err != nil {
		return fmt.Errorf("migrate_e002_job_state_constraint_add: %w", err)
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("CREATE INDEX IF NOT EXISTS e002_v01_stop_claim_idx ON %s (tenant_id,delivered_at,lease_until,created_at,event_id)", adapter.table("e002_v01_stop_outbox"))); err != nil {
		return fmt.Errorf("index_e002_v01_stop_claim: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("commit_e002_schema_init: %w", err)
	}
	return nil
}

func (adapter *PostgresAdapter) resetForTesting(ctx context.Context) error {
	if _, err := adapter.db.ExecContext(ctx, "DROP SCHEMA IF EXISTS "+quoteIdentifier(adapter.schema)+" CASCADE"); err != nil {
		return err
	}
	return adapter.initialize(ctx)
}

func (adapter *PostgresAdapter) fault(stage string) error {
	if adapter.faultHook == nil {
		return nil
	}
	return adapter.faultHook(stage)
}

func setDurableCommit(ctx context.Context, tx *sql.Tx) error {
	_, err := tx.ExecContext(ctx, "SET LOCAL synchronous_commit = on")
	return err
}

func (adapter *PostgresAdapter) insertAuditTx(ctx context.Context, tx *sql.Tx, event AuditEvent) (int64, error) {
	if event.SchemaVersion == 1 {
		return adapter.insertV01AuditTx(ctx, tx, event)
	}
	if event.SchemaVersion != 0 {
		return 0, fmt.Errorf("%w: invalid_audit_schema_version", ErrInvalid)
	}
	if err := validateText(event.RequestID, "request_id"); err != nil {
		return 0, err
	}
	if err := validateText(event.OperationID, "operation_id"); err != nil {
		return 0, err
	}
	if event.Decision != "allow" && event.Decision != "deny" {
		return 0, fmt.Errorf("%w: invalid_audit_decision", ErrInvalid)
	}
	if err := validateText(event.ReasonCode, "reason_code"); err != nil {
		return 0, err
	}
	if event.CreatedAt < 0 {
		return 0, fmt.Errorf("%w: invalid_audit_timestamp", ErrInvalid)
	}
	if event.EventID == "" {
		id, err := newID()
		if err != nil {
			return 0, err
		}
		event.EventID = id
	}
	outcome := event.Outcome
	if outcome == nil {
		outcome = map[string]any{}
	}
	outcomeJSON, err := encodeObject(outcome, "audit_outcome")
	if err != nil {
		return 0, err
	}
	var sequence int64
	err = tx.QueryRowContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(event_id, request_id, tenant_id, operation_id, decision, reason_code, outcome_json, created_at)
		VALUES ($1,$2,NULLIF($3,''),$4,$5,$6,$7,$8)
		RETURNING sequence`, adapter.table("e002_audit")),
		event.EventID, event.RequestID, event.TenantID, event.OperationID,
		event.Decision, event.ReasonCode, outcomeJSON, event.CreatedAt,
	).Scan(&sequence)
	return sequence, err
}

func (adapter *PostgresAdapter) insertV01AuditTx(ctx context.Context, tx *sql.Tx, event AuditEvent) (int64, error) {
	invalid := func(reason string) (int64, error) {
		return 0, fmt.Errorf("%w: %s", ErrAuditUnavailable, reason)
	}
	if !uuidPattern.MatchString(event.RequestID) {
		return invalid("invalid_request_id")
	}
	if event.Route == "" || event.Method == "" {
		return invalid("missing_route_or_method")
	}
	if event.AuthzDecision != "allow" && event.AuthzDecision != "deny" &&
		event.AuthzDecision != "error" && event.AuthzDecision != "not_evaluated" {
		return invalid("invalid_authz_decision")
	}
	if event.ValidationResult != "pass" && event.ValidationResult != "fail" && event.ValidationResult != "skipped" {
		return invalid("invalid_validation_result")
	}
	switch event.AdmissionOutcome {
	case "admitted", "replayed", "rejected_parse", "rejected_principal", "rejected_authz", "rejected_validation", "rejected_idempotency_conflict", "rejected_capacity":
	default:
		return invalid("invalid_admission_outcome")
	}
	if event.ExecutionOutcome != "not_executed" && event.ExecutionOutcome != "completed" && event.ExecutionOutcome != "failed" {
		return invalid("invalid_execution_outcome")
	}
	if event.HTTPStatus < 100 || event.HTTPStatus > 599 {
		return invalid("invalid_http_status")
	}
	var sequence int64
	err := tx.QueryRowContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(request_id, principal_id, tenant_id, route, method, authz_decision, authz_reason_code,
		 validation_result, validation_error_code, admission_outcome, execution_outcome,
		 execution_error_code, http_status)
		VALUES ($1::uuid, NULLIF($2,''), NULLIF($3,''), $4, $5, $6, NULLIF($7,''),
		        $8, NULLIF($9,''), $10, $11, NULLIF($12,''), $13)
		RETURNING sequence`, adapter.table("e002_v01_audit")),
		event.RequestID, event.PrincipalID, event.TenantID, event.Route, event.Method,
		event.AuthzDecision, event.AuthzReasonCode, event.ValidationResult,
		event.ValidationErrorCode, event.AdmissionOutcome, event.ExecutionOutcome,
		event.ExecutionErrorCode, event.HTTPStatus,
	).Scan(&sequence)
	if err != nil {
		return 0, fmt.Errorf("%w: %v", ErrAuditUnavailable, err)
	}
	return sequence, nil
}

func (adapter *PostgresAdapter) AppendAudit(ctx context.Context, event AuditEvent) (int64, error) {
	if err := adapter.fault("before_audit_begin"); err != nil {
		return 0, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return 0, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return 0, err
	}
	if err := adapter.fault("before_audit_insert"); err != nil {
		return 0, err
	}
	sequence, err := adapter.insertAuditTx(ctx, tx, event)
	if err != nil {
		return 0, err
	}
	if err := tx.Commit(); err != nil {
		return 0, err
	}
	if err := adapter.fault("after_audit_commit"); err != nil {
		return 0, err
	}
	return sequence, nil
}

func (adapter *PostgresAdapter) AdmitJob(ctx context.Context, request AdmissionRequest) (AdmissionResult, error) {
	if err := validateText(request.TenantID, "tenant_id"); err != nil {
		return AdmissionResult{}, err
	}
	if err := validateText(request.OperationID, "operation_id"); err != nil {
		return AdmissionResult{}, err
	}
	if err := validateText(request.IdempotencyKey, "idempotency_key"); err != nil {
		return AdmissionResult{}, err
	}
	if request.AuditEvent.OperationID != request.OperationID {
		return AdmissionResult{}, fmt.Errorf("%w: audit_operation_mismatch", ErrInvalid)
	}
	if err := validateText(request.AuditEvent.RequestID, "request_id"); err != nil {
		return AdmissionResult{}, err
	}
	if request.AuditEvent.CreatedAt < 0 {
		return AdmissionResult{}, fmt.Errorf("%w: invalid_created_at", ErrInvalid)
	}
	payloadJSON, err := encodeObject(request.Payload, "payload")
	if err != nil {
		return AdmissionResult{}, err
	}
	outboxJSON, err := encodeObject(request.OutboxPayload, "outbox_payload")
	if err != nil {
		return AdmissionResult{}, err
	}
	requestHash, err := canonicalHash(map[string]any{
		"operation_id": request.OperationID,
		"payload":      request.Payload,
	})
	if err != nil {
		return AdmissionResult{}, err
	}
	scope, err := canonicalJSON([]string{request.TenantID, request.OperationID, request.IdempotencyKey})
	if err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("before_begin"); err != nil {
		return AdmissionResult{}, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return AdmissionResult{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return AdmissionResult{}, err
	}
	if request.OperationID == "jobs.submit" {
		owner, stored, reserveErr := reserveV01IdempotencyTx(ctx, tx, adapter, request.TenantID, request.OperationID, request.IdempotencyKey, requestHash)
		if reserveErr != nil {
			return AdmissionResult{}, reserveErr
		}
		if owner {
			// Migrate an existing pre-Option-A admission record on first use.
			// This prevents a deployment transition from admitting a duplicate job.
			var previousHash, previousOutcome string
			legacyErr := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT request_hash, outcome_json FROM %s
				WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3`, adapter.table("e002_idempotency_records")),
				request.TenantID, request.OperationID, request.IdempotencyKey,
			).Scan(&previousHash, &previousOutcome)
			if legacyErr == nil {
				var legacyBody map[string]any
				if err := json.Unmarshal([]byte(previousOutcome), &legacyBody); err != nil {
					return AdmissionResult{}, err
				}
				if _, err := tx.ExecContext(ctx, "UPDATE "+adapter.table("e002_idempotency_reservations")+" SET request_hash=$4 WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3",
					request.TenantID, request.OperationID, request.IdempotencyKey, previousHash); err != nil {
					return AdmissionResult{}, err
				}
				if err := storeV01IdempotencyResultTx(ctx, tx, adapter, request.TenantID, request.OperationID, request.IdempotencyKey, previousHash, 202, legacyBody); err != nil {
					return AdmissionResult{}, err
				}
				result := AdmissionResult{Outcome: legacyBody}
				audit := request.AuditEvent
				audit.TenantID = request.TenantID
				audit.OperationID = request.OperationID
				if previousHash == requestHash {
					result.Status = "replayed"
					audit.Decision, audit.ReasonCode, audit.Outcome = "allow", "IDEMPOTENCY_REPLAY", legacyBody
					setV01AdmissionOutcome(&audit, "replayed", "not_executed", 202)
				} else {
					result.Status = "conflict"
					result.Outcome = map[string]any{"code": "IDEMPOTENCY_PAYLOAD_CONFLICT"}
					audit.Decision, audit.ReasonCode, audit.Outcome = "deny", "IDEMPOTENCY_PAYLOAD_CONFLICT", result.Outcome
					setV01AdmissionOutcome(&audit, "rejected_idempotency_conflict", "not_executed", 409)
				}
				if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
					return AdmissionResult{}, err
				}
				if err := tx.Commit(); err != nil {
					return AdmissionResult{}, err
				}
				return result, nil
			}
			if !errors.Is(legacyErr, sql.ErrNoRows) {
				return AdmissionResult{}, legacyErr
			}
		} else {
			result := AdmissionResult{}
			audit := request.AuditEvent
			audit.TenantID = request.TenantID
			audit.OperationID = request.OperationID
			if stored.RequestHash == requestHash {
				result.Status = "replayed"
				result.Outcome = stored.Body
				audit.Decision, audit.ReasonCode, audit.Outcome = "allow", "IDEMPOTENCY_REPLAY", stored.Body
				setV01AdmissionOutcome(&audit, "replayed", "not_executed", 202)
			} else {
				result.Status = "conflict"
				result.Outcome = map[string]any{"code": "IDEMPOTENCY_PAYLOAD_CONFLICT"}
				audit.Decision, audit.ReasonCode, audit.Outcome = "deny", "IDEMPOTENCY_PAYLOAD_CONFLICT", result.Outcome
				setV01AdmissionOutcome(&audit, "rejected_idempotency_conflict", "not_executed", 409)
			}
			if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
				return AdmissionResult{}, err
			}
			if err := tx.Commit(); err != nil {
				return AdmissionResult{}, err
			}
			return result, nil
		}
	} else {
		// Legacy E-002 operations retain their original idempotency protocol.
		if _, err := tx.ExecContext(ctx,
			"SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", string(scope),
		); err != nil {
			return AdmissionResult{}, err
		}
		var previousHash, previousOutcome string
		err = tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT request_hash, outcome_json FROM %s
			WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3`, adapter.table("e002_idempotency_records")),
			request.TenantID, request.OperationID, request.IdempotencyKey,
		).Scan(&previousHash, &previousOutcome)
		if err != nil && !errors.Is(err, sql.ErrNoRows) {
			return AdmissionResult{}, err
		}
		if err == nil {
			result := AdmissionResult{}
			audit := AuditEvent{
				RequestID: request.AuditEvent.RequestID, TenantID: request.TenantID,
				OperationID: request.OperationID, CreatedAt: request.AuditEvent.CreatedAt,
			}
			if previousHash == requestHash {
				result.Status = "replayed"
				if err := json.Unmarshal([]byte(previousOutcome), &result.Outcome); err != nil {
					return AdmissionResult{}, err
				}
				audit.Decision, audit.ReasonCode, audit.Outcome = "allow", "IDEMPOTENCY_REPLAY", result.Outcome
			} else {
				result.Status = "conflict"
				result.Outcome = map[string]any{"code": "IDEMPOTENCY_PAYLOAD_CONFLICT"}
				audit.Decision, audit.ReasonCode, audit.Outcome = "deny", "IDEMPOTENCY_PAYLOAD_CONFLICT", result.Outcome
			}
			if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
				return AdmissionResult{}, err
			}
			if err := tx.Commit(); err != nil {
				return AdmissionResult{}, err
			}
			return result, nil
		}
	}

	if request.OperationID == "jobs.submit" {
		if _, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", "e002-global-job-capacity-v1"); err != nil {
			return AdmissionResult{}, err
		}
		var outstanding, running int64
		if err := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT
			COUNT(*) FILTER (WHERE state IN ('queued','running','cancellation_requested')),
			COUNT(*) FILTER (WHERE state IN ('running','cancellation_requested'))
			FROM %s WHERE operation_id='jobs.submit'`, adapter.table("e002_jobs"))).Scan(&outstanding, &running); err != nil {
			return AdmissionResult{}, err
		}
		if outstanding >= 1000 || running >= 16 {
			if _, err := tx.ExecContext(ctx, fmt.Sprintf(`DELETE FROM %s
				WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3`, adapter.table("e002_idempotency_reservations")),
				request.TenantID, request.OperationID, request.IdempotencyKey); err != nil {
				return AdmissionResult{}, err
			}
			outcome := map[string]any{"code":"RateLimited","reason":"durable_work_queue_at_capacity"}
			audit := request.AuditEvent
			audit.TenantID, audit.OperationID = request.TenantID, request.OperationID
			audit.Decision, audit.ReasonCode, audit.Outcome = "deny", "durable_work_queue_at_capacity", outcome
			audit.AuthzReasonCode = "durable_work_queue_at_capacity"
			setV01AdmissionOutcome(&audit, "rejected_capacity", "not_executed", 429)
			if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
				return AdmissionResult{}, err
			}
			if err := tx.Commit(); err != nil {
				return AdmissionResult{}, err
			}
			return AdmissionResult{Status:"rate_limited", Outcome:outcome}, nil
		}
	}
	jobID, err := newID()
	if err != nil {
		return AdmissionResult{}, err
	}
	eventID, err := newID()
	if err != nil {
		return AdmissionResult{}, err
	}
	outcome := map[string]any{"job_id": jobID, "state": "queued"}
	outcomeJSON, err := encodeObject(outcome, "admission_outcome")
	if err != nil {
		return AdmissionResult{}, err
	}
	var now int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil {
		return AdmissionResult{}, err
	}

	deadlineAt := int64(0)
	if request.OperationID == "jobs.submit" {
		deadlineAt = now + 3_600_000
		if deadlineAt < now {
			return AdmissionResult{}, fmt.Errorf("%w: job_deadline_overflow", ErrInvalid)
		}
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(job_id, tenant_id, operation_id, payload_json, state, created_at, deadline_at)
		VALUES ($1,$2,$3,$4,'queued',$5,$6)`, adapter.table("e002_jobs")),
		jobID, request.TenantID, request.OperationID, payloadJSON, now, deadlineAt,
	); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("after_job"); err != nil {
		return AdmissionResult{}, err
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(event_id, tenant_id, operation_id, job_id, payload_json, created_at)
		VALUES ($1,$2,$3,$4,$5,$6)`, adapter.table("e002_outbox")),
		eventID, request.TenantID, request.OperationID, jobID, outboxJSON, now,
	); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("after_outbox"); err != nil {
		return AdmissionResult{}, err
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(tenant_id, operation_id, idempotency_key, request_hash, job_id, outcome_json)
		VALUES ($1,$2,$3,$4,$5,$6)`, adapter.table("e002_idempotency_records")),
		request.TenantID, request.OperationID, request.IdempotencyKey, requestHash, jobID, outcomeJSON,
	); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("after_idempotency"); err != nil {
		return AdmissionResult{}, err
	}
	if request.OperationID == "jobs.submit" {
		if err := storeV01IdempotencyResultTx(ctx, tx, adapter, request.TenantID, request.OperationID, request.IdempotencyKey, requestHash, 202, outcome); err != nil {
			return AdmissionResult{}, err
		}
	}
	admissionAudit := request.AuditEvent
	admissionAudit.TenantID = request.TenantID
	admissionAudit.OperationID = request.OperationID
	admissionAudit.Decision = "allow"
	admissionAudit.ReasonCode = "JOB_ADMITTED"
	admissionAudit.Outcome = outcome
	setV01AdmissionOutcome(&admissionAudit, "admitted", "completed", 202)
	if _, err := adapter.insertAuditTx(ctx, tx, admissionAudit); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("after_audit"); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("before_commit"); err != nil {
		return AdmissionResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return AdmissionResult{}, err
	}
	if err := adapter.fault("after_commit"); err != nil {
		// The caller has an ambiguous outcome. A retry with the same key must
		// reconcile through the durable idempotency record.
		return AdmissionResult{}, err
	}
	return AdmissionResult{Status: "created", Outcome: outcome}, nil
}

func (adapter *PostgresAdapter) LookupIdempotency(ctx context.Context, tenantID, operationID, key string) (*IdempotencyRecord, error) {
	var record IdempotencyRecord
	var outcomeJSON string
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf(`SELECT tenant_id, operation_id, idempotency_key,
		request_hash, job_id::text, outcome_json FROM %s
		WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3`, adapter.table("e002_idempotency_records")),
		tenantID, operationID, key,
	).Scan(&record.TenantID, &record.OperationID, &record.IdempotencyKey,
		&record.RequestHash, &record.JobID, &outcomeJSON)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	record.Outcome, err = decodeObject(outcomeJSON)
	return &record, err
}

func (adapter *PostgresAdapter) ReadJob(ctx context.Context, jobID string) (*Job, error) {
	var job Job
	var payloadJSON string
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf(`SELECT job_id::text, tenant_id, operation_id,
		payload_json, state, cancellation_generation, created_at FROM %s WHERE job_id=$1`, adapter.table("e002_jobs")),
		jobID,
	).Scan(&job.JobID, &job.TenantID, &job.OperationID, &payloadJSON, &job.State, &job.CancellationGeneration, &job.CreatedAt)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	job.Payload, err = decodeObject(payloadJSON)
	return &job, err
}


func (adapter *PostgresAdapter) CreateItem(ctx context.Context, request ItemCreateRequest) (*Item, int64, error) {
	if err := validateText(request.TenantID, "tenant_id"); err != nil {
		return nil, 0, err
	}
	if err := validateText(request.Name, "item_name"); err != nil {
		return nil, 0, err
	}
	if request.AuditEvent.OperationID != "" && request.AuditEvent.OperationID != "items.create" {
		return nil, 0, fmt.Errorf("%w: audit_operation_mismatch", ErrInvalid)
	}
	if err := adapter.fault("before_v01_item_begin"); err != nil {
		return nil, 0, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return nil, 0, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("before_v01_item_insert"); err != nil {
		return nil, 0, err
	}
	itemID, err := newID()
	if err != nil {
		return nil, 0, err
	}
	item := &Item{ItemID: itemID, TenantID: request.TenantID, Name: request.Name, CreatedAt: request.AuditEvent.CreatedAt}
	err = tx.QueryRowContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(item_id, tenant_id, name, created_at)
		VALUES ($1,$2,$3,$4)
		ON CONFLICT (tenant_id, name) DO NOTHING
		RETURNING item_id::text`, adapter.table("e002_v01_items")),
		itemID, request.TenantID, request.Name, request.AuditEvent.CreatedAt,
	).Scan(&item.ItemID)
	if errors.Is(err, sql.ErrNoRows) {
		event := request.AuditEvent
		event.TenantID = request.TenantID
		event.OperationID = "items.create"
		event.Decision = "deny"
		event.ReasonCode = "ITEM_NAME_CONFLICT"
		event.Outcome = map[string]any{"name": request.Name, "status": "conflict"}
		if err := adapter.fault("before_v01_item_audit"); err != nil {
			return nil, 0, err
		}
		sequence, auditErr := adapter.insertAuditTx(ctx, tx, event)
		if auditErr != nil {
			return nil, 0, auditErr
		}
		if err := adapter.fault("after_v01_item_audit"); err != nil {
			return nil, 0, err
		}
		if err := adapter.fault("before_v01_item_commit"); err != nil {
			return nil, 0, err
		}
		if err := tx.Commit(); err != nil {
			return nil, 0, err
		}
		return nil, sequence, ErrConflict
	}
	if err != nil {
		var postgresError *pgconn.PgError
		if errors.As(err, &postgresError) && postgresError.Code == "23505" {
			return nil, 0, ErrConflict
		}
		return nil, 0, err
	}
	if err := adapter.fault("after_v01_item_insert"); err != nil {
		return nil, 0, err
	}
	event := request.AuditEvent
	event.TenantID = request.TenantID
	event.OperationID = "items.create"
	event.Decision = "allow"
	event.ReasonCode = "AUTHORIZED"
	event.Outcome = map[string]any{"item_id": item.ItemID, "name": item.Name}
	if err := adapter.fault("before_v01_item_audit"); err != nil {
		return nil, 0, err
	}
	sequence, err := adapter.insertAuditTx(ctx, tx, event)
	if err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("after_v01_item_audit"); err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("before_v01_item_commit"); err != nil {
		return nil, 0, err
	}
	if err := tx.Commit(); err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("after_v01_item_commit"); err != nil {
		return nil, sequence, err
	}
	return item, sequence, nil
}

func (adapter *PostgresAdapter) insertResourceReadAuditTx(
	ctx context.Context,
	tx *sql.Tx,
	event AuditEvent,
	tenantID string,
	operationID string,
	status string,
	outcome map[string]any,
) (int64, error) {
	if event.OperationID != "" && event.OperationID != operationID {
		return 0, fmt.Errorf("%w: audit_operation_mismatch", ErrInvalid)
	}
	event.TenantID = tenantID
	event.OperationID = operationID
	event.Outcome = outcome
	switch status {
	case "found":
		event.Decision, event.ReasonCode = "allow", "AUTHORIZED"
	case "tenant_mismatch":
		event.Decision, event.ReasonCode = "deny", "TENANT_MISMATCH"
	default:
		event.Decision, event.ReasonCode = "deny", "RESOURCE_NOT_FOUND"
	}
	if event.SchemaVersion == 1 {
		switch status {
		case "found":
			setV01AdmissionOutcome(&event, "admitted", "completed", 200)
		case "tenant_mismatch":
			event.AuthzDecision = "deny"
			event.AuthzReasonCode = "TENANT_MISMATCH"
			setV01AdmissionOutcome(&event, "rejected_authz", "not_executed", 403)
		default:
			event.AuthzDecision = "deny"
			event.AuthzReasonCode = "RESOURCE_NOT_FOUND"
			setV01AdmissionOutcome(&event, "rejected_authz", "not_executed", 404)
		}
	}
	return adapter.insertAuditTx(ctx, tx, event)
}

// ReadItemForTenant commits the read outcome and its final audit row together.
// Malformed identifiers are recorded as not-found without issuing a UUID cast.
// This keeps caller-controlled path values out of PostgreSQL UUID parsing.
func (adapter *PostgresAdapter) ReadItemForTenant(
	ctx context.Context,
	tenantID string,
	itemID string,
	event AuditEvent,
) (ResourceReadResult, error) {
	if !uuidPattern.MatchString(itemID) {
		return adapter.readItem(ctx, tenantID, itemID, false, event)
	}
	return adapter.readItem(ctx, tenantID, itemID, false, event)
}

func (adapter *PostgresAdapter) ReadItemByNameForTenant(
	ctx context.Context,
	tenantID string,
	name string,
	event AuditEvent,
) (ResourceReadResult, error) {
	if err := validateText(name, "item_name"); err != nil {
		return ResourceReadResult{}, err
	}
	return adapter.readItem(ctx, tenantID, name, true, event)
}

func (adapter *PostgresAdapter) readItem(
	ctx context.Context,
	tenantID string,
	lookup string,
	byName bool,
	event AuditEvent,
) (ResourceReadResult, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil {
		return ResourceReadResult{}, err
	}
	if err := adapter.fault("before_v01_read_begin"); err != nil {
		return ResourceReadResult{}, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead})
	if err != nil {
		return ResourceReadResult{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return ResourceReadResult{}, err
	}

	result := ResourceReadResult{Status: "not_found"}
	if byName {
		var item Item
		err := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT item_id::text, tenant_id, name, created_at
			FROM %s WHERE tenant_id=$1 AND name=$2 ORDER BY created_at,item_id LIMIT 1`,
			adapter.table("e002_v01_items")), tenantID, lookup,
		).Scan(&item.ItemID, &item.TenantID, &item.Name, &item.CreatedAt)
		if err == nil {
			result.Status, result.Item = "found", &item
		} else if !errors.Is(err, sql.ErrNoRows) {
			return ResourceReadResult{}, err
		} else {
			var exists bool
			if err := tx.QueryRowContext(ctx, fmt.Sprintf(
				"SELECT EXISTS(SELECT 1 FROM %s WHERE name=$1 AND tenant_id<>$2)",
				adapter.table("e002_v01_items")), lookup, tenantID,
			).Scan(&exists); err != nil {
				return ResourceReadResult{}, err
			}
			if exists {
				result.Status = "tenant_mismatch"
			}
		}
	} else if uuidPattern.MatchString(lookup) {
		var owner string
		err := tx.QueryRowContext(ctx, fmt.Sprintf(
			"SELECT tenant_id FROM %s WHERE item_id=$1::uuid",
			adapter.table("e002_v01_items")), lookup,
		).Scan(&owner)
		if err == nil {
			if owner != tenantID {
				result.Status = "tenant_mismatch"
			} else {
				var item Item
				if err := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT item_id::text, tenant_id, name, created_at
					FROM %s WHERE item_id=$1::uuid AND tenant_id=$2`,
					adapter.table("e002_v01_items")), lookup, tenantID,
				).Scan(&item.ItemID, &item.TenantID, &item.Name, &item.CreatedAt); err != nil {
					return ResourceReadResult{}, err
				}
				result.Status, result.Item = "found", &item
			}
		} else if !errors.Is(err, sql.ErrNoRows) {
			return ResourceReadResult{}, err
		}
	}
	outcome := map[string]any{"status": result.Status}
	if byName {
		outcome["name"] = lookup
	} else {
		outcome["item_id"] = lookup
	}
	if result.Item != nil {
		outcome["item_id"] = result.Item.ItemID
		outcome["name"] = result.Item.Name
	}
	if err := adapter.fault("before_v01_read_audit"); err != nil {
		return ResourceReadResult{}, err
	}
	sequence, err := adapter.insertResourceReadAuditTx(ctx, tx, event, tenantID, "items.read", result.Status, outcome)
	if err != nil {
		return ResourceReadResult{}, err
	}
	if err := adapter.fault("after_v01_read_audit"); err != nil {
		return ResourceReadResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return ResourceReadResult{}, err
	}
	result.AuditSequence = sequence
	return result, nil
}

func (adapter *PostgresAdapter) ReadJobForTenant(
	ctx context.Context,
	tenantID string,
	jobID string,
	event AuditEvent,
) (ResourceReadResult, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil {
		return ResourceReadResult{}, err
	}
	if err := adapter.fault("before_v01_read_begin"); err != nil {
		return ResourceReadResult{}, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead})
	if err != nil {
		return ResourceReadResult{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return ResourceReadResult{}, err
	}
	result := ResourceReadResult{Status: "not_found"}
	if uuidPattern.MatchString(jobID) {
		var owner string
		err := tx.QueryRowContext(ctx, fmt.Sprintf(
			"SELECT tenant_id FROM %s WHERE job_id=$1::uuid",
			adapter.table("e002_jobs")), jobID,
		).Scan(&owner)
		if err == nil {
			if owner != tenantID {
				result.Status = "tenant_mismatch"
			} else {
				var job Job
				var payloadJSON string
				if err := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT job_id::text, tenant_id, operation_id,
					payload_json, state, cancellation_generation, created_at FROM %s WHERE job_id=$1::uuid AND tenant_id=$2`,
					adapter.table("e002_jobs")), jobID, tenantID,
				).Scan(&job.JobID, &job.TenantID, &job.OperationID, &payloadJSON, &job.State, &job.CancellationGeneration, &job.CreatedAt); err != nil {
					return ResourceReadResult{}, err
				}
				job.Payload, err = decodeObject(payloadJSON)
				if err != nil {
					return ResourceReadResult{}, err
				}
				result.Status, result.Job = "found", &job
			}
		} else if !errors.Is(err, sql.ErrNoRows) {
			return ResourceReadResult{}, err
		}
	}
	outcome := map[string]any{"status": result.Status, "job_id": jobID}
	if result.Job != nil {
		outcome["state"] = result.Job.State
		outcome["cancellation_generation"] = result.Job.CancellationGeneration
	}
	if err := adapter.fault("before_v01_read_audit"); err != nil {
		return ResourceReadResult{}, err
	}
	sequence, err := adapter.insertResourceReadAuditTx(ctx, tx, event, tenantID, "jobs.read", result.Status, outcome)
	if err != nil {
		return ResourceReadResult{}, err
	}
	if err := adapter.fault("after_v01_read_audit"); err != nil {
		return ResourceReadResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return ResourceReadResult{}, err
	}
	result.AuditSequence = sequence
	return result, nil
}

func scanOutbox(scanner interface{ Scan(...any) error }) (*OutboxEvent, error) {
	var event OutboxEvent
	var payloadJSON string
	var leaseOwner sql.NullString
	var leaseUntil, deliveredAt sql.NullInt64
	err := scanner.Scan(
		&event.EventID, &event.TenantID, &event.OperationID, &event.JobID,
		&payloadJSON, &event.CreatedAt, &leaseOwner, &event.LeaseToken,
		&leaseUntil, &deliveredAt,
	)
	if err != nil {
		return nil, err
	}
	event.Payload, err = decodeObject(payloadJSON)
	if err != nil {
		return nil, err
	}
	if leaseOwner.Valid {
		event.LeaseOwner = leaseOwner.String
	}
	if leaseUntil.Valid {
		value := leaseUntil.Int64
		event.LeaseUntil = &value
	}
	if deliveredAt.Valid {
		value := deliveredAt.Int64
		event.DeliveredAt = &value
	}
	return &event, nil
}

const outboxColumns = "event_id::text, tenant_id, operation_id, job_id::text, payload_json, created_at, lease_owner, lease_token, lease_until, delivered_at"

func (adapter *PostgresAdapter) ReadOutboxForJob(ctx context.Context, jobID string) (*OutboxEvent, error) {
	event, err := scanOutbox(adapter.db.QueryRowContext(ctx,
		fmt.Sprintf("SELECT %s FROM %s WHERE job_id=$1", outboxColumns, adapter.table("e002_outbox")),
		jobID,
	))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return event, err
}

func (adapter *PostgresAdapter) ClaimOutbox(ctx context.Context, consumer string, limit int, leaseSeconds, now int64) ([]OutboxEvent, error) {
	if err := validateText(consumer, "consumer"); err != nil {
		return nil, err
	}
	if limit < 1 || limit > 1000 || leaseSeconds < 1 || now < 0 {
		return nil, fmt.Errorf("%w: invalid_outbox_claim", ErrInvalid)
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return nil, err
	}
	rows, err := tx.QueryContext(ctx, fmt.Sprintf(`SELECT event_id::text FROM %s
		WHERE delivered_at IS NULL AND (lease_until IS NULL OR lease_until <= $1)
		ORDER BY created_at, event_id LIMIT $2 FOR UPDATE SKIP LOCKED`, adapter.table("e002_outbox")),
		now, limit,
	)
	if err != nil {
		return nil, err
	}
	var ids []string
	for rows.Next() {
		var eventID string
		if err := rows.Scan(&eventID); err != nil {
			_ = rows.Close()
			return nil, err
		}
		ids = append(ids, eventID)
	}
	if err := rows.Err(); err != nil {
		_ = rows.Close()
		return nil, err
	}
	_ = rows.Close()

	claimed := make([]OutboxEvent, 0, len(ids))
	for _, eventID := range ids {
		if _, err := tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s
			SET lease_owner=$1, lease_token=lease_token+1, lease_until=$2
			WHERE event_id=$3 AND delivered_at IS NULL`, adapter.table("e002_outbox")),
			consumer, now+leaseSeconds, eventID,
		); err != nil {
			return nil, err
		}
		event, err := scanOutbox(tx.QueryRowContext(ctx,
			fmt.Sprintf("SELECT %s FROM %s WHERE event_id=$1", outboxColumns, adapter.table("e002_outbox")),
			eventID,
		))
		if err != nil {
			return nil, err
		}
		claimed = append(claimed, *event)
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return claimed, nil
}

func (adapter *PostgresAdapter) AckOutbox(ctx context.Context, eventID, consumer string, leaseToken, now int64) (bool, error) {
	if err := validateText(eventID, "event_id"); err != nil {
		return false, err
	}
	if err := validateText(consumer, "consumer"); err != nil {
		return false, err
	}
	if leaseToken < 1 || now < 0 {
		return false, fmt.Errorf("%w: invalid_outbox_ack", ErrInvalid)
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return false, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return false, err
	}
	result, err := tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s
		SET delivered_at=$1, lease_owner=NULL, lease_until=NULL
		WHERE event_id=$2 AND lease_owner=$3 AND lease_token=$4
		  AND lease_until>$1 AND delivered_at IS NULL`, adapter.table("e002_outbox")),
		now, eventID, consumer, leaseToken,
	)
	if err != nil {
		return false, err
	}
	affected, err := result.RowsAffected()
	if err != nil {
		return false, err
	}
	if err := tx.Commit(); err != nil {
		return false, err
	}
	return affected == 1, nil
}

func (adapter *PostgresAdapter) ApplyConsumerEffect(ctx context.Context, consumer, eventID string, effect map[string]any, now int64) (bool, error) {
	if err := validateText(consumer, "consumer"); err != nil {
		return false, err
	}
	if err := validateText(eventID, "event_id"); err != nil {
		return false, err
	}
	if now < 0 {
		return false, fmt.Errorf("%w: invalid_consumer_timestamp", ErrInvalid)
	}
	effectJSON, err := encodeObject(effect, "consumer_effect")
	if err != nil {
		return false, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return false, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return false, err
	}
	result, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s (consumer,event_id,consumed_at)
		VALUES ($1,$2,$3) ON CONFLICT (consumer,event_id) DO NOTHING`, adapter.table("e002_consumed_events")),
		consumer, eventID, now,
	)
	if err != nil {
		return false, err
	}
	affected, err := result.RowsAffected()
	if err != nil {
		return false, err
	}
	if affected == 0 {
		if err := tx.Commit(); err != nil {
			return false, err
		}
		return false, nil
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s (consumer,event_id,effect_json)
		VALUES ($1,$2,$3)`, adapter.table("e002_consumer_effects")),
		consumer, eventID, effectJSON,
	); err != nil {
		return false, err
	}
	if err := tx.Commit(); err != nil {
		return false, err
	}
	return true, nil
}

func (adapter *PostgresAdapter) Recover(ctx context.Context) (RecoveryCounts, error) {
	var counts RecoveryCounts
	tables := []struct {
		name string
		dest *int64
	}{
		{"e002_jobs", &counts.Jobs},
		{"e002_outbox", &counts.Outbox},
		{"e002_idempotency_records", &counts.Idempotency},
		{"e002_audit", &counts.Audit},
		{"e002_consumed_events", &counts.ConsumedEvents},
		{"e002_consumer_effects", &counts.ConsumerEffects},
		{"e002_v01_stop_outbox", &counts.StopCommands},
		{"e002_v01_stop_acks", &counts.StopAcks},
		{"e002_v01_cancellation_idempotency", &counts.CancellationKeys},
		{"e002_idempotency_reservations", &counts.IdempotencyReservations},
		{"e002_v01_idempotency_results", &counts.IdempotencyResults},
		{"e002_v01_item_idempotency", &counts.ItemIdempotency},
	}
	for _, table := range tables {
		if err := adapter.db.QueryRowContext(ctx,
			"SELECT COUNT(*) FROM "+adapter.table(table.name),
		).Scan(table.dest); err != nil {
			return RecoveryCounts{}, err
		}
	}
	var v01AuditCount int64
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT COUNT(*) FROM "+adapter.table("e002_v01_audit"),
	).Scan(&v01AuditCount); err != nil {
		return RecoveryCounts{}, err
	}
	counts.Audit += v01AuditCount
	return counts, nil
}

func (adapter *PostgresAdapter) Metadata(ctx context.Context) (Metadata, error) {
	var metadata Metadata
	metadata.Engine = "postgresql"
	metadata.Canonicalization = CanonicalizationVersion
	metadata.DurabilityProfile = "fsync=on + synchronous_commit=on"
	err := adapter.db.QueryRowContext(ctx, "SHOW server_version").Scan(&metadata.EngineVersion)
	if err != nil {
		return Metadata{}, err
	}
	if err := adapter.db.QueryRowContext(ctx, "SHOW fsync").Scan(&metadata.Fsync); err != nil {
		return Metadata{}, err
	}
	if err := adapter.db.QueryRowContext(ctx, "SHOW synchronous_commit").Scan(&metadata.SynchronousCommit); err != nil {
		return Metadata{}, err
	}
	if err := adapter.db.QueryRowContext(ctx, "SHOW wal_level").Scan(&metadata.WALLevel); err != nil {
		return Metadata{}, err
	}
	if err := adapter.db.QueryRowContext(ctx, "SHOW transaction_isolation").Scan(&metadata.TransactionIsolation); err != nil {
		return Metadata{}, err
	}
	return metadata, nil
}

func (adapter *PostgresAdapter) Close() error {
	if adapter == nil || adapter.db == nil {
		return nil
	}
	return adapter.db.Close()
}

var _ Adapter = (*PostgresAdapter)(nil)

