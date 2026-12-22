package main

import (
	"context"
	"fmt"
	"sync"
	"time"

	"agent-native-e002-go/storage"
)

const (
	goWorkerClaimLimit = 4
	goWorkerMaxActive  = 16
	goWorkerLease      = int64(30_000)
	goWorkerPoll       = 500 * time.Millisecond
)

type runningGoExecution struct {
	cancel       chan struct{}
	done         chan struct{}
	cancelOnce   sync.Once
	store        *storage.PostgresAdapter
	tenantID     string
	jobID        string
	workerID     string
	executionGen int64
}

func (execution *runningGoExecution) requestStop(ctx context.Context, cancellationGeneration int64) bool {
	current, err := execution.store.CurrentCancellationGeneration(
		ctx, execution.tenantID, execution.jobID, cancellationGeneration, execution.executionGen,
	)
	if err != nil || !current {
		return false
	}
	execution.cancelOnce.Do(func() { close(execution.cancel) })
	return true
}

type goJobExecutionSupervisor struct {
	store        *storage.PostgresAdapter
	signingKey   []byte
	bearerToken  string
	pollInterval time.Duration
	observability *workerObservability
	mu           sync.Mutex
	active       map[string]*runningGoExecution
	wg           sync.WaitGroup
}

func newGoJobExecutionSupervisor(store *storage.PostgresAdapter, signingKey []byte, bearerToken string) (*goJobExecutionSupervisor, error) {
	if store == nil || len(signingKey) < 32 || bearerToken == "" {
		return nil, fmt.Errorf("worker_configuration_invalid")
	}
	principal, err := verifyT16Bearer("Bearer "+bearerToken, signingKey, time.Now())
	if err != nil {
		return nil, fmt.Errorf("worker_authentication_failed")
	}
	if allowed, _ := authorizeT16(principal, "jobs.submit", "/jobs", time.Now()); !allowed {
		return nil, fmt.Errorf("worker_jobs_submit_capability_required")
	}
	if allowed, _ := authorizeT16(principal, "jobs.stop", "/jobs", time.Now()); !allowed {
		return nil, fmt.Errorf("worker_jobs_stop_capability_required")
	}
	return &goJobExecutionSupervisor{
		store: store, signingKey: append([]byte(nil), signingKey...),
		bearerToken: bearerToken, pollInterval: goWorkerPoll,
		observability: newWorkerObservability(), active: make(map[string]*runningGoExecution),
	}, nil
}

func executionKey(tenantID, jobID string, executionGeneration int64) string {
	return fmt.Sprintf("%s\x00%s\x00%d", tenantID, jobID, executionGeneration)
}

func (supervisor *goJobExecutionSupervisor) register(execution *runningGoExecution) bool {
	if execution == nil || execution.executionGen < 1 {
		return false
	}
	key := executionKey(execution.tenantID, execution.jobID, execution.executionGen)
	supervisor.mu.Lock()
	defer supervisor.mu.Unlock()
	if _, exists := supervisor.active[key]; exists {
		return false
	}
	supervisor.active[key] = execution
	return true
}

func (supervisor *goJobExecutionSupervisor) unregister(execution *runningGoExecution) {
	if execution == nil {
		return
	}
	key := executionKey(execution.tenantID, execution.jobID, execution.executionGen)
	supervisor.mu.Lock()
	defer supervisor.mu.Unlock()
	if supervisor.active[key] == execution {
		delete(supervisor.active, key)
	}
}

func (supervisor *goJobExecutionSupervisor) resolve(tenantID, jobID string, executionGeneration int64) *runningGoExecution {
	supervisor.mu.Lock()
	defer supervisor.mu.Unlock()
	return supervisor.active[executionKey(tenantID, jobID, executionGeneration)]
}

func (supervisor *goJobExecutionSupervisor) activeCount() int {
	supervisor.mu.Lock()
	defer supervisor.mu.Unlock()
	return len(supervisor.active)
}

