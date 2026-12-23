package storage

import (
	"context"
	"database/sql"
	"fmt"
	"testing"
)

func TestGlobalRunningCapacityBlocksNewClaimsButAllowsExpiredReclaim(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()

	for i := 0; i < 16; i++ {
		request := testAdmission(fmt.Sprintf("global-running-%d", i), "tenant-a", "jobs.submit", fmt.Sprintf("global-running-key-%d", i), "rebuild")
		if _, err := adapter.AdmitJob(ctx, request); err != nil {
			t.Fatalf("admit running fixture %d: %v", i, err)
		}
	}
	queued, err := adapter.AdmitJob(ctx, testAdmission("global-running-queued", "tenant-b", "jobs.submit", "global-running-queued-key", "rebuild"))
	if err != nil || queued.Status != "created" {
		t.Fatalf("admit cross-tenant queued fixture: result=%+v err=%v", queued, err)
	}
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 16, 30_000)
	if err != nil || len(claimed) != 16 {
		t.Fatalf("fill global running capacity: claimed=%d err=%v", len(claimed), err)
	}
	blocked, err := adapter.ClaimJobEvents(ctx, "tenant-b", "worker-b", 1, 30_000)
	if err != nil || len(blocked) != 0 {
		t.Fatalf("global running cap allowed an extra worker: claimed=%d err=%v", len(blocked), err)
	}

	expired := claimed[0]
	if _, err := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_outbox")+" SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1", expired.EventID); err != nil {
		t.Fatal(err)
	}
	reclaimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-c", 1, 30_000)
	if err != nil || len(reclaimed) != 1 || reclaimed[0].EventID != expired.EventID {
		t.Fatalf("global cap prevented reclaim of expired running work: reclaimed=%+v err=%v", reclaimed, err)
	}
	if reclaimed[0].ExecutionGeneration <= expired.ExecutionGeneration {
		t.Fatalf("reclaim did not advance execution generation: old=%d new=%d", expired.ExecutionGeneration, reclaimed[0].ExecutionGeneration)
	}
}

func TestClaimExpiresOverdueQueuedJobAtomically(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	admitted, err := adapter.AdmitJob(ctx, testAdmission("queued-deadline-expiry", "tenant-a", "jobs.submit", "queued-deadline-expiry-key", "rebuild"))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	if jobID == "" { t.Fatalf("admission omitted job id: %+v", admitted) }
	var deadlineAt, databaseNow int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT deadline_at,(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint FROM "+adapter.table("e002_jobs")+" WHERE job_id=$1", jobID).Scan(&deadlineAt,&databaseNow); err != nil { t.Fatal(err) }
	if deadlineAt <= databaseNow { t.Fatalf("job deadline must be based on admission time, not historical audit time: deadline=%d database_now=%d",deadlineAt,databaseNow) }
	event, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || event == nil { t.Fatalf("read outbox: event=%+v err=%v", event, err) }
	if _, err := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_jobs")+" SET deadline_at=1 WHERE job_id=$1", jobID); err != nil { t.Fatal(err) }
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 300)
	if err != nil || len(claimed) != 0 { t.Fatalf("expired queued job was claimed: claimed=%d err=%v", len(claimed), err) }
	var state string
	if err := adapter.db.QueryRowContext(ctx, "SELECT state FROM "+adapter.table("e002_jobs")+" WHERE job_id=$1", jobID).Scan(&state); err != nil { t.Fatal(err) }
	var delivered sql.NullInt64
	if err := adapter.db.QueryRowContext(ctx, "SELECT delivered_at FROM "+adapter.table("e002_outbox")+" WHERE event_id=$1", event.EventID).Scan(&delivered); err != nil { t.Fatal(err) }
	var audits int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_audit")+" WHERE request_id=$1", "deadline-expired-"+event.EventID).Scan(&audits); err != nil { t.Fatal(err) }
	var terminalState, terminalReason, sourceEventID string
	var executionGeneration, cancellationGeneration int64
	var terminalCount int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*),MIN(terminal_state),MIN(terminal_reason),MIN(source_event_id::text),MIN(execution_generation),MIN(cancellation_generation) FROM "+adapter.table("e002_v01_terminal_outbox")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&terminalCount,&terminalState,&terminalReason,&sourceEventID,&executionGeneration,&cancellationGeneration); err != nil { t.Fatal(err) }
	if state != "expired" || !delivered.Valid || audits != 1 || terminalCount != 1 || terminalState != "expired" || terminalReason != "deadline_expired" || sourceEventID != event.EventID || executionGeneration != 0 || cancellationGeneration != 0 {
		t.Fatalf("expiry was not atomically terminalized: state=%s delivered=%v audits=%d terminal_count=%d terminal=%s/%s source=%s generations=%d/%d", state, delivered.Valid, audits, terminalCount, terminalState, terminalReason, sourceEventID, executionGeneration, cancellationGeneration)
	}
}

