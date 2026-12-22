package storage

import (
	"context"
	"errors"
	"testing"
)

func runningTestJob(t *testing.T, adapter *PostgresAdapter, name string) string {
	t.Helper()
	result, err := adapter.AdmitJob(context.Background(), testAdmission("cancel-admit-"+name, "tenant-a", "jobs.create", "cancel-key-"+name, name))
	if err != nil { t.Fatalf("admit job: %v", err) }
	jobID, _ := result.Outcome["job_id"].(string)
	if jobID == "" { t.Fatal("admission returned no job id") }
	if _, err := adapter.db.ExecContext(context.Background(), "UPDATE "+adapter.table("e002_jobs")+" SET state='running',execution_generation=1 WHERE job_id=$1::uuid", jobID); err != nil {
		t.Fatalf("mark job running: %v", err)
	}
	return jobID
}

func TestCancellationGenerationStopOutboxAndAcknowledgement(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	jobID := runningTestJob(t, adapter, "lifecycle")
	request := CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"cancel-1",AuditEvent:AuditEvent{RequestID:"cancel-request-1",CreatedAt:200}}
	first,err:=adapter.RequestCancellation(ctx,request)
	if err!=nil||first.Status!="requested"||first.CancellationGeneration!=1||first.StopEventID=="" { t.Fatalf("request cancellation: result=%+v err=%v",first,err) }
	replayed,err:=adapter.RequestCancellation(ctx,request)
	if err!=nil||!replayed.Replayed||replayed.StopEventID!=first.StopEventID||replayed.CancellationGeneration!=1 { t.Fatalf("idempotency replay: result=%+v err=%v",replayed,err) }
	secondKey,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"cancel-2",AuditEvent:AuditEvent{RequestID:"cancel-request-2",CreatedAt:201}})
	if err!=nil||secondKey.Status!="already_requested"||secondKey.StopEventID!=first.StopEventID { t.Fatalf("same generation did not reuse stop command: result=%+v err=%v",secondKey,err) }

	claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",10,30_000,202)
	if err!=nil||len(claimed)!=1||claimed[0].LeaseToken!=1||claimed[0].LeaseOwner!="worker-a" { t.Fatalf("claim stop command: commands=%+v err=%v",claimed,err) }
	otherTenant,err:=adapter.ClaimStopCommands(ctx,"tenant-b","worker-b",10,30_000,203)
	if err!=nil||len(otherTenant)!=0 { t.Fatalf("cross-tenant claim: commands=%+v err=%v",otherTenant,err) }
	renewed,err:=adapter.RenewStopCommandLease(ctx,first.StopEventID,"tenant-a","worker-a",1,30_000,204)
	if err!=nil||!renewed { t.Fatalf("renew lease: renewed=%v err=%v",renewed,err) }
	ackID,_:=newID()
	ack:=StopAcknowledgement{AcknowledgementID:ackID,EventID:first.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:1,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:205}
	outcome,err:=adapter.AcknowledgeStop(ctx,ack)
	if err!=nil||outcome["termination_confirmed"]!=true { t.Fatalf("acknowledge stop: outcome=%v err=%v",outcome,err) }
	duplicate,err:=adapter.AcknowledgeStop(ctx,ack)
	if err!=nil||duplicate["termination_confirmed"]!=true { t.Fatalf("duplicate acknowledgement was not idempotent: outcome=%v err=%v",duplicate,err) }
	job,err:=adapter.ReadJob(ctx,jobID)
	if err!=nil||job==nil||job.State!="cancelled"||job.CancellationGeneration!=1 { t.Fatalf("job did not reach acknowledged terminal state: job=%+v err=%v",job,err) }
	counts,err:=adapter.Recover(ctx)
	if err!=nil||counts.StopCommands!=1||counts.StopAcks!=1||counts.CancellationKeys!=2 { t.Fatalf("durable cancellation counts: %+v err=%v",counts,err) }
	var delivered int
	if err:=adapter.db.QueryRowContext(ctx,"SELECT COUNT(*) FROM "+adapter.table("e002_v01_stop_outbox")+" WHERE delivered_at IS NOT NULL").Scan(&delivered);err!=nil||delivered!=1 { t.Fatalf("stop event not acknowledged: delivered=%d err=%v",delivered,err) }
}

