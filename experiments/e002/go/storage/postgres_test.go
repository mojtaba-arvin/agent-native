package storage

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"
)

const testSchema = "e002_go_test"

func openTestAdapter(t *testing.T, reset bool, options ...Option) *PostgresAdapter {
	t.Helper()
	dsn := os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN")
	if dsn == "" {
		t.Skip("requires AGENT_NATIVE_E002_POSTGRES_DSN and PostgreSQL 16.4")
	}
	options = append(options, WithSchema(testSchema))
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	adapter, err := NewPostgresAdapter(ctx, dsn, options...)
	if err != nil {
		t.Fatalf("open Go PostgreSQL adapter: %v", err)
	}
	if reset {
		if err := adapter.resetForTesting(ctx); err != nil {
			_ = adapter.Close()
			t.Fatalf("reset Go PostgreSQL adapter: %v", err)
		}
	}
	t.Cleanup(func() { _ = adapter.Close() })
	return adapter
}

func testAdmission(requestID, tenant, operation, key, name string) AdmissionRequest {
	return AdmissionRequest{
		TenantID:       tenant,
		OperationID:    operation,
		IdempotencyKey: key,
		Payload:        map[string]any{"name": name},
		OutboxPayload:  map[string]any{"topic": "job.created", "name": name},
		AuditEvent: AuditEvent{
			RequestID: requestID, TenantID: tenant, OperationID: operation,
			CreatedAt: 100,
		},
	}
}

func TestAppendAuditDurable(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	sequence, err := adapter.AppendAudit(ctx, AuditEvent{
		RequestID: "append-audit-1", TenantID: "tenant-a",
		OperationID: "catalog.read", Decision: "allow",
		ReasonCode: "AUTHORIZED", Outcome: map[string]any{"record_id": "fixture-1"},
		CreatedAt: 100,
	})
	if err != nil {
		t.Fatalf("append audit: %v", err)
	}
	if sequence < 1 {
		t.Fatalf("invalid audit sequence: %d", sequence)
	}
	if err := adapter.Close(); err != nil {
		t.Fatalf("close adapter: %v", err)
	}
	reopened := openTestAdapter(t, false)
	counts, err := reopened.Recover(ctx)
	if err != nil {
		t.Fatalf("recover after reopen: %v", err)
	}
	if counts.Audit != 1 {
		t.Fatalf("audit record did not survive reopen: %+v", counts)
	}
}