func TestJobClaimStopsAfterThreeActualExecutionStarts(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	admitted, err := adapter.AdmitJob(ctx, testAdmission("three-start-bound", "tenant-a", "jobs.submit", "three-start-bound-key", "rebuild"))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	if jobID == "" { t.Fatalf("admission omitted job id: %+v", admitted) }
	event, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || event == nil { t.Fatalf("read outbox: event=%+v err=%v", event, err) }
	for attempt := 1; attempt <= 3; attempt++ {
		claimed, claimErr := adapter.ClaimJobEvents(ctx, "tenant-a", fmt.Sprintf("worker-%d", attempt), 1, 300)
		if claimErr != nil || len(claimed) != 1 { t.Fatalf("claim attempt %d: claimed=%d err=%v", attempt, len(claimed), claimErr) }
		if claimed[0].ExecutionGeneration != int64(attempt) { t.Fatalf("attempt %d has generation %d", attempt, claimed[0].ExecutionGeneration) }
		if _, updateErr := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_outbox")+" SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1", event.EventID); updateErr != nil { t.Fatalf("expire lease after attempt %d: %v", attempt, updateErr) }
	}
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-four", 1, 300)
	if err != nil || len(claimed) != 0 { t.Fatalf("fourth execution start was not blocked: claimed=%d err=%v", len(claimed), err) }
	var state string
	var attempts int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT state,attempt_count FROM "+adapter.table("e002_jobs")+" WHERE job_id=$1", jobID).Scan(&state,&attempts); err != nil { t.Fatal(err) }
	if state != "cancellation_requested" || attempts != 3 { t.Fatalf("third expired execution must request exact-generation stop without a fourth start: state=%s attempts=%d",state,attempts) }
	var now int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil { t.Fatal(err) }
	commands, err := adapter.ClaimStopCommands(ctx, "tenant-a", "worker-stop", 1, 30_000, now)
	if err != nil || len(commands) != 1 { t.Fatalf("retry-exhaustion stop command: commands=%+v err=%v", commands, err) }
	if commands[0].Payload["terminal_state"] != "failed" || commands[0].Payload["terminal_reason"] != "retry_exhausted" || commands[0].Payload["execution_generation"] != float64(3) { t.Fatalf("retry-exhaustion intent/generation mismatch: %+v", commands[0].Payload) }
	ackID, err := newID()
	if err != nil { t.Fatal(err) }
	_, err = adapter.AcknowledgeStop(ctx, StopAcknowledgement{AcknowledgementID:ackID,EventID:commands[0].EventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:commands[0].CancellationGeneration,WorkerID:"worker-stop",LeaseToken:commands[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(3),"terminal_state":"failed","terminal_reason":"retry_exhausted"},Now:now})
	if err != nil { t.Fatalf("settle retry exhaustion after exact-generation termination acknowledgement: %v", err) }
	job, err := adapter.ReadJob(ctx, jobID)
	if err != nil || job == nil || job.State != "failed" { t.Fatalf("retry exhaustion did not settle failed: job=%+v err=%v", job, err) }
}


