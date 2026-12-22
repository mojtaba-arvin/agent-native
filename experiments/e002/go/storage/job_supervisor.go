package storage

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
)

// ClaimJobEvents leases durable jobs.submit events without allowing a worker
// to reclaim a job whose cancellation has already won the state transition.
func (adapter *PostgresAdapter) ClaimJobEvents(
	ctx context.Context,
	tenantID string,
	workerID string,
	limit int,
	leaseMillis int64,
) ([]OutboxEvent, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil {
		return nil, err
	}
	if err := validateText(workerID, "worker_id"); err != nil {
		return nil, err
	}
	if limit < 1 || limit > 64 || leaseMillis < 300 {
		return nil, invalid("invalid_job_claim")
	}
	processIdentity, err := CurrentExecutionProcessIdentity()
	if err != nil {
		return nil, invalid("execution_process_identity_unavailable")
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return nil, err
	}
	if _, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", "e002-global-job-capacity-v1"); err != nil {
		return nil, err
	}
	var now int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil {
		return nil, err
	}

	// Expire queued jobs in the same transaction that acknowledges their
	// submit event. Queued work has no live execution to stop, so this is a
	// safe terminal transition; running work requires the stop protocol.
	expiredRows, err := tx.QueryContext(ctx, fmt.Sprintf(`SELECT j.job_id::text,j.tenant_id,o.event_id::text,j.deadline_at
		FROM %s j JOIN %s o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id
		WHERE j.operation_id='jobs.submit' AND j.state='queued' AND j.deadline_at>0 AND j.deadline_at<=$1
		  AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL
		ORDER BY j.deadline_at,j.job_id FOR UPDATE OF j,o SKIP LOCKED`, adapter.table("e002_jobs"), adapter.table("e002_outbox")), now)
	if err != nil { return nil, err }
	type expiredJob struct { jobID, tenantID, eventID string; deadlineAt int64 }
	var expiredJobs []expiredJob
	for expiredRows.Next() {
		var job expiredJob
		if err := expiredRows.Scan(&job.jobID,&job.tenantID,&job.eventID,&job.deadlineAt); err != nil { _ = expiredRows.Close(); return nil, err }
		expiredJobs = append(expiredJobs,job)
	}
	if err := expiredRows.Err(); err != nil { _ = expiredRows.Close(); return nil, err }
	_ = expiredRows.Close()
	for _, job := range expiredJobs {
		updated, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET state='expired' WHERE tenant_id=$1 AND job_id=$2::uuid AND state='queued' AND deadline_at<=$3", adapter.table("e002_jobs")), job.tenantID,job.jobID,now)
		if err != nil { return nil, err }
		if affected, err := updated.RowsAffected(); err != nil || affected != 1 { if err != nil { return nil, err }; return nil, invalid("queued_job_expiry_race") }
		acked, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::uuid AND tenant_id=$3 AND delivered_at IS NULL", adapter.table("e002_outbox")), now,job.eventID,job.tenantID)
		if err != nil { return nil, err }
		if affected, err := acked.RowsAffected(); err != nil || affected != 1 { if err != nil { return nil, err }; return nil, invalid("queued_job_expiry_outbox_race") }
		if err := adapter.insertTerminalOutcomeTx(ctx, tx, job.tenantID, job.jobID, 0, 0, "expired", "deadline_expired", now, nil); err != nil { return nil, err }
		if _, err := adapter.insertAuditTx(ctx,tx,AuditEvent{RequestID:"deadline-expired-"+job.eventID,TenantID:job.tenantID,OperationID:"jobs.submit",Decision:"allow",ReasonCode:"JOB_EXPIRED",Outcome:map[string]any{"job_id":job.jobID,"event_id":job.eventID,"outcome":"expired","deadline_at":job.deadlineAt},CreatedAt:now}); err != nil { return nil, err }
	}
	// Running deadlines and exhausted attempts require an exact-generation
	// stop command. A lease timeout alone never terminalizes a running job.
	stopRows, err := tx.QueryContext(ctx, fmt.Sprintf(`SELECT j.job_id::text,j.tenant_id,j.cancellation_generation,j.execution_generation,j.attempt_count,j.deadline_at
		FROM %s j JOIN %s o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id
		WHERE j.operation_id='jobs.submit' AND j.state='running' AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL
		  AND ((j.deadline_at>0 AND j.deadline_at<=$1) OR (j.attempt_count>=3 AND (o.lease_until IS NULL OR o.lease_until<=$1)))
		ORDER BY CASE WHEN j.deadline_at>0 AND j.deadline_at<=$1 THEN 0 ELSE 1 END,j.deadline_at,j.job_id
		LIMIT 64 FOR UPDATE OF j,o SKIP LOCKED`, adapter.table("e002_jobs"), adapter.table("e002_outbox")), now)
	if err != nil { return nil, err }
	type terminalCandidate struct { jobID, tenantID string; cancellationGeneration, executionGeneration, attemptCount, deadlineAt int64 }
	var terminalCandidates []terminalCandidate
	for stopRows.Next() {
		var candidate terminalCandidate
		if err := stopRows.Scan(&candidate.jobID,&candidate.tenantID,&candidate.cancellationGeneration,&candidate.executionGeneration,&candidate.attemptCount,&candidate.deadlineAt); err != nil { _ = stopRows.Close(); return nil, err }
		terminalCandidates = append(terminalCandidates,candidate)
	}
	if err := stopRows.Err(); err != nil { _ = stopRows.Close(); return nil, err }
	_ = stopRows.Close()
	for _, candidate := range terminalCandidates {
		if candidate.cancellationGeneration >= 1<<63-1 { return nil, invalid("cancellation_generation_overflow") }
		terminalState, terminalReason, auditReason := "failed", "retry_exhausted", "JOB_RETRY_EXHAUSTED_STOP_REQUESTED"
		if candidate.deadlineAt > 0 && candidate.deadlineAt <= now {
			terminalState, terminalReason, auditReason = "expired", "deadline_expired", "JOB_DEADLINE_STOP_REQUESTED"
		}
		nextGeneration := candidate.cancellationGeneration + 1
		updated, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET state='cancellation_requested',cancellation_generation=$1 WHERE tenant_id=$2 AND job_id=$3::uuid AND state='running' AND cancellation_generation=$4 AND execution_generation=$5", adapter.table("e002_jobs")), nextGeneration, candidate.tenantID, candidate.jobID, candidate.cancellationGeneration, candidate.executionGeneration)
		if err != nil { return nil, err }
		if affected, err := updated.RowsAffected(); err != nil || affected != 1 { if err != nil { return nil, err }; return nil, invalid("running_job_terminal_request_race") }
		eventID, err := adapter.enqueueStopCommandTx(ctx, tx, candidate.tenantID, candidate.jobID, nextGeneration, candidate.executionGeneration, terminalState, terminalReason, now)
		if err != nil { return nil, err }
		if _, err := adapter.insertAuditTx(ctx, tx, AuditEvent{
			RequestID: "termination-request-"+eventID, TenantID: candidate.tenantID, OperationID: "jobs.submit", Decision: "allow", ReasonCode: auditReason,
			Outcome: map[string]any{"job_id":candidate.jobID,"event_id":eventID,"execution_generation":candidate.executionGeneration,"cancellation_generation":nextGeneration,"attempt_count":candidate.attemptCount,"terminal_state":terminalState,"terminal_reason":terminalReason},
			CreatedAt: now,
		}); err != nil { return nil, err }
	}

	var running, expiredRunning int64
	if err := tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT
		COUNT(DISTINCT j.job_id) FILTER (WHERE j.state IN ('running','cancellation_requested')),
		COUNT(DISTINCT j.job_id) FILTER (WHERE j.state='running' AND o.event_id IS NOT NULL AND o.delivered_at IS NULL AND (o.lease_until IS NULL OR o.lease_until <= $1))
		FROM %s j LEFT JOIN %s o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id AND o.operation_id='jobs.submit'
		WHERE j.operation_id='jobs.submit'`, adapter.table("e002_jobs"), adapter.table("e002_outbox")), now).Scan(&running, &expiredRunning); err != nil {
		return nil, err
	}
	freeSlots := int64(16) - running
	if freeSlots < 0 { freeSlots = 0 }
	claimLimit := int64(limit)
	if eligible := freeSlots + expiredRunning; claimLimit > eligible { claimLimit = eligible }
	if claimLimit == 0 {
		if err := tx.Commit(); err != nil { return nil, err }
		return []OutboxEvent{}, nil
	}

	rows, err := tx.QueryContext(ctx, fmt.Sprintf(`SELECT o.event_id::text
		FROM %s o
		JOIN %s j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id
		WHERE o.tenant_id=$1
		  AND o.operation_id='jobs.submit'
		  AND o.delivered_at IS NULL
		  AND (o.lease_until IS NULL OR o.lease_until <= $2)
		  AND j.state IN ('queued','running')
		  AND (j.state='queued' OR (j.state='running' AND j.attempt_count < 3))
		  AND (j.state='running' OR $4::bigint < 16)
		ORDER BY CASE WHEN j.state='running' THEN 0 ELSE 1 END,o.created_at,o.event_id
		LIMIT $3::bigint
		FOR UPDATE OF j,o SKIP LOCKED`,
		adapter.table("e002_outbox"), adapter.table("e002_jobs")),
		tenantID, now, claimLimit, running,
	)
	if err != nil {
		return nil, err
	}
	var eventIDs []string
	for rows.Next() {
		var eventID string
		if err := rows.Scan(&eventID); err != nil {
			_ = rows.Close()
			return nil, err
		}
		eventIDs = append(eventIDs, eventID)
	}
	if err := rows.Err(); err != nil {
		_ = rows.Close()
		return nil, err
	}
	_ = rows.Close()

	claimed := make([]OutboxEvent, 0, len(eventIDs))
	for _, eventID := range eventIDs {
		result, err := tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s
			SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2
			WHERE event_id=$3 AND tenant_id=$4 AND operation_id='jobs.submit' AND delivered_at IS NULL`,
			adapter.table("e002_outbox")),
			workerID, now+leaseMillis, eventID, tenantID,
		)
		if err != nil {
			return nil, err
		}
		if affected, err := result.RowsAffected(); err != nil || affected != 1 {
			if err != nil {
				return nil, err
			}
			return nil, invalid("job_claim_lost")
		}
		var executionGeneration int64
		if err := tx.QueryRowContext(ctx, fmt.Sprintf(`UPDATE %s
			SET state='running',execution_generation=execution_generation+1,attempt_count=attempt_count+1,
				execution_host_id=$3,execution_boot_id=$4,execution_pid_namespace=$5,
				execution_pid=$6,execution_process_start_token=$7
			WHERE job_id=(SELECT job_id FROM %s WHERE event_id=$1 AND tenant_id=$2)
			  AND tenant_id=$2 AND state IN ('queued','running')
			RETURNING execution_generation`,
			adapter.table("e002_jobs"), adapter.table("e002_outbox")),
			eventID, tenantID, processIdentity.HostID, processIdentity.BootID,
			processIdentity.PIDNamespace, processIdentity.PID, processIdentity.ProcessStartToken,
		).Scan(&executionGeneration); err != nil {
			return nil, err
		}
		event, err := scanOutbox(tx.QueryRowContext(ctx,
			fmt.Sprintf("SELECT %s FROM %s WHERE event_id=$1 AND tenant_id=$2", outboxColumns, adapter.table("e002_outbox")),
			eventID, tenantID,
		))
		if err != nil {
			return nil, err
		}
		event.ExecutionGeneration = executionGeneration
		claimed = append(claimed, *event)
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return claimed, nil
}