func TestStopAcknowledgementRejectsStaleExecutionGeneration(t *testing.T) {
	adapter := openTestAdapter(t, true)
	ctx := context.Background()
	jobID := runningTestJob(t, adapter, "stale-execution-generation")
	request := CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"stale-exec-cancel",AuditEvent:AuditEvent{RequestID:"stale-exec-request",CreatedAt:111}}
	result,err:=adapter.RequestCancellation(ctx,request)
	if err!=nil||result.Status!="requested" { t.Fatalf("request cancellation: result=%+v err=%v",result,err) }
	claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",1,1000,112)
	if err!=nil||len(claimed)!=1 { t.Fatalf("claim stop command: commands=%v err=%v",claimed,err) }
	if _,err:=adapter.db.ExecContext(ctx,"UPDATE "+adapter.table("e002_jobs")+" SET execution_generation=2 WHERE tenant_id=$1 AND job_id=$2::uuid","tenant-a",jobID);err!=nil { t.Fatal(err) }
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:"00000000-0000-4000-8000-000000000091",EventID:result.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:result.CancellationGeneration,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:113})
	if err==nil { t.Fatal("stale execution generation acknowledgement was accepted") }
	var state string
	if err:=adapter.db.QueryRowContext(ctx,"SELECT state FROM "+adapter.table("e002_jobs")+" WHERE tenant_id=$1 AND job_id=$2::uuid","tenant-a",jobID).Scan(&state);err!=nil { t.Fatal(err) }
	if state!="cancellation_requested" { t.Fatalf("stale execution acknowledgement changed target state: %s",state) }
}

func TestCancellationLeaseFencingRejectsExpiredWorker(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"fencing")
	request,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"fence-key",AuditEvent:AuditEvent{RequestID:"fence-request",CreatedAt:100}})
	if err!=nil { t.Fatal(err) }
	first,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-old",1,10,101)
	if err!=nil||len(first)!=1||first[0].LeaseToken!=1 { t.Fatalf("first claim: %+v %v",first,err) }
	second,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-new",1,10,112)
	if err!=nil||len(second)!=1||second[0].LeaseToken!=2 { t.Fatalf("reclaim did not advance fencing token: %+v %v",second,err) }
	ackID,_:=newID()
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-old",LeaseToken:1,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:113})
	if err==nil { t.Fatal("expired worker unexpectedly acknowledged stop") }
	ackID2,_:=newID()
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID2,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-new",LeaseToken:2,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:113})
	if err!=nil { t.Fatalf("current lease holder could not acknowledge: %v",err) }
}

func TestCancellationTransactionRollsBackAtEveryInjectedBoundary(t *testing.T) {
	stages:=[]string{"after_cancellation_state","after_stop_outbox_insert","after_cancellation_idempotency","after_cancellation_audit","before_cancellation_commit"}
	for _,stage:=range stages {
		t.Run(stage,func(t *testing.T){
			injected:=errors.New("injected cancellation transaction failure")
			adapter:=openTestAdapter(t,true,withFaultHook(func(got string)error{if got==stage{return injected};return nil}))
			ctx:=context.Background()
			jobID:=runningTestJob(t,adapter,"rollback-"+stage)
			_,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"rollback-key",AuditEvent:AuditEvent{RequestID:"rollback-"+stage,CreatedAt:300}})
			if !errors.Is(err,injected){t.Fatalf("expected injected failure at %s, got %v",stage,err)}
			job,readErr:=adapter.ReadJob(ctx,jobID)
			if readErr!=nil||job==nil||job.State!="running"||job.CancellationGeneration!=0{t.Fatalf("partial job transition survived rollback: job=%+v err=%v",job,readErr)}
			counts,countErr:=adapter.Recover(ctx)
			if countErr!=nil{t.Fatal(countErr)}
			if counts.StopCommands!=0||counts.CancellationKeys!=0||counts.Audit!=1{t.Fatalf("partial cancellation records survived rollback: %+v",counts)}
		})
	}
}