func (supervisor *goJobExecutionSupervisor) run(ctx context.Context) error {
	if supervisor.observability == nil {
		supervisor.observability = newWorkerObservability()
	}
	principal, err := verifyT16Bearer("Bearer "+supervisor.bearerToken, supervisor.signingKey, time.Now())
	if err != nil {
		return fmt.Errorf("worker_authentication_failed")
	}
	workerID, tenantID := principal.principalID, principal.tenantID
	if workerID == "" || tenantID == "" {
		return fmt.Errorf("worker_identity_missing")
	}
	pollInterval := supervisor.pollInterval
	if pollInterval <= 0 {
		pollInterval = goWorkerPoll
	}
	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()

	for {
		if err := supervisor.processStopCommands(ctx, tenantID, workerID); err != nil && ctx.Err() == nil {
			// Never log tenant IDs, job IDs, tokens, payloads, or raw database errors.
			logWorkerFailure("stop_command_poll")
		}
		available := goWorkerMaxActive - supervisor.activeCount()
		if available > 0 {
			claimLimit := goWorkerClaimLimit
			if available < claimLimit { claimLimit = available }
			claimed, claimErr := supervisor.store.ClaimJobEvents(ctx, tenantID, workerID, claimLimit, goWorkerLease)
			if claimErr != nil {
				supervisor.observability.observeClaim("failure")
				if ctx.Err() == nil {
					logWorkerFailure("job_claim")
				}
			} else if len(claimed) == 0 {
				supervisor.observability.observeClaim("empty")
			} else {
				supervisor.observability.observeClaim("success")
				for _, event := range claimed {
					if event.LeaseToken > 1 {
						supervisor.observability.leaseReclaims.Add(1)
					}
					supervisor.startClaimedJob(ctx, tenantID, workerID, event)
				}
			}
		}
		select {
		case <-ctx.Done():
			supervisor.observability.beginDrain()
			joined := make(chan struct{})
			go func() {
				supervisor.wg.Wait()
				close(joined)
			}()
			select {
			case <-joined:
			case <-time.After(3 * time.Second):
			}
			// A cancellation may have committed just before shutdown. Active
			// handles remain registered until this final authenticated ack pass.
			drainCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			_ = supervisor.processStopCommands(drainCtx, tenantID, workerID)
			cancel()
			supervisor.observability.finishDrain(supervisor.activeCount())
			return nil
		case <-ticker.C:
		}
	}
}

func logWorkerFailure(stage string) { 
	// Stable stage-only diagnostic; raw errors may contain DSNs or tenant data.
	fmt.Printf("v0.1 Go worker operation failed: %s\n", stage)
}

func (supervisor *goJobExecutionSupervisor) startClaimedJob(ctx context.Context, tenantID, workerID string, event storage.OutboxEvent) {
	execution := &runningGoExecution{
		cancel: make(chan struct{}), done: make(chan struct{}), store: supervisor.store,
		tenantID: tenantID, jobID: event.JobID, workerID: workerID,
		executionGen: event.ExecutionGeneration,
	}
	if !supervisor.register(execution) {
		return
	}
	supervisor.wg.Add(1)
	startedAt := time.Now()
	go func() {
		defer supervisor.wg.Done()
		defer close(execution.done)
		for {
			select {
			case <-ctx.Done():
				// Keep the joined handle available for the final stop-command
				// acknowledgement pass during bounded service shutdown.
				return
			case <-execution.cancel:
				// The stop consumer owns unregistering after durable ack.
				return
			default:
			}
			page, err := supervisor.store.RunItemsRebuildPage(ctx, event, workerID, event.ExecutionGeneration)
			if err != nil {
				supervisor.observability.observeExecution(time.Since(startedAt), false)
				logWorkerFailure("items_rebuild_page")
				supervisor.unregisterIfNoPendingCancellation(execution)
				return
			}
			pauseGoSupervisorAfterPageForProcessCrashTest()
			supervisor.observability.markProgress()
			if page.Finished {
				// Successful terminal completion has no stop acknowledgement;
				// release this exact generation immediately.
				supervisor.observability.observeExecution(time.Since(startedAt), true)
				supervisor.unregister(execution)
				return
			}
			// Cancellation changes the durable job state before the stop consumer
			// necessarily signals this goroutine. Do not treat that expected fence
			// transition as a lease-renewal failure or emit a misleading error.
			_, pendingCancellation, cancellationErr := supervisor.store.PendingCancellationGeneration(
				ctx, tenantID, event.JobID, event.ExecutionGeneration,
			)
			if cancellationErr != nil {
				logWorkerFailure("cancellation_probe")
				supervisor.unregisterIfNoPendingCancellation(execution)
				return
			}
			if pendingCancellation {
				return
			}
			renewed, err := supervisor.store.RenewJobLease(
				ctx, event.EventID, tenantID, workerID, event.LeaseToken, event.ExecutionGeneration, goWorkerLease,
			)
			if err != nil {
				supervisor.observability.observeLeaseRenewal("database")
				supervisor.observability.retryDatabase.Add(1)
				logWorkerFailure("job_lease_renewal")
				supervisor.unregisterIfNoPendingCancellation(execution)
				return
			}
			if !renewed {
				supervisor.observability.observeLeaseRenewal("lease_lost")
				logWorkerFailure("job_lease_renewal")
				supervisor.unregisterIfNoPendingCancellation(execution)
				return
			}
			supervisor.observability.observeLeaseRenewal("success")
		}
	}()
}

func (supervisor *goJobExecutionSupervisor) unregisterIfNoPendingCancellation(execution *runningGoExecution) {
	probeCtx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	_, pending, err := supervisor.store.PendingCancellationGeneration(
		probeCtx, execution.tenantID, execution.jobID, execution.executionGen,
	)
	if err == nil && !pending {
		supervisor.unregister(execution)
	}
}

