package main

import (
	"fmt"
	"strings"
	"sync/atomic"
	"time"
)

const workerProgressStaleAfter = 5 * time.Second

type durationHistogram struct {
	buckets [5]atomic.Uint64
	sumNanos atomic.Uint64
	count atomic.Uint64
}

var durationBucketSeconds = [...]float64{0.1, 0.5, 1, 5, 30}

func (h *durationHistogram) observe(value time.Duration) {
	if value < 0 {
		value = 0
	}
	seconds := value.Seconds()
	for index, bound := range durationBucketSeconds {
		if seconds <= bound {
			h.buckets[index].Add(1)
			break
		}
	}
	h.sumNanos.Add(uint64(value))
	h.count.Add(1)
}

type workerObservability struct {
	lastProgress atomic.Int64
	claimSuccess atomic.Uint64
	claimEmpty atomic.Uint64
	claimFailure atomic.Uint64
	leaseRenewSuccess atomic.Uint64
	leaseRenewDatabaseFailure atomic.Uint64
	leaseRenewLost atomic.Uint64
	leaseReclaims atomic.Uint64
	fencingRejections atomic.Uint64
	executionSuccess durationHistogram
	executionFailure durationHistogram
	retryDatabase atomic.Uint64
	retryExecutor atomic.Uint64
	cancellationConfirmed atomic.Uint64
	cancellationDeferredCancelled atomic.Uint64
	cancellationDeferredLeaseLost atomic.Uint64
	cancellationDeferredTimeout atomic.Uint64
	cancellationDeferredDatabase atomic.Uint64
	cancellationDeferredUnknown atomic.Uint64
	drainStarted atomic.Int64
	drainDuration durationHistogram
	drainOutcome atomic.Int64
	unresolved atomic.Int64
}

func newWorkerObservability() *workerObservability {
	return &workerObservability{}
}

func (o *workerObservability) markProgress() {
	o.lastProgress.Store(time.Now().Unix())
}

func (o *workerObservability) deferCancellation(reason string) {
	switch reason {
	case "lease_lost":
		o.cancellationDeferredLeaseLost.Add(1)
	case "timeout":
		o.cancellationDeferredTimeout.Add(1)
	case "database":
		o.cancellationDeferredDatabase.Add(1)
	case "cancelled":
		o.cancellationDeferredCancelled.Add(1)
	default:
		o.cancellationDeferredUnknown.Add(1)
	}
}

func (o *workerObservability) observeClaim(outcome string) {
	switch outcome {
	case "success":
		o.markProgress()
		o.claimSuccess.Add(1)
	case "empty":
		o.markProgress()
		o.claimEmpty.Add(1)
	default:
		o.claimFailure.Add(1)
	}
}

func (o *workerObservability) observeLeaseRenewal(outcome string) {
	switch outcome {
	case "success":
		o.leaseRenewSuccess.Add(1)
	case "database":
		o.leaseRenewDatabaseFailure.Add(1)
	default:
		o.leaseRenewLost.Add(1)
		o.fencingRejections.Add(1)
	}
}

func (o *workerObservability) observeExecution(duration time.Duration, success bool) {
	if success {
		o.executionSuccess.observe(duration)
		return
	}
	o.executionFailure.observe(duration)
	o.retryExecutor.Add(1)
}

func (o *workerObservability) beginDrain() {
	o.drainStarted.CompareAndSwap(0, time.Now().UnixNano())
}

func (o *workerObservability) finishDrain(unresolved int) {
	started := o.drainStarted.Load()
	if started != 0 {
		o.drainDuration.observe(time.Since(time.Unix(0, started)))
	}
	o.unresolved.Store(int64(unresolved))
	if unresolved == 0 {
		o.drainOutcome.Store(1)
	} else {
		o.drainOutcome.Store(2)
	}
}

func (o *workerObservability) progressUnix() int64 {
	return o.lastProgress.Load()
}

func (o *workerObservability) workerReady(enabled, databaseReady bool, now time.Time) bool {
	last := o.lastProgress.Load()
	return enabled && databaseReady && last > 0 && now.Sub(time.Unix(last, 0)) <= workerProgressStaleAfter
}

func metricBool(value bool) int {
	if value {
		return 1
	}
	return 0
}