func TestCancellationAcknowledgementRollsBackAsOneUnit(t *testing.T) {
	stages:=[]string{"after_stop_ack_insert","after_stop_job_transition","after_stop_audit","before_stop_outbox_ack","after_stop_outbox_ack","before_stop_ack_commit"}
	for _,stage:=range stages{
		t.Run(stage,func(t *testing.T){
			injected:=errors.New("injected stop acknowledgement failure")
			adapter:=openTestAdapter(t,true,withFaultHook(func(got string)error{if got==stage{return injected};return nil}))
			ctx:=context.Background()
			jobID:=runningTestJob(t,adapter,"ack-rollback-"+stage)
			request,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"ack-rollback-key",AuditEvent:AuditEvent{RequestID:"ack-rollback-request",CreatedAt:400}})
			if err!=nil{t.Fatal(err)}
			claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",1,30_000,401)
			if err!=nil||len(claimed)!=1{t.Fatalf("claim: %+v %v",claimed,err)}
			ackID,_:=newID()
			_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:402})
			if !errors.Is(err,injected){t.Fatalf("expected injected failure at %s, got %v",stage,err)}
			job,readErr:=adapter.ReadJob(ctx,jobID)
			if readErr!=nil||job==nil||job.State!="cancellation_requested"{t.Fatalf("partial terminal state survived rollback: job=%+v err=%v",job,readErr)}
			counts,countErr:=adapter.Recover(ctx)
			if countErr!=nil{t.Fatal(countErr)}
			if counts.StopAcks!=0||counts.Audit!=2{t.Fatalf("partial acknowledgement records survived rollback: %+v",counts)}
			var delivered int
			if err:=adapter.db.QueryRowContext(ctx,"SELECT COUNT(*) FROM "+adapter.table("e002_v01_stop_outbox")+" WHERE event_id=$1::uuid AND delivered_at IS NOT NULL",request.StopEventID).Scan(&delivered);err!=nil||delivered!=0{t.Fatalf("partial outbox delivery survived rollback: delivered=%d err=%v",delivered,err)}
		})
	}
}

func TestCancellationGenerationOverflowAndConflictingAcknowledgement(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"overflow")
	if _,err:=adapter.db.ExecContext(ctx,"UPDATE "+adapter.table("e002_jobs")+" SET cancellation_generation=$1 WHERE job_id=$2::uuid",int64(^uint64(0)>>1),jobID);err!=nil{t.Fatal(err)}
	if _,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"overflow-key",AuditEvent:AuditEvent{RequestID:"overflow-request",CreatedAt:500}});err==nil{t.Fatal("generation overflow was accepted")}
}

func TestConcurrentStopClaimersCannotOwnSameLiveLease(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"concurrent-claim")
	_,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"concurrent-key",AuditEvent:AuditEvent{RequestID:"concurrent-request",CreatedAt:600}})
	if err!=nil{t.Fatal(err)}
	type claimResult struct{ commands []StopCommand; err error }
	start:=make(chan struct{})
	results:=make(chan claimResult,2)
	for _,worker:=range []string{"worker-a","worker-b"}{
		worker:=worker
		go func(){<-start;commands,err:=adapter.ClaimStopCommands(ctx,"tenant-a",worker,1,30_000,601);results<-claimResult{commands:commands,err:err}}()
	}
	close(start)
	first,second:=<-results,<-results
	if first.err!=nil||second.err!=nil{t.Fatalf("concurrent claim error: first=%v second=%v",first.err,second.err)}
	total:=len(first.commands)+len(second.commands)
	if total!=1{t.Fatalf("one live command was claimed by %d workers: first=%+v second=%+v",total,first.commands,second.commands)}
}

func TestStopAcknowledgementRejectsStaleGenerationAndConflictingReplay(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"stale-generation")
	request,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"stale-key",AuditEvent:AuditEvent{RequestID:"stale-request",CreatedAt:700}})
	if err!=nil{t.Fatal(err)}
	claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",1,30_000,701)
	if err!=nil||len(claimed)!=1{t.Fatalf("claim: %+v %v",claimed,err)}
	if _,err:=adapter.db.ExecContext(ctx,"UPDATE "+adapter.table("e002_jobs")+" SET cancellation_generation=2 WHERE job_id=$1::uuid",jobID);err!=nil{t.Fatal(err)}
	ackID,_:=newID()
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:702})
	if err==nil{t.Fatal("stale cancellation generation was acknowledged")}
	if _,err:=adapter.db.ExecContext(ctx,"UPDATE "+adapter.table("e002_jobs")+" SET cancellation_generation=1 WHERE job_id=$1::uuid",jobID);err!=nil{t.Fatal(err)}
	outcome:=map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"}
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:outcome,Now:703})
	if err!=nil{t.Fatalf("valid acknowledgement: %v",err)}
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"different":true},Now:704})
	if !errors.Is(err,ErrConflict){t.Fatalf("conflicting acknowledgement UUID reuse was not rejected: %v",err)}
}