func TestRunningDeadlineRequestsExactGenerationStopAndRetainsCapacityUntilAck(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	admitted, err := adapter.AdmitJob(ctx, testAdmission("running-deadline-expiry", "tenant-a", "jobs.submit", "running-deadline-expiry-key", "rebuild"))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 30_000)
	if err != nil || len(claimed) != 1 || claimed[0].ExecutionGeneration != 1 { t.Fatalf("claim running job: claimed=%+v err=%v", claimed, err) }
	if _, err := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_jobs")+" SET deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID); err != nil { t.Fatal(err) }
	blocked, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-b", 1, 30_000)
	if err != nil || len(blocked) != 0 { t.Fatalf("overdue running job was reclaimed instead of stopped: claimed=%+v err=%v", blocked, err) }
	var state string
	var cancellationGeneration, executionGeneration int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT state,cancellation_generation,execution_generation FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&state,&cancellationGeneration,&executionGeneration); err != nil { t.Fatal(err) }
	if state != "cancellation_requested" || cancellationGeneration != 1 || executionGeneration != 1 { t.Fatalf("deadline stop request lost exact generation: state=%s cancellation=%d execution=%d", state,cancellationGeneration,executionGeneration) }
	var now int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint").Scan(&now); err != nil { t.Fatal(err) }
	commands, err := adapter.ClaimStopCommands(ctx, "tenant-a", "worker-stop", 1, 30_000, now)
	if err != nil || len(commands) != 1 { t.Fatalf("deadline stop command: commands=%+v err=%v", commands, err) }
	if commands[0].Payload["terminal_state"] != "expired" || commands[0].Payload["terminal_reason"] != "deadline_expired" || commands[0].Payload["execution_generation"] != float64(1) { t.Fatalf("deadline stop intent/generation mismatch: %+v", commands[0].Payload) }
	ackNow := now + 1
	ackID, err := newID()
	if err != nil { t.Fatal(err) }
	_, err = adapter.AcknowledgeStop(ctx, StopAcknowledgement{AcknowledgementID:ackID,EventID:commands[0].EventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-stop",LeaseToken:commands[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"expired","terminal_reason":"deadline_expired"},Now:ackNow})
	if err != nil { t.Fatalf("settle deadline after exact-generation termination acknowledgement: %v", err) }
	job, err := adapter.ReadJob(ctx, jobID)
	if err != nil || job == nil || job.State != "expired" { t.Fatalf("deadline expiry did not settle expired: job=%+v err=%v", job, err) }
	outbox, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || outbox == nil || outbox.DeliveredAt == nil { t.Fatalf("terminal settlement did not acknowledge submit outbox: outbox=%+v err=%v", outbox, err) }
	var terminalState, terminalReason, sourceEventID string
	if err := adapter.db.QueryRowContext(ctx, "SELECT terminal_state,terminal_reason,source_event_id::text,execution_generation,cancellation_generation FROM "+adapter.table("e002_v01_terminal_outbox")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&terminalState,&terminalReason,&sourceEventID,&executionGeneration,&cancellationGeneration); err != nil { t.Fatal(err) }
	if terminalState != "expired" || terminalReason != "deadline_expired" || sourceEventID != commands[0].EventID || executionGeneration != 1 || cancellationGeneration != 1 {
		t.Fatalf("stop acknowledgement did not atomically emit exact terminal outcome: state=%s reason=%s source=%s generations=%d/%d", terminalState, terminalReason, sourceEventID, executionGeneration, cancellationGeneration)
	}
}

func TestClaimJobEventsReclaimFencesStaleWorkerAndCommitsTerminalAudit(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()

	admitted, err := adapter.AdmitJob(ctx, testAdmission(
		"go-worker-admission", "tenant-a", "jobs.submit", "go-worker-key", "rebuild",
	))
	if err != nil {
		t.Fatalf("admit job: %v", err)
	}
	jobID, _ := admitted.Outcome["job_id"].(string)
	if jobID == "" {
		t.Fatalf("admission omitted job id: %+v", admitted)
	}
	event, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || event == nil {
		t.Fatalf("read durable outbox event: event=%+v err=%v", event, err)
	}

	first, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 300)
	if err != nil || len(first) != 1 {
		t.Fatalf("first claim: events=%+v err=%v", first, err)
	}
	if first[0].LeaseToken != 1 || first[0].LeaseOwner != "worker-a" || first[0].ExecutionGeneration != 1 {
		t.Fatalf("unexpected first lease: %+v", first[0])
	}
	if renewed, err := adapter.RenewJobLease(ctx, event.EventID, "tenant-a", "worker-a", first[0].LeaseToken, first[0].ExecutionGeneration, 300); err != nil || !renewed {
		t.Fatalf("live worker could not renew lease: renewed=%v err=%v", renewed, err)
	}
	if events, err := adapter.ClaimJobEvents(ctx, "tenant-b", "worker-b", 1, 300); err != nil || len(events) != 0 {
		t.Fatalf("live lease must not be stolen: events=%+v err=%v", events, err)
	}

	if _, err := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_outbox")+" SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1", event.EventID); err != nil {
		t.Fatalf("expire lease using database clock: %v", err)
	}

	reclaimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-b", 1, 300)
	if err != nil || len(reclaimed) != 1 {
		t.Fatalf("expired lease reclaim: events=%+v err=%v", reclaimed, err)
	}
	if reclaimed[0].LeaseToken <= first[0].LeaseToken || reclaimed[0].LeaseOwner != "worker-b" ||
		reclaimed[0].ExecutionGeneration <= first[0].ExecutionGeneration {
		t.Fatalf("reclaim did not advance both fences: first=%+v reclaimed=%+v", first[0], reclaimed[0])
	}
	var attempts int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT attempt_count FROM "+adapter.table("e002_jobs")+" WHERE job_id=$1", jobID).Scan(&attempts); err != nil || attempts != 2 {
		t.Fatalf("attempt count did not advance on reclaim: attempts=%d err=%v", attempts, err)
	}
	if renewed, err := adapter.RenewJobLease(ctx, event.EventID, "tenant-a", "worker-b", reclaimed[0].LeaseToken, first[0].ExecutionGeneration, 300); err != nil || renewed {
		t.Fatalf("new lease token with stale execution generation was accepted: renewed=%v err=%v", renewed, err)
	}
	if renewed, err := adapter.RenewJobLease(ctx, event.EventID, "tenant-a", "worker-a", first[0].LeaseToken, first[0].ExecutionGeneration, 300); err != nil || renewed {
		t.Fatalf("stale worker renewed a reclaimed lease: renewed=%v err=%v", renewed, err)
	}
	if finished, err := adapter.FinishJob(ctx, event.EventID, "tenant-a", "worker-a", first[0].LeaseToken, first[0].ExecutionGeneration, "completed"); err != nil || finished {
		t.Fatalf("stale worker committed a terminal state: finished=%v err=%v", finished, err)
	}
	if finished, err := adapter.FinishJob(ctx, event.EventID, "tenant-a", "worker-b", reclaimed[0].LeaseToken, reclaimed[0].ExecutionGeneration, "completed"); err != nil || !finished {
		t.Fatalf("current worker failed to commit terminal state: finished=%v err=%v", finished, err)
	}

	job, err := adapter.ReadJob(ctx, jobID)
	if err != nil || job == nil || job.State != "completed" {
		t.Fatalf("job did not reach durable terminal state: job=%+v err=%v", job, err)
	}
	delivered, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || delivered == nil || delivered.DeliveredAt == nil {
		t.Fatalf("outbox was not acknowledged with terminal state: event=%+v err=%v", delivered, err)
	}
	assertV01Audit(t, adapter, "worker-"+event.EventID, "allow", "JOB_COMPLETED")
	var terminalState, terminalReason, sourceEventID string
	var executionGeneration, cancellationGeneration int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT terminal_state,terminal_reason,source_event_id::text,execution_generation,cancellation_generation FROM "+adapter.table("e002_v01_terminal_outbox")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&terminalState,&terminalReason,&sourceEventID,&executionGeneration,&cancellationGeneration); err != nil { t.Fatal(err) }
	if terminalState != "completed" || terminalReason != "completed" || sourceEventID != event.EventID || executionGeneration != reclaimed[0].ExecutionGeneration || cancellationGeneration != 0 {
		t.Fatalf("completion did not emit its exact terminal outcome: state=%s reason=%s source=%s generations=%d/%d", terminalState, terminalReason, sourceEventID, executionGeneration, cancellationGeneration)
	}
}