func TestV01JobAdmissionRejectsAtGlobalCapacityAfterIdempotency(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()

	request := testAdmission("00000000-0000-4000-8000-000000000101", "tenant-a", "jobs.submit", "capacity-key", "rebuild")
	request.AuditEvent.SchemaVersion = 1
	request.AuditEvent.Route, request.AuditEvent.Method = "/items/rebuild", "POST"
	request.AuditEvent.AuthzDecision, request.AuditEvent.ValidationResult = "allow", "pass"
	created, err := adapter.AdmitJob(ctx, request)
	if err != nil || created.Status != "created" {
		t.Fatalf("initial admission failed: result=%+v err=%v", created, err)
	}

	for i := 0; i < 999; i++ {
		jobID, idErr := newID()
		if idErr != nil { t.Fatal(idErr) }
		_, err = adapter.db.ExecContext(ctx, fmt.Sprintf(`INSERT INTO %s
			(job_id,tenant_id,operation_id,payload_json,state,created_at,deadline_at)
			VALUES ($1,'other-tenant','jobs.submit','{}','queued',100,3700100)`, adapter.table("e002_jobs")), jobID)
		if err != nil { t.Fatalf("seed outstanding job %d: %v", i, err) }
	}

	replayRequest := request
	replayRequest.AuditEvent.RequestID = "00000000-0000-4000-8000-000000000103"
	replay, err := adapter.AdmitJob(ctx, replayRequest)
	if err != nil || replay.Status != "replayed" || replay.Outcome["job_id"] != created.Outcome["job_id"] {
		t.Fatalf("idempotent replay must precede capacity rejection: result=%+v err=%v", replay, err)
	}

	unique := testAdmission("00000000-0000-4000-8000-000000000102", "tenant-b", "jobs.submit", "capacity-key-2", "rebuild")
	unique.AuditEvent.SchemaVersion = 1
	unique.AuditEvent.Route, unique.AuditEvent.Method = "/items/rebuild", "POST"
	unique.AuditEvent.AuthzDecision, unique.AuditEvent.ValidationResult = "allow", "pass"
	rejected, err := adapter.AdmitJob(ctx, unique)
	if err != nil || rejected.Status != "rate_limited" {
		t.Fatalf("new admission at global capacity was not rate limited: result=%+v err=%v", rejected, err)
	}
	if rejected.Outcome["code"] != "RateLimited" || rejected.Outcome["reason"] != "durable_work_queue_at_capacity" {
		t.Fatalf("unexpected capacity response: %+v", rejected.Outcome)
	}
	var jobs, outbox, reservations, results int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_jobs")).Scan(&jobs); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_outbox")).Scan(&outbox); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_idempotency_reservations")+" WHERE idempotency_key='capacity-key-2'").Scan(&reservations); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_idempotency_results")+" WHERE idempotency_key='capacity-key-2'").Scan(&results); err != nil { t.Fatal(err) }
	if jobs != 1000 || outbox != 1 || reservations != 0 || results != 0 {
		t.Fatalf("capacity rejection wrote durable work or stranded reservation: jobs=%d outbox=%d reservations=%d results=%d", jobs, outbox, reservations, results)
	}
	var auditOutcome, auditReason string
	var auditStatus int
	if err := adapter.db.QueryRowContext(ctx, "SELECT admission_outcome,authz_reason_code,http_status FROM "+adapter.table("e002_v01_audit")+" WHERE request_id='00000000-0000-4000-8000-000000000102'").Scan(&auditOutcome,&auditReason,&auditStatus); err != nil { t.Fatal(err) }
	if auditOutcome != "rejected_capacity" || auditReason != "durable_work_queue_at_capacity" || auditStatus != 429 {
		t.Fatalf("capacity audit mismatch: outcome=%s reason=%s status=%d", auditOutcome,auditReason,auditStatus)
	}
}

func TestV01JobAdmissionRejectsAtGlobalRunningCapacity(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()

	for i := 0; i < 16; i++ {
		if _, err := adapter.AdmitJob(ctx, testAdmission(fmt.Sprintf("running-admission-%d", i), "tenant-a", "jobs.submit", fmt.Sprintf("running-admission-key-%d", i), "rebuild")); err != nil {
			t.Fatalf("admit running fixture %d: %v", i, err)
		}
	}
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 16, 30_000)
	if err != nil || len(claimed) != 16 {
		t.Fatalf("fill global running capacity: claimed=%d err=%v", len(claimed), err)
	}
	request := testAdmission("00000000-0000-4000-8000-000000000201", "tenant-b", "jobs.submit", "running-admission-rejected-key", "rebuild")
	request.AuditEvent.SchemaVersion = 1
	request.AuditEvent.Route, request.AuditEvent.Method = "/items/rebuild", "POST"
	request.AuditEvent.AuthzDecision, request.AuditEvent.ValidationResult = "allow", "pass"
	rejected, err := adapter.AdmitJob(ctx, request)
	if err != nil || rejected.Status != "rate_limited" {
		t.Fatalf("admission at global running capacity was not rate limited: result=%+v err=%v", rejected, err)
	}
	if rejected.Outcome["code"] != "RateLimited" || rejected.Outcome["reason"] != "durable_work_queue_at_capacity" {
		t.Fatalf("unexpected capacity response: %+v", rejected.Outcome)
	}
	var jobs, outbox, reservations int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_jobs")).Scan(&jobs); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_outbox")).Scan(&outbox); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_idempotency_reservations")+" WHERE idempotency_key='running-admission-rejected-key'").Scan(&reservations); err != nil { t.Fatal(err) }
	if jobs != 16 || outbox != 16 || reservations != 0 {
		t.Fatalf("running-cap rejection wrote work or stranded reservation: jobs=%d outbox=%d reservations=%d", jobs,outbox,reservations)
	}
}