func (adapter *PostgresAdapter) ExecutionProcessIdentityForCancellation(ctx context.Context, tenantID, jobID string, cancellationGeneration, executionGeneration int64) (ExecutionProcessIdentity, bool, error) {
	if validateText(tenantID, "tenant_id") != nil || !uuidPattern.MatchString(jobID) || cancellationGeneration < 1 || executionGeneration < 1 {
		return ExecutionProcessIdentity{}, false, invalid("invalid_execution_process_identity_lookup")
	}
	var hostID, bootID, pidNamespace, startToken sql.NullString
	var pid sql.NullInt64
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT execution_host_id,execution_boot_id,execution_pid_namespace,execution_pid,execution_process_start_token FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid AND state='cancellation_requested' AND cancellation_generation=$3 AND execution_generation=$4", adapter.table("e002_jobs")), tenantID, jobID, cancellationGeneration, executionGeneration).Scan(&hostID, &bootID, &pidNamespace, &pid, &startToken)
	if errors.Is(err, sql.ErrNoRows) { return ExecutionProcessIdentity{}, false, nil }
	if err != nil { return ExecutionProcessIdentity{}, false, err }
	if !hostID.Valid || !bootID.Valid || !pidNamespace.Valid || !pid.Valid || !startToken.Valid {
		return ExecutionProcessIdentity{}, false, invalid("execution_process_identity_missing")
	}
	return ExecutionProcessIdentity{HostID:hostID.String,BootID:bootID.String,PIDNamespace:pidNamespace.String,PID:pid.Int64,ProcessStartToken:startToken.String}, true, nil
}

