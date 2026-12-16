package storage

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
)

func TestCreateItemIdempotentReplayAndConflicts(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	request:=IdempotentItemCreateRequest{TenantID:"tenant-a",Name:"lamp",IdempotencyKey:"item-key",AuditEvent:AuditEvent{RequestID:"item-create-1",CreatedAt:100}}
	first,_,err:=adapter.CreateItemIdempotent(ctx,request)
	if err!=nil||first==nil{t.Fatalf("first create: item=%+v err=%v",first,err)}
	retry:=request
	retry.AuditEvent.RequestID="item-create-retry"
	replayed,_,err:=adapter.CreateItemIdempotent(ctx,retry)
	if err!=nil||replayed==nil||replayed.ItemID!=first.ItemID{t.Fatalf("idempotent replay: first=%+v replay=%+v err=%v",first,replayed,err)}
	conflict:=request
	conflict.Name="desk"
	conflict.AuditEvent.RequestID="item-create-key-conflict"
	if _,_,err:=adapter.CreateItemIdempotent(ctx,conflict);!errors.Is(err,ErrConflict){t.Fatalf("same key with different payload was accepted: %v",err)}
	nameConflict:=request
	nameConflict.IdempotencyKey="different-key"
	nameConflict.AuditEvent.RequestID="item-create-name-conflict"
	if _,_,err:=adapter.CreateItemIdempotent(ctx,nameConflict);!errors.Is(err,ErrConflict){t.Fatalf("same tenant/name with a new key was accepted: %v",err)}
	var items int
	if err:=adapter.db.QueryRowContext(ctx,"SELECT COUNT(*) FROM "+adapter.table("e002_v01_items")+" WHERE tenant_id=$1",request.TenantID).Scan(&items);err!=nil||items!=1{t.Fatalf("idempotency created duplicate items: count=%d err=%v",items,err)}
	counts,err:=adapter.Recover(ctx)
	if err!=nil||counts.ItemIdempotency!=1{t.Fatalf("item idempotency recovery count: %+v err=%v",counts,err)}
}

func TestCreateItemIdempotentPostCommitRetryReturnsCommittedItem(t *testing.T) {
	injected:=errors.New("response lost after item commit")
	adapter:=openTestAdapter(t,true,withFaultHook(func(stage string)error{if stage=="after_item_create_commit"{return injected};return nil}))
	ctx:=context.Background()
	request:=IdempotentItemCreateRequest{TenantID:"tenant-a",Name:"lamp",IdempotencyKey:"item-post-commit-key",AuditEvent:AuditEvent{RequestID:"item-post-commit-1",CreatedAt:200}}
	if _,_,err:=adapter.CreateItemIdempotent(ctx,request);!errors.Is(err,injected){t.Fatalf("expected post-commit ambiguity, got %v",err)}
	retry:=request
	retry.AuditEvent.RequestID="item-post-commit-retry"
	item,_,err:=adapter.CreateItemIdempotent(ctx,retry)
	if err!=nil||item==nil||item.Name!="lamp"{t.Fatalf("post-commit retry did not recover item: item=%+v err=%v",item,err)}
	var count int
	if err:=adapter.db.QueryRowContext(ctx,"SELECT COUNT(*) FROM "+adapter.table("e002_v01_items")+" WHERE tenant_id=$1",request.TenantID).Scan(&count);err!=nil||count!=1{t.Fatalf("post-commit retry duplicated item: count=%d err=%v",count,err)}
}

func TestCancellationTenantMismatchAndMissingResourceAreAuditedWithoutMutation(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"tenant-mismatch")
	mismatch,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-b",JobID:jobID,IdempotencyKey:"mismatch-key",AuditEvent:AuditEvent{RequestID:"cancel-mismatch",CreatedAt:300}})
	if err!=nil||mismatch.Status!="tenant_mismatch"{t.Fatalf("tenant mismatch result: %+v err=%v",mismatch,err)}
	job,err:=adapter.ReadJob(ctx,jobID)
	if err!=nil||job==nil||job.State!="running"||job.CancellationGeneration!=0{t.Fatalf("tenant mismatch mutated target job: job=%+v err=%v",job,err)}
	missingID,_:=newID()
	missing,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:missingID,IdempotencyKey:"missing-key",AuditEvent:AuditEvent{RequestID:"cancel-missing",CreatedAt:301}})
	if err!=nil||missing.Status!="not_found"{t.Fatalf("missing job result: %+v err=%v",missing,err)}
	invalid,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:"not-a-uuid",IdempotencyKey:"invalid-key",AuditEvent:AuditEvent{RequestID:"cancel-invalid",CreatedAt:302}})
	if err!=nil||invalid.Status!="not_found"{t.Fatalf("invalid job id result: %+v err=%v",invalid,err)}
	counts,err:=adapter.Recover(ctx)
	if err!=nil||counts.StopCommands!=0||counts.CancellationKeys!=0||counts.Audit!=4{t.Fatalf("denied cancellation audit/mutation counts: %+v err=%v",counts,err)}
}