func TestAtomicJobOutboxIdempotencyAuditCommit(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	request := testAdmission("admission-1", "tenant-a", "jobs.create", "key-1", "lamp")
	result, err := adapter.AdmitJob(ctx, request)
	if err != nil {
		t.Fatalf("admit job: %v", err)
	}
	if result.Status != "created" {
		t.Fatalf("unexpected admission status: %+v", result)
	}
	jobID, _ := result.Outcome["job_id"].(string)
	if jobID == "" {
		t.Fatalf("missing job id: %+v", result)
	}
	job, err := adapter.ReadJob(ctx, jobID)
	if err != nil || job == nil || job.State != "queued" {
		t.Fatalf("job not durable: job=%+v err=%v", job, err)
	}
	event, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || event == nil || event.JobID != jobID {
		t.Fatalf("outbox event not durable: event=%+v err=%v", event, err)
	}
	record, err := adapter.LookupIdempotency(ctx, "tenant-a", "jobs.create", "key-1")
	if err != nil || record == nil || record.JobID != jobID {
		t.Fatalf("idempotency result not durable: record=%+v err=%v", record, err)
	}
	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 || counts.Audit != 1 {
		t.Fatalf("admission records did not commit atomically: %+v", counts)
	}
	metadata, err := adapter.Metadata(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if metadata.Engine != "postgresql" || metadata.EngineVersion == "" ||
		metadata.Fsync != "on" || metadata.SynchronousCommit != "on" ||
		metadata.WALLevel == "" || metadata.TransactionIsolation != "read committed" {
		t.Fatalf("durability profile or engine metadata is not the required local durable commit: %+v", metadata)
	}
	if metadata.Canonicalization != CanonicalizationVersion {
		t.Fatalf("canonicalization version mismatch: %+v", metadata)
	}
}

func TestRecoverCommittedState(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	result, err := adapter.AdmitJob(ctx, testAdmission("recover-1", "tenant-a", "jobs.create", "recover-key", "desk"))
	if err != nil {
		t.Fatal(err)
	}
	jobID := result.Outcome["job_id"].(string)
	if err := adapter.Close(); err != nil {
		t.Fatal(err)
	}
	reopened := openTestAdapter(t, false)
	counts, err := reopened.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 || counts.Audit != 1 {
		t.Fatalf("committed state did not recover: %+v", counts)
	}
	job, err := reopened.ReadJob(ctx, jobID)
	if err != nil || job == nil || job.Payload["name"] != "desk" {
		t.Fatalf("recovered job mismatch: job=%+v err=%v", job, err)
	}
}



func assertV01Audit(t *testing.T, adapter *PostgresAdapter, requestID, decision, reason string) {
	t.Helper()
	var gotDecision, gotReason string
	err := adapter.db.QueryRowContext(
		context.Background(),
		"SELECT decision, reason_code FROM "+adapter.table("e002_audit")+" WHERE request_id=$1",
		requestID,
	).Scan(&gotDecision, &gotReason)
	if err != nil {
		t.Fatalf("read audit %s: %v", requestID, err)
	}
	if gotDecision != decision || gotReason != reason {
		t.Fatalf("audit %s = (%s,%s), want (%s,%s)", requestID, gotDecision, gotReason, decision, reason)
	}
}

func TestV01ItemCreateReadTenantScopeAndAudit(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	created, createSequence, err := adapter.CreateItem(ctx, ItemCreateRequest{
		TenantID: "tenant-a",
		Name: "lamp",
		AuditEvent: AuditEvent{RequestID: "v01-item-create", CreatedAt: 100},
	})
	if err != nil || created == nil || created.ItemID == "" || createSequence < 1 {
		t.Fatalf("create item: item=%+v sequence=%d err=%v", created, createSequence, err)
	}
	assertV01Audit(t, adapter, "v01-item-create", "allow", "AUTHORIZED")

	byID, err := adapter.ReadItemForTenant(ctx, "tenant-a", created.ItemID, AuditEvent{
		RequestID: "v01-item-read-id", CreatedAt: 101,
	})
	if err != nil || byID.Status != "found" || byID.Item == nil || byID.Item.Name != "lamp" {
		t.Fatalf("read item by id: result=%+v err=%v", byID, err)
	}
	assertV01Audit(t, adapter, "v01-item-read-id", "allow", "AUTHORIZED")
	byName, err := adapter.ReadItemByNameForTenant(ctx, "tenant-a", "lamp", AuditEvent{
		RequestID: "v01-item-read-name", CreatedAt: 102,
	})
	if err != nil || byName.Status != "found" || byName.Item == nil || byName.Item.ItemID != created.ItemID {
		t.Fatalf("read item by name: result=%+v err=%v", byName, err)
	}
	crossTenantID, err := adapter.ReadItemForTenant(ctx, "tenant-b", created.ItemID, AuditEvent{
		RequestID: "v01-item-cross-tenant-id", CreatedAt: 103,
	})
	if err != nil || crossTenantID.Status != "tenant_mismatch" || crossTenantID.Item != nil {
		t.Fatalf("cross-tenant item id read leaked data: result=%+v err=%v", crossTenantID, err)
	}
	assertV01Audit(t, adapter, "v01-item-cross-tenant-id", "deny", "TENANT_MISMATCH")
	crossTenantName, err := adapter.ReadItemByNameForTenant(ctx, "tenant-b", "lamp", AuditEvent{
		RequestID: "v01-item-cross-tenant-name", CreatedAt: 104,
	})
	if err != nil || crossTenantName.Status != "tenant_mismatch" || crossTenantName.Item != nil {
		t.Fatalf("cross-tenant item name read leaked data: result=%+v err=%v", crossTenantName, err)
	}
	missing, err := adapter.ReadItemForTenant(ctx, "tenant-a", "00000000-0000-4000-8000-000000000001", AuditEvent{
		RequestID: "v01-item-missing", CreatedAt: 105,
	})
	if err != nil || missing.Status != "not_found" || missing.Item != nil {
		t.Fatalf("missing item result: result=%+v err=%v", missing, err)
	}
	assertV01Audit(t, adapter, "v01-item-missing", "deny", "RESOURCE_NOT_FOUND")
	malformed, err := adapter.ReadItemForTenant(ctx, "tenant-a", "not-a-uuid", AuditEvent{
		RequestID: "v01-item-malformed", CreatedAt: 106,
	})
	if err != nil || malformed.Status != "not_found" || malformed.Item != nil {
		t.Fatalf("malformed item id result: result=%+v err=%v", malformed, err)
	}
	_, conflictSequence, err := adapter.CreateItem(ctx, ItemCreateRequest{
		TenantID: "tenant-a",
		Name: "lamp",
		AuditEvent: AuditEvent{RequestID: "v01-item-conflict", CreatedAt: 107},
	})
	if !errors.Is(err, ErrConflict) || conflictSequence < 1 {
		t.Fatalf("duplicate tenant/name was not audited as a conflict: sequence=%d err=%v", conflictSequence, err)
	}
	assertV01Audit(t, adapter, "v01-item-conflict", "deny", "ITEM_NAME_CONFLICT")

	var itemCount int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_items")).Scan(&itemCount); err != nil {
		t.Fatal(err)
	}
	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if itemCount != 1 || counts.Jobs != 0 || counts.Outbox != 0 || counts.Idempotency != 0 || counts.Audit != 8 {
		t.Fatalf("reads mutated durable command state or missed audit: items=%d counts=%+v", itemCount, counts)
	}
}

