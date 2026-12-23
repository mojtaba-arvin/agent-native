package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
)

func (adapter *PostgresAdapter) ReapStopCommand(
	ctx context.Context,
	command StopCommand,
	workerID string,
	now int64,
) (map[string]any, error) {
	if !uuidPattern.MatchString(command.EventID) || !uuidPattern.MatchString(command.JobID) || command.CancellationGeneration < 1 || command.LeaseToken < 1 || now < 0 {
		return nil, fmt.Errorf("%w: invalid_reaper_command", ErrInvalid)
	}
	if err := validateText(command.TenantID, "tenant_id"); err != nil { return nil, err }
	if err := validateText(workerID, "worker_id"); err != nil { return nil, err }

	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil { return nil, err }
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil { return nil, err }
	var dbNow int64
	if err := tx.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&dbNow); err != nil { return nil, err }

	var payloadJSON string
	var leaseOwner sql.NullString
	var eventJob string
	var eventGeneration, leaseToken int64
	var leaseUntil, delivered sql.NullInt64
	err = tx.QueryRowContext(ctx, fmt.Sprintf(
		"SELECT job_id::text,cancellation_generation,payload_json,lease_owner,lease_token,lease_until,delivered_at FROM %s WHERE event_id=$1::uuid AND tenant_id=$2 FOR UPDATE",
		adapter.table("e002_v01_stop_outbox"),
	), command.EventID, command.TenantID).Scan(&eventJob,&eventGeneration,&payloadJSON,&leaseOwner,&leaseToken,&leaseUntil,&delivered)
	if errors.Is(err, sql.ErrNoRows) { return nil, fmt.Errorf("%w: reaper_stop_event_not_found", ErrInvalid) }
	if err != nil { return nil, err }
	if eventJob != command.JobID || eventGeneration != command.CancellationGeneration { return nil, fmt.Errorf("%w: reaper_stop_target_mismatch", ErrInvalid) }
	var payload map[string]any
	if err := json.Unmarshal([]byte(payloadJSON), &payload); err != nil { return nil, err }
	payloadJob, _ := payload["job_id"].(string)
	payloadCancellation, ok := payload["cancellation_generation"].(float64)
	executionGenerationFloat, executionOK := payload["execution_generation"].(float64)
	terminalState, stateOK := payload["terminal_state"].(string)
	terminalReason, reasonOK := payload["terminal_reason"].(string)
	if !ok || !executionOK || !stateOK || !reasonOK || payloadJob != command.JobID ||
		int64(payloadCancellation) != command.CancellationGeneration || executionGenerationFloat < 1 ||
		float64(int64(executionGenerationFloat)) != executionGenerationFloat || !validStopTerminalIntent(terminalState, terminalReason) {
		return nil, fmt.Errorf("%w: reaper_stop_payload_invalid", ErrInvalid)
	}
	executionGeneration := int64(executionGenerationFloat)

	var priorJSON string
	err = tx.QueryRowContext(ctx, fmt.Sprintf(
		"SELECT proof_json FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid AND execution_generation=$3 AND cancellation_generation=$4 AND stop_event_id=$5::uuid",
		adapter.table("e002_v01_reaper_proofs"),
	), command.TenantID, command.JobID, executionGeneration, command.CancellationGeneration, command.EventID).Scan(&priorJSON)
	if err == nil {
		var prior map[string]any
		if err := json.Unmarshal([]byte(priorJSON), &prior); err != nil { return nil, err }
		if err := tx.Commit(); err != nil { return nil, err }
		return map[string]any{"result":"replayed","replayed":true,"termination_proof":prior}, nil
	}
	if !errors.Is(err, sql.ErrNoRows) { return nil, err }
	if !leaseOwner.Valid || leaseOwner.String != workerID || leaseToken != command.LeaseToken || !leaseUntil.Valid || leaseUntil.Int64 <= dbNow || delivered.Valid {
		return nil, fmt.Errorf("%w: reaper_stop_lease_lost", ErrInvalid)
	}

	var state, originalWorkerID, hostID, namespaceID, bootID, startToken string
	var currentCancellation, currentExecution int64
	var pid sql.NullInt64
	err = tx.QueryRowContext(ctx, fmt.Sprintf(
		"SELECT state,cancellation_generation,execution_generation,execution_worker_id,execution_host_id,execution_pid_namespace,execution_boot_id,execution_pid,execution_start_token FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid FOR UPDATE",
		adapter.table("e002_jobs"),
	), command.TenantID, command.JobID).Scan(&state,&currentCancellation,&currentExecution,&originalWorkerID,&hostID,&namespaceID,&bootID,&pid,&startToken)
	if errors.Is(err, sql.ErrNoRows) { return nil, fmt.Errorf("%w: reaper_job_not_found", ErrInvalid) }
	if err != nil { return nil, err }
	if state != "cancellation_requested" || currentCancellation != command.CancellationGeneration || currentExecution != executionGeneration {
		return nil, fmt.Errorf("%w: reaper_job_generation_stale", ErrInvalid)
	}
	if originalWorkerID == "" || !pid.Valid || hostID == "" || namespaceID == "" || bootID == "" || startToken == "" {
		return nil, fmt.Errorf("%w: reaper_process_identity_missing", ErrInvalid)
	}
	expected := ProcessIdentity{HostID:hostID,PIDNamespaceID:namespaceID,BootID:bootID,PID:int(pid.Int64),StartToken:startToken}
	observer, err := CurrentProcessIdentity()
	if err != nil { return nil, fmt.Errorf("%w: reaper_observer_identity_unavailable", ErrInvalid) }
	observation, err := InspectProcessIncarnation("/proc", expected, observer)
	if err != nil { return nil, fmt.Errorf("%w: reaper_process_probe_failed", ErrInvalid) }
	if observation == ProcessStillLive { return nil, fmt.Errorf("%w: reaper_process_still_live", ErrInvalid) }

	proofID, err := newID()
	if err != nil { return nil, err }
	proof := map[string]any{
		"proof_id":proofID,"proof_type":"linux_procfs_process_incarnation",
		"tenant_id":command.TenantID,"job_id":command.JobID,
		"execution_generation":executionGeneration,"cancellation_generation":command.CancellationGeneration,
		"stop_event_id":command.EventID,"worker_id":originalWorkerID,"original_worker_id":originalWorkerID,"reaper_worker_id":workerID,
		"host_id":expected.HostID,"pid_namespace_id":expected.PIDNamespaceID,"boot_id":expected.BootID,
		"pid":expected.PID,"start_token":expected.StartToken,
		"observer_host_id":observer.HostID,"observer_pid_namespace_id":observer.PIDNamespaceID,"observer_boot_id":observer.BootID,
		"observation":string(observation),"observed_at":dbNow,
	}
	proofJSON, err := encodeObject(proof, "reaper_proof")
	if err != nil { return nil, err }
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(
		"INSERT INTO %s (proof_id,tenant_id,job_id,execution_generation,cancellation_generation,stop_event_id,worker_id,reaper_worker_id,host_id,pid_namespace_id,boot_id,pid,start_token,observation,observed_at,proof_json) VALUES ($1::uuid,$2,$3::uuid,$4,$5,$6::uuid,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)",
		adapter.table("e002_v01_reaper_proofs"),
	), proofID,command.TenantID,command.JobID,executionGeneration,command.CancellationGeneration,command.EventID,originalWorkerID,workerID,expected.HostID,expected.PIDNamespaceID,expected.BootID,expected.PID,expected.StartToken,string(observation),dbNow,proofJSON); err != nil { return nil, err }

	ackID, err := newID()
	if err != nil { return nil, err }
	outcome := map[string]any{
		"event_id":command.EventID,"acknowledgement_id":ackID,"tenant_id":command.TenantID,"job_id":command.JobID,
		"execution_generation":executionGeneration,"cancellation_generation":command.CancellationGeneration,
		"worker_id":workerID,"terminal_state":terminalState,"terminal_reason":terminalReason,
		"termination_confirmed":true,"termination_proof":proof,"replayed":false,
	}
	outcomeJSON, err := encodeObject(outcome, "reaper_ack_outcome")
	if err != nil { return nil, err }
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(
		"INSERT INTO %s (ack_id,event_id,tenant_id,job_id,cancellation_generation,worker_id,outcome_json,acknowledged_at) VALUES ($1::uuid,$2::uuid,$3,$4::uuid,$5,$6,$7,$8)",
		adapter.table("e002_v01_stop_acks"),
	), ackID,command.EventID,command.TenantID,command.JobID,command.CancellationGeneration,workerID,outcomeJSON,dbNow); err != nil { return nil, err }

	updated, err := tx.ExecContext(ctx, fmt.Sprintf(
		"UPDATE %s SET state=$1 WHERE tenant_id=$2 AND job_id=$3::uuid AND state='cancellation_requested' AND cancellation_generation=$4 AND execution_generation=$5",
		adapter.table("e002_jobs"),
	), terminalState,command.TenantID,command.JobID,command.CancellationGeneration,executionGeneration)
	if err != nil { return nil, err }
	if count, err := updated.RowsAffected(); err != nil || count != 1 {
		if err != nil { return nil, err }
		return nil, fmt.Errorf("%w: reaper_job_transition_race", ErrInvalid)
	}
	if err := adapter.insertTerminalOutcomeTx(ctx,tx,command.TenantID,command.JobID,executionGeneration,command.CancellationGeneration,terminalState,terminalReason,command.EventID,dbNow); err != nil { return nil, err }
	submitAcked, err := tx.ExecContext(ctx, fmt.Sprintf(
		"UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE tenant_id=$2 AND job_id=$3::uuid AND operation_id='jobs.submit' AND delivered_at IS NULL",
		adapter.table("e002_outbox"),
	), dbNow,command.TenantID,command.JobID)
	if err != nil { return nil, err }
	if count, err := submitAcked.RowsAffected(); err != nil || count != 1 {
		if err != nil { return nil, err }
		return nil, fmt.Errorf("%w: reaper_submit_outbox_not_acknowledged", ErrInvalid)
	}
	auditReason := "WORKER_TERMINATED"
	if terminalReason == "deadline_expired" { auditReason = "JOB_EXPIRED" }
	if terminalReason == "retry_exhausted" { auditReason = "JOB_FAILED_RETRY_EXHAUSTED" }
	if _, err := adapter.insertAuditTx(ctx,tx,AuditEvent{
		RequestID:"reaper-"+ackID,TenantID:command.TenantID,OperationID:"jobs.stop",Decision:"allow",ReasonCode:auditReason,
		Outcome:map[string]any{"job_id":command.JobID,"execution_generation":executionGeneration,"cancellation_generation":command.CancellationGeneration,"original_worker_id":originalWorkerID,"reaper_worker_id":workerID,"terminal_state":terminalState,"terminal_reason":terminalReason,"proof_id":proofID},
		CreatedAt:dbNow,
	}); err != nil { return nil, err }
	acked, err := tx.ExecContext(ctx, fmt.Sprintf(
		"UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL",
		adapter.table("e002_v01_stop_outbox"),
	), dbNow,command.EventID,command.TenantID,workerID,command.LeaseToken)
	if err != nil { return nil, err }
	if count, err := acked.RowsAffected(); err != nil || count != 1 {
		if err != nil { return nil, err }
		return nil, fmt.Errorf("%w: reaper_stop_outbox_lease_lost", ErrInvalid)
	}
	if err := tx.Commit(); err != nil { return nil, err }
	return outcome, nil
}
