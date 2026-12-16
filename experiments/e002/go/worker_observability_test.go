package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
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

func TestWorkerObservabilityProgressIsClaimLoopOnly(t *testing.T) {
	observability := newWorkerObservability()
	observability.observeLeaseRenewal("success")
	observability.observeExecution(100*time.Millisecond, true)
	if observability.progressUnix() != 0 {
		t.Fatal("lease renewal or execution completion must not mask a stalled claim loop")
	}
	observability.observeClaim("failure")
	if observability.progressUnix() != 0 {
		t.Fatal("failed claim must not refresh claim-loop progress")
	}
	observability.observeClaim("empty")
	if observability.progressUnix() == 0 {
		t.Fatal("successful empty claim must refresh claim-loop progress")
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

func TestWorkerObservabilityUnknownCancellationReasonIsNotMisclassified(t *testing.T) {
	observability := newWorkerObservability()
	observability.deferCancellation("unexpected_internal")
	metrics := observability.prometheus(true, true, true, 0, 0)
	if !strings.Contains(metrics, `outcome="deferred",reason_class="unknown"} 1`) {
		t.Fatal("unknown cancellation reason must remain explicitly unclassified")
	}
	if !strings.Contains(metrics, `outcome="deferred",reason_class="cancelled"} 0`) {
		t.Fatal("unknown cancellation reason must not be misclassified as cancelled")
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
	if !strings.Contains(metrics, `outcome="success"`) || !strings.Contains(metrics, `outcome="deferred"`) {
		t.Fatal("cancellation outcomes do not match the shared contract")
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
	if missing.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("health errors must not be cached")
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

func workerObservabilityIntegrationToken(t *testing.T, key []byte) string {
	t.Helper()
	now := time.Now().Unix()
	grants := "jobs.submit~/jobs~-~0,jobs.stop~/jobs~-~0"
	payload := fmt.Sprintf(
		"AN-CAP-V1|agent-native|agent-native-api|%d|%d|worker-a|tenant-a|%s",
		now-1, now+600, grants,
	)
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(payload))
	return payload + "." + hex.EncodeToString(mac.Sum(nil))
}

func TestWorkerObservabilityPostgresHealthSeparatesHttpAndWorkerReadiness(t *testing.T) {
	encodedKey := os.Getenv("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX")
	if os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN") == "" || encodedKey == "" {
		t.Skip("worker observability integration requires the explicit E-002 PostgreSQL DSN and test identity key")
	}
	key, err := hex.DecodeString(encodedKey)
	if err != nil {
		t.Fatal(err)
	}
	service, err := newV01ServiceFromEnv()
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = service.store.Close() }()

	handler := newHandler(1, time.Second)
	app := handler.(*application)
	app.v01 = service
	token := workerObservabilityIntegrationToken(t, key)

	disabled := v01HTTPRequest(handler, http.MethodGet, "/internal/worker/health", "", "Bearer "+token, "")
	if disabled.Code != http.StatusOK {
		t.Fatalf("disabled-worker health status=%d body=%s", disabled.Code, disabled.Body.String())
	}
	var disabledHealth map[string]any
	if err := json.Unmarshal(disabled.Body.Bytes(), &disabledHealth); err != nil {
		t.Fatal(err)
	}
	if disabledHealth["http_readiness"] != true || disabledHealth["database_readiness"] != true {
		t.Fatalf("disabled worker incorrectly degraded durable HTTP readiness: %#v", disabledHealth)
	}
	if disabledHealth["worker_readiness"] != false {
		t.Fatalf("disabled worker must not be reported ready: %#v", disabledHealth)
	}

	supervisor, err := newGoJobExecutionSupervisor(service.store, key, token)
	if err != nil {
		t.Fatal(err)
	}
	supervisor.observability = app.observability
	app.worker = supervisor
	app.observability.observeClaim("empty")

	ready := v01HTTPRequest(handler, http.MethodGet, "/internal/worker/health", "", "Bearer "+token, "")
	if ready.Code != http.StatusOK {
		t.Fatalf("ready-worker health status=%d body=%s", ready.Code, ready.Body.String())
	}
	var readyHealth map[string]any
	if err := json.Unmarshal(ready.Body.Bytes(), &readyHealth); err != nil {
		t.Fatal(err)
	}
	if readyHealth["worker_readiness"] != true {
		t.Fatalf("successful empty claim must make an idle worker ready: %#v", readyHealth)
	}

	metrics := v01HTTPRequest(handler, http.MethodGet, "/internal/worker/metrics", "", "Bearer "+token, "")
	if metrics.Code != http.StatusOK {
		t.Fatalf("metrics status=%d body=%s", metrics.Code, metrics.Body.String())
	}
	if metrics.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("metrics responses must not be cached")
	}
	if !strings.Contains(metrics.Body.String(), "agent_native_worker_queue_oldest_eligible_age_seconds") {
		t.Fatal("metrics endpoint omitted the tenant-scoped queue age gauge")
	}
	if strings.Contains(metrics.Body.String(), "tenant-a") || strings.Contains(metrics.Body.String(), "worker-a") {
		t.Fatal("metrics endpoint exposed tenant or worker identity")
	}
}
