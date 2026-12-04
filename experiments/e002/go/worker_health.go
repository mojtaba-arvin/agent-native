package main

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"time"
)

func (app *application) serveWorkerObservability(w http.ResponseWriter, r *http.Request) bool {
	if r.URL.Path != "/internal/worker/health" && r.URL.Path != "/internal/worker/metrics" {
		return false
	}
	w.Header().Set("Cache-Control", "no-store")
	if r.Method != http.MethodGet {
		w.Header().Set("Allow", http.MethodGet)
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return true
	}
	if app.v01 == nil || app.observability == nil {
		http.Error(w, "worker observability unavailable", http.StatusServiceUnavailable)
		return true
	}
	authorization := r.Header.Values("Authorization")
	if len(authorization) != 1 || !strings.HasPrefix(authorization[0], "Bearer ") {
		http.Error(w, "unauthorized", http.StatusUnauthorized)
		return true
	}
	principal, err := verifyT16Bearer(authorization[0], app.v01.signingKey, time.Now())
	if err != nil || principal.principalID == "" || principal.tenantID == "" {
		http.Error(w, "unauthorized", http.StatusUnauthorized)
		return true
	}
	now := time.Now()
	submitAllowed, _ := authorizeT16(principal, "jobs.submit", "/jobs", now)
	stopAllowed, _ := authorizeT16(principal, "jobs.stop", "/jobs", now)
	if !submitAllowed || !stopAllowed {
		http.Error(w, "forbidden", http.StatusForbidden)
		return true
	}

	probeCtx, cancel := context.WithTimeout(r.Context(), 500*time.Millisecond)
	defer cancel()
	databaseReady := app.v01.store.Ping(probeCtx) == nil
	queueAge := -1.0
	if databaseReady {
		if age, ageErr := app.v01.store.OldestEligibleJobAgeSeconds(probeCtx, principal.tenantID); ageErr == nil {
			queueAge = age
		}
	}
	httpReady := app.v01 != nil && databaseReady
	workerEnabled := app.worker != nil
	workerReady := app.observability.workerReady(workerEnabled, databaseReady, now)
	active := 0
	if app.worker != nil {
		active = app.worker.activeCount()
	}

	if r.URL.Path == "/internal/worker/metrics" {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(app.observability.prometheus(databaseReady, httpReady, workerEnabled, active, queueAge)))
		return true
	}

	lastProgress := app.observability.progressUnix()
	drainOutcome := app.observability.drainOutcome.Load()
	health := map[string]any{
		"process_liveness": true,
		"http_readiness": httpReady,
		"database_readiness": databaseReady,
		"worker_readiness": workerReady,
		"claim_loop_progress": map[string]any{
			"last_progress_unix_seconds": lastProgress,
			"stale": !workerReady,
		},
		"active_executions": active,
		"shutdown": map[string]any{
			"drained": drainOutcome == 1,
			"reclaimable": drainOutcome == 2,
			"unresolved": app.observability.unresolved.Load(),
		},
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_ = json.NewEncoder(w).Encode(health)
	return true
}
