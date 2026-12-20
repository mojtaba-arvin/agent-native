package storage

import (
	"context"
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
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 16, 30_000)
	if err != nil || len(claimed) != 16 {
		t.Fatalf("fill global running capacity: claimed=%d err=%v", len(claimed), err)
	}
	queued, err := adapter.AdmitJob(ctx, testAdmission("global-running-queued", "tenant-b", "jobs.submit", "global-running-queued-key", "rebuild"))
	if err != nil || queued.Status != "created" {
		t.Fatalf("admit cross-tenant queued fixture: result=%+v err=%v", queued, err)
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
}