func TestV01JobReadIsTenantScopedAndAudited(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	admitted, err := adapter.AdmitJob(ctx, testAdmission(
		"v01-job-admit", "tenant-a", "jobs.create", "v01-job-key", "desk",
	))
	if err != nil {
		t.Fatal(err)
	}
	jobID := admitted.Outcome["job_id"].(string)

	owned, err := adapter.ReadJobForTenant(ctx, "tenant-a", jobID, AuditEvent{
		RequestID: "v01-job-read-owned", CreatedAt: 101,
	})
	if err != nil || owned.Status != "found" || owned.Job == nil || owned.Job.JobID != jobID {
		t.Fatalf("owned job read: result=%+v err=%v", owned, err)
	}
	denied, err := adapter.ReadJobForTenant(ctx, "tenant-b", jobID, AuditEvent{
		RequestID: "v01-job-read-cross-tenant", CreatedAt: 102,
	})
	if err != nil || denied.Status != "tenant_mismatch" || denied.Job != nil {
		t.Fatalf("cross-tenant job read leaked data: result=%+v err=%v", denied, err)
	}
	missing, err := adapter.ReadJobForTenant(ctx, "tenant-a", "00000000-0000-4000-8000-000000000002", AuditEvent{
		RequestID: "v01-job-read-missing", CreatedAt: 103,
	})
	if err != nil || missing.Status != "not_found" || missing.Job != nil {
		t.Fatalf("missing job read: result=%+v err=%v", missing, err)
	}
	malformed, err := adapter.ReadJobForTenant(ctx, "tenant-a", "bad-id", AuditEvent{
		RequestID: "v01-job-read-malformed", CreatedAt: 104,
	})
	if err != nil || malformed.Status != "not_found" || malformed.Job != nil {
		t.Fatalf("malformed job id read: result=%+v err=%v", malformed, err)
	}

	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 || counts.Audit != 5 {
		t.Fatalf("tenant-scoped reads mutated command state or missed audit: %+v", counts)
	}
}