func TestTenantJobReadReturnsCancellationGeneration(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"job-generation-read")
	_,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"read-generation-key",AuditEvent:AuditEvent{RequestID:"read-generation-cancel",CreatedAt:400}})
	if err!=nil{t.Fatal(err)}
	result,err:=adapter.ReadJobForTenant(ctx,"tenant-a",jobID,AuditEvent{RequestID:"read-generation",CreatedAt:401})
	if err!=nil||result.Status!="found"||result.Job==nil||result.Job.CancellationGeneration!=1{t.Fatalf("tenant job read lost cancellation generation: %+v err=%v",result,err)}
}

func TestCreateItemIdempotentUsesSingleReservationOwnerAcrossConnections(t *testing.T) {
	adapter := openTestAdapter(t, true)
	const contenders = 32
	start := make(chan struct{})
	results := make([]*Item, contenders)
	errs := make([]error, contenders)
	var wait sync.WaitGroup
	wait.Add(contenders)
	for index := 0; index < contenders; index++ {
		go func(index int) {
			defer wait.Done()
			<-start
			result, _, err := adapter.CreateItemIdempotent(context.Background(), IdempotentItemCreateRequest{
				TenantID: "tenant-a",
				Name: "concurrent-lamp",
				IdempotencyKey: "concurrent-item-key",
				AuditEvent: AuditEvent{RequestID: fmt.Sprintf("concurrent-item-%02d", index), CreatedAt: 500 + int64(index)},
			})
			results[index], errs[index] = result, err
		}(index)
	}
	close(start)
	wait.Wait()
	var itemID string
	for index := range results {
		if errs[index] != nil {
			t.Fatalf("contender %d failed: %v", index, errs[index])
		}
		if results[index] == nil {
			t.Fatalf("contender %d returned no item", index)
		}
		if itemID == "" {
			itemID = results[index].ItemID
		}
		if results[index].ItemID != itemID {
			t.Fatalf("contender %d observed a different item: got=%s want=%s", index, results[index].ItemID, itemID)
		}
	}
	counts, err := adapter.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if counts.ItemIdempotency != 1 || counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != contenders {
		t.Fatalf("Option A reservation/effect/audit cardinality mismatch: %+v", counts)
	}
}

func TestCreateItemIdempotentMigratesLegacyCommittedKey(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	itemID, err := newID()
	if err != nil {
		t.Fatal(err)
	}
	requestHash, err := canonicalHash(map[string]any{"name": "legacy-lamp"})
	if err != nil {
		t.Fatal(err)
	}
	legacyOutcome, err := encodeObject(map[string]any{"item_id": itemID, "name": "legacy-lamp"}, "legacy_item_outcome")
	if err != nil {
		t.Fatal(err)
	}
	tx, err := adapter.db.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_v01_items")+" (item_id,tenant_id,name,created_at) VALUES ($1::uuid,$2,$3,$4)",
		itemID, "tenant-a", "legacy-lamp", 100,
	); err != nil {
		_ = tx.Rollback()
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_v01_item_idempotency")+" (tenant_id,idempotency_key,request_hash,item_id,outcome_json,created_at) VALUES ($1,$2,$3,$4::uuid,$5,$6)",
		"tenant-a", "legacy-item-key", requestHash, itemID, legacyOutcome, 100,
	); err != nil {
		_ = tx.Rollback()
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	item, _, err := adapter.CreateItemIdempotent(ctx, IdempotentItemCreateRequest{
		TenantID: "tenant-a", Name: "legacy-lamp", IdempotencyKey: "legacy-item-key",
		AuditEvent: AuditEvent{RequestID: "legacy-item-replay", CreatedAt: 200},
	})
	if err != nil || item == nil || item.ItemID != itemID {
		t.Fatalf("legacy key was not replayed: item=%+v err=%v", item, err)
	}
	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 0 || counts.ItemIdempotency != 1 || counts.IdempotencyReservations != 1 || counts.IdempotencyResults != 1 || counts.Audit != 1 {
		t.Fatalf("legacy key migration duplicated or lost state: %+v", counts)
	}
}

func TestCreateItemIdempotentReplaysStoredBusinessConflict(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	_, _, err := adapter.CreateItem(ctx, ItemCreateRequest{
		TenantID: "tenant-a",
		Name: "already-present",
		AuditEvent: AuditEvent{RequestID: "existing-item-create", CreatedAt: 600},
	})
	if err != nil {
		t.Fatal(err)
	}
	request := IdempotentItemCreateRequest{
		TenantID: "tenant-a",
		Name: "already-present",
		IdempotencyKey: "stored-name-conflict",
		AuditEvent: AuditEvent{RequestID: "name-conflict-owner", CreatedAt: 601},
	}
	if _, _, err := adapter.CreateItemIdempotent(ctx, request); !errors.Is(err, ErrConflict) {
		t.Fatalf("expected name conflict, got %v", err)
	}
	request.AuditEvent.RequestID = "name-conflict-replay"
	if _, _, err := adapter.CreateItemIdempotent(ctx, request); !errors.Is(err, ErrConflict) {
		t.Fatalf("stored conflict was not replayed, got %v", err)
	}
	counts, err := adapter.Recover(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts.Jobs != 0 || counts.ItemIdempotency != 0 || counts.IdempotencyReservations != 1 ||
		counts.IdempotencyResults != 1 || counts.Audit != 3 {
		t.Fatalf("stored conflict replay changed business state or missed audit: %+v", counts)
	}
}