func (o *workerObservability) prometheus(databaseReady, httpReady, workerEnabled bool, active int, queueAge float64) string {
	now := time.Now()
	workerReady := o.workerReady(workerEnabled, databaseReady, now)
	var out strings.Builder
	fixed := `service="agent-native",runtime_candidate="go"`
	writeGauge := func(name, help, labels string, value any) {
		fmt.Fprintf(&out, "# HELP %s %s\n# TYPE %s gauge\n%s{%s} %v\n", name, help, name, name, labels, value)
	}
	writeCounter := func(name, help, labels string, value uint64) {
		fmt.Fprintf(&out, "# HELP %s %s\n# TYPE %s counter\n%s{%s} %d\n", name, help, name, name, labels, value)
	}
	writeGauge("agent_native_process_liveness", "Process event loop liveness.", fixed, 1)
	writeGauge("agent_native_http_readiness", "Durable HTTP admission readiness.", fixed, metricBool(httpReady))
	writeGauge("agent_native_database_readiness", "PostgreSQL readiness.", fixed, metricBool(databaseReady))
	writeGauge("agent_native_worker_readiness", "Worker readiness based on enabled state, database health, and recent claim-loop progress.", fixed, metricBool(workerReady))
	writeCounter("agent_native_worker_claim_total", "Worker claim-loop outcomes.", fixed+`,outcome="success",reason_class="none"`, o.claimSuccess.Load())
	fmt.Fprintf(&out, "agent_native_worker_claim_total{%s,outcome=\"empty\",reason_class=\"none\"} %d\n", fixed, o.claimEmpty.Load())
	fmt.Fprintf(&out, "agent_native_worker_claim_total{%s,outcome=\"failure\",reason_class=\"database\"} %d\n", fixed, o.claimFailure.Load())
	lastProgress := o.lastProgress.Load()
	writeGauge("agent_native_worker_claim_loop_progress_timestamp_seconds", "Unix timestamp of the last successful or empty claim-loop iteration.", fixed, lastProgress)
	writeGauge("agent_native_worker_queue_oldest_eligible_age_seconds", "Age of the oldest eligible tenant-scoped jobs.submit event; -1 means the probe was unavailable.", fixed+`,operation_class="items.rebuild"`, queueAge)
	writeGauge("agent_native_worker_active_executions", "Currently registered live executions.", fixed+`,operation_class="items.rebuild"`, active)
	writeCounter("agent_native_worker_lease_renewal_total", "Lease renewal outcomes.", fixed+`,outcome="success",reason_class="none"`, o.leaseRenewSuccess.Load())
	fmt.Fprintf(&out, "agent_native_worker_lease_renewal_total{%s,outcome=\"failure\",reason_class=\"database\"} %d\n", fixed, o.leaseRenewDatabaseFailure.Load())
	fmt.Fprintf(&out, "agent_native_worker_lease_renewal_total{%s,outcome=\"failure\",reason_class=\"lease_lost\"} %d\n", fixed, o.leaseRenewLost.Load())
	writeCounter("agent_native_worker_lease_reclaim_total", "Jobs claimed after a previous lease token.", fixed+`,operation_class="items.rebuild"`, o.leaseReclaims.Load())
	writeCounter("agent_native_worker_fencing_rejection_total", "Lease renewal rejected because ownership or fencing no longer matched.", fixed+`,operation_class="items.rebuild"`, o.fencingRejections.Load())
	writeHistogram := func(name, labels string, histogram *durationHistogram) {
		var cumulative uint64
		for index, bound := range durationBucketSeconds {
			cumulative += histogram.buckets[index].Load()
			fmt.Fprintf(&out, "%s{%s,le=\"%.1f\"} %d\n", name+"_bucket", labels, bound, cumulative)
		}
		fmt.Fprintf(&out, "%s{%s,le=\"+Inf\"} %d\n", name+"_bucket", labels, histogram.count.Load())
		fmt.Fprintf(&out, "%s_sum{%s} %.9f\n%s_count{%s} %d\n", name, labels, float64(histogram.sumNanos.Load())/1e9, name, labels, histogram.count.Load())
	}
	fmt.Fprintf(&out, "# HELP agent_native_worker_execution_duration_seconds Duration of completed and failed items.rebuild executions.\n# TYPE agent_native_worker_execution_duration_seconds histogram\n")
	writeHistogram("agent_native_worker_execution_duration_seconds", fixed+`,operation_class="items.rebuild",outcome="success"`, &o.executionSuccess)
	writeHistogram("agent_native_worker_execution_duration_seconds", fixed+`,operation_class="items.rebuild",outcome="failure"`, &o.executionFailure)
	writeCounter("agent_native_worker_retry_total", "Execution retry outcomes.", fixed+`,operation_class="items.rebuild",reason_class="database"`, o.retryDatabase.Load())
	fmt.Fprintf(&out, "agent_native_worker_retry_total{%s,operation_class=\"items.rebuild\",reason_class=\"executor\"} %d\n", fixed, o.retryExecutor.Load())
	writeCounter("agent_native_worker_cancellation_total", "Cancellation outcomes.", fixed+`,outcome="success",reason_class="cancelled"`, o.cancellationConfirmed.Load())
	fmt.Fprintf(&out, "agent_native_worker_cancellation_total{%s,outcome=\"deferred\",reason_class=\"cancelled\"} %d\n", fixed, o.cancellationDeferredCancelled.Load())
	fmt.Fprintf(&out, "agent_native_worker_cancellation_total{%s,outcome=\"deferred\",reason_class=\"lease_lost\"} %d\n", fixed, o.cancellationDeferredLeaseLost.Load())
	fmt.Fprintf(&out, "agent_native_worker_cancellation_total{%s,outcome=\"deferred\",reason_class=\"timeout\"} %d\n", fixed, o.cancellationDeferredTimeout.Load())
	fmt.Fprintf(&out, "agent_native_worker_cancellation_total{%s,outcome=\"deferred\",reason_class=\"database\"} %d\n", fixed, o.cancellationDeferredDatabase.Load())
	fmt.Fprintf(&out, "agent_native_worker_cancellation_total{%s,outcome=\\\"deferred\\\",reason_class=\\\"unknown\\\"} %d\\n", fixed, o.cancellationDeferredUnknown.Load())
	drainOutcome := "unresolved"
	if o.drainOutcome.Load() == 1 {
		drainOutcome = "success"
	}
	fmt.Fprintf(&out, "# HELP agent_native_worker_drain_duration_seconds Graceful worker drain duration.\n# TYPE agent_native_worker_drain_duration_seconds histogram\n")
	writeHistogram("agent_native_worker_drain_duration_seconds", fixed+`,outcome="`+drainOutcome+`"`, &o.drainDuration)
	writeGauge("agent_native_worker_unresolved_handles", "Live execution handles remaining after the bounded drain.", fixed, o.unresolved.Load())
	return out.String()
}