func TestV01ItemAndAuditRollbackAtEveryBoundary(t *testing.T) {
	stages := []string{
		"before_v01_item_begin",
		"before_v01_item_insert",
		"after_v01_item_insert",
		"before_v01_item_audit",
		"after_v01_item_audit",
		"before_v01_item_commit",
	}
	for _, stage := range stages {
		t.Run(stage, func(t *testing.T) {
			adapter := openTestAdapter(t, true, withFaultHook(func(actual string) error {
				if actual == stage {
					return errors.New("injected_v01_item_failure")
				}
				return nil
			}))
			_, _, err := adapter.CreateItem(context.Background(), ItemCreateRequest{
				TenantID: "tenant-a",
				Name: "faulted-item",
				AuditEvent: AuditEvent{RequestID: "v01-item-fault-" + stage, CreatedAt: 200},
			})
			if err == nil {
				t.Fatal("expected injected item/audit failure")
			}
			var items, audits int64
			if err := adapter.db.QueryRowContext(context.Background(),
				"SELECT COUNT(*) FROM "+adapter.table("e002_v01_items")).Scan(&items); err != nil {
				t.Fatal(err)
			}
			if err := adapter.db.QueryRowContext(context.Background(),
				"SELECT COUNT(*) FROM "+adapter.table("e002_audit")).Scan(&audits); err != nil {
				t.Fatal(err)
			}
			if items != 0 || audits != 0 {
				t.Fatalf("partial item/audit state survived %s: items=%d audits=%d", stage, items, audits)
			}
		})
	}
}

func TestV01JobSubmissionOptionAHasOneOwnerAcrossConnections(t *testing.T) {
	adapter := openTestAdapter(t, true)
	const contenders = 32
	start := make(chan struct{})
	results := make([]AdmissionResult, contenders)
	errs := make([]error, contenders)
	var wait sync.WaitGroup
	wait.Add(contenders)
	for index := 0; index < contenders; index++ {
		go func(index int) {
			defer wait.Done()
			<-start
			request := testAdmission(
				fmt.Sprintf("v01-submit-concurrent-%02d", index),
				"tenant-a", "jobs.submit", "v01-submit-concurrent-key", "rebuild",
			)
			results[index], errs[index] = adapter.AdmitJob(context.Background(), request)
		}(index)
	}
	close(start)
	wait.Wait()
	var jobID string
	for index := range results {
		if errs[index] != nil {
			t.Fatalf("contender %d failed: %v", index, errs[index])
		}
		if results[index].Status != "created" && results[index].Status != "replayed" {
			t.Fatalf("contender %d returned unexpected result: %+v", index, results[index])
		}
		got, ok := results[index].Outcome["job_id"].(string)
		if !ok || got == "" {
			t.Fatalf("contender %d returned no job id: %+v", index, results[index])
		}
		if jobID == "" {
			jobID = got
		}
		if got != jobID {
			t.Fatalf("contender %d observed another job: got=%s want=%s", index, got, jobID)
		}
	}
	counts, err := adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 ||
		counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != contenders {
		t.Fatalf("Option A atomicity/cardinality mismatch: %+v", counts)
	}
}

