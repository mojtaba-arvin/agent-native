package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"
)

func TestItemsRebuildPagesResumeAndFenceTenantAndExecutionGeneration(t *testing.T) {
	dsn := os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN")
	if dsn == "" { t.Skip("requires AGENT_NATIVE_E002_POSTGRES_DSN and PostgreSQL 16.4") }
	ctx := context.Background()
	schema := fmt.Sprintf("e002_go_rebuild_%d", time.Now().UnixNano())
	adapter, err := NewPostgresAdapter(ctx, dsn, WithSchema(schema))
	if err != nil { t.Fatalf("open rebuild test adapter: %v", err) }
	t.Cleanup(func() {
		_ = adapter.Close()
		db, openErr := sql.Open("pgx", dsn)
		if openErr == nil {
			_, _ = db.ExecContext(context.Background(), "DROP SCHEMA IF EXISTS "+quoteIdentifier(schema)+" CASCADE")
			_ = db.Close()
		}
	})

	for index := 0; index < 250; index++ {
		itemID, idErr := newID()
		if idErr != nil { t.Fatal(idErr) }
		if _, err := adapter.db.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s(item_id,tenant_id,name,created_at) VALUES($1,$2,$3,$4)", adapter.table("e002_v01_items")), itemID, "tenant-a", fmt.Sprintf("item-%03d", index), int64(100+index)); err != nil {
			t.Fatalf("insert source item %d: %v", index, err)
		}
	}
	foreignID, err := newID()
	if err != nil { t.Fatal(err) }
	if _, err := adapter.db.ExecContext(ctx, fmt.Sprintf("INSERT INTO %s(item_id,tenant_id,name,created_at) VALUES($1,$2,$3,$4)", adapter.table("e002_v01_items")), foreignID, "tenant-b", "foreign-item", int64(999)); err != nil {
		t.Fatal(err)
	}

	payload := map[string]any{"operation":"items.rebuild"}
	admitted, err := adapter.AdmitJob(ctx, AdmissionRequest{
		TenantID:"tenant-a", OperationID:"jobs.submit", IdempotencyKey:"items-rebuild-key",
		Payload:payload,
		OutboxPayload:map[string]any{"topic":"jobs.submit","payload":payload},
		AuditEvent:AuditEvent{RequestID:"items-rebuild-admission",TenantID:"tenant-a",OperationID:"jobs.submit",CreatedAt:100},
	})
	if err != nil { t.Fatalf("admit rebuild: %v", err) }
	jobID, _ := admitted.Outcome["job_id"].(string)
	if jobID == "" { t.Fatalf("admission returned no job ID: %+v", admitted) }
	event, err := adapter.ReadOutboxForJob(ctx, jobID)
	if err != nil || event == nil { t.Fatalf("read rebuild outbox: event=%+v err=%v", event, err) }

	first, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-a", 1, 30_000)
	if err != nil || len(first) != 1 { t.Fatalf("first claim: events=%+v err=%v", first, err) }
	stale, err := adapter.RunItemsRebuildPage(ctx, first[0], "worker-a", first[0].ExecutionGeneration+1)
	if err != nil || stale.Finished || stale.ProcessedItems != 0 { t.Fatalf("stale generation was accepted: result=%+v err=%v", stale, err) }
	page1, err := adapter.RunItemsRebuildPage(ctx, first[0], "worker-a", first[0].ExecutionGeneration)
	if err != nil || page1.Finished || page1.ProcessedItems != 100 { t.Fatalf("first page: result=%+v err=%v", page1, err) }

	if _, err := adapter.db.ExecContext(ctx, fmt.Sprintf("UPDATE %s SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint-1 WHERE event_id=$1", adapter.table("e002_outbox")), event.EventID); err != nil {
		t.Fatalf("expire lease: %v", err)
	}
	reclaimed, err := adapter.ClaimJobEvents(ctx, "tenant-a", "worker-b", 1, 30_000)
	if err != nil || len(reclaimed) != 1 { t.Fatalf("reclaim: events=%+v err=%v", reclaimed, err) }
	if reclaimed[0].LeaseToken <= first[0].LeaseToken || reclaimed[0].ExecutionGeneration <= first[0].ExecutionGeneration {
		t.Fatalf("reclaim did not advance both fences: first=%+v reclaimed=%+v", first[0], reclaimed[0])
	}
	oldWorker, err := adapter.RunItemsRebuildPage(ctx, first[0], "worker-a", first[0].ExecutionGeneration)
	if err != nil || oldWorker.Finished { t.Fatalf("old worker committed after reclaim: result=%+v err=%v", oldWorker, err) }

	for {
		page, err := adapter.RunItemsRebuildPage(ctx, reclaimed[0], "worker-b", reclaimed[0].ExecutionGeneration)
		if err != nil { t.Fatalf("run rebuild page: %v", err) }
		if page.Finished {
			if page.ProcessedItems != 250 || page.Published == nil || !*page.Published {
				t.Fatalf("unexpected terminal page: %+v", page)
			}
			break
		}
		renewed, err := adapter.RenewJobLease(ctx, event.EventID, "tenant-a", "worker-b", reclaimed[0].LeaseToken, reclaimed[0].ExecutionGeneration, 30_000)
		if err != nil || !renewed { t.Fatalf("renew current lease: renewed=%v err=%v", renewed, err) }
	}

	var projection, foreignProjection, activeRevision int64
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT COUNT(*) FROM %s WHERE tenant_id='tenant-a'", adapter.table("e002_v01_item_catalog_projection"))).Scan(&projection); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT COUNT(*) FROM %s WHERE tenant_id='tenant-b'", adapter.table("e002_v01_item_catalog_projection"))).Scan(&foreignProjection); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT active_revision FROM %s WHERE tenant_id='tenant-a'", adapter.table("e002_v01_item_catalog_state"))).Scan(&activeRevision); err != nil { t.Fatal(err) }
	var resultJSON, state string
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT result_json FROM %s WHERE tenant_id='tenant-a' AND job_id=$1", adapter.table("e002_worker_job_results")), jobID).Scan(&resultJSON); err != nil { t.Fatal(err) }
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT state FROM %s WHERE tenant_id='tenant-a' AND job_id=$1", adapter.table("e002_jobs")), jobID).Scan(&state); err != nil { t.Fatal(err) }
	var result map[string]any
	if err := json.Unmarshal([]byte(resultJSON), &result); err != nil { t.Fatal(err) }
	if projection != 250 || foreignProjection != 0 || activeRevision != 1 || state != "completed" ||
		result["processed_items"] != float64(250) || result["published"] != true {
		t.Fatalf("unexpected durable rebuild state: projection=%d foreign=%d active=%d state=%s result=%v", projection, foreignProjection, activeRevision, state, result)
	}
	if err := adapter.db.QueryRowContext(ctx, fmt.Sprintf("SELECT COUNT(*) FROM %s WHERE request_id=$1 AND reason_code='JOB_COMPLETED'", adapter.table("e002_audit")), "worker-"+event.EventID).Scan(&projection); err != nil || projection != 1 {
		t.Fatalf("terminal audit missing: count=%d err=%v", projection, err)
	}
}

