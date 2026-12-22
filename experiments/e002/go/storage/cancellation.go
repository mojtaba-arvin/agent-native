package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
)

type CancellationRequest struct {
	TenantID       string
	JobID          string
	IdempotencyKey string
	AuditEvent     AuditEvent
}

type CancellationResult struct {
	Status                 string `json:"status"`
	JobID                  string `json:"job_id"`
	CancellationGeneration int64  `json:"cancellation_generation,omitempty"`
	StopEventID            string `json:"stop_event_id,omitempty"`
	Replayed               bool   `json:"replayed"`
}

type StopCommand struct {
	EventID                string         `json:"event_id"`
	TenantID               string         `json:"tenant_id"`
	JobID                  string         `json:"job_id"`
	CancellationGeneration int64          `json:"cancellation_generation"`
	Payload                map[string]any `json:"payload"`
	CreatedAt              int64          `json:"created_at"`
	LeaseOwner             string         `json:"lease_owner,omitempty"`
	LeaseToken             int64          `json:"lease_token"`
	LeaseUntil             *int64         `json:"lease_until,omitempty"`
	DeliveredAt            *int64         `json:"delivered_at,omitempty"`
}

type StopAcknowledgement struct {
	AcknowledgementID      string
	EventID                string
	TenantID               string
	JobID                  string
	CancellationGeneration int64
	WorkerID               string
	LeaseToken             int64
	Outcome                map[string]any
	Now                    int64
}

func validStopTerminalIntent(state, reason string) bool {
	switch state {
	case "cancelled":
		return reason == "manual_cancellation"
	case "expired":
		return reason == "deadline_expired"
	case "failed":
		return reason == "retry_exhausted"
	default:
		return false
	}
}

func (adapter *PostgresAdapter) enqueueStopCommandTx(
	ctx context.Context,
	tx *sql.Tx,
	tenantID, jobID string,
	cancellationGeneration, executionGeneration int64,
	terminalState, terminalReason string,
	now int64,
) (string, error) {
	if cancellationGeneration < 1 || executionGeneration < 1 || now < 0 || !validStopTerminalIntent(terminalState, terminalReason) {
		return "", invalid("invalid_stop_terminal_intent")
	}
	eventID, err := newID()
	if err != nil {
		return "", err
	}
	payload, err := encodeObject(map[string]any{
		"job_id": jobID,
		"cancellation_generation": cancellationGeneration,
		"execution_generation": executionGeneration,
		"terminal_state": terminalState,
		"terminal_reason": terminalReason,
	}, "stop_payload")
	if err != nil {
		return "", err
	}
	_, err = tx.ExecContext(ctx, fmt.Sprintf(
		"INSERT INTO %s (event_id,tenant_id,job_id,cancellation_generation,payload_json,created_at) VALUES ($1::uuid,$2,$3::uuid,$4,$5,$6)",
		adapter.table("e002_v01_stop_outbox"),
	), eventID, tenantID, jobID, cancellationGeneration, payload, now)
	if err != nil {
		return "", err
	}
	return eventID, nil
}

func scanStopCommand(scanner interface{ Scan(...any) error }) (*StopCommand, error) {
	var command StopCommand
	var payloadJSON string
	var leaseOwner sql.NullString
	var leaseUntil, deliveredAt sql.NullInt64
	err := scanner.Scan(
		&command.EventID, &command.TenantID, &command.JobID,
		&command.CancellationGeneration, &payloadJSON, &command.CreatedAt,
		&leaseOwner, &command.LeaseToken, &leaseUntil, &deliveredAt,
	)
	if err != nil {
		return nil, err
	}
	if err := json.Unmarshal([]byte(payloadJSON), &command.Payload); err != nil {
		return nil, err
	}
	if leaseOwner.Valid {
		command.LeaseOwner = leaseOwner.String
	}
	if leaseUntil.Valid {
		value := leaseUntil.Int64
		command.LeaseUntil = &value
	}
	if deliveredAt.Valid {
		value := deliveredAt.Int64
		command.DeliveredAt = &value
	}
	return &command, nil
}

const stopCommandColumns = "event_id::text,tenant_id,job_id::text,cancellation_generation,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at"

