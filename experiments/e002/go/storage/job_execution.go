package storage

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
)

type RebuildPageOutcome struct {
	ProcessedItems int64
	Finished       bool
	Published      *bool
}

func (adapter *PostgresAdapter) ensureJobExecutionSchema(ctx context.Context) error {
	statements := []string{
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT PRIMARY KEY,
			next_revision BIGINT NOT NULL DEFAULT 0 CHECK(next_revision >= 0),
			active_revision BIGINT NOT NULL DEFAULT 0 CHECK(active_revision >= 0)
		)`, adapter.table("e002_v01_item_catalog_state")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			job_id UUID NOT NULL,
			revision BIGINT NOT NULL CHECK(revision > 0),
			cursor UUID,
			processed_items BIGINT NOT NULL DEFAULT 0 CHECK(processed_items >= 0),
			state TEXT NOT NULL CHECK(state IN ('running','completed','failed','cancelled')),
			created_at BIGINT NOT NULL,
			updated_at BIGINT NOT NULL,
			PRIMARY KEY(tenant_id,job_id)
		)`, adapter.table("e002_v01_item_catalog_rebuild_runs")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			revision BIGINT NOT NULL,
			item_id UUID NOT NULL,
			name TEXT NOT NULL,
			name_key TEXT NOT NULL,
			source_created_at BIGINT NOT NULL,
			PRIMARY KEY(tenant_id,revision,item_id)
		)`, adapter.table("e002_v01_item_catalog_projection")),
		fmt.Sprintf("CREATE INDEX IF NOT EXISTS e002_v01_item_catalog_active_idx ON %s (tenant_id,revision,item_id)", adapter.table("e002_v01_item_catalog_projection")),
		fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			tenant_id TEXT NOT NULL,
			job_id UUID NOT NULL,
			result_json TEXT NOT NULL,
			created_at BIGINT NOT NULL,
			PRIMARY KEY(tenant_id,job_id)
		)`, adapter.table("e002_worker_job_results")),
	}
	for _, statement := range statements {
		if _, err := adapter.db.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("initialize_job_execution_schema: %w", err)
		}
	}
	// Process identity is persisted at claim time so a replacement supervisor
	// can distinguish an exited process from a live process after restart.
	for _, column := range []string{
		"execution_host_id TEXT",
		"execution_worker_id TEXT",
		"execution_pid_namespace TEXT",
		"execution_boot_id TEXT",
		"execution_pid BIGINT",
		"execution_start_token TEXT",
	} {
		if _, err := adapter.db.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s", adapter.table("e002_jobs"), column)); err != nil {
			return fmt.Errorf("migrate_execution_process_identity: %w", err)
		}
	}
	_, err := adapter.db.ExecContext(ctx, fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
		proof_id UUID PRIMARY KEY,
		tenant_id TEXT NOT NULL,
		job_id UUID NOT NULL REFERENCES %s(job_id),
		execution_generation BIGINT NOT NULL CHECK(execution_generation > 0),
		cancellation_generation BIGINT NOT NULL CHECK(cancellation_generation > 0),
		stop_event_id UUID NOT NULL,
		worker_id TEXT NOT NULL,
		reaper_worker_id TEXT NOT NULL,
		host_id TEXT NOT NULL,
		pid_namespace_id TEXT NOT NULL,
		boot_id TEXT NOT NULL,
		pid BIGINT NOT NULL CHECK(pid > 0),
		start_token TEXT NOT NULL,
		observation TEXT NOT NULL CHECK(observation IN ('process_absent','pid_reused','host_rebooted')),
		observed_at BIGINT NOT NULL,
		proof_json TEXT NOT NULL,
		UNIQUE(tenant_id,job_id,execution_generation,cancellation_generation,stop_event_id)
	)`, adapter.table("e002_v01_reaper_proofs"), adapter.table("e002_jobs")))
	if err != nil {
		return fmt.Errorf("initialize_reaper_proof_schema: %w", err)
	}
	return nil
}

// RunItemsRebuildPage commits no more than 100 source rows. Projection rows and
// the resume cursor share one transaction; publication and terminal state share
// another transaction with result, outbox delivery, and append-only audit.
func (adapter *PostgresAdapter) RunItemsRebuildPage(
	ctx context.Context,
	event OutboxEvent,
	workerID string,
	executionGeneration int64,
) (RebuildPageOutcome, error) {
	if err := validateText(workerID, "worker_id"); err != nil {
		return RebuildPageOutcome{}, err
	}
	payload, ok := event.Payload["payload"].(map[string]any)
	if event.OperationID != "jobs.submit" || event.Payload["topic"] != "jobs.submit" ||
		!ok || payload["operation"] != "items.rebuild" || executionGeneration < 1 || event.LeaseToken < 1 {
		return RebuildPageOutcome{}, fmt.Errorf("%w: invalid_job_payload", ErrInvalid)
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return RebuildPageOutcome{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return RebuildPageOutcome{}, err
	}
	var now int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil {
		return RebuildPageOutcome{}, err
	}
	fenceQuery := fmt.Sprintf(`SELECT 1
		FROM %s o JOIN %s j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id
		WHERE o.event_id=$1 AND o.job_id=$2 AND o.tenant_id=$3
		  AND o.operation_id='jobs.submit' AND o.lease_owner=$4
		  AND o.lease_token=$5 AND o.lease_until>$6 AND o.delivered_at IS NULL
		  AND j.state='running' AND j.execution_generation=$7
		FOR UPDATE OF o,j`, adapter.table("e002_outbox"), adapter.table("e002_jobs"))
	var fence int
	if err := tx.QueryRowContext(ctx, fenceQuery, event.EventID, event.JobID, event.TenantID, workerID, event.LeaseToken, now, executionGeneration).Scan(&fence); err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return RebuildPageOutcome{Finished: false}, nil
		}
		return RebuildPageOutcome{}, err
	}

	stateTable := adapter.table("e002_v01_item_catalog_state")
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s(tenant_id,next_revision,active_revision) VALUES($1,0,0) ON CONFLICT(tenant_id) DO NOTHING", stateTable), event.TenantID); err != nil {
		return RebuildPageOutcome{}, err
	}
	runTable := adapter.table("e002_v01_item_catalog_rebuild_runs")
	var revision, processed int64
	var cursor sql.NullString
	err = tx.QueryRowContext(ctx, fmt.Sprintf("SELECT revision,cursor::text,processed_items FROM %s WHERE tenant_id=$1 AND job_id=$2 FOR UPDATE", runTable), event.TenantID, event.JobID).Scan(&revision, &cursor, &processed)
	if errors.Is(err, sql.ErrNoRows) {
		if err := tx.QueryRowContext(ctx, fmt.Sprintf("UPDATE %s SET next_revision=next_revision+1 WHERE tenant_id=$1 RETURNING next_revision", stateTable), event.TenantID).Scan(&revision); err != nil {
			return RebuildPageOutcome{}, err
		}
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s(tenant_id,job_id,revision,cursor,processed_items,state,created_at,updated_at) VALUES($1,$2,$3,NULL,0,'running',$4,$4)", runTable), event.TenantID, event.JobID, revision, now); err != nil {
			return RebuildPageOutcome{}, err
		}
		processed = 0
		cursor = sql.NullString{}
	} else if err != nil {
		return RebuildPageOutcome{}, err
	}

	var cursorValue any
	if cursor.Valid {
		cursorValue = cursor.String
	}
	itemRows, err := tx.QueryContext(ctx, fmt.Sprintf("SELECT item_id::text,name,created_at FROM %s WHERE tenant_id=$1 AND ($2::uuid IS NULL OR item_id>$2::uuid) ORDER BY item_id ASC LIMIT 100", adapter.table("e002_v01_items")), event.TenantID, cursorValue)
	if err != nil {
		return RebuildPageOutcome{}, err
	}
	type sourceItem struct { id, name string; createdAt int64 }
	page := make([]sourceItem, 0, 100)
	for itemRows.Next() {
		var item sourceItem
		if err := itemRows.Scan(&item.id, &item.name, &item.createdAt); err != nil {
			_ = itemRows.Close()
			return RebuildPageOutcome{}, err
		}
		page = append(page, item)
	}
	if err := itemRows.Err(); err != nil {
		_ = itemRows.Close()
		return RebuildPageOutcome{}, err
	}
	_ = itemRows.Close()

	if len(page) > 0 {
		projection := adapter.table("e002_v01_item_catalog_projection")
		for _, item := range page {
			_, err := tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s(tenant_id,revision,item_id,name,name_key,source_created_at)
				VALUES($1,$2,$3,$4,lower(btrim($4) COLLATE "C"),$5)
				ON CONFLICT(tenant_id,revision,item_id) DO UPDATE
				SET name=EXCLUDED.name,name_key=EXCLUDED.name_key,source_created_at=EXCLUDED.source_created_at`, projection),
				event.TenantID, revision, item.id, item.name, item.createdAt)
			if err != nil { return RebuildPageOutcome{}, err }
		}
		processed += int64(len(page))
		lastID := page[len(page)-1].id
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET cursor=$1,processed_items=$2,updated_at=$3 WHERE tenant_id=$4 AND job_id=$5 AND revision=$6 AND state='running'", runTable), lastID, processed, now, event.TenantID, event.JobID, revision); err != nil {
			return RebuildPageOutcome{}, err
		}
		if err := tx.Commit(); err != nil { return RebuildPageOutcome{}, err }
		return RebuildPageOutcome{ProcessedItems: processed}, nil
	}

	var active int64
	if err := tx.QueryRowContext(ctx, fmt.Sprintf("UPDATE %s SET active_revision=GREATEST(active_revision,$2) WHERE tenant_id=$1 RETURNING active_revision", stateTable), event.TenantID, revision).Scan(&active); err != nil {
		return RebuildPageOutcome{}, err
	}
	published := active == revision
	result := map[string]any{"operation":"items.rebuild","status":"completed","revision":revision,"processed_items":processed,"published":published}
	resultJSON, err := encodeObject(result, "worker_job_result")
	if err != nil { return RebuildPageOutcome{}, err }
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s(tenant_id,job_id,result_json,created_at) VALUES($1,$2,$3,$4) ON CONFLICT(tenant_id,job_id) DO UPDATE SET result_json=EXCLUDED.result_json,created_at=EXCLUDED.created_at", adapter.table("e002_worker_job_results")), event.TenantID, event.JobID, resultJSON, now); err != nil {
		return RebuildPageOutcome{}, err
	}
	jobUpdate, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET state='completed' WHERE job_id=$1 AND tenant_id=$2 AND state='running' AND execution_generation=$3", adapter.table("e002_jobs")), event.JobID, event.TenantID, executionGeneration)
	if err != nil { return RebuildPageOutcome{}, err }
	if affected, _ := jobUpdate.RowsAffected(); affected != 1 {
		return RebuildPageOutcome{ProcessedItems:processed}, nil
	}
	outboxUpdate, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2 AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL", adapter.table("e002_outbox")), now, event.EventID, event.TenantID, workerID, event.LeaseToken)
	if err != nil { return RebuildPageOutcome{}, err }
	if affected, _ := outboxUpdate.RowsAffected(); affected != 1 {
		return RebuildPageOutcome{ProcessedItems:processed}, nil
	}
	if _, err := adapter.insertAuditTx(ctx, tx, AuditEvent{
		RequestID:"worker-"+event.EventID, TenantID:event.TenantID, OperationID:"jobs.submit",
		Decision:"allow", ReasonCode:"JOB_COMPLETED",
		Outcome:map[string]any{"job_id":event.JobID,"event_id":event.EventID,"worker_id":workerID,"outcome":"completed","lease_token":event.LeaseToken,"execution_generation":executionGeneration},
		CreatedAt:now,
	}); err != nil { return RebuildPageOutcome{}, err }
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET state='completed',updated_at=$1 WHERE tenant_id=$2 AND job_id=$3 AND revision=$4", runTable), now, event.TenantID, event.JobID, revision); err != nil {
		return RebuildPageOutcome{}, err
	}
	if err := tx.Commit(); err != nil { return RebuildPageOutcome{}, err }
	return RebuildPageOutcome{ProcessedItems:processed,Finished:true,Published:&published}, nil
}

