package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"agent-native-e002-go/storage"
)

type goSupervisorEvidence struct {
	dir, sourceSHA, runID, workflow, schema, postgresVersion, testName string
	records []map[string]any
}

func newGoSupervisorEvidence(t *testing.T, db *sql.DB, schema, testName string) *goSupervisorEvidence {
	t.Helper()
	var version string
	if err := db.QueryRow("SHOW server_version").Scan(&version); err != nil {
		t.Fatalf("read PostgreSQL version: %v", err)
	}
	sourceSHA := os.Getenv("E002_SOURCE_SHA")
	if sourceSHA == "" {
		sourceSHA = os.Getenv("GITHUB_SHA")
	}
	if sourceSHA == "" {
		sourceSHA = "local"
	}
	runID := os.Getenv("GITHUB_RUN_ID")
	if runID == "" {
		runID = "local"
	}
	workflow := os.Getenv("GITHUB_WORKFLOW")
	if workflow == "" {
		workflow = "local"
	}
	return &goSupervisorEvidence{
		dir: os.Getenv("E002_LIFECYCLE_EVIDENCE_DIR"),
		sourceSHA: sourceSHA,
		runID: runID,
		workflow: workflow,
		schema: schema,
		postgresVersion: version,
		testName: testName,
	}
}

func (e *goSupervisorEvidence) record(stage string, details map[string]any) {
	e.records = append(e.records, map[string]any{
		"schema_version": "e002.lifecycle.v1",
		"source_sha": e.sourceSHA,
		"run_id": e.runID,
		"workflow": e.workflow,
		"trace_id": e.runID + ":" + e.testName,
		"test_name": e.testName,
		"schema": e.schema,
		"postgres_version": e.postgresVersion,
		"stage": stage,
		"observed_at_ms": time.Now().UnixMilli(),
		"details": details,
	})
}

func (e *goSupervisorEvidence) flush(t *testing.T) {
	t.Helper()
	if e.dir == "" {
		return
	}
	if err := os.MkdirAll(e.dir, 0o755); err != nil {
		t.Fatalf("create lifecycle evidence directory: %v", err)
	}
	path := filepath.Join(e.dir, "go-supervisor-postgres-lifecycle.jsonl")
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		t.Fatalf("open Go lifecycle evidence: %v", err)
	}
	defer file.Close()
	encoder := json.NewEncoder(file)
	for _, record := range e.records {
		if err := encoder.Encode(record); err != nil {
			t.Fatalf("write Go lifecycle evidence: %v", err)
		}
	}
}

func goSupervisorWorkerToken(key []byte, principal, tenant string) string {
	now := time.Now().Unix()
	grants := strings.Join([]string{
		"jobs.submit~/jobs~-~0",
		"jobs.stop~/jobs~-~0",
	}, ",")
	payload := fmt.Sprintf(
		"AN-CAP-V1|agent-native|agent-native-api|%d|%d|%s|%s|%s",
		now-1, now+600, principal, tenant, grants,
	)
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(payload))
	return "Bearer " + payload + "." + hex.EncodeToString(mac.Sum(nil))
}

func setupGoSupervisorPostgres(t *testing.T) (*v01Service, *sql.DB, []byte, string) {
	t.Helper()
	dsn := os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN")
	encodedKey := os.Getenv("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX")
	if dsn == "" || encodedKey == "" {
		t.Skip("requires AGENT_NATIVE_E002_POSTGRES_DSN and AGENT_NATIVE_TOKEN_HMAC_KEY_HEX")
	}
	key, err := hex.DecodeString(encodedKey)
	if err != nil || len(key) < 32 {
		t.Fatal("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX must contain at least 32 bytes")
	}
	schema := fmt.Sprintf("e002_go_supervisor_%d", time.Now().UnixNano())
	t.Setenv("AGENT_NATIVE_E002_POSTGRES_SCHEMA", schema)
	service, err := newV01ServiceFromEnv()
	if err != nil {
		t.Fatalf("initialize v0.1 service: %v", err)
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		_ = service.store.Close()
		t.Fatalf("open lifecycle evidence database: %v", err)
	}
	t.Cleanup(func() {
		_ = db.Close()
		_ = service.store.Close()
		dropDB, openErr := sql.Open("pgx", dsn)
		if openErr == nil {
			_, _ = dropDB.ExecContext(context.Background(), fmt.Sprintf("DROP SCHEMA IF EXISTS %q CASCADE", schema))
			_ = dropDB.Close()
		}
	})
	return service, db, key, schema
}

func seedGoSupervisorItems(t *testing.T, db *sql.DB, schema string, start, end int) {
	t.Helper()
	query := fmt.Sprintf(
		"INSERT INTO %q.e002_v01_items(item_id,tenant_id,name,created_at) SELECT gen_random_uuid(),'tenant-a','supervisor-item-' || value,value FROM generate_series($1,$2) AS value",
		schema,
	)
	if _, err := db.ExecContext(context.Background(), query, start, end); err != nil {
		t.Fatalf("seed supervisor items %d..%d: %v", start, end, err)
	}
}