// RequestCancellation advances one running job's cancellation generation and
// inserts its dedicated stop command, idempotency result, and audit record in
// one durable PostgreSQL transaction. A second key against an already-requested
// generation reuses that generation and its unique stop command.
func (adapter *PostgresAdapter) RequestCancellation(ctx context.Context, request CancellationRequest) (CancellationResult, error) {
	if err := validateText(request.TenantID, "tenant_id"); err != nil {
		return CancellationResult{}, err
	}
	if !uuidPattern.MatchString(request.JobID) {
		event := request.AuditEvent
		event.TenantID = request.TenantID
		event.OperationID = "jobs.cancel"
		event.Decision = "deny"
		event.ReasonCode = "RESOURCE_NOT_FOUND"
		event.Outcome = map[string]any{"job_id": request.JobID, "status": "not_found"}
		if _, err := adapter.AppendAudit(ctx, event); err != nil {
			return CancellationResult{}, err
		}
		return CancellationResult{Status: "not_found", JobID: request.JobID}, nil
	}
	if err := validateText(request.IdempotencyKey, "idempotency_key"); err != nil {
		return CancellationResult{}, err
	}
	if err := validateText(request.AuditEvent.RequestID, "request_id"); err != nil {
		return CancellationResult{}, err
	}
	if request.AuditEvent.CreatedAt < 0 {
		return CancellationResult{}, fmt.Errorf("%w: invalid_created_at", ErrInvalid)
	}
	if request.AuditEvent.OperationID != "" && request.AuditEvent.OperationID != "jobs.cancel" {
		return CancellationResult{}, fmt.Errorf("%w: audit_operation_mismatch", ErrInvalid)
	}
	requestHash, err := canonicalHash(map[string]any{"tenant_id": request.TenantID, "job_id": request.JobID})
	if err != nil {
		return CancellationResult{}, err
	}
	scope, err := canonicalJSON([]string{request.TenantID, request.JobID, request.IdempotencyKey})
	if err != nil {
		return CancellationResult{}, err
	}
	if err := adapter.fault("before_cancellation_begin"); err != nil {
		return CancellationResult{}, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return CancellationResult{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil {
		return CancellationResult{}, err
	}
	if _, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", string(scope)); err != nil {
		return CancellationResult{}, err
	}
	var previousHash, previousJSON string
	err = tx.QueryRowContext(ctx, fmt.Sprintf("SELECT request_hash,result_json FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid AND idempotency_key=$3", adapter.table("e002_v01_cancellation_idempotency")), request.TenantID, request.JobID, request.IdempotencyKey).Scan(&previousHash, &previousJSON)
	if err == nil {
		if previousHash != requestHash {
			return CancellationResult{}, ErrConflict
		}
		var result CancellationResult
		if err := json.Unmarshal([]byte(previousJSON), &result); err != nil {
			return CancellationResult{}, err
		}
		result.Replayed = true
		decision, reason := "allow", "IDEMPOTENCY_REPLAY"
		if result.Status == "not_cancellable" {
			decision, reason = "deny", "JOB_NOT_CANCELLABLE"
		}
		audit := AuditEvent{RequestID: request.AuditEvent.RequestID, TenantID: request.TenantID, OperationID: "jobs.cancel", Decision: decision, ReasonCode: reason, Outcome: map[string]any{"job_id": request.JobID, "status": result.Status, "replayed": true}, CreatedAt: request.AuditEvent.CreatedAt}
		if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
			return CancellationResult{}, err
		}
		if err := tx.Commit(); err != nil {
			return CancellationResult{}, err
		}
		return result, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return CancellationResult{}, err
	}

	var state string
	var generation int64
	var executionGeneration int64
	err = tx.QueryRowContext(ctx, fmt.Sprintf("SELECT state,cancellation_generation,execution_generation FROM %s WHERE job_id=$1::uuid AND tenant_id=$2 FOR UPDATE", adapter.table("e002_jobs")), request.JobID, request.TenantID).Scan(&state, &generation, &executionGeneration)
	if errors.Is(err, sql.ErrNoRows) {
		status, reason := "not_found", "RESOURCE_NOT_FOUND"
		var owner string
		ownerErr := tx.QueryRowContext(ctx, fmt.Sprintf("SELECT tenant_id FROM %s WHERE job_id=$1::uuid", adapter.table("e002_jobs")), request.JobID).Scan(&owner)
		if ownerErr == nil && owner != request.TenantID {
			status, reason = "tenant_mismatch", "TENANT_MISMATCH"
		} else if ownerErr != nil && !errors.Is(ownerErr, sql.ErrNoRows) {
			return CancellationResult{}, ownerErr
		}
		event := request.AuditEvent
		event.TenantID = request.TenantID
		event.OperationID = "jobs.cancel"
		event.Decision = "deny"
		event.ReasonCode = reason
		event.Outcome = map[string]any{"job_id": request.JobID, "status": status}
		if _, auditErr := adapter.insertAuditTx(ctx, tx, event); auditErr != nil {
			return CancellationResult{}, auditErr
		}
		if commitErr := tx.Commit(); commitErr != nil {
			return CancellationResult{}, commitErr
		}
		return CancellationResult{Status: status, JobID: request.JobID}, nil
	}
	if err != nil {
		return CancellationResult{}, err
	}
	result := CancellationResult{Status: "not_cancellable", JobID: request.JobID}
	switch state {
	case "running":
		if generation == int64(^uint64(0)>>1) {
			return CancellationResult{}, fmt.Errorf("%w: cancellation_generation_overflow", ErrInvalid)
		}
		generation++
		result.Status = "requested"
		result.CancellationGeneration = generation
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET state='cancellation_requested',cancellation_generation=$1 WHERE tenant_id=$2 AND job_id=$3::uuid AND state='running'", adapter.table("e002_jobs")), generation, request.TenantID, request.JobID); err != nil {
			return CancellationResult{}, err
		}
		if err := adapter.fault("after_cancellation_state"); err != nil {
			return CancellationResult{}, err
		}
	case "cancellation_requested":
		if generation < 1 {
			return CancellationResult{}, fmt.Errorf("%w: cancellation_generation_missing", ErrInvalid)
		}
		result.Status = "already_requested"
		result.CancellationGeneration = generation
	case "queued", "completed", "failed", "cancelled":
	default:
		return CancellationResult{}, fmt.Errorf("%w: unsupported_job_state", ErrInvalid)
	}
	if result.CancellationGeneration > 0 {
		var eventID string
		err := tx.QueryRowContext(ctx, fmt.Sprintf("SELECT event_id::text FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid AND cancellation_generation=$3", adapter.table("e002_v01_stop_outbox")), request.TenantID, request.JobID, result.CancellationGeneration).Scan(&eventID)
		if errors.Is(err, sql.ErrNoRows) {
			eventID, err = newID()
			if err != nil {
				return CancellationResult{}, err
			}
			if executionGeneration < 1 {
				return CancellationResult{}, fmt.Errorf("%w: stop_execution_generation_missing", ErrInvalid)
			}
			payload, encodeErr := encodeObject(map[string]any{
				"job_id": request.JobID,
				"cancellation_generation": result.CancellationGeneration,
				"execution_generation": executionGeneration,
				"terminal_state": "cancelled",
				"terminal_reason": "manual_cancellation",
			}, "stop_payload")
			if encodeErr != nil {
				return CancellationResult{}, encodeErr
			}
			if _, err := tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s (event_id,tenant_id,job_id,cancellation_generation,payload_json,created_at) VALUES ($1::uuid,$2,$3::uuid,$4,$5,$6)", adapter.table("e002_v01_stop_outbox")), eventID, request.TenantID, request.JobID, result.CancellationGeneration, payload, request.AuditEvent.CreatedAt); err != nil {
				return CancellationResult{}, err
			}
			if err := adapter.fault("after_stop_outbox_insert"); err != nil {
				return CancellationResult{}, err
			}
		} else if err != nil {
			return CancellationResult{}, err
		}
		result.StopEventID = eventID
	}
	resultJSON, err := json.Marshal(result)
	if err != nil {
		return CancellationResult{}, err
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s (tenant_id,job_id,idempotency_key,request_hash,result_json,created_at) VALUES ($1,$2::uuid,$3,$4,$5,$6)", adapter.table("e002_v01_cancellation_idempotency")), request.TenantID, request.JobID, request.IdempotencyKey, requestHash, string(resultJSON), request.AuditEvent.CreatedAt); err != nil {
		return CancellationResult{}, err
	}
	if err := adapter.fault("after_cancellation_idempotency"); err != nil {
		return CancellationResult{}, err
	}
	decision, reason := "allow", "CANCELLATION_REQUESTED"
	if result.Status == "not_cancellable" {
		decision, reason = "deny", "JOB_NOT_CANCELLABLE"
	}
	audit := AuditEvent{RequestID: request.AuditEvent.RequestID, TenantID: request.TenantID, OperationID: "jobs.cancel", Decision: decision, ReasonCode: reason, Outcome: map[string]any{"job_id": request.JobID, "status": result.Status, "cancellation_generation": result.CancellationGeneration, "stop_event_id": result.StopEventID}, CreatedAt: request.AuditEvent.CreatedAt}
	if _, err := adapter.insertAuditTx(ctx, tx, audit); err != nil {
		return CancellationResult{}, err
	}
	if err := adapter.fault("after_cancellation_audit"); err != nil {
		return CancellationResult{}, err
	}
	if err := adapter.fault("before_cancellation_commit"); err != nil {
		return CancellationResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return CancellationResult{}, err
	}
	if err := adapter.fault("after_cancellation_commit"); err != nil {
		return CancellationResult{}, err
	}
	return result, nil
}

