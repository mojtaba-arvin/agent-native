//go:build e002test

package main

import (
	"bytes"
	"context"
	"encoding/hex"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

func TestGoSupervisorProcessCrashHelper(t *testing.T) {
	if os.Getenv("E002_GO_CRASH_HELPER") != "1" {
		t.Skip("helper process is launched by TestGoSupervisorProcessCrashRecovery")
	}
	key, err := hex.DecodeString(os.Getenv("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX"))
	if err != nil || len(key) < 32 {
		t.Fatal("crash helper requires the configured 32-byte token key")
	}
	service, err := newV01ServiceFromEnv()
	if err != nil {
		t.Fatalf("initialize crash-helper PostgreSQL service: %v", err)
	}
	defer service.store.Close()
	supervisor, err := newGoJobExecutionSupervisor(
		service.store,
		key,
		goSupervisorWorkerToken(key, "worker-crash", "tenant-a"),
	)
	if err != nil {
		t.Fatalf("initialize crash-helper supervisor: %v", err)
	}
	supervisor.pollInterval = 10 * time.Millisecond
	if err := supervisor.run(context.Background()); err != nil {
		t.Fatalf("crash-helper supervisor stopped unexpectedly: %v", err)
	}
}

func TestGoSupervisorProcessCrashRecovery(t *testing.T) {
	service, db, key, schema := setupGoSupervisorPostgres(t)
	evidence := newGoSupervisorEvidence(t, db, schema, "go_supervisor_process_crash_recovery")
	t.Cleanup(func() { evidence.flush(t) })

	seedGoSupervisorItems(t, db, schema, 1, 5_250)
	handler := &application{v01: service}
	userToken := v01IntegrationToken(t, key, "principal-a", "tenant-a")
	idempotencyKey := "go-gate6-process-crash-" + fmt.Sprint(time.Now().UnixNano())
	jobID := submitGoRebuildJob(t, handler, userToken, idempotencyKey)
	evidence.record("job_admitted", map[string]any{"job_id": jobID, "attempt_count": 1})

	marker := filepath.Join(t.TempDir(), "page-committed.marker")
	var childOutput bytes.Buffer
	child := exec.Command(os.Args[0], "-test.run=^TestGoSupervisorProcessCrashHelper$", "-test.v")
	child.Env = append(os.Environ(),
		"E002_GO_CRASH_HELPER=1",
		"E002_GO_CRASH_PAUSE_MARKER="+marker,
		"AGENT_NATIVE_E002_POSTGRES_DSN="+os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN"),
		"AGENT_NATIVE_E002_POSTGRES_SCHEMA="+schema,
		"AGENT_NATIVE_TOKEN_HMAC_KEY_HEX="+hex.EncodeToString(key),
	)
	child.Stdout = &childOutput
	child.Stderr = &childOutput
	if err := child.Start(); err != nil {
		t.Fatalf("start isolated Go supervisor process: %v", err)
	}
	defer func() {
		if child.ProcessState == nil {
			_ = child.Process.Kill()
			_ = child.Wait()
		}
	}()

	markerDeadline := time.Now().Add(30 * time.Second)
	for {
		if _, err := os.Stat(marker); err == nil {
			break
		}
		if err := child.Process.Signal(syscall.Signal(0)); err != nil {
			waitErr := child.Wait()
			t.Fatalf("crash helper exited before its committed-page marker: wait=%v output=%s", waitErr, childOutput.String())
		}
		if time.Now().After(markerDeadline) {
			_ = child.Process.Kill()
			waitErr := child.Wait()
			t.Fatalf("crash helper did not commit a page before deadline: wait=%v output=%s", waitErr, childOutput.String())
		}
		time.Sleep(10 * time.Millisecond)
	}
	markerContent, err := os.ReadFile(marker)
	if err != nil || string(markerContent) != "page-committed" {
		t.Fatalf("invalid committed-page marker: err=%v content=%q", err, markerContent)
	}

	stateBefore, generationBefore, attemptsBefore := waitGoJobSnapshot(t, db, schema, jobID, "running", 5*time.Second)
	if stateBefore != "running" || generationBefore != 1 || attemptsBefore != 1 {
		t.Fatalf("pre-crash state=%s generation=%d attempts=%d, want running/1/1", stateBefore, generationBefore, attemptsBefore)
	}
	processedBefore := waitGoJobProgress(t, db, schema, jobID, 5*time.Second)
	if processedBefore <= 0 || processedBefore >= 5_250 {
		t.Fatalf("pre-crash committed cursor=%d, want a partial page before 5250", processedBefore)
	}
	evidence.record("page_committed_before_process_crash", map[string]any{
		"processed_items":      processedBefore,
		"execution_generation": generationBefore,
		"attempt_count":        attemptsBefore,
	})

	childPID := child.Process.Pid
	if err := child.Process.Kill(); err != nil {
		t.Fatalf("kill Go worker process: %v", err)
	}
	waitErr := child.Wait()
	if waitErr == nil || child.ProcessState == nil || child.ProcessState.Success() {
		t.Fatalf("Go worker process did not terminate by kill; wait=%v", waitErr)
	}
	evidence.record("worker_process_killed", map[string]any{"worker_pid": childPID, "kill_confirmed": true})

	stateAfterCrash, generationAfterCrash, attemptsAfterCrash := waitGoJobSnapshot(t, db, schema, jobID, "running", 5*time.Second)
	if stateAfterCrash != "running" || generationAfterCrash != generationBefore || attemptsAfterCrash != attemptsBefore {
		t.Fatalf("crash manufactured a terminal/retry state: %s generation=%d attempts=%d", stateAfterCrash, generationAfterCrash, attemptsAfterCrash)
	}
	expireGoJobLease(t, db, schema, jobID)
	evidence.record("crashed_worker_lease_expired", map[string]any{
		"execution_generation": generationAfterCrash,
		"attempt_count":        attemptsAfterCrash,
	})

	restartSupervisor, err := newGoJobExecutionSupervisor(
		service.store,
		key,
		goSupervisorWorkerToken(key, "worker-restart", "tenant-a"),
	)
	if err != nil {
		t.Fatalf("initialize restarted Go supervisor: %v", err)
	}
	restartSupervisor.pollInterval = 10 * time.Millisecond
	restartCtx, restartCancel := context.WithCancel(context.Background())
	restartDone := make(chan error, 1)
	go func() { restartDone <- restartSupervisor.run(restartCtx) }()
	restartDoneRead := false
	t.Cleanup(func() {
		restartCancel()
		if restartDoneRead {
			return
		}
		select {
		case <-restartDone:
		case <-time.After(10 * time.Second):
			t.Error("restarted Go supervisor did not stop during cleanup")
		}
	})
	stateAfterRestart, generationAfterRestart, attemptsAfterRestart := waitGoJobSnapshot(
		t, db, schema, jobID, "completed", 90*time.Second,
	)
	if stateAfterRestart != "completed" || generationAfterRestart != generationBefore+1 || attemptsAfterRestart != attemptsBefore+1 {
		restartCancel()
		t.Fatalf("recovery state=%s generation=%d attempts=%d, want completed/2/2", stateAfterRestart, generationAfterRestart, attemptsAfterRestart)
	}

	var processedAfter, revision int64
	var rebuildState string
	runQuery := fmt.Sprintf(
		"SELECT processed_items,revision,state FROM %q.e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid",
		schema,
	)
	if err := db.QueryRowContext(context.Background(), runQuery, jobID).Scan(&processedAfter, &revision, &rebuildState); err != nil {
		restartCancel()
		t.Fatalf("read recovered rebuild run: %v", err)
	}
	if processedAfter != 5_250 || rebuildState != "completed" {
		restartCancel()
		t.Fatalf("recovered rebuild processed=%d state=%s, want 5250/completed", processedAfter, rebuildState)
	}

	var projectionRows int64
	projectionQuery := fmt.Sprintf(
		"SELECT COUNT(*) FROM %q.e002_v01_item_catalog_projection WHERE tenant_id='tenant-a' AND revision=$1",
		schema,
	)
	if err := db.QueryRowContext(context.Background(), projectionQuery, revision).Scan(&projectionRows); err != nil {
		restartCancel()
		t.Fatalf("count recovered projection rows: %v", err)
	}
	if projectionRows != 5_250 {
		restartCancel()
		t.Fatalf("recovered projection rows=%d, want 5250", projectionRows)
	}

	restartCancel()
	select {
	case runErr := <-restartDone:
		restartDoneRead = true
		if runErr != nil {
			t.Fatalf("restarted Go supervisor shutdown: %v", runErr)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("restarted Go supervisor did not stop")
	}
	if restartSupervisor.activeCount() != 0 {
		t.Fatalf("restarted Go supervisor leaked active handles: %d", restartSupervisor.activeCount())
	}

	countQuery := func(query string) int64 {
		t.Helper()
		var count int64
		if err := db.QueryRowContext(context.Background(), query, jobID).Scan(&count); err != nil {
			t.Fatalf("count recovery integrity rows: %v", err)
		}
		return count
	}
	jobs := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_jobs WHERE job_id=$1::text::uuid", schema))
	outbox := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_outbox WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND operation_id='jobs.submit'", schema))
	delivered := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_outbox WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND operation_id='jobs.submit' AND delivered_at IS NOT NULL", schema))
	rebuildRuns := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid", schema))
	workerResults := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_worker_job_results WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid", schema))
	if jobs != 1 || outbox != 1 || delivered != 1 || rebuildRuns != 1 || workerResults != 1 {
		t.Fatalf("recovery integrity jobs=%d outbox=%d delivered=%d rebuild_runs=%d worker_results=%d; want all 1", jobs, outbox, delivered, rebuildRuns, workerResults)
	}
	evidence.record("lease_reclaimed_after_process_restart", map[string]any{
		"execution_generation": generationAfterRestart,
		"attempt_count":        attemptsAfterRestart,
	})
	evidence.record("job_completed_after_process_restart", map[string]any{
		"job_state":        stateAfterRestart,
		"processed_items":  processedAfter,
		"projection_rows": projectionRows,
	})
	evidence.record("recovery_integrity_verified", map[string]any{
		"jobs":             jobs,
		"outbox_events":    outbox,
		"delivered_events": delivered,
		"rebuild_runs":     rebuildRuns,
		"worker_results":   workerResults,
	})

	replayedJobID := submitGoRebuildJob(t, handler, userToken, idempotencyKey)
	if replayedJobID != jobID {
		t.Fatalf("post-recovery idempotency replay returned job %s, want original %s", replayedJobID, jobID)
	}
	jobsAfterReplay := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_jobs WHERE job_id=$1::text::uuid", schema))
	outboxAfterReplay := countQuery(fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_outbox WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND operation_id='jobs.submit'", schema))
	if jobsAfterReplay != 1 || outboxAfterReplay != 1 {
		t.Fatalf("idempotency replay created duplicates: jobs=%d outbox=%d", jobsAfterReplay, outboxAfterReplay)
	}
	evidence.record("idempotency_replay_after_process_restart", map[string]any{
		"same_job":     replayedJobID == jobID,
		"job_count":    jobsAfterReplay,
		"outbox_count": outboxAfterReplay,
	})
}