func submitGoRebuildJob(t *testing.T, handler http.Handler, userToken, key string) string {
	t.Helper()
	response := v01HTTPRequest(handler, http.MethodPost, "/items/rebuild", "{}", userToken, key)
	if response.Code != http.StatusAccepted {
		t.Fatalf("submit rebuild job returned %d: %s", response.Code, response.Body.String())
	}
	var body struct {
		Data struct {
			ID string `json:"id"`
		} `json:"data"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || body.Data.ID == "" {
		t.Fatalf("decode admitted job response: err=%v body=%s", err, response.Body.String())
	}
	return body.Data.ID
}

func waitGoJobSnapshot(t *testing.T, db *sql.DB, schema, jobID, expectedState string, timeout time.Duration) (string, int64, int64) {
	t.Helper()
	query := fmt.Sprintf("SELECT state,execution_generation,attempt_count FROM %q.e002_jobs WHERE job_id=$1::text::uuid", schema)
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		var state string
		var generation, attempts int64
		err := db.QueryRowContext(context.Background(), query, jobID).Scan(&state, &generation, &attempts)
		if err == nil && (expectedState == "" || state == expectedState) {
			return state, generation, attempts
		}
		if err != nil && err != sql.ErrNoRows {
			t.Fatalf("read job snapshot: %v", err)
		}
		time.Sleep(10 * time.Millisecond)
	}
	var state string
	var generation, attempts int64
	_ = db.QueryRowContext(context.Background(), query, jobID).Scan(&state, &generation, &attempts)
	t.Fatalf("job %s did not reach state %q before timeout; last state=%q generation=%d attempts=%d", jobID, expectedState, state, generation, attempts)
	return "", 0, 0
}

func waitGoJobProgress(t *testing.T, db *sql.DB, schema, jobID string, timeout time.Duration) int64 {
	t.Helper()
	query := fmt.Sprintf("SELECT processed_items FROM %q.e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid", schema)
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		var processed int64
		err := db.QueryRowContext(context.Background(), query, jobID).Scan(&processed)
		if err == nil && processed > 0 {
			return processed
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("job %s did not commit a rebuild page before timeout", jobID)
	return 0
}

func expireGoJobLease(t *testing.T, db *sql.DB, schema, jobID string) {
	t.Helper()
	query := fmt.Sprintf("UPDATE %q.e002_outbox SET lease_until=0,lease_owner=NULL WHERE job_id=$1::text::uuid AND operation_id='jobs.submit' AND delivered_at IS NULL", schema)
	if _, err := db.ExecContext(context.Background(), query, jobID); err != nil {
		t.Fatalf("expire job lease: %v", err)
	}
}

func TestGoSupervisorPostgresLifecycleEvidence(t *testing.T) {
	service, db, key, schema := setupGoSupervisorPostgres(t)
	evidence := newGoSupervisorEvidence(t, db, schema, "go_supervisor_postgres_lifecycle")
	t.Cleanup(func() { evidence.flush(t) })

	seedGoSupervisorItems(t, db, schema, 1, 250)
	handler := &application{v01: service}
	userToken := v01IntegrationToken(t, key, "principal-a", "tenant-a")
	workerToken := goSupervisorWorkerToken(key, "worker-a", "tenant-a")
	supervisor, err := newGoJobExecutionSupervisor(service.store, key, workerToken)
	if err != nil {
		t.Fatalf("initialize Go execution supervisor: %v", err)
	}
	supervisor.pollInterval = 10 * time.Millisecond
	ctx, cancel := context.WithCancel(context.Background())
	runDone := make(chan error, 1)
	go func() {
		defer close(runDone)
		runDone <- supervisor.run(ctx)
	}()
	t.Cleanup(func() {
		cancel()
		select {
		case <-runDone:
		case <-time.After(10 * time.Second):
			t.Error("Go supervisor did not stop within 10 seconds")
		}
	})

	jobID := submitGoRebuildJob(t, handler, userToken, "go-parity-complete-"+fmt.Sprint(time.Now().UnixNano()))
	evidence.record("job_admitted_via_http", map[string]any{"job_id": jobID, "state": "queued"})
	_, generation, attempts := waitGoJobSnapshot(t, db, schema, jobID, "completed", 30*time.Second)
	if generation != 1 || attempts != 1 {
		t.Fatalf("first execution snapshot generation=%d attempts=%d, want 1/1", generation, attempts)
	}
	deadline := time.Now().Add(2 * time.Second)
	for supervisor.activeCount() != 0 && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if supervisor.activeCount() != 0 {
		t.Fatalf("completed execution handle leaked: active=%d", supervisor.activeCount())
	}
	evidence.record("job_completed", map[string]any{"execution_generation": generation, "attempt_count": attempts})
	evidence.record("execution_handle_unregistered", map[string]any{"active_execution_count": supervisor.activeCount()})

	seedGoSupervisorItems(t, db, schema, 251, 50_250)
	cancelJobID := submitGoRebuildJob(t, handler, userToken, "go-parity-cancel-"+fmt.Sprint(time.Now().UnixNano()))
	_, cancelGeneration, _ := waitGoJobSnapshot(t, db, schema, cancelJobID, "running", 10*time.Second)
	evidence.record("execution_claimed", map[string]any{"job_id": cancelJobID, "execution_generation": cancelGeneration})
	cancelResponse := v01HTTPRequest(handler, http.MethodPost, "/jobs/"+cancelJobID+"/cancel", "{}", userToken, "")
	if cancelResponse.Code != http.StatusOK {
		t.Fatalf("request cancellation returned %d: %s", cancelResponse.Code, cancelResponse.Body.String())
	}
	var cancelBody struct {
		Data struct {
			State string `json:"state"`
		} `json:"data"`
	}
	if err := json.Unmarshal(cancelResponse.Body.Bytes(), &cancelBody); err != nil {
		t.Fatalf("decode cancellation response: %v", err)
	}
	evidence.record("stop_command_created", map[string]any{"job_id": cancelJobID, "cancellation_state": cancelBody.Data.State})
	_, _, _ = waitGoJobSnapshot(t, db, schema, cancelJobID, "cancelled", 20*time.Second)
	ackQuery := fmt.Sprintf("SELECT COUNT(*) FROM %q.e002_v01_stop_acks WHERE job_id=$1::text::uuid", schema)
	var acknowledgements int
	if err := db.QueryRowContext(context.Background(), ackQuery, cancelJobID).Scan(&acknowledgements); err != nil || acknowledgements != 1 {
		t.Fatalf("durable stop acknowledgements=%d err=%v, want exactly 1", acknowledgements, err)
	}
	deadline = time.Now().Add(2 * time.Second)
	for supervisor.activeCount() != 0 && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if supervisor.activeCount() != 0 {
		t.Fatalf("cancelled execution handle not unregistered after durable ack: active=%d", supervisor.activeCount())
	}
	evidence.record("worker_stop_confirmed", map[string]any{"job_id": cancelJobID, "active_execution_count": supervisor.activeCount()})
	evidence.record("durable_acknowledgement_committed", map[string]any{"job_id": cancelJobID, "acknowledgement_count": acknowledgements, "terminal_state": "cancelled"})

	shutdownJobID := submitGoRebuildJob(t, handler, userToken, "go-parity-shutdown-"+fmt.Sprint(time.Now().UnixNano()))
	_, shutdownGeneration, shutdownAttempts := waitGoJobSnapshot(t, db, schema, shutdownJobID, "running", 10*time.Second)
	processed := waitGoJobProgress(t, db, schema, shutdownJobID, 10*time.Second)
	evidence.record("shutdown_job_claimed", map[string]any{"job_id": shutdownJobID, "execution_generation": shutdownGeneration, "processed_items": processed})
	cancel()
	select {
	case runErr := <-runDone:
		if runErr != nil {
			t.Fatalf("Go supervisor shutdown: %v", runErr)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("Go supervisor exceeded bounded shutdown wait")
	}
	state, generationAfterShutdown, attemptsAfterShutdown := waitGoJobSnapshot(t, db, schema, shutdownJobID, "running", time.Second)
	if state != "running" || generationAfterShutdown != shutdownGeneration || attemptsAfterShutdown != shutdownAttempts {
		t.Fatalf("shutdown manufactured terminal/retry state: %s gen=%d attempts=%d", state, generationAfterShutdown, attemptsAfterShutdown)
	}
	evidence.record("worker_shutdown_nonterminal", map[string]any{"job_state": state, "execution_generation": generationAfterShutdown, "attempt_count": attemptsAfterShutdown})
	expireGoJobLease(t, db, schema, shutdownJobID)

	restartSupervisor, err := newGoJobExecutionSupervisor(service.store, key, goSupervisorWorkerToken(key, "worker-b", "tenant-a"))
	if err != nil {
		t.Fatalf("initialize restart supervisor: %v", err)
	}
	restartSupervisor.pollInterval = 10 * time.Millisecond
	restartCtx, restartCancel := context.WithCancel(context.Background())
	restartDone := make(chan error, 1)
	go func() { restartDone <- restartSupervisor.run(restartCtx) }()
	_, reclaimedGeneration, reclaimedAttempts := waitGoJobSnapshot(t, db, schema, shutdownJobID, "completed", 30*time.Second)
	if reclaimedGeneration != shutdownGeneration+1 || reclaimedAttempts != shutdownAttempts+1 {
		t.Fatalf("reclaim generation/attempt = %d/%d, want %d/%d", reclaimedGeneration, reclaimedAttempts, shutdownGeneration+1, shutdownAttempts+1)
	}
	evidence.record("lease_reclaimed", map[string]any{"execution_generation": reclaimedGeneration, "attempt_count": reclaimedAttempts})
	evidence.record("job_completed_after_restart", map[string]any{"execution_generation": reclaimedGeneration, "attempt_count": reclaimedAttempts})
	restartCancel()
	select {
	case runErr := <-restartDone:
		if runErr != nil {
			t.Fatalf("restart supervisor shutdown: %v", runErr)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("restart supervisor did not stop")
	}
}
