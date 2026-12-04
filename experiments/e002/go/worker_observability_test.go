package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestWorkerObservabilityEmptyClaimIsProgress(t *testing.T) {
	observability := newWorkerObservability()
	observability.observeClaim("empty")
	if observability.progressUnix() == 0 {
		t.Fatal("successful empty claim did not update progress")
	}
	if !observability.workerReady(true, true, time.Now()) {
		t.Fatal("healthy idle worker should be ready after an empty claim")
	}
}

func TestWorkerObservabilityStalledClaimLoopIsNotReady(t *testing.T) {
	observability := newWorkerObservability()
	observability.lastProgress.Store(time.Now().Add(-10 * time.Second).Unix())
	if observability.workerReady(true, true, time.Now()) {
		t.Fatal("stale claim-loop progress must make worker readiness false")
	}
	if observability.workerReady(false, true, time.Now()) {
		t.Fatal("disabled worker must not be reported ready")
	}
	if observability.workerReady(true, false, time.Now()) {
		t.Fatal("worker must not be ready while database is unavailable")
	}
}

func TestWorkerObservabilityMetricsMatchFixedContractNames(t *testing.T) {
	observability := newWorkerObservability()
	observability.observeClaim("success")
	observability.observeClaim("empty")
	observability.observeLeaseRenewal("success")
	observability.observeLeaseRenewal("lease_lost")
	observability.observeExecution(250*time.Millisecond, true)
	observability.observeExecution(2*time.Second, false)
	observability.cancellationConfirmed.Add(1)
	observability.deferCancellation("cancelled")
	metrics := observability.prometheus(true, true, true, 1, 0.5)

	for _, name := range []string{
		"agent_native_process_liveness",
		"agent_native_http_readiness",
		"agent_native_database_readiness",
		"agent_native_worker_readiness",
		"agent_native_worker_claim_total",
		"agent_native_worker_claim_loop_progress_timestamp_seconds",
		"agent_native_worker_queue_oldest_eligible_age_seconds",
		"agent_native_worker_active_executions",
		"agent_native_worker_lease_renewal_total",
		"agent_native_worker_lease_reclaim_total",
		"agent_native_worker_fencing_rejection_total",
		"agent_native_worker_execution_duration_seconds",
		"agent_native_worker_retry_total",
		"agent_native_worker_cancellation_total",
		"agent_native_worker_drain_duration_seconds",
		"agent_native_worker_unresolved_handles",
	} {
		if !strings.Contains(metrics, name) {
			t.Errorf("metrics output omitted %s", name)
		}
	}
	for _, prohibited := range []string{
		"tenant_id=", "job_id=", "request_id=", "event_id=", "worker_id=", "payload=", "credential=", "raw_error=",
	} {
		if strings.Contains(metrics, prohibited) {
			t.Errorf("metrics output contains prohibited label %q", prohibited)
		}
	}
	if strings.Contains(metrics, `outcome="confirmed"`) {
		t.Fatal("metrics output contains an outcome outside the shared contract")
	}
	if !strings.Contains(metrics, `runtime_candidate="go"`) || !strings.Contains(metrics, `service="agent-native"`) {
		t.Fatal("metrics output is missing fixed service/runtime labels")
	}
}

func TestWorkerObservabilityHealthRequiresWorkerCapability(t *testing.T) {
	handler := newHandler(1, time.Second)
	app := handler.(*application)
	app.v01 = &v01Service{signingKey: []byte("0123456789abcdef0123456789abcdef")}

	missing := httptest.NewRecorder()
	handler.ServeHTTP(missing, httptest.NewRequest(http.MethodGet, "/internal/worker/health", nil))
	if missing.Code != http.StatusUnauthorized {
		t.Fatalf("missing authorization status = %d, want 401", missing.Code)
	}

	insufficient := httptest.NewRequest(http.MethodGet, "/internal/worker/health", nil)
	insufficient.Header.Set("Authorization", v01IntegrationToken(t, app.v01.signingKey, "worker-a", "tenant-a"))
	forbidden := httptest.NewRecorder()
	handler.ServeHTTP(forbidden, insufficient)
	if forbidden.Code != http.StatusForbidden {
		t.Fatalf("insufficient worker capability status = %d, want 403", forbidden.Code)
	}

	duplicate := httptest.NewRequest(http.MethodGet, "/internal/worker/metrics", nil)
	duplicate.Header.Add("Authorization", "Bearer one")
	duplicate.Header.Add("Authorization", "Bearer two")
	duplicateResponse := httptest.NewRecorder()
	handler.ServeHTTP(duplicateResponse, duplicate)
	if duplicateResponse.Code != http.StatusUnauthorized {
		t.Fatalf("duplicate authorization status = %d, want 401", duplicateResponse.Code)
	}
}