// ClaimStopCommands claims only the caller's tenant-scoped commands. SKIP LOCKED
// plus a monotonically increasing lease token fences concurrent and stale workers.
func (adapter *PostgresAdapter) ClaimStopCommands(ctx context.Context, tenantID, workerID string, limit int, leaseMillis, now int64) ([]StopCommand, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil { return nil, err }
	if err := validateText(workerID, "worker_id"); err != nil { return nil, err }
	if limit < 1 || limit > 1000 || leaseMillis < 1 || now < 0 || now > int64(^uint64(0)>>1)-leaseMillis {
		return nil, fmt.Errorf("%w: invalid_stop_claim", ErrInvalid)
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil { return nil, err }
	defer func() { _ = tx.Rollback() }()
	if err := setDurableCommit(ctx, tx); err != nil { return nil, err }
	rows, err := tx.QueryContext(ctx, fmt.Sprintf("SELECT event_id::text FROM %s WHERE tenant_id=$1 AND delivered_at IS NULL AND (lease_until IS NULL OR lease_until <= $2) ORDER BY created_at,event_id LIMIT $3 FOR UPDATE SKIP LOCKED", adapter.table("e002_v01_stop_outbox")), tenantID, now, limit)
	if err != nil { return nil, err }
	var ids []string
	for rows.Next() { var id string; if err := rows.Scan(&id); err != nil { _ = rows.Close(); return nil, err }; ids = append(ids,id) }
	if err := rows.Err(); err != nil { _ = rows.Close(); return nil, err }
	_ = rows.Close()
	commands := make([]StopCommand,0,len(ids))
	for _, id := range ids {
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2 WHERE event_id=$3::uuid AND tenant_id=$4 AND delivered_at IS NULL", adapter.table("e002_v01_stop_outbox")), workerID, now+leaseMillis, id, tenantID); err != nil { return nil, err }
		command, err := scanStopCommand(tx.QueryRowContext(ctx, fmt.Sprintf("SELECT %s FROM %s WHERE event_id=$1::uuid", stopCommandColumns, adapter.table("e002_v01_stop_outbox")), id))
		if err != nil { return nil, err }
		commands = append(commands,*command)
	}
	if err := tx.Commit(); err != nil { return nil, err }
	return commands,nil
}

func (adapter *PostgresAdapter) RenewStopCommandLease(ctx context.Context, eventID, tenantID, workerID string, leaseToken, leaseMillis, now int64) (bool,error) {
	if !uuidPattern.MatchString(eventID) || leaseToken < 1 || leaseMillis < 1 || now < 0 || now > int64(^uint64(0)>>1)-leaseMillis {
		return false, fmt.Errorf("%w: invalid_stop_lease_renewal", ErrInvalid)
	}
	if err := validateText(tenantID,"tenant_id"); err != nil { return false,err }
	if err := validateText(workerID,"worker_id"); err != nil { return false,err }
	result,err:=adapter.db.ExecContext(ctx,fmt.Sprintf("UPDATE %s SET lease_until=$1 WHERE event_id=$2::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$6 AND delivered_at IS NULL",adapter.table("e002_v01_stop_outbox")),now+leaseMillis,eventID,tenantID,workerID,leaseToken,now)
	if err!=nil{return false,err}
	affected,err:=result.RowsAffected()
	return affected==1,err
}

// AcknowledgeStop commits the unique acknowledgement, terminal job transition,
// audit record, and outbox delivery atomically. The caller must invoke it only
// after the execution handle confirms termination.
func (adapter *PostgresAdapter) AcknowledgeStop(ctx context.Context, request StopAcknowledgement) (map[string]any,error) {
	if !uuidPattern.MatchString(request.AcknowledgementID) || !uuidPattern.MatchString(request.EventID) || !uuidPattern.MatchString(request.JobID) {
		return nil,fmt.Errorf("%w: invalid_stop_ack_identifier",ErrInvalid)
	}
	if err:=validateText(request.TenantID,"tenant_id");err!=nil{return nil,err}
	if err:=validateText(request.WorkerID,"worker_id");err!=nil{return nil,err}
	if request.CancellationGeneration<1 || request.LeaseToken<1 || request.Now<0{return nil,fmt.Errorf("%w: invalid_stop_ack_fields",ErrInvalid)}
	outcomeJSON,err:=encodeObject(request.Outcome,"stop_ack_outcome")
	if err!=nil{return nil,err}
	confirmed, ok := request.Outcome["termination_confirmed"].(bool)
	if !ok || !confirmed {
		return nil, fmt.Errorf("%w: worker_termination_not_confirmed", ErrInvalid)
	}
	tx,err:=adapter.db.BeginTx(ctx,&sql.TxOptions{Isolation:sql.LevelSerializable})
	if err!=nil{return nil,err}
	defer func(){_ = tx.Rollback()}()
	if err:=setDurableCommit(ctx,tx);err!=nil{return nil,err}
	var oldEvent,oldTenant,oldJob,oldWorker,oldOutcome string
	var oldGeneration int64
	err=tx.QueryRowContext(ctx,fmt.Sprintf("SELECT event_id::text,tenant_id,job_id::text,cancellation_generation,worker_id,outcome_json FROM %s WHERE ack_id=$1::uuid",adapter.table("e002_v01_stop_acks")),request.AcknowledgementID).Scan(&oldEvent,&oldTenant,&oldJob,&oldGeneration,&oldWorker,&oldOutcome)
	if err==nil {
		if oldEvent!=request.EventID||oldTenant!=request.TenantID||oldJob!=request.JobID||oldGeneration!=request.CancellationGeneration||oldWorker!=request.WorkerID||oldOutcome!=outcomeJSON{return nil,ErrConflict}
		var prior map[string]any
		if err:=json.Unmarshal([]byte(oldOutcome),&prior);err!=nil{return nil,err}
		if err:=tx.Commit();err!=nil{return nil,err}
		return prior,nil
	}
	if !errors.Is(err,sql.ErrNoRows){return nil,err}
	var eventTenant,eventJob,payloadJSON,leaseOwner string
	var eventGeneration,leaseToken,leaseUntil int64
	var delivered sql.NullInt64
	err=tx.QueryRowContext(ctx,fmt.Sprintf("SELECT tenant_id,job_id::text,cancellation_generation,payload_json,lease_owner,lease_token,lease_until,delivered_at FROM %s WHERE event_id=$1::uuid FOR UPDATE",adapter.table("e002_v01_stop_outbox")),request.EventID).Scan(&eventTenant,&eventJob,&eventGeneration,&payloadJSON,&leaseOwner,&leaseToken,&leaseUntil,&delivered)
	if errors.Is(err,sql.ErrNoRows){return nil,fmt.Errorf("%w: stop_event_not_found",ErrInvalid)}
	if err!=nil{return nil,err}
	if eventTenant!=request.TenantID{return nil,fmt.Errorf("%w: stop_tenant_mismatch",ErrInvalid)}
	if eventJob!=request.JobID||eventGeneration!=request.CancellationGeneration{return nil,fmt.Errorf("%w: stop_target_mismatch",ErrInvalid)}
	if leaseOwner!=request.WorkerID||leaseToken!=request.LeaseToken||leaseUntil<=request.Now||delivered.Valid{return nil,fmt.Errorf("%w: stop_lease_lost",ErrInvalid)}
	var payload map[string]any
	if err:=json.Unmarshal([]byte(payloadJSON),&payload);err!=nil{return nil,err}
	payloadJob,_:=payload["job_id"].(string)
	payloadGeneration,ok:=payload["cancellation_generation"].(float64)
	if !ok||payloadJob!=request.JobID||int64(payloadGeneration)!=request.CancellationGeneration{return nil,fmt.Errorf("%w: stop_payload_mismatch",ErrInvalid)}
	payloadExecutionGeneration,ok:=payload["execution_generation"].(float64)
	if !ok||payloadExecutionGeneration<1||float64(int64(payloadExecutionGeneration))!=payloadExecutionGeneration{return nil,fmt.Errorf("%w: stop_payload_execution_generation_invalid",ErrInvalid)}
	outcomeExecutionGeneration,ok:=request.Outcome["execution_generation"].(int64)
	if !ok||outcomeExecutionGeneration!=int64(payloadExecutionGeneration){return nil,fmt.Errorf("%w: stop_outcome_execution_generation_mismatch",ErrInvalid)}
	terminalState,_:=payload["terminal_state"].(string)
	terminalReason,_:=payload["terminal_reason"].(string)
	if !validStopTerminalIntent(terminalState,terminalReason){return nil,fmt.Errorf("%w: stop_payload_terminal_intent_invalid",ErrInvalid)}
	outcomeTerminalState,_:=request.Outcome["terminal_state"].(string)
	outcomeTerminalReason,_:=request.Outcome["terminal_reason"].(string)
	if outcomeTerminalState!=terminalState||outcomeTerminalReason!=terminalReason{return nil,fmt.Errorf("%w: stop_outcome_terminal_intent_mismatch",ErrInvalid)}
	var state string
	var currentGeneration, currentExecutionGeneration int64
	var hostID, bootID, pidNamespace, startToken sql.NullString
	var pid sql.NullInt64
	err=tx.QueryRowContext(ctx,fmt.Sprintf("SELECT state,cancellation_generation,execution_generation,execution_host_id,execution_boot_id,execution_pid_namespace,execution_pid,execution_process_start_token FROM %s WHERE tenant_id=$1 AND job_id=$2::uuid FOR UPDATE",adapter.table("e002_jobs")),request.TenantID,request.JobID).Scan(&state,&currentGeneration,&currentExecutionGeneration,&hostID,&bootID,&pidNamespace,&pid,&startToken)
	if errors.Is(err,sql.ErrNoRows){return nil,fmt.Errorf("%w: stop_target_not_found",ErrInvalid)}
	if err!=nil{return nil,err}
	if state!="cancellation_requested"{return nil,fmt.Errorf("%w: stop_target_not_cancellation_requested",ErrInvalid)}
	if currentGeneration!=request.CancellationGeneration{return nil,fmt.Errorf("%w: stop_generation_stale",ErrInvalid)}
	if currentExecutionGeneration!=int64(payloadExecutionGeneration){return nil,fmt.Errorf("%w: stop_execution_generation_stale",ErrInvalid)}
	var terminationProof *TerminationProof
	if rawProof, exists := request.Outcome["termination_proof"]; exists && rawProof != nil {
		encodedProof, encodeErr := json.Marshal(rawProof)
		if encodeErr != nil { return nil, invalid("termination_proof_encoding_invalid") }
		var parsed TerminationProof
		if decodeErr := json.Unmarshal(encodedProof, &parsed); decodeErr != nil { return nil, invalid("termination_proof_encoding_invalid") }
		if !hostID.Valid || !bootID.Valid || !pidNamespace.Valid || !pid.Valid || !startToken.Valid { return nil, invalid("termination_proof_identity_missing") }
		stored := ExecutionProcessIdentity{HostID:hostID.String,BootID:bootID.String,PIDNamespace:pidNamespace.String,PID:pid.Int64,ProcessStartToken:startToken.String}
		if validateErr := ValidateTerminationProof(&parsed, stored, request.TenantID, request.JobID, int64(payloadExecutionGeneration)); validateErr != nil { return nil, validateErr }
		terminationProof = &parsed
	}
	var outcome map[string]any
	if err:=json.Unmarshal([]byte(outcomeJSON),&outcome);err!=nil{return nil,err}
	if _,err:=tx.ExecContext(ctx,fmt.Sprintf("INSERT INTO %s (ack_id,event_id,tenant_id,job_id,cancellation_generation,worker_id,outcome_json,acknowledged_at) VALUES ($1::uuid,$2::uuid,$3,$4::uuid,$5,$6,$7,$8)",adapter.table("e002_v01_stop_acks")),request.AcknowledgementID,request.EventID,request.TenantID,request.JobID,request.CancellationGeneration,request.WorkerID,outcomeJSON,request.Now);err!=nil{return nil,err}
	if err:=adapter.fault("after_stop_ack_insert");err!=nil{return nil,err}
	updated,err:=tx.ExecContext(ctx,fmt.Sprintf("UPDATE %s SET state=$1 WHERE tenant_id=$2 AND job_id=$3::uuid AND state='cancellation_requested' AND cancellation_generation=$4",adapter.table("e002_jobs")),terminalState,request.TenantID,request.JobID,request.CancellationGeneration)
	if err!=nil{return nil,err}
	affected,err:=updated.RowsAffected()
	if err!=nil{return nil,err}
	if affected!=1{return nil,fmt.Errorf("%w: stop_target_state_changed",ErrInvalid)}
	if err:=adapter.fault("after_stop_job_transition");err!=nil{return nil,err}
	if err := adapter.insertTerminalOutcomeTx(ctx, tx, request.TenantID, request.JobID, int64(payloadExecutionGeneration), request.CancellationGeneration, terminalState, terminalReason, request.Now, terminationProof); err != nil { return nil, err }
	// Terminal settlement also acknowledges the original submit event so it
	// cannot be reclaimed after the stop command commits.
	submitAcked, submitErr := tx.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE tenant_id=$2 AND job_id=$3::uuid AND operation_id=(SELECT operation_id FROM %s WHERE tenant_id=$2 AND job_id=$3::uuid) AND delivered_at IS NULL", adapter.table("e002_outbox"), adapter.table("e002_jobs")), request.Now, request.TenantID, request.JobID)
	if submitErr != nil { return nil, submitErr }
	if count, countErr := submitAcked.RowsAffected(); countErr != nil || count != 1 { if countErr != nil { return nil, countErr }; return nil, fmt.Errorf("%w: submit_outbox_not_acknowledged", ErrInvalid) }
	auditReason := "WORKER_TERMINATED"
	switch terminalReason {
	case "deadline_expired":
		auditReason = "JOB_EXPIRED"
	case "retry_exhausted":
		auditReason = "JOB_FAILED_RETRY_EXHAUSTED"
	}
	audit:=AuditEvent{RequestID:"worker-stop-"+request.AcknowledgementID,TenantID:request.TenantID,OperationID:"jobs.stop",Decision:"allow",ReasonCode:auditReason,Outcome:map[string]any{"job_id":request.JobID,"cancellation_generation":request.CancellationGeneration,"execution_generation":int64(payloadExecutionGeneration),"worker_id":request.WorkerID,"terminal_state":terminalState,"terminal_reason":terminalReason},CreatedAt:request.Now}
	if _,err:=adapter.insertAuditTx(ctx,tx,audit);err!=nil{return nil,err}
	if err:=adapter.fault("after_stop_audit");err!=nil{return nil,err}
	if err:=adapter.fault("before_stop_outbox_ack");err!=nil{return nil,err}
	acked,err:=tx.ExecContext(ctx,fmt.Sprintf("UPDATE %s SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL",adapter.table("e002_v01_stop_outbox")),request.Now,request.EventID,request.TenantID,request.WorkerID,request.LeaseToken)
	if err!=nil{return nil,err}
	ackCount,err:=acked.RowsAffected()
	if err!=nil{return nil,err}
	if ackCount!=1{return nil,fmt.Errorf("%w: stop_outbox_lease_lost_before_ack",ErrInvalid)}
	if err:=adapter.fault("after_stop_outbox_ack");err!=nil{return nil,err}
	if err:=adapter.fault("before_stop_ack_commit");err!=nil{return nil,err}
	if err:=tx.Commit();err!=nil{return nil,err}
	if err:=adapter.fault("after_stop_ack_commit");err!=nil{return nil,err}
	return outcome,nil
}
