//! Bounded, privacy-preserving observability for the durable Rust worker.

use std::sync::atomic::{AtomicI64, AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const STALE_AFTER: Duration = Duration::from_secs(5);

#[derive(Default)]
pub struct WorkerObservability {
    last_progress_unix: AtomicI64,
    active_executions: AtomicI64,
    unresolved_handles: AtomicI64,
    claim_success: AtomicU64,
    claim_empty: AtomicU64,
    claim_failure: AtomicU64,
    lease_renew_success: AtomicU64,
    lease_renew_failure: AtomicU64,
    lease_renew_database_failure: AtomicU64,
    lease_reclaims: AtomicU64,
    fencing_rejections: AtomicU64,
    execution_success: AtomicU64,
    execution_failure: AtomicU64,
    execution_success_nanos: AtomicU64,
    execution_failure_nanos: AtomicU64,
    execution_success_buckets: [AtomicU64; 5],
    execution_failure_buckets: [AtomicU64; 5],
    retry_database: AtomicU64,
    retry_executor: AtomicU64,
    cancellation_confirmed: AtomicU64,
    cancellation_deferred_cancelled: AtomicU64,
    cancellation_deferred_lease_lost: AtomicU64,
    cancellation_deferred_timeout: AtomicU64,
    cancellation_deferred_database: AtomicU64,
    cancellation_deferred_unknown: AtomicU64,
    drain_started_unix_nanos: AtomicI64,
    drain_duration_nanos: AtomicU64,
    drain_outcome: AtomicI64,
}

impl WorkerObservability {
    pub fn mark_progress(&self) {
        self.last_progress_unix.store(unix_seconds(), Ordering::Relaxed);
    }

    pub fn observe_claim(&self, claimed: usize, succeeded: bool) {
        if !succeeded {
            self.claim_failure.fetch_add(1, Ordering::Relaxed);
            return;
        }
        self.mark_progress();
        if claimed == 0 {
            self.claim_empty.fetch_add(1, Ordering::Relaxed);
        } else {
            self.claim_success.fetch_add(1, Ordering::Relaxed);
        }
    }

    pub fn observe_lease_renewal(&self, renewed: bool, database_failure: bool) {
        if renewed {
            self.lease_renew_success.fetch_add(1, Ordering::Relaxed);
        } else {
            self.lease_renew_failure.fetch_add(1, Ordering::Relaxed);
            if database_failure {
                self.lease_renew_database_failure.fetch_add(1, Ordering::Relaxed);
                self.retry_database.fetch_add(1, Ordering::Relaxed);
            } else {
                self.fencing_rejections.fetch_add(1, Ordering::Relaxed);
            }
        }
    }

    pub fn observe_reclaim(&self) {
        self.lease_reclaims.fetch_add(1, Ordering::Relaxed);
    }

    pub fn execution_started(&self) {
        self.active_executions.fetch_add(1, Ordering::Relaxed);
    }

    pub fn execution_task_failed(&self) {
        self.active_executions.fetch_sub(1, Ordering::Relaxed);
        self.execution_failure.fetch_add(1, Ordering::Relaxed);
        self.retry_executor.fetch_add(1, Ordering::Relaxed);
    }

    pub fn execution_finished(&self, duration: Duration, succeeded: bool) {
        self.active_executions.fetch_sub(1, Ordering::Relaxed);
        if succeeded {
            self.execution_success.fetch_add(1, Ordering::Relaxed);
            self.execution_success_nanos.fetch_add(duration.as_nanos().min(u64::MAX as u128) as u64, Ordering::Relaxed);
            record_duration_bucket(&self.execution_success_buckets, duration);
        } else {
            self.execution_failure.fetch_add(1, Ordering::Relaxed);
            self.execution_failure_nanos.fetch_add(duration.as_nanos().min(u64::MAX as u128) as u64, Ordering::Relaxed);
            record_duration_bucket(&self.execution_failure_buckets, duration);
            self.retry_executor.fetch_add(1, Ordering::Relaxed);
        }
    }

    pub fn observe_cancellation(
        &self,
        confirmed: usize,
        deferred_cancelled: usize,
        deferred_lease_lost: usize,
        deferred_timeout: usize,
        deferred_database: usize,
        deferred_unknown: usize,
    ) {
        self.cancellation_confirmed.fetch_add(confirmed as u64, Ordering::Relaxed);
        self.cancellation_deferred_cancelled.fetch_add(deferred_cancelled as u64, Ordering::Relaxed);
        self.cancellation_deferred_lease_lost.fetch_add(deferred_lease_lost as u64, Ordering::Relaxed);
        self.cancellation_deferred_timeout.fetch_add(deferred_timeout as u64, Ordering::Relaxed);
        self.cancellation_deferred_database.fetch_add(deferred_database as u64, Ordering::Relaxed);
        self.cancellation_deferred_unknown.fetch_add(deferred_unknown as u64, Ordering::Relaxed);
    }

    pub fn cancellation_confirmed(&self) {
        self.cancellation_confirmed.fetch_add(1, Ordering::Relaxed);
    }

    pub fn begin_drain(&self) {
        let now = unix_nanos();
        let _ = self.drain_started_unix_nanos.compare_exchange(0, now, Ordering::Relaxed, Ordering::Relaxed);
    }

    pub fn finish_drain(&self, unresolved: usize) {
        let started = self.drain_started_unix_nanos.load(Ordering::Relaxed);
        if started > 0 {
            self.drain_duration_nanos.store(unix_nanos().saturating_sub(started) as u64, Ordering::Relaxed);
        }
        self.unresolved_handles.store(unresolved as i64, Ordering::Relaxed);
        self.drain_outcome.store(if unresolved == 0 { 1 } else { 2 }, Ordering::Relaxed);
    }

    pub fn last_progress_unix(&self) -> i64 {
        self.last_progress_unix.load(Ordering::Relaxed)
    }

    pub fn active_executions(&self) -> usize {
        self.active_executions.load(Ordering::Relaxed).max(0) as usize
    }

    pub fn unresolved_handles(&self) -> usize {
        self.unresolved_handles.load(Ordering::Relaxed).max(0) as usize
    }

    pub fn drain_status(&self) -> (bool, bool, usize) {
        let outcome = self.drain_outcome.load(Ordering::Relaxed);
        (outcome == 1, outcome == 2, self.unresolved_handles())
    }

    pub fn database_readiness(&self, database_ready: bool) -> bool {
        database_ready
    }

    pub fn worker_readiness(&self, enabled: bool, database_ready: bool) -> bool {
        if !enabled || !database_ready {
            return false;
        }
        let last = self.last_progress_unix();
        last > 0 && unix_seconds().saturating_sub(last) <= STALE_AFTER.as_secs() as i64
    }

    pub fn prometheus(&self, database_ready: bool, http_ready: bool, worker_enabled: bool, queue_age_seconds: f64) -> String {
        let fixed = "service=\"agent-native\",runtime_candidate=\"rust\"";
        let ready = self.worker_readiness(worker_enabled, database_ready);
        let mut out = String::new();
        macro_rules! gauge { ($name:literal, $help:literal, $labels:expr, $value:expr) => {{
            out.push_str(&format!("# HELP {} {}\n# TYPE {} gauge\n{}{{{}}} {}\n", $name, $help, $name, $name, $labels, $value));
        }}; }
        macro_rules! counter { ($name:literal, $help:literal, $labels:expr, $value:expr) => {{
            out.push_str(&format!("# HELP {} {}\n# TYPE {} counter\n{}{{{}}} {}\n", $name, $help, $name, $name, $labels, $value));
        }}; }
        gauge!("agent_native_process_liveness", "Process event loop liveness.", fixed, 1);
        gauge!("agent_native_http_readiness", "Durable HTTP admission readiness.", fixed, bool_value(http_ready));
        gauge!("agent_native_database_readiness", "PostgreSQL readiness.", fixed, bool_value(database_ready));
        gauge!("agent_native_worker_readiness", "Worker readiness based on enabled state, database health, and recent claim-loop progress.", fixed, bool_value(ready));
        counter!("agent_native_worker_claim_total", "Worker claim-loop outcomes.", &format!("{fixed},outcome=\"success\",reason_class=\"none\""), self.claim_success.load(Ordering::Relaxed));
        out.push_str(&format!("agent_native_worker_claim_total{{{fixed},outcome=\"empty\",reason_class=\"none\"}} {}\n", self.claim_empty.load(Ordering::Relaxed)));
        out.push_str(&format!("agent_native_worker_claim_total{{{fixed},outcome=\"failure\",reason_class=\"database\"}} {}\n", self.claim_failure.load(Ordering::Relaxed)));
        gauge!("agent_native_worker_claim_loop_progress_timestamp_seconds", "Unix timestamp of the last successful or empty claim-loop iteration.", fixed, self.last_progress_unix());
        gauge!("agent_native_worker_queue_oldest_eligible_age_seconds", "Age of the oldest eligible tenant-scoped job; -1 means unavailable.", &format!("{fixed},operation_class=\"items.rebuild\""), queue_age_seconds);
        gauge!("agent_native_worker_active_executions", "Currently registered live executions.", &format!("{fixed},operation_class=\"items.rebuild\""), self.active_executions());
        counter!("agent_native_worker_lease_renewal_total", "Lease renewal outcomes.", &format!("{fixed},outcome=\"success\",reason_class=\"none\""), self.lease_renew_success.load(Ordering::Relaxed));
        out.push_str(&format!("agent_native_worker_lease_renewal_total{{{fixed},outcome=\"failure\",reason_class=\"database\"}} {}\n", self.lease_renew_database_failure.load(Ordering::Relaxed)));
        out.push_str(&format!("agent_native_worker_lease_renewal_total{{{fixed},outcome=\"failure\",reason_class=\"lease_lost\"}} {}\n", self.lease_renew_failure.load(Ordering::Relaxed).saturating_sub(self.lease_renew_database_failure.load(Ordering::Relaxed))));
        counter!("agent_native_worker_lease_reclaim_total", "Jobs claimed after a previous lease token.", &format!("{fixed},operation_class=\"items.rebuild\""), self.lease_reclaims.load(Ordering::Relaxed));
        counter!("agent_native_worker_fencing_rejection_total", "Lease renewal rejected because ownership or fencing no longer matched.", &format!("{fixed},operation_class=\"items.rebuild\""), self.fencing_rejections.load(Ordering::Relaxed));
        for (outcome, count, nanos) in [
            ("success", self.execution_success.load(Ordering::Relaxed), self.execution_success_nanos.load(Ordering::Relaxed)),
            ("failure", self.execution_failure.load(Ordering::Relaxed), self.execution_failure_nanos.load(Ordering::Relaxed)),
        ] {
            let labels = format!("{fixed},operation_class=\"items.rebuild\",outcome=\"{outcome}\"");
            let buckets = if outcome == "success" { &self.execution_success_buckets } else { &self.execution_failure_buckets };
            out.push_str("# HELP agent_native_worker_execution_duration_seconds Worker execution duration.\n# TYPE agent_native_worker_execution_duration_seconds histogram\n");
            let mut cumulative = 0u64;
            for (index, bound) in [0.1, 0.5, 1.0, 5.0, 30.0].iter().enumerate() {
                cumulative += buckets[index].load(Ordering::Relaxed);
                out.push_str(&format!("agent_native_worker_execution_duration_seconds_bucket{{{labels},le=\"{bound}\"}} {cumulative}\n"));
            }
            out.push_str(&format!("agent_native_worker_execution_duration_seconds_bucket{{{labels},le=\"+Inf\"}} {count}\nagent_native_worker_execution_duration_seconds_count{{{labels}}} {count}\nagent_native_worker_execution_duration_seconds_sum{{{labels}}} {}\n", nanos as f64 / 1_000_000_000.0));
        }
        counter!("agent_native_worker_retry_total", "Worker retries by bounded reason class.", &format!("{fixed},operation_class=\"items.rebuild\",reason_class=\"database\""), self.retry_database.load(Ordering::Relaxed));
        counter!("agent_native_worker_retry_total", "Worker retries by bounded reason class.", &format!("{fixed},operation_class=\"items.rebuild\",reason_class=\"executor\""), self.retry_executor.load(Ordering::Relaxed));
        counter!("agent_native_worker_cancellation_total", "Cancellation outcomes.", &format!("{fixed},outcome=\"success\",reason_class=\"cancelled\""), self.cancellation_confirmed.load(Ordering::Relaxed));
        counter!("agent_native_worker_cancellation_total", "Cancellation outcomes.", &format!("{fixed},outcome=\"deferred\",reason_class=\"cancelled\""), self.cancellation_deferred_cancelled.load(Ordering::Relaxed));
        counter!("agent_native_worker_cancellation_total", "Cancellation outcomes.", &format!("{fixed},outcome=\"deferred\",reason_class=\"lease_lost\""), self.cancellation_deferred_lease_lost.load(Ordering::Relaxed));
        counter!("agent_native_worker_cancellation_total", "Cancellation outcomes.", &format!("{fixed},outcome=\"deferred\",reason_class=\"timeout\""), self.cancellation_deferred_timeout.load(Ordering::Relaxed));
        counter!("agent_native_worker_cancellation_total", "Cancellation outcomes.", &format!("{fixed},outcome=\"deferred\",reason_class=\"database\""), self.cancellation_deferred_database.load(Ordering::Relaxed));
        out.push_str(&format!("agent_native_worker_cancellation_total{{{fixed},outcome=\\\"deferred\\\",reason_class=\\\"unknown\\\"}} {}\\n", self.cancellation_deferred_unknown.load(Ordering::Relaxed)));
        let drain_outcome = self.drain_outcome.load(Ordering::Relaxed);
        let drain_label = if drain_outcome == 1 { "success" } else { "unresolved" };
        let drain_count = u64::from(drain_outcome != 0);
        let drain_seconds = self.drain_duration_nanos.load(Ordering::Relaxed) as f64 / 1_000_000_000.0;
        let drain_labels = format!("{fixed},outcome=\"{drain_label}\"");
        out.push_str("# HELP agent_native_worker_drain_duration_seconds Time spent draining worker executions.\n# TYPE agent_native_worker_drain_duration_seconds histogram\n");
        for bound in [0.1, 0.5, 1.0, 5.0, 30.0] {
            let bucket_count = if drain_count == 1 && drain_seconds <= bound { 1 } else { 0 };
            out.push_str(&format!("agent_native_worker_drain_duration_seconds_bucket{{{drain_labels},le=\"{bound}\"}} {bucket_count}\n"));
        }
        out.push_str(&format!("agent_native_worker_drain_duration_seconds_bucket{{{drain_labels},le=\"+Inf\"}} {drain_count}\nagent_native_worker_drain_duration_seconds_count{{{drain_labels}}} {drain_count}\nagent_native_worker_drain_duration_seconds_sum{{{drain_labels}}} {drain_seconds}\n"));
        gauge!("agent_native_worker_unresolved_handles", "Execution handles not confirmed terminal at shutdown.", fixed, self.unresolved_handles());
        out
    }
}

fn record_duration_bucket(buckets: &[AtomicU64; 5], duration: Duration) {
    let seconds = duration.as_secs_f64();
    for (index, bound) in [0.1, 0.5, 1.0, 5.0, 30.0].iter().enumerate() {
        if seconds <= *bound {
            buckets[index].fetch_add(1, Ordering::Relaxed);
            break;
        }
    }
}

fn bool_value(value: bool) -> u8 { if value { 1 } else { 0 } }
fn unix_seconds() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs().min(i64::MAX as u64) as i64
}
fn unix_nanos() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos().min(i64::MAX as u128) as i64
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_claim_is_progress_and_makes_enabled_worker_ready() {
        let observability = WorkerObservability::default();
        observability.observe_claim(0, true);
        assert!(observability.last_progress_unix() > 0);
        assert!(observability.worker_readiness(true, true));
        assert!(!observability.worker_readiness(false, true));
        assert!(!observability.worker_readiness(true, false));
    }

    #[test]
    fn execution_and_lease_renewal_do_not_mask_a_stalled_claim_loop() {
        let observability = WorkerObservability::default();
        observability.execution_started();
        observability.execution_finished(Duration::from_millis(100), true);
        observability.observe_lease_renewal(true, false);
        observability.observe_claim(0, false);
        assert_eq!(observability.last_progress_unix(), 0);
        assert!(!observability.worker_readiness(true, true));

        observability.observe_claim(0, true);
        assert!(observability.last_progress_unix() > 0);
        assert!(observability.worker_readiness(true, true));
    }

    #[test]
    fn failed_claim_does_not_refresh_progress() {
        let observability = WorkerObservability::default();
        observability.observe_claim(0, false);
        assert_eq!(observability.last_progress_unix(), 0);
        assert!(!observability.worker_readiness(true, true));
    }

    #[test]
    fn stale_progress_degrades_worker_without_changing_http_readiness() {
        let observability = WorkerObservability::default();
        observability.last_progress_unix.store(unix_seconds() - 10, Ordering::Relaxed);
        assert!(!observability.worker_readiness(true, true));
        let metrics = observability.prometheus(true, true, true, -1.0);
        assert!(metrics.contains("agent_native_http_readiness"));
        assert!(metrics.contains("agent_native_worker_readiness"));
    }


    #[test]
    fn retry_metrics_preserve_database_and_executor_reason_classes() {
        let observability = WorkerObservability::default();
        observability.observe_lease_renewal(false, true);
        observability.execution_started();
        observability.execution_finished(Duration::from_millis(10), false);
        let metrics = observability.prometheus(true, true, true, 0.0);
        assert!(metrics.contains(r#"agent_native_worker_retry_total{service="agent-native",runtime_candidate="rust",operation_class="items.rebuild",reason_class="database"} 1"#));
        assert!(metrics.contains(r#"agent_native_worker_retry_total{service="agent-native",runtime_candidate="rust",operation_class="items.rebuild",reason_class="executor"} 1"#));
    }

    #[test]
    fn deferred_cancellation_metrics_preserve_go_reason_classes() {
        let observability = WorkerObservability::default();
        observability.observe_cancellation(0, 1, 1, 1, 1, 1);
        let metrics = observability.prometheus(true, true, true, 0.0);
        for reason in ["cancelled", "lease_lost", "timeout", "database", "unknown"] {
            assert!(metrics.contains(&format!(r#"outcome="deferred",reason_class="{reason}""#)));
        }
    }

    #[test]
    fn metrics_use_fixed_labels_and_never_emit_tenant_or_job_identifiers() {
        let observability = WorkerObservability::default();
        observability.observe_claim(1, true);
        observability.execution_started();
        observability.execution_finished(Duration::from_millis(12), true);
        observability.observe_cancellation(2, 1, 1, 1, 1, 1);
        observability.begin_drain();
        observability.finish_drain(0);
        let metrics = observability.prometheus(true, true, true, 0.0);
        assert!(metrics.contains("runtime_candidate=\"rust\""));
        for forbidden in ["tenant_id", "job_id", "request_id", "worker_id", "payload", "credential"] {
            assert!(!metrics.contains(forbidden));
        }
        assert!(metrics.contains("agent_native_worker_execution_duration_seconds"));
        assert!(metrics.contains("le=\"0.1\""));
        assert!(metrics.contains("le=\"+Inf\""));
        assert!(metrics.contains("outcome=\"success\""));
        assert!(metrics.contains("outcome=\"deferred\""));
        assert!(metrics.contains("agent_native_worker_drain_duration_seconds_bucket"));
    }
}