func TestExecutionGenerationForCancellationUsesExactDurableGeneration(t *testing.T) {
	dsn := os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN")
	if dsn == "" {
		t.Skip("requires AGENT_NATIVE_E002_POSTGRES_DSN and PostgreSQL 16.4")
	}
	ctx := context.Background()
	schema := fmt.Sprintf("e002_go_cancel_generation_%d", time.Now().UnixNano())
	adapter, err := NewPostgresAdapter(ctx, dsn, WithSchema(schema))
	if err != nil {
		t.Fatalf("open cancellation generation adapter: %v", err)
	}
	t.Cleanup(func() {
		_ = adapter.Close()
		db, openErr := sql.Open("pgx", dsn)
		if openErr == nil {
			_, _ = db.ExecContext(context.Background(), "DROP SCHEMA IF EXISTS "+quoteIdentifier(schema)+" CASCADE")
			_ = db.Close()
		}
	})

	jobID, err := newID()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := adapter.db.ExecContext(ctx, fmt.Sprintf(
		"INSERT INTO %s(job_id,tenant_id,operation_id,payload_json,state,created_at,cancellation_generation,execution_generation) VALUES($1::text::uuid,'tenant-a','jobs.submit','{}','cancellation_requested',1,7,3)",
		adapter.table("e002_jobs"),
	), jobID); err != nil {
		t.Fatalf("insert cancellation fixture: %v", err)
	}

	generation, current, err := adapter.ExecutionGenerationForCancellation(ctx, "tenant-a", jobID, 7)
	if err != nil || !current || generation != 3 {
		t.Fatalf("current cancellation lookup = (%d,%v,%v), want (3,true,nil)", generation, current, err)
	}
	generation, current, err = adapter.ExecutionGenerationForCancellation(ctx, "tenant-a", jobID, 8)
	if err != nil || current || generation != 0 {
		t.Fatalf("stale cancellation lookup = (%d,%v,%v), want (0,false,nil)", generation, current, err)
	}
}