func (supervisor *goJobExecutionSupervisor) processStopCommands(ctx context.Context, tenantID, workerID string) error {
	now := time.Now().UnixMilli()
	commands, err := supervisor.store.ClaimStopCommands(ctx, tenantID, workerID, 16, goWorkerLease, now)
	if err != nil { return err }
	for _, command := range commands {
		terminalState, stateOK := command.Payload["terminal_state"].(string)
		terminalReason, reasonOK := command.Payload["terminal_reason"].(string)
		validIntent := stateOK && reasonOK && ((terminalState == "cancelled" && terminalReason == "manual_cancellation") || (terminalState == "expired" && terminalReason == "deadline_expired") || (terminalState == "failed" && terminalReason == "retry_exhausted"))
		if !validIntent {
			supervisor.observability.deferCancellation("unknown")
			logWorkerFailure("stop_terminal_intent_invalid")
			continue
		}
		executionGeneration, current, generationErr := supervisor.store.ExecutionGenerationForCancellation(
			ctx, command.TenantID, command.JobID, command.CancellationGeneration,
		)
		if generationErr != nil {
			supervisor.observability.deferCancellation("database")
			logWorkerFailure("stop_execution_generation_lookup")
			continue
		}
		if !current {
			supervisor.observability.deferCancellation("cancelled")
			continue
		}
		commandExecutionGeneration, ok := command.Payload["execution_generation"].(float64)
		if !ok || commandExecutionGeneration < 1 || int64(commandExecutionGeneration) != executionGeneration {
			supervisor.observability.deferCancellation("stale_execution_generation")
			continue
		}
		execution := supervisor.resolve(command.TenantID, command.JobID, executionGeneration)
		if execution == nil {
			identity, found, identityErr := supervisor.store.ExecutionProcessIdentityForCancellation(ctx, command.TenantID, command.JobID, command.CancellationGeneration, executionGeneration)
			if identityErr != nil || !found {
				supervisor.observability.deferCancellation("lease_lost")
				continue
			}
			observer, observerErr := storage.CurrentExecutionProcessIdentity()
			if observerErr != nil {
				supervisor.observability.deferCancellation("database")
				continue
			}
			proof, proved, proofErr := identity.ProveTermination(command.TenantID, command.JobID, executionGeneration, observer, time.Now().UnixMilli())
			if proofErr != nil || !proved {
				supervisor.observability.deferCancellation("lease_lost")
				continue
			}
			ackID, idErr := newV01RequestID()
			if idErr != nil { continue }
			_, ackErr := supervisor.store.AcknowledgeStop(ctx, storage.StopAcknowledgement{
				AcknowledgementID: ackID, EventID: command.EventID, TenantID: tenantID,
				JobID: command.JobID, CancellationGeneration: command.CancellationGeneration,
				WorkerID: workerID, LeaseToken: command.LeaseToken,
				Outcome: map[string]any{"status":terminalState,"terminal_state":terminalState,"terminal_reason":terminalReason,"execution_generation":executionGeneration,"termination_confirmed":true,"termination_proof":proof},
				Now: time.Now().UnixMilli(),
			})
			if ackErr != nil {
				supervisor.observability.deferCancellation("database")
				logWorkerFailure("reaper_stop_acknowledgement")
			} else {
				supervisor.observability.cancellationConfirmed.Add(1)
			}
			continue
		}
		if !execution.requestStop(ctx, command.CancellationGeneration) {
			supervisor.observability.deferCancellation("lease_lost")
			continue
		}
		renewTicker := time.NewTicker(time.Duration(goWorkerLease/3) * time.Millisecond)
		terminated := false
		leaseValid := true
		for !terminated && leaseValid {
			select {
			case <-ctx.Done():
				leaseValid = false
			case <-execution.done:
				terminated = true
			case <-renewTicker.C:
				renewed, renewErr := supervisor.store.RenewStopCommandLease(
					ctx, command.EventID, tenantID, workerID, command.LeaseToken, goWorkerLease, time.Now().UnixMilli(),
				)
				leaseValid = renewErr == nil && renewed
			}
		}
		renewTicker.Stop()
		if !terminated {
			supervisor.observability.deferCancellation("timeout")
			continue
		}
		if !leaseValid {
			supervisor.observability.deferCancellation("lease_lost")
			continue
		}
		if ctx.Err() != nil {
			supervisor.observability.deferCancellation("timeout")
			continue
		}
		ackID, idErr := newV01RequestID()
		if idErr != nil { continue }
		_, ackErr := supervisor.store.AcknowledgeStop(ctx, storage.StopAcknowledgement{
			AcknowledgementID: ackID, EventID: command.EventID, TenantID: tenantID,
			JobID: command.JobID, CancellationGeneration: command.CancellationGeneration,
			WorkerID: workerID, LeaseToken: command.LeaseToken,
			Outcome: map[string]any{"status":terminalState,"terminal_state":terminalState,"terminal_reason":terminalReason,"execution_generation":execution.executionGen,"termination_confirmed":true},
			Now: time.Now().UnixMilli(),
		})
		if ackErr != nil {
			supervisor.observability.deferCancellation("database")
			logWorkerFailure("stop_acknowledgement")
		} else {
			supervisor.observability.cancellationConfirmed.Add(1)
			supervisor.unregister(execution)
		}
	}
	return nil
}