func (adapter *PostgresAdapter) insertTerminalOutcomeTx(ctx context.Context, tx *sql.Tx, tenantID, jobID string, executionGeneration, cancellationGeneration int64, terminalState, terminalReason string, now int64, proof *TerminationProof) error {
	valid := validStopTerminalIntent(terminalState, terminalReason) ||
		(terminalState == "completed" && terminalReason == "job_completed") ||
		(terminalState == "failed" && terminalReason == "job_failed")
	if !valid { return invalid("terminal_outcome_intent_invalid") }
	eventID, err := newID()
	if err != nil { return err }
	payload, err := encodeObject(map[string]any{"event_id":eventID,"tenant_id":tenantID,"job_id":jobID,"execution_generation":executionGeneration,"cancellation_generation":cancellationGeneration,"terminal_state":terminalState,"terminal_reason":terminalReason,"termination_proof":proof}, "terminal_outcome_payload")
	if err != nil { return err }
	_, err = tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s (event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,payload_json,created_at) VALUES ($1::uuid,$2,$3::uuid,$4,$5,$6,$7,$8,$9)", adapter.table("e002_v01_terminal_outbox")), eventID,tenantID,jobID,executionGeneration,cancellationGeneration,terminalState,terminalReason,payload,now)
	return err
}

// RenewJobLease extends only a still-live lease owned by the same tenant and
// worker while the durable job remains running.
func (adapter *PostgresAdapter) RenewJobLease(
	ctx context.Context,
	eventID, tenantID, workerID string,
	leaseToken, executionGeneration, leaseMillis int64,
) (bool, error) {
	if !uuidPattern.MatchString(eventID) || validateText(tenantID, "tenant_id") != nil ||
		validateText(workerID, "worker_id") != nil || leaseToken < 1 || executionGeneration < 1 ||
		leaseMillis < 300 {
		return false, invalid("invalid_job_lease_renewal")
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return false, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return false, err
	}
	var now int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil {
		return false, err
	}
	result, err := tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s o
		SET lease_until=$1
		FROM %s j
		WHERE o.event_id=$2 AND o.tenant_id=$3 AND o.lease_owner=$4
		  AND o.lease_token=$5 AND o.lease_until>$6 AND o.delivered_at IS NULL
		  AND o.operation_id='jobs.submit'
		  AND j.job_id=o.job_id AND j.tenant_id=o.tenant_id AND j.state='running' AND j.execution_generation=$7`,
		adapter.table("e002_outbox"), adapter.table("e002_jobs")),
		now+leaseMillis, eventID, tenantID, workerID, leaseToken, now, executionGeneration,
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

// FinishJob atomically commits the terminal state, outbox acknowledgement,
// and audit record. A stale worker or a cancellation transition cannot win.
func (adapter *PostgresAdapter) FinishJob(
	ctx context.Context,
	eventID, tenantID, workerID string,
	leaseToken, executionGeneration int64,
	outcome string,
) (bool, error) {
	if !uuidPattern.MatchString(eventID) || validateText(tenantID, "tenant_id") != nil ||
		validateText(workerID, "worker_id") != nil || leaseToken < 1 || executionGeneration < 1 ||
		(outcome != "completed" && outcome != "failed") {
		return false, invalid("invalid_job_terminal_outcome")
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return false, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return false, err
	}
	var now int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil {
		return false, err
	}
	var jobID string
	err = tx.QueryRowContext(ctx, fmt.Sprintf(`SELECT o.job_id::text FROM %s o
		JOIN %s j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id
		WHERE o.event_id=$1 AND o.tenant_id=$2 AND o.operation_id='jobs.submit'
		  AND o.lease_owner=$3 AND o.lease_token=$4 AND o.lease_until>$5
		  AND o.delivered_at IS NULL AND j.execution_generation=$6 AND j.state='running'
		FOR UPDATE OF o,j`, adapter.table("e002_outbox"), adapter.table("e002_jobs")),
		eventID, tenantID, workerID, leaseToken, now, executionGeneration,
	).Scan(&jobID)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	result, err := tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s
		SET state=$1
		WHERE job_id=$2 AND tenant_id=$3 AND execution_generation=$4 AND state='running'`,
		adapter.table("e002_jobs")),
		outcome, jobID, tenantID, executionGeneration,
	)
	if err != nil {
		return false, err
	}
	if affected, err := result.RowsAffected(); err != nil || affected != 1 {
		if err != nil {
			return false, err
		}
		return false, nil
	}
	result, err = tx.ExecContext(ctx, fmt.Sprintf(`UPDATE %s
		SET delivered_at=$1,lease_owner=NULL,lease_until=NULL
		WHERE event_id=$2 AND tenant_id=$3 AND lease_owner=$4
		  AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL`,
		adapter.table("e002_outbox")),
		now, eventID, tenantID, workerID, leaseToken,
	)
	if err != nil {
		return false, err
	}
	if affected, err := result.RowsAffected(); err != nil || affected != 1 {
		if err != nil {
			return false, err
		}
		return false, nil
	}
	reason := "JOB_" + strings.ToUpper(outcome)
	if err := adapter.insertTerminalOutcomeTx(ctx, tx, tenantID, jobID, executionGeneration, 0, outcome, "job_"+outcome, now, nil); err != nil { return false, err }
	if _, err := adapter.insertAuditTx(ctx, tx, AuditEvent{
		RequestID: "worker-" + eventID,
		TenantID: tenantID,
		OperationID: "jobs.submit",
		Decision: "allow",
		ReasonCode: reason,
		Outcome: map[string]any{
			"job_id": jobID, "event_id": eventID, "worker_id": workerID,
			"outcome": outcome, "lease_token": leaseToken,
			"execution_generation": executionGeneration,
		},
		CreatedAt: now,
	}); err != nil {
		return false, err
	}
	if err := tx.Commit(); err != nil {
		return false, err
	}
	return true, nil
}