func TestV01JobSubmissionOptionARollsBackReservationAndEffectsBeforeCommit(t *testing.T) {
	injected := errors.New("injected v0.1 pre-commit failure")
	fired := false
	adapter := openTestAdapter(t, true, withFaultHook(func(stage string) error {
		if stage == "before_commit" && !fired {
			fired = true
			return injected
		}
		return nil
	}))
	request := testAdmission("v01-submit-rollback", "tenant-a", "jobs.submit", "v01-submit-rollback-key", "rebuild")
	if _, err := adapter.AdmitJob(context.Background(), request); !errors.Is(err, injected) {
		t.Fatalf("expected injected pre-commit failure, got %v", err)
	}
	counts, err := adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 0 || counts.Outbox != 0 || counts.Idempotency != 0 ||
		counts.IdempotencyReservations != 0 || counts.IdempotencyResults != 0 || counts.Audit != 0 {
		t.Fatalf("pre-commit rollback left partial state: %+v", counts)
	}
	request.AuditEvent.RequestID = "v01-submit-rollback-retry"
	result, err := adapter.AdmitJob(context.Background(), request)
	if err != nil || result.Status != "created" {
		t.Fatalf("retry did not become reservation owner after rollback: result=%+v err=%v", result, err)
	}
	counts, err = adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != 1 {
		t.Fatalf("retry did not commit one complete transaction: %+v", counts)
	}
}

func TestV01JobSubmissionOptionAReplaysAfterCommitBeforeResponse(t *testing.T) {
	injected := errors.New("response lost after v0.1 job commit")
	fired := false
	adapter := openTestAdapter(t, true, withFaultHook(func(stage string) error {
		if stage == "after_commit" && !fired {
			fired = true
			return injected
		}
		return nil
	}))
	request := testAdmission("00000000-0000-4000-8000-000000000101", "tenant-a", "jobs.submit", "v01-submit-commit-key", "rebuild")
	request.AuditEvent.SchemaVersion = 1
	request.AuditEvent.PrincipalID = "gate5-user"
	request.AuditEvent.Route = "/items/rebuild"
	request.AuditEvent.Method = "POST"
	request.AuditEvent.AuthzDecision = "allow"
	request.AuditEvent.AuthzReasonCode = "AUTHORIZED"
	request.AuditEvent.ValidationResult = "pass"
	request.AuditEvent.AdmissionOutcome = "admitted"
	request.AuditEvent.ExecutionOutcome = "completed"
	request.AuditEvent.HTTPStatus = 200
	if _, err := adapter.AdmitJob(context.Background(), request); !errors.Is(err, injected) {
		t.Fatalf("expected post-commit ambiguity, got %v", err)
	}
	var ownerAdmissionOutcome, ownerExecutionOutcome string
	var ownerHTTPStatus int
	err := adapter.db.QueryRowContext(
		context.Background(),
		"SELECT admission_outcome, execution_outcome, http_status FROM "+adapter.table("e002_v01_audit")+" WHERE request_id=$1",
		request.AuditEvent.RequestID,
	).Scan(&ownerAdmissionOutcome, &ownerExecutionOutcome, &ownerHTTPStatus)
	if err != nil {
		t.Fatalf("read admission-owner audit: %v", err)
	}
	if ownerAdmissionOutcome != "admitted" || ownerExecutionOutcome != "completed" || ownerHTTPStatus != 202 {
		t.Fatalf("admission-owner audit = (%s,%s,%d), want (admitted,completed,202)", ownerAdmissionOutcome, ownerExecutionOutcome, ownerHTTPStatus)
	}
	request.AuditEvent.RequestID = "00000000-0000-4000-8000-000000000102"
	result, err := adapter.AdmitJob(context.Background(), request)
	if err != nil || result.Status != "replayed" {
		t.Fatalf("retry did not replay committed response: result=%+v err=%v", result, err)
	}
	var admissionOutcome, executionOutcome string
	var httpStatus int
	err = adapter.db.QueryRowContext(
		context.Background(),
		"SELECT admission_outcome, execution_outcome, http_status FROM "+adapter.table("e002_v01_audit")+" WHERE request_id=$1",
		request.AuditEvent.RequestID,
	).Scan(&admissionOutcome, &executionOutcome, &httpStatus)
	if err != nil {
		t.Fatalf("read replay audit: %v", err)
	}
	if admissionOutcome != "replayed" || executionOutcome != "not_executed" || httpStatus != 202 {
		t.Fatalf("replay audit = (%s,%s,%d), want (replayed,not_executed,202)", admissionOutcome, executionOutcome, httpStatus)
	}
	counts, err := adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 ||
		counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != 2 {
		t.Fatalf("post-commit retry duplicated effects or lost audit: %+v", counts)
	}
}

