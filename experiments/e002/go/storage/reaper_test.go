package storage

import (
	"context"
	"fmt"
	"testing"
	"time"
)

func createReaperFixture(t *testing.T, adapter *PostgresAdapter, label string) (StopCommand, string, ProcessIdentity) {
	t.Helper()
	ctx := context.Background()
	identity, err := CurrentProcessIdentity()
	if err != nil { t.Fatalf("read current process identity: %v", err) }
	admitted, err := adapter.AdmitJob(ctx, testAdmission("reaper-"+label, "tenant-a", "jobs.submit", "reaper-"+label+"-key", "rebuild"))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	if jobID == "" { t.Fatalf("admission omitted job id: %+v", admitted) }
	claimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 30_000)
	if err != nil || len(claimed) != 1 { t.Fatalf("claim job: count=%d err=%v", len(claimed), err) }
	if claimed[0].ExecutionGeneration != 1 { t.Fatalf("unexpected execution generation: %d", claimed[0].ExecutionGeneration) }

	now := time.Now().UnixMilli()
	tx, err := adapter.db.BeginTx(ctx, nil)
	if err != nil { t.Fatal(err) }
	if _, err := tx.ExecContext(ctx, "UPDATE "+adapter.table("e002_jobs")+" SET state='cancellation_requested',cancellation_generation=1 WHERE tenant_id=$1 AND job_id=$2::uuid AND state='running' AND execution_generation=1", "tenant-a", jobID); err != nil { _ = tx.Rollback(); t.Fatal(err) }
	eventID, err := adapter.enqueueStopCommandTx(ctx, tx, "tenant-a", jobID, 1, 1, "expired", "deadline_expired", now)
	if err != nil { _ = tx.Rollback(); t.Fatal(err) }
	if err := tx.Commit(); err != nil { t.Fatal(err) }
	commands, err := adapter.ClaimStopCommands(ctx, "tenant-a", "worker-reaper", 1, 30_000, now)
	if err != nil || len(commands) != 1 { t.Fatalf("claim stop command: count=%d err=%v", len(commands), err) }
	if commands[0].EventID != eventID { t.Fatalf("claimed wrong stop event: got=%s want=%s", commands[0].EventID,eventID) }
	return commands[0], jobID, identity
}

func TestReaperAtomicallySettlesOnlyAbsentProcessAndReplaysProof(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	command, jobID, identity := createReaperFixture(t, adapter, "absent")
	const impossiblePID = 4194303
	if _, err := adapter.db.ExecContext(ctx, "UPDATE "+adapter.table("e002_jobs")+" SET execution_pid=$1 WHERE tenant_id=$2 AND job_id=$3::uuid", impossiblePID, "tenant-a", jobID); err != nil { t.Fatal(err) }

	now := time.Now().UnixMilli()
	proof, err := adapter.ReapStopCommand(ctx, command, "worker-reaper", now)
	if err != nil { t.Fatalf("reap absent process: %v", err) }
	firstProof, ok := proof["termination_proof"].(map[string]any)
	if !ok || firstProof["observation"] != string(ProcessAbsent) { t.Fatalf("unexpected reaper observation: %+v", proof) }
	if firstProof["original_worker_id"] != "worker-a" || firstProof["reaper_worker_id"] != "worker-reaper" {
		t.Fatalf("reaper proof lost original/reaper worker identity: %+v", firstProof)
	}
	var state string
	if err := adapter.db.QueryRowContext(ctx, "SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&state); err != nil { t.Fatal(err) }
	if state != "expired" { t.Fatalf("reaper did not settle terminal state: %s", state) }
	var proofs, terminals, audits int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_reaper_proofs")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&proofs); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_terminal_outbox")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&terminals); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_stop_acks")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&audits); err != nil { t.Fatal(err) }
	if proofs != 1 || terminals != 1 || audits != 1 { t.Fatalf("expected exactly one proof/terminal/ack: %d/%d/%d",proofs,terminals,audits) }
	replayed, err := adapter.ReapStopCommand(ctx, command, "worker-reaper", now+1)
	if err != nil { t.Fatalf("replay existing reaper proof: %v", err) }
	replayedProof, ok := replayed["termination_proof"].(map[string]any)
	if !ok || replayedProof["proof_id"] != firstProof["proof_id"] {
		t.Fatalf("replay returned different proof: first=%v second=%v", firstProof["proof_id"], replayed)
	}
	if identity.HostID == "" { t.Fatal(fmt.Errorf("fixture identity unexpectedly empty")) }
	var stillOpen int64
	if err := adapter.db.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+adapter.table("e002_v01_stop_outbox")+" WHERE event_id=$1::uuid AND delivered_at IS NULL", command.EventID).Scan(&stillOpen); err != nil { t.Fatal(err) }
	if stillOpen != 0 { t.Fatal("reaper did not acknowledge stop outbox event") }
}

func TestReaperNeverAcknowledgesLiveProcessOrForeignIdentity(t *testing.T) {
	adapter := openTestAdapter(t, true)
	defer adapter.Close()
	ctx := context.Background()
	command, jobID, identity := createReaperFixture(t, adapter, "live")
	if _, err := adapter.ReapStopCommand(ctx, command, "worker-reaper", time.Now().UnixMilli()); err == nil {
		t.Fatal("reaper acknowledged a still-live process")
	}
	var state string
	if err := adapter.db.QueryRowContext(ctx, "SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid", "tenant-a", jobID).Scan(&state); err != nil { t.Fatal(err) }
	if state != "cancellation_requested" { t.Fatalf("live process was terminalized: %s", state) }
	foreign := identity
	foreign.HostID = "different-host"
	if _, err := InspectProcessIncarnation("/proc", identity, foreign); err == nil {
		t.Fatal("reaper accepted a foreign host identity")
	}
}