func TestCompletionDeadlineRaceIsFencedByFirstCommit(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()

	// Completion commits first: a later deadline sweep must not request stop.
	completedAdmission, err := adapter.AdmitJob(ctx, testAdmission(
		"completion-before-deadline", "tenant-a", "jobs.submit", "completion-before-deadline-key", "rebuild",
	))
	if err != nil {
		t.Fatalf("admit completion-first job: %v", err)
	}
	completedJobID, _ := completedAdmission.Outcome["job_id"].(string)
	if completedJobID == "" {
		t.Fatalf("completion-first admission omitted job id: %+v", completedAdmission)
	}
	completedClaims, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 30_000)
	if err != nil || len(completedClaims) != 1 || completedClaims[0].ExecutionGeneration != 1 {
		t.Fatalf("claim completion-first job: claims=%+v err=%v", completedClaims, err)
	}
	if _, err := adapter.db.ExecContext(ctx,
		"UPDATE "+adapter.table("e002_jobs")+" SET deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::uuid",
		"tenant-a", completedJobID,
	); err != nil {
		t.Fatalf("expire completion-first deadline: %v", err)
	}
	finished, err := adapter.FinishJob(
		ctx, completedClaims[0].EventID, "tenant-a", "worker-a",
		completedClaims[0].LeaseToken, completedClaims[0].ExecutionGeneration, "completed",
	)
	if err != nil || !finished {
		t.Fatalf("completion should win when it commits first: finished=%v err=%v", finished, err)
	}
	laterClaims, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-b", 1, 30_000)
	if err != nil || len(laterClaims) != 0 {
		t.Fatalf("deadline sweep reclaimed completed work: claims=%+v err=%v", laterClaims, err)
	}
	var completedState string
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid",
		"tenant-a", completedJobID,
	).Scan(&completedState); err != nil {
		t.Fatal(err)
	}
	if completedState != "completed" {
		t.Fatalf("completion-first job state=%q", completedState)
	}
	var now int64
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
	).Scan(&now); err != nil {
		t.Fatal(err)
	}
	completedStops, err := adapter.ClaimStopCommands(ctx, "tenant-a", "worker-stop", 1, 30_000, now)
	if err != nil || len(completedStops) != 0 {
		t.Fatalf("completed job must not create a stop command: commands=%+v err=%v", completedStops, err)
	}

	// Deadline commits first: completion is fenced until the exact stop ack.
	expiredAdmission, err := adapter.AdmitJob(ctx, testAdmission(
		"deadline-before-completion", "tenant-a", "jobs.submit", "deadline-before-completion-key", "rebuild",
	))
	if err != nil {
		t.Fatalf("admit deadline-first job: %v", err)
	}
	expiredJobID, _ := expiredAdmission.Outcome["job_id"].(string)
	if expiredJobID == "" {
		t.Fatalf("deadline-first admission omitted job id: %+v", expiredAdmission)
	}
	expiredClaims, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 30_000)
	if err != nil || len(expiredClaims) != 1 || expiredClaims[0].ExecutionGeneration != 1 {
		t.Fatalf("claim deadline-first job: claims=%+v err=%v", expiredClaims, err)
	}
	if _, err := adapter.db.ExecContext(ctx,
		"UPDATE "+adapter.table("e002_jobs")+" SET deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::uuid",
		"tenant-a", expiredJobID,
	); err != nil {
		t.Fatalf("expire deadline-first job: %v", err)
	}
	laterClaims, err = adapter.ClaimJobEvents(ctx, "tenant-a", "worker-b", 1, 30_000)
	if err != nil || len(laterClaims) != 0 {
		t.Fatalf("deadline transition unexpectedly claimed work: claims=%+v err=%v", laterClaims, err)
	}
	finished, err = adapter.FinishJob(
		ctx, expiredClaims[0].EventID, "tenant-a", "worker-a",
		expiredClaims[0].LeaseToken, expiredClaims[0].ExecutionGeneration, "completed",
	)
	if err != nil || finished {
		t.Fatalf("completion overrode committed deadline stop: finished=%v err=%v", finished, err)
	}
	var cancellationState string
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid",
		"tenant-a", expiredJobID,
	).Scan(&cancellationState); err != nil {
		t.Fatal(err)
	}
	if cancellationState != "cancellation_requested" {
		t.Fatalf("deadline-first job must remain non-terminal until stop ack: state=%q", cancellationState)
	}
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
	).Scan(&now); err != nil {
		t.Fatal(err)
	}
	commands, err := adapter.ClaimStopCommands(ctx, "tenant-a", "worker-stop", 1, 30_000, now)
	if err != nil || len(commands) != 1 {
		t.Fatalf("deadline-first stop command: commands=%+v err=%v", commands, err)
	}
	if commands[0].Payload["terminal_state"] != "expired" ||
		commands[0].Payload["terminal_reason"] != "deadline_expired" ||
		commands[0].Payload["execution_generation"] != float64(expiredClaims[0].ExecutionGeneration) {
		t.Fatalf("deadline-first stop intent/generation mismatch: %+v", commands[0].Payload)
	}
	ackID, err := newID()
	if err != nil {
		t.Fatal(err)
	}
	_, err = adapter.AcknowledgeStop(ctx, StopAcknowledgement{
		AcknowledgementID: ackID,
		EventID: commands[0].EventID,
		TenantID: "tenant-a",
		JobID: expiredJobID,
		CancellationGeneration: commands[0].CancellationGeneration,
		WorkerID: "worker-stop",
		LeaseToken: commands[0].LeaseToken,
		Outcome: map[string]any{
			"termination_confirmed": true,
			"execution_generation":  expiredClaims[0].ExecutionGeneration,
			"terminal_state": "expired",
			"terminal_reason": "deadline_expired",
		},
		Now: now + 1,
	})
	if err != nil {
		t.Fatalf("settle deadline-first stop: %v", err)
	}
	var finalState string
	if err := adapter.db.QueryRowContext(ctx,
		"SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid",
		"tenant-a", expiredJobID,
	).Scan(&finalState); err != nil {
		t.Fatal(err)
	}
	if finalState != "expired" {
		t.Fatalf("deadline-first job did not settle expired: state=%q", finalState)
	}
}



func TestClaimPersistsExactLinuxProcessIncarnation(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	identity, err := CurrentProcessIdentity()
	if err != nil { t.Fatalf("read process identity: %v", err) }
	admitted, err := adapter.AdmitJob(ctx, testAdmission("process-identity-claim", "tenant-a", "jobs.submit", "process-identity-claim-key", "rebuild"))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-process-identity", 1, 30_000)
	if err != nil || len(claimed) != 1 { t.Fatalf("claim job: claimed=%d err=%v", len(claimed), err) }
	var workerID, hostID, namespaceID, bootID, startToken string
	var pid int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT execution_worker_id,execution_host_id,execution_pid_namespace,execution_boot_id,execution_pid,execution_start_token FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&workerID,&hostID,&namespaceID,&bootID,&pid,&startToken); err != nil {
		t.Fatalf("read persisted process identity: %v", err)
	}
	if workerID != "worker-process-identity" || hostID != identity.HostID || namespaceID != identity.PIDNamespaceID || bootID != identity.BootID || pid != int64(identity.PID) || startToken != identity.StartToken {
		t.Fatalf("claimed process identity mismatch: got=%q/%q/%q/%d/%q want=%+v", hostID,namespaceID,bootID,pid,startToken,identity)
	}
}