func TestStopAcknowledgementRequiresExplicitTerminationConfirmation(t *testing.T) {
	adapter:=openTestAdapter(t,true)
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"false-confirmation")
	request,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"false-confirmation-key",AuditEvent:AuditEvent{RequestID:"false-confirmation-request",CreatedAt:800}})
	if err!=nil{t.Fatal(err)}
	claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",1,30_000,801)
	if err!=nil||len(claimed)!=1{t.Fatalf("claim: %+v %v",claimed,err)}
	ackID,_:=newID()
	_,err=adapter.AcknowledgeStop(ctx,StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":false},Now:802})
	if err==nil{t.Fatal("unconfirmed stop was acknowledged")}
	job,err:=adapter.ReadJob(ctx,jobID)
	if err!=nil||job==nil||job.State!="cancellation_requested"{t.Fatalf("unconfirmed stop changed job state: job=%+v err=%v",job,err)}
	counts,err:=adapter.Recover(ctx)
	if err!=nil||counts.StopAcks!=0{t.Fatalf("unconfirmed stop created durable ack: %+v err=%v",counts,err)}
}

func TestCancellationPostCommitAmbiguityReplaysCommittedGeneration(t *testing.T) {
	injected:=errors.New("response lost after durable cancellation commit")
	adapter:=openTestAdapter(t,true,withFaultHook(func(stage string)error{if stage=="after_cancellation_commit"{return injected};return nil}))
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"post-commit-cancel")
	request:=CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"post-commit-key",AuditEvent:AuditEvent{RequestID:"post-commit-request",CreatedAt:900}}
	if _,err:=adapter.RequestCancellation(ctx,request);!errors.Is(err,injected){t.Fatalf("expected ambiguous post-commit error, got %v",err)}
	retry:=request
	retry.AuditEvent.RequestID="post-commit-retry"
	replayed,err:=adapter.RequestCancellation(ctx,retry)
	if err!=nil||!replayed.Replayed||replayed.CancellationGeneration!=1||replayed.StopEventID==""{t.Fatalf("committed request did not replay: %+v %v",replayed,err)}
	var events int
	if err:=adapter.db.QueryRowContext(ctx,"SELECT COUNT(*) FROM "+adapter.table("e002_v01_stop_outbox")+" WHERE tenant_id=$1 AND job_id=$2::uuid",request.TenantID,jobID).Scan(&events);err!=nil||events!=1{t.Fatalf("post-commit retry duplicated stop command: events=%d err=%v",events,err)}
}

func TestAcknowledgementPostCommitAmbiguityReplaysStableUUID(t *testing.T) {
	injected:=errors.New("response lost after durable acknowledgement commit")
	adapter:=openTestAdapter(t,true,withFaultHook(func(stage string)error{if stage=="after_stop_ack_commit"{return injected};return nil}))
	ctx:=context.Background()
	jobID:=runningTestJob(t,adapter,"post-commit-ack")
	request,err:=adapter.RequestCancellation(ctx,CancellationRequest{TenantID:"tenant-a",JobID:jobID,IdempotencyKey:"post-commit-ack-key",AuditEvent:AuditEvent{RequestID:"post-commit-ack-request",CreatedAt:1000}})
	if err!=nil{t.Fatal(err)}
	claimed,err:=adapter.ClaimStopCommands(ctx,"tenant-a","worker-a",1,30_000,1001)
	if err!=nil||len(claimed)!=1{t.Fatalf("claim: %+v %v",claimed,err)}
	ackID,_:=newID()
	ack:=StopAcknowledgement{AcknowledgementID:ackID,EventID:request.StopEventID,TenantID:"tenant-a",JobID:jobID,CancellationGeneration:1,WorkerID:"worker-a",LeaseToken:claimed[0].LeaseToken,Outcome:map[string]any{"termination_confirmed":true,"execution_generation":int64(1),"terminal_state":"cancelled","terminal_reason":"manual_cancellation"},Now:1002}
	if _,err:=adapter.AcknowledgeStop(ctx,ack);!errors.Is(err,injected){t.Fatalf("expected ambiguous post-commit error, got %v",err)}
	outcome,err:=adapter.AcknowledgeStop(ctx,ack)
	if err!=nil||outcome["termination_confirmed"]!=true{t.Fatalf("stable acknowledgement retry failed: outcome=%v err=%v",outcome,err)}
	job,err:=adapter.ReadJob(ctx,jobID)
	if err!=nil||job==nil||job.State!="cancelled"{t.Fatalf("durable terminal state missing: job=%+v err=%v",job,err)}
	counts,err:=adapter.Recover(ctx)
	if err!=nil||counts.StopAcks!=1{t.Fatalf("acknowledgement was duplicated or lost: %+v err=%v",counts,err)}
}