func TestV01JobSubmissionOptionAConflictingDigestDoesNotAdmitSecondJob(t *testing.T) {
	adapter := openTestAdapter(t, true)
	first := testAdmission("v01-submit-conflict-owner", "tenant-a", "jobs.submit", "v01-submit-conflict-key", "rebuild")
	created, err := adapter.AdmitJob(context.Background(), first)
	if err != nil || created.Status != "created" {
		t.Fatalf("initial job admission failed: result=%+v err=%v", created, err)
	}
	conflicting := testAdmission("v01-submit-conflict-retry", "tenant-a", "jobs.submit", "v01-submit-conflict-key", "different-operation")
	result, err := adapter.AdmitJob(context.Background(), conflicting)
	if err != nil || result.Status != "conflict" {
		t.Fatalf("different digest was not rejected: result=%+v err=%v", result, err)
	}
	counts, err := adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 ||
		counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != 2 {
		t.Fatalf("conflicting retry mutated business state or missed audit: %+v", counts)
	}
}

func TestV01JobSubmissionOptionAMigratesLegacyCommittedKey(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	request := testAdmission("legacy-submit-replay", "tenant-a", "jobs.submit", "legacy-submit-key", "rebuild")
	requestHash, err := canonicalHash(map[string]any{"operation_id": request.OperationID, "payload": request.Payload})
	if err != nil {
		t.Fatal(err)
	}
	jobID, err := newID()
	if err != nil {
		t.Fatal(err)
	}
	eventID, err := newID()
	if err != nil {
		t.Fatal(err)
	}
	payloadJSON, err := encodeObject(request.Payload, "legacy_job_payload")
	if err != nil {
		t.Fatal(err)
	}
	outboxJSON, err := encodeObject(request.OutboxPayload, "legacy_outbox_payload")
	if err != nil {
		t.Fatal(err)
	}
	outcome := map[string]any{"job_id": jobID, "state": "queued"}
	outcomeJSON, err := encodeObject(outcome, "legacy_job_outcome")
	if err != nil {
		t.Fatal(err)
	}
	tx, err := adapter.db.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_jobs")+" (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::uuid,$2,$3,$4,'queued',$5)",
		jobID, request.TenantID, request.OperationID, payloadJSON, request.AuditEvent.CreatedAt,
	); err != nil {
		_ = tx.Rollback()
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_outbox")+" (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::uuid,$2,$3,$4::uuid,$5,$6)",
		eventID, request.TenantID, request.OperationID, jobID, outboxJSON, request.AuditEvent.CreatedAt,
	); err != nil {
		_ = tx.Rollback()
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_idempotency_records")+" (tenant_id,operation_id,idempotency_key,request_hash,job_id,outcome_json) VALUES ($1,$2,$3,$4,$5::uuid,$6)",
		request.TenantID, request.OperationID, request.IdempotencyKey, requestHash, jobID, outcomeJSON,
	); err != nil {
		_ = tx.Rollback()
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	result, err := adapter.AdmitJob(ctx, request)
	if err != nil || result.Status != "replayed" || result.Outcome["job_id"] != jobID {
		t.Fatalf("legacy job key was not replayed: result=%+v err=%v", result, err)
	}
	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 1 || counts.Outbox != 1 || counts.Idempotency != 1 ||
		counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != 1 {
		t.Fatalf("legacy job migration duplicated or lost state: %+v", counts)
	}
}
