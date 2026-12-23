package storage

import (
	"context"
	"database/sql"
	"fmt"
)

func (adapter *PostgresAdapter) insertTerminalOutcomeTx(
	ctx context.Context,
	tx *sql.Tx,
	tenantID, jobID string,
	executionGeneration, cancellationGeneration int64,
	terminalState, terminalReason, sourceEventID string,
	now int64,
) error {
	validReason := (terminalState == "completed" && terminalReason == "completed") ||
		(terminalState == "failed" && (terminalReason == "execution_failed" || terminalReason == "retry_exhausted")) ||
		(terminalState == "cancelled" && terminalReason == "manual_cancellation") ||
		(terminalState == "expired" && terminalReason == "deadline_expired")
	if validateText(tenantID, "tenant_id") != nil || !uuidPattern.MatchString(jobID) || !uuidPattern.MatchString(sourceEventID) ||
		executionGeneration < 0 || cancellationGeneration < 0 || now < 0 || !validReason {
		return invalid("invalid_terminal_outcome")
	}
	eventID, err := newID()
	if err != nil { return err }
	payload, err := encodeObject(map[string]any{
		"job_id": jobID,
		"execution_generation": executionGeneration,
		"cancellation_generation": cancellationGeneration,
		"terminal_state": terminalState,
		"terminal_reason": terminalReason,
		"source_event_id": sourceEventID,
	}, "terminal_outcome_payload")
	if err != nil { return err }
	_, err = tx.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s
		(event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,source_event_id,payload_json,created_at)
		VALUES ($1::uuid,$2,$3::uuid,$4,$5,$6,$7,$8::uuid,$9,$10)`, adapter.table("e002_v01_terminal_outbox")),
		eventID, tenantID, jobID, executionGeneration, cancellationGeneration, terminalState, terminalReason, sourceEventID, payload, now)
	return err
}