func (adapter *PostgresAdapter) ExecutionGenerationForCancellation(ctx context.Context, tenantID, jobID string, cancellationGeneration int64) (int64, bool, error) {
	var executionGeneration int64
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf(
		"SELECT execution_generation FROM %s WHERE tenant_id=$1 AND job_id=$2::text::uuid AND state='cancellation_requested' AND cancellation_generation=$3 AND execution_generation>0",
		adapter.table("e002_jobs"),
	), tenantID, jobID, cancellationGeneration).Scan(&executionGeneration)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, false, nil
	}
	return executionGeneration, err == nil, err
}

func (adapter *PostgresAdapter) CurrentCancellationGeneration(ctx context.Context, tenantID, jobID string, generation, executionGeneration int64) (bool, error) {
	var current bool
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT state='cancellation_requested' AND cancellation_generation=$3 AND execution_generation=$4 FROM %s WHERE tenant_id=$1 AND job_id=$2", adapter.table("e002_jobs")), tenantID, jobID, generation, executionGeneration).Scan(&current)
	if errors.Is(err, sql.ErrNoRows) { return false, nil }
	return current, err
}

func (adapter *PostgresAdapter) PendingCancellationGeneration(ctx context.Context, tenantID, jobID string, executionGeneration int64) (int64, bool, error) {
	var generation int64
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT cancellation_generation FROM %s WHERE tenant_id=$1 AND job_id=$2 AND state='cancellation_requested' AND execution_generation=$3 AND cancellation_generation>0", adapter.table("e002_jobs")), tenantID, jobID, executionGeneration).Scan(&generation)
	if errors.Is(err, sql.ErrNoRows) { return 0, false, nil }
	return generation, err == nil, err
}
