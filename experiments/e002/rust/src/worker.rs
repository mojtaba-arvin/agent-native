//! Authenticated adapter between durable jobs.stop commands and live execution handles.
//!
//! Worker identity is derived exclusively from a verified capability token. A
//! durable acknowledgement is written only after the registered execution
//! handle confirms terminal process/task completion.

use std::{
    collections::HashMap,
    sync::{Arc, RwLock},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use async_trait::async_trait;
use serde_json::Value;
use tokio::{sync::watch, time::{sleep, timeout}};

use crate::{
    storage::{OutboxEvent, StorageResult, V01PostgresStore},
    v01::{Authorization, Authorizer, Principal, PrincipalResolver},
};

const DEFAULT_CLAIM_LIMIT: i64 = 1;
const DEFAULT_LEASE_MILLIS: i64 = 30_000;
const MIN_RENEW_INTERVAL: Duration = Duration::from_millis(100);
const MAX_BACKOFF: Duration = Duration::from_secs(30);

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WorkerError {
    Unauthenticated,
    Forbidden,
    InvalidCommand,
    Storage(String),
    Execution(String),
    ClockUnavailable,
}

impl std::fmt::Display for WorkerError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Unauthenticated => formatter.write_str("worker_unauthenticated"),
            Self::Forbidden => formatter.write_str("worker_capability_denied"),
            Self::InvalidCommand => formatter.write_str("invalid_worker_stop_command"),
            Self::Storage(_) => formatter.write_str("worker_storage_operation_failed"),
            Self::Execution(_) => formatter.write_str("worker_execution_handle_failed"),
            Self::ClockUnavailable => formatter.write_str("worker_clock_unavailable"),
        }
    }
}

impl std::error::Error for WorkerError {}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct WorkerPollReport {
    pub claimed: usize,
    pub acknowledged: usize,
    pub deferred: usize,
    pub deferred_cancelled: usize,
    pub deferred_lease_lost: usize,
    pub deferred_timeout: usize,
    pub deferred_database: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum DeferredCancellationReason {
    Cancelled,
    LeaseLost,
    Timeout,
    Database,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum CancellationOutcome {
    Confirmed,
    Deferred(DeferredCancellationReason),
}

#[async_trait]
pub trait WorkerStore: Send + Sync {
    async fn claim_stop_commands(
        &self, tenant_id: &str, worker_id: &str, limit: i64,
        lease_millis: i64, now_millis: i64,
    ) -> StorageResult<Vec<OutboxEvent>>;
    async fn execution_generation_for_cancellation(
        &self, tenant_id: &str, job_id: &str, cancellation_generation: i64,
    ) -> StorageResult<Option<i64>>;
    async fn renew_stop_lease(
        &self, event_id: &str, tenant_id: &str, worker_id: &str,
        lease_token: i64, lease_millis: i64, now_millis: i64,
    ) -> StorageResult<bool>;
    async fn acknowledge_stop(
        &self, event_id: &str, tenant_id: &str, target_job_id: &str,
        cancellation_generation: i64, worker_id: &str, lease_token: i64,
        acknowledgement_id: &str, now_millis: i64,
    ) -> StorageResult<Value>;
    async fn reap_stop_command(
        &self, event_id: &str, tenant_id: &str, target_job_id: &str,
        cancellation_generation: i64, worker_id: &str, lease_token: i64,
        now_millis: i64,
    ) -> StorageResult<Value>;
}

#[async_trait]
impl WorkerStore for V01PostgresStore {
    async fn claim_stop_commands(&self, tenant_id: &str, worker_id: &str, limit: i64, lease_millis: i64, now_millis: i64) -> StorageResult<Vec<OutboxEvent>> {
        self.claim_worker_stop_commands(tenant_id, worker_id, limit, lease_millis, now_millis).await
    }

    async fn execution_generation_for_cancellation(&self, tenant_id: &str, job_id: &str, cancellation_generation: i64) -> StorageResult<Option<i64>> {
        V01PostgresStore::execution_generation_for_cancellation(self, tenant_id, job_id, cancellation_generation).await
    }

    async fn renew_stop_lease(&self, event_id: &str, tenant_id: &str, worker_id: &str, lease_token: i64, lease_millis: i64, now_millis: i64) -> StorageResult<bool> {
        self.renew_worker_stop_lease(event_id, tenant_id, worker_id, lease_token, lease_millis, now_millis).await
    }

    async fn acknowledge_stop(&self, event_id: &str, tenant_id: &str, target_job_id: &str, cancellation_generation: i64, worker_id: &str, lease_token: i64, acknowledgement_id: &str, now_millis: i64) -> StorageResult<Value> {
        self.acknowledge_worker_stop(event_id, tenant_id, target_job_id, cancellation_generation, worker_id, lease_token, acknowledgement_id, now_millis).await
    }

    async fn reap_stop_command(&self, event_id: &str, tenant_id: &str, target_job_id: &str, cancellation_generation: i64, worker_id: &str, lease_token: i64, now_millis: i64) -> StorageResult<Value> {
        self.reap_worker_stop_command(event_id, tenant_id, target_job_id, cancellation_generation, worker_id, lease_token, now_millis).await
    }
}

#[async_trait]
pub trait ExecutionHandle: Send + Sync {
    /// Ask the exact execution generation to stop. This is not itself proof of termination.
    /// Implementations must make repeated requests for the same generation idempotent and
    /// cancellation-safe because the worker renews its lease while this future is pending.
    async fn request_stop(&self, cancellation_generation: i64) -> Result<(), String>;
    /// Resolve true only after the underlying task/process is terminal and joined/reaped.
    /// The future must be cancellation-safe; the worker periodically drops and recreates
    /// this wait while renewing the lease.
    async fn wait_terminated(&self, cancellation_generation: i64) -> Result<bool, String>;
}

pub trait ExecutionRegistry: Send + Sync {
    fn resolve(&self, tenant_id: &str, job_id: &str, execution_generation: i64) -> Option<Arc<dyn ExecutionHandle>>;
    fn unregister(&self, _tenant_id: &str, _job_id: &str, _execution_generation: i64) {}
}

/// Thread-safe registry keyed by the exact durable execution generation.
#[derive(Default)]
pub struct InMemoryExecutionRegistry {
    handles: RwLock<HashMap<(String, String, i64), Arc<dyn ExecutionHandle>>>,
}

impl InMemoryExecutionRegistry {
    pub fn register(&self, tenant_id: String, job_id: String, generation: i64, handle: Arc<dyn ExecutionHandle>) -> Result<(), &'static str> {
        if tenant_id.trim().is_empty() || job_id.trim().is_empty() || generation < 1 {
            return Err("invalid_execution_handle_key");
        }
        let mut handles = self.handles.write().map_err(|_| "execution_registry_poisoned")?;
        let key = (tenant_id, job_id, generation);
        if handles.contains_key(&key) {
            return Err("execution_handle_already_registered");
        }
        handles.insert(key, handle);
        Ok(())
    }

    pub fn unregister(&self, tenant_id: &str, job_id: &str, generation: i64) -> Result<(), &'static str> {
        let mut handles = self.handles.write().map_err(|_| "execution_registry_poisoned")?;
        handles.remove(&(tenant_id.to_owned(), job_id.to_owned(), generation));
        Ok(())
    }
}

impl ExecutionRegistry for InMemoryExecutionRegistry {
    fn resolve(&self, tenant_id: &str, job_id: &str, generation: i64) -> Option<Arc<dyn ExecutionHandle>> {
        let handles = self.handles.read().ok()?;
        handles
            .get(&(tenant_id.to_owned(), job_id.to_owned(), generation))
            .cloned()
    }

    fn unregister(&self, tenant_id: &str, job_id: &str, execution_generation: i64) {
        if let Ok(mut handles) = self.handles.write() {
            handles.remove(&(tenant_id.to_owned(), job_id.to_owned(), execution_generation));
        }
    }
}

pub struct AuthenticatedWorkerAdapter {
    store: Arc<dyn WorkerStore>,
    resolver: Arc<dyn PrincipalResolver>,
    authorizer: Arc<dyn Authorizer>,
    registry: Arc<dyn ExecutionRegistry>,
    claim_limit: i64,
    lease_millis: i64,
}

impl AuthenticatedWorkerAdapter {
    pub fn new(
        store: Arc<dyn WorkerStore>,
        resolver: Arc<dyn PrincipalResolver>,
        authorizer: Arc<dyn Authorizer>,
        registry: Arc<dyn ExecutionRegistry>,
    ) -> Self {
        Self { store, resolver, authorizer, registry, claim_limit: DEFAULT_CLAIM_LIMIT, lease_millis: DEFAULT_LEASE_MILLIS }
    }

    pub fn with_limits(mut self, claim_limit: i64, lease_millis: i64) -> Result<Self, &'static str> {
        if !(1..=1000).contains(&claim_limit) || lease_millis < 300 {
            return Err("invalid_worker_adapter_limits");
        }
        self.claim_limit = claim_limit;
        self.lease_millis = lease_millis;
        Ok(self)
    }

    /// The caller supplies only a bearer credential. Tenant and worker identity
    /// are resolved from its signature; no caller-supplied identity fields exist.
    pub async fn poll_once(&self, authorization_header: &str) -> Result<WorkerPollReport, WorkerError> {
        let mut headers = std::collections::BTreeMap::new();
        headers.insert("authorization".to_owned(), authorization_header.to_owned());
        let principal = self.resolver.resolve(&headers).map_err(|_| WorkerError::Unauthenticated)?
            .ok_or(WorkerError::Unauthenticated)?;
        if principal.principal_id.trim().is_empty() || principal.tenant_id.trim().is_empty() {
            return Err(WorkerError::Unauthenticated);
        }
        if self.authorizer.authorize(&principal, "/jobs", "jobs.stop") != Authorization::Allow {
            return Err(WorkerError::Forbidden);
        }
        let now = now_millis()?;
        let commands = self.store.claim_stop_commands(
            &principal.tenant_id, &principal.principal_id, self.claim_limit, self.lease_millis, now,
        ).await.map_err(|error| WorkerError::Storage(error.to_string()))?;
        let mut report = WorkerPollReport { claimed: commands.len(), ..WorkerPollReport::default() };
        for command in commands {
            match self.process_command(&principal, &command).await? {
                CancellationOutcome::Confirmed => report.acknowledged += 1,
                CancellationOutcome::Deferred(reason) => {
                    report.deferred += 1;
                    match reason {
                        DeferredCancellationReason::Cancelled => report.deferred_cancelled += 1,
                        DeferredCancellationReason::LeaseLost => report.deferred_lease_lost += 1,
                        DeferredCancellationReason::Timeout => report.deferred_timeout += 1,
                        DeferredCancellationReason::Database => report.deferred_database += 1,
                    }
                }
            }
        }
        Ok(report)
    }

    async fn process_command(
        &self,
        principal: &Principal,
        event: &OutboxEvent,
    ) -> Result<CancellationOutcome, WorkerError> {
        if event.operation_id != "jobs.stop" {
            return Err(WorkerError::InvalidCommand);
        }
        let payload = event.payload.get("payload").ok_or(WorkerError::InvalidCommand)?;
        let job_id = payload.get("job_id").and_then(Value::as_str).ok_or(WorkerError::InvalidCommand)?;
        let generation = payload.get("cancellation_generation").and_then(Value::as_i64).filter(|value| *value > 0).ok_or(WorkerError::InvalidCommand)?;
        if self.authorizer.authorize(principal, &format!("/jobs/{job_id}/stop"), "jobs.stop") != Authorization::Allow {
            return Err(WorkerError::Forbidden);
        }
        let execution_generation = match self.store.execution_generation_for_cancellation(
            &principal.tenant_id, job_id, generation,
        ).await {
            Ok(Some(value)) => value,
            Ok(None) => return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Cancelled)),
            Err(_) => return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Database)),
        };
        let command_execution_generation = payload
            .get("execution_generation")
            .and_then(Value::as_i64)
            .filter(|value| *value > 0)
            .ok_or(WorkerError::InvalidCommand)?;
        let terminal_state = payload.get("terminal_state").and_then(Value::as_str).ok_or(WorkerError::InvalidCommand)?;
        let terminal_reason = payload.get("terminal_reason").and_then(Value::as_str).ok_or(WorkerError::InvalidCommand)?;
        if !matches!((terminal_state, terminal_reason),
            ("cancelled", "manual_cancellation") | ("expired", "deadline_expired") | ("failed", "retry_exhausted")) {
            return Err(WorkerError::InvalidCommand);
        }
        if command_execution_generation != execution_generation {
            return Err(WorkerError::InvalidCommand);
        }
        let Some(handle) = self.registry.resolve(&principal.tenant_id, job_id, execution_generation) else {
            // A replacement worker has no in-memory execution handle after a
            // process crash. Reap only when the persisted process incarnation
            // is independently proven absent by same-host procfs inspection.
            return match self.store.reap_stop_command(
                &event.event_id,
                &principal.tenant_id,
                job_id,
                generation,
                &principal.principal_id,
                event.lease_token,
                now_millis()?,
            ).await {
                Ok(_) => Ok(CancellationOutcome::Confirmed),
                Err(_) => Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost)),
            };
        };
        let renew_interval =
            (Duration::from_millis(self.lease_millis as u64) / 3).max(MIN_RENEW_INTERVAL);
        // Bound one cancellation attempt to its lease window. A timeout is a
        // deferred outcome, never proof of termination or permission to ack.
        let cancellation_deadline =
            tokio::time::Instant::now() + Duration::from_millis(self.lease_millis as u64);
        loop {
            if tokio::time::Instant::now() >= cancellation_deadline {
                return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Timeout));
            }
            match timeout(renew_interval, handle.request_stop(generation)).await {
                Ok(Ok(())) => break,
                Ok(Err(_)) => {
                    return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost));
                }
                Err(_) => {
                    let renewed = match self.store.renew_stop_lease(
                        &event.event_id,
                        &principal.tenant_id,
                        &principal.principal_id,
                        event.lease_token,
                        self.lease_millis,
                        now_millis()?,
                    ).await {
                        Ok(value) => value,
                        Err(_) => return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Database)),
                    };
                    if !renewed {
                        return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost));
                    }
                }
            }
        }
        loop {
            if tokio::time::Instant::now() >= cancellation_deadline {
                return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Timeout));
            }
            match timeout(renew_interval, handle.wait_terminated(generation)).await {
                Ok(Ok(true)) => break,
                Ok(Ok(false)) => {
                    sleep(renew_interval).await;
                    let renewed = match self.store.renew_stop_lease(
                        &event.event_id,
                        &principal.tenant_id,
                        &principal.principal_id,
                        event.lease_token,
                        self.lease_millis,
                        now_millis()?,
                    ).await {
                        Ok(value) => value,
                        Err(_) => return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Database)),
                    };
                    if !renewed {
                        return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost));
                    }
                }
                Err(_) => {
                    let renewed = match self.store.renew_stop_lease(
                        &event.event_id,
                        &principal.tenant_id,
                        &principal.principal_id,
                        event.lease_token,
                        self.lease_millis,
                        now_millis()?,
                    ).await {
                        Ok(value) => value,
                        Err(_) => return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Database)),
                    };
                    if !renewed {
                        return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost));
                    }
                }
                Ok(Err(_)) => {
                    return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::LeaseLost));
                }
            }
        }
        let acknowledgement_id = event.event_id.clone();
        if self.store.acknowledge_stop(
            &event.event_id, &principal.tenant_id, job_id, generation,
            &principal.principal_id, event.lease_token, &acknowledgement_id, now_millis()?,
        ).await.is_err() {
            return Ok(CancellationOutcome::Deferred(DeferredCancellationReason::Database));
        }
        self.registry.unregister(&principal.tenant_id, job_id, execution_generation);
        Ok(CancellationOutcome::Confirmed)
    }

    /// Poll forever with bounded exponential backoff. Authentication and
    /// authorization failures terminate the worker; transient storage or
    /// executor failures retry without ever issuing a premature acknowledgement.
    pub async fn run(&self, authorization_header: String, mut shutdown: watch::Receiver<bool>) -> Result<(), WorkerError> {
        let mut backoff = Duration::from_secs(1);
        loop {
            if *shutdown.borrow() { return Ok(()); }
            match self.poll_once(&authorization_header).await {
                Ok(report) => {
                    backoff = Duration::from_secs(1);
                    if report.claimed == 0 || report.deferred > 0 {
                        tokio::select! {
                            _ = sleep(backoff) => {},
                            changed = shutdown.changed() => if changed.is_err() || *shutdown.borrow() { return Ok(()); },
                        }
                    }
                }
                Err(error @ WorkerError::Unauthenticated) | Err(error @ WorkerError::Forbidden) => return Err(error),
                Err(_) => {
                    tokio::select! {
                        _ = sleep(backoff) => {},
                        changed = shutdown.changed() => if changed.is_err() || *shutdown.borrow() { return Ok(()); },
                    }
                    backoff = (backoff * 2).min(MAX_BACKOFF);
                }
            }
        }
    }
}

fn now_millis() -> Result<i64, WorkerError> {
    let value = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|_| WorkerError::ClockUnavailable)?.as_millis();
    i64::try_from(value).map_err(|_| WorkerError::ClockUnavailable)
}


#[cfg(test)]
mod tests {
    use super::*;
    use crate::v01::CapabilityGrant;
    use serde_json::json;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use tokio::sync::Mutex;

    struct TestResolver;
    impl PrincipalResolver for TestResolver {
        fn resolve(&self, headers: &std::collections::BTreeMap<String, String>) -> Result<Option<Principal>, ()> {
            match headers.get("authorization").map(String::as_str) {
                Some("Bearer worker-token") => Ok(Some(Principal {
                    principal_id: "worker-authenticated".to_owned(),
                    tenant_id: "tenant-a".to_owned(),
                    expires_at: i64::MAX,
                    grants: vec![CapabilityGrant {
                        capability: "jobs.stop".to_owned(),
                        resource_prefix: "/jobs".to_owned(),
                        expires_at: None,
                    }],
                })),
                Some("Bearer denied-token") => Ok(Some(Principal {
                    principal_id: "worker-denied".to_owned(),
                    tenant_id: "tenant-a".to_owned(),
                    expires_at: i64::MAX,
                    grants: Vec::new(),
                })),
                _ => Ok(None),
            }
        }
    }

    struct TestAuthorizer;
    impl Authorizer for TestAuthorizer {
        fn authorize(&self, principal: &Principal, _route: &str, capability: &str) -> Authorization {
            if principal.grants.iter().any(|grant| grant.capability == capability) {
                Authorization::Allow
            } else {
                Authorization::Deny
            }
        }
    }

    struct TestStore {
        commands: Mutex<Vec<OutboxEvent>>,
        acknowledgements: Mutex<Vec<(String, String, String, i64, String, i64, String)>>,
        renewals: AtomicUsize,
        claims: AtomicUsize,
    }

    impl TestStore {
        fn new(commands: Vec<OutboxEvent>) -> Self {
            Self {
                commands: Mutex::new(commands),
                acknowledgements: Mutex::new(Vec::new()),
                renewals: AtomicUsize::new(0),
                claims: AtomicUsize::new(0),
            }
        }
    }

    #[async_trait]
    impl WorkerStore for TestStore {
        async fn claim_stop_commands(&self, _tenant: &str, _worker: &str, _limit: i64, _lease: i64, _now: i64) -> StorageResult<Vec<OutboxEvent>> {
            self.claims.fetch_add(1, Ordering::SeqCst);
            Ok(std::mem::take(&mut *self.commands.lock().await))
        }

        async fn execution_generation_for_cancellation(&self, _tenant: &str, _job: &str, cancellation_generation: i64) -> StorageResult<Option<i64>> {
            Ok((cancellation_generation == 7).then_some(1))
        }

        async fn renew_stop_lease(&self, _event: &str, _tenant: &str, _worker: &str, _token: i64, _lease: i64, _now: i64) -> StorageResult<bool> {
            self.renewals.fetch_add(1, Ordering::SeqCst);
            Ok(true)
        }

        async fn acknowledge_stop(&self, event: &str, tenant: &str, job: &str, generation: i64, worker: &str, token: i64, _ack: &str, _now: i64) -> StorageResult<Value> {
            self.acknowledgements.lock().await.push((event.to_owned(), tenant.to_owned(), job.to_owned(), generation, worker.to_owned(), token, _ack.to_owned()));
            Ok(json!({"acknowledged":true}))
        }

        async fn reap_stop_command(&self, _event: &str, _tenant: &str, _job: &str, _generation: i64, _worker: &str, _token: i64, _now: i64) -> StorageResult<Value> {
            Err(std::io::Error::other("test reaper not configured").into())
        }
    }

    struct PendingRequestHandle;

    #[async_trait]
    impl ExecutionHandle for PendingRequestHandle {
        async fn request_stop(&self, _generation: i64) -> Result<(), String> {
            std::future::pending().await
        }

        async fn wait_terminated(&self, _generation: i64) -> Result<bool, String> {
            Ok(true)
        }
    }

    struct TestHandle {
        wait_calls: AtomicUsize,
        terminate_after: usize,
        stop_requested: AtomicUsize,
    }

    #[async_trait]
    impl ExecutionHandle for TestHandle {
        async fn request_stop(&self, _generation: i64) -> Result<(), String> {
            self.stop_requested.fetch_add(1, Ordering::SeqCst);
            Ok(())
        }

        async fn wait_terminated(&self, _generation: i64) -> Result<bool, String> {
            let call = self.wait_calls.fetch_add(1, Ordering::SeqCst) + 1;
            Ok(call >= self.terminate_after)
        }
    }

    fn stop_event() -> OutboxEvent {
        OutboxEvent {
            event_id: "00000000-0000-4000-8000-000000000001".to_owned(),
            tenant_id: "tenant-a".to_owned(),
            operation_id: "jobs.stop".to_owned(),
            job_id: "00000000-0000-4000-8000-000000000002".to_owned(),
            payload: json!({"topic":"jobs.stop","payload":{"job_id":"00000000-0000-4000-8000-000000000003","cancellation_generation":7,"execution_generation":1,"terminal_state":"cancelled","terminal_reason":"manual_cancellation"}}),
            created_at: 1,
            lease_owner: Some("worker-authenticated".to_owned()),
            lease_token: 4,
            lease_until: Some(i64::MAX),
            delivered_at: None,
        }
    }

    fn adapter(store: Arc<TestStore>, registry: Arc<InMemoryExecutionRegistry>) -> AuthenticatedWorkerAdapter {
        AuthenticatedWorkerAdapter::new(
            store,
            Arc::new(TestResolver),
            Arc::new(TestAuthorizer),
            registry,
        ).with_limits(1, 900).unwrap()
    }

    #[test]
    fn execution_registry_resolves_and_unregisters_exact_generation() {
        let registry = InMemoryExecutionRegistry::default();
        let handle = Arc::new(TestHandle {
            wait_calls: AtomicUsize::new(0),
            terminate_after: 1,
            stop_requested: AtomicUsize::new(0),
        });
        registry
            .register("tenant-a".into(), "job-a".into(), 7, handle)
            .unwrap();
        assert!(registry.resolve("tenant-a", "job-a", 7).is_some());
        assert!(registry.resolve("tenant-a", "job-a", 8).is_none());
        ExecutionRegistry::unregister(&registry, "tenant-a", "job-a", 7);
        assert!(registry.resolve("tenant-a", "job-a", 7).is_none());
    }

    #[test]
    fn execution_registry_rejects_duplicate_live_generation() {
        let registry = InMemoryExecutionRegistry::default();
        let handle = Arc::new(TestHandle {
            wait_calls: AtomicUsize::new(0),
            terminate_after: 1,
            stop_requested: AtomicUsize::new(0),
        });
        registry.register("tenant-a".into(), "job-a".into(), 1, handle.clone()).unwrap();
        let duplicate = registry.register("tenant-a".into(), "job-a".into(), 1, handle);
        assert_eq!(duplicate, Err("execution_handle_already_registered"));
        assert!(registry.resolve("tenant-a", "job-a", 1).is_some());
    }

    #[tokio::test]
    async fn authenticated_worker_stops_exact_generation_and_acknowledges_after_confirmation() {
        let store = Arc::new(TestStore::new(vec![stop_event()]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let handle = Arc::new(TestHandle { wait_calls: AtomicUsize::new(0), terminate_after: 1, stop_requested: AtomicUsize::new(0) });
        registry.register("tenant-a".to_owned(),"00000000-0000-4000-8000-000000000003".to_owned(),1,handle.clone()).unwrap();
        let report = adapter(store.clone(),registry).poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report,WorkerPollReport{claimed:1,acknowledged:1,deferred:0,..WorkerPollReport::default()});
        assert_eq!(handle.stop_requested.load(Ordering::SeqCst),1);
        let acknowledgements=store.acknowledgements.lock().await;
        assert_eq!(acknowledgements.len(),1);
        assert_eq!(acknowledgements[0].1,"tenant-a");
        assert_eq!(acknowledgements[0].2,"00000000-0000-4000-8000-000000000003");
        assert_eq!(acknowledgements[0].3,7);
        assert_eq!(acknowledgements[0].4,"worker-authenticated");
        assert_eq!(acknowledgements[0].5,4);
        assert_eq!(acknowledgements[0].6,acknowledgements[0].0);
    }

    #[tokio::test]
    async fn stop_command_rejects_payload_generation_mismatch() {
        let mut event = stop_event();
        event.payload["payload"]["execution_generation"] = json!(2);
        let store = Arc::new(TestStore::new(vec![event]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let adapter = adapter(store.clone(), registry);
        let report = adapter.poll_once("Bearer worker-token").await;
        assert!(report.is_err());
        assert!(store.acknowledgements.lock().await.is_empty());
    }

    #[tokio::test]
    async fn stop_command_never_falls_back_to_a_different_execution_generation() {
        let store = Arc::new(TestStore::new(vec![stop_event()]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let stale_handle = Arc::new(TestHandle {
            wait_calls: AtomicUsize::new(0),
            terminate_after: 1,
            stop_requested: AtomicUsize::new(0),
        });
        // The durable cancellation belongs to execution generation 1, but only
        // generation 2 is registered. A tenant/job-only or generation-zero
        // fallback would incorrectly stop and acknowledge this stale handle.
        registry.register(
            "tenant-a".to_owned(),
            "00000000-0000-4000-8000-000000000003".to_owned(),
            2,
            stale_handle.clone(),
        ).unwrap();

        let report = adapter(store.clone(), registry).poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report, WorkerPollReport { claimed: 1, acknowledged: 0, deferred: 1, deferred_lease_lost: 1, ..WorkerPollReport::default() });
        assert_eq!(stale_handle.stop_requested.load(Ordering::SeqCst), 0);
        assert!(store.acknowledgements.lock().await.is_empty());
    }

    #[tokio::test]
    async fn worker_renews_fenced_lease_while_waiting_for_real_termination() {
        let store=Arc::new(TestStore::new(vec![stop_event()]));
        let registry=Arc::new(InMemoryExecutionRegistry::default());
        let handle=Arc::new(TestHandle{wait_calls:AtomicUsize::new(0),terminate_after:2,stop_requested:AtomicUsize::new(0)});
        registry.register("tenant-a".to_owned(),"00000000-0000-4000-8000-000000000003".to_owned(),1,handle).unwrap();
        let report=adapter(store.clone(),registry).poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report.acknowledged,1);
        assert_eq!(store.renewals.load(Ordering::SeqCst),1);
    }

    #[tokio::test]
    async fn unauthenticated_or_unauthorized_workers_never_claim_commands() {
        let store=Arc::new(TestStore::new(vec![stop_event()]));
        let registry=Arc::new(InMemoryExecutionRegistry::default());
        let worker=adapter(store.clone(),registry);
        assert_eq!(worker.poll_once("Bearer invalid").await.unwrap_err(),WorkerError::Unauthenticated);
        assert_eq!(worker.poll_once("Bearer denied-token").await.unwrap_err(),WorkerError::Forbidden);
        assert_eq!(store.claims.load(Ordering::SeqCst),0);
    }

    #[tokio::test]
    async fn timeout_or_worker_task_shutdown_never_acknowledges_unconfirmed_stop() {
        let store = Arc::new(TestStore::new(vec![stop_event()]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let handle = Arc::new(TestHandle {
            wait_calls: AtomicUsize::new(0),
            terminate_after: usize::MAX,
            stop_requested: AtomicUsize::new(0),
        });
        registry.register(
            "tenant-a".to_owned(),
            "00000000-0000-4000-8000-000000000003".to_owned(),
            1,
            handle,
        ).unwrap();
        let worker = adapter(store.clone(), registry);
        let result = timeout(Duration::from_millis(50), worker.poll_once("Bearer worker-token")).await;
        assert!(result.is_err(), "non-terminating execution unexpectedly completed");
        assert!(store.acknowledgements.lock().await.is_empty(), "worker acknowledged without terminal confirmation");
    }

    #[tokio::test]
    async fn slow_stop_request_renews_lease_without_acknowledging() {
        let store = Arc::new(TestStore::new(vec![stop_event()]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        registry.register(
            "tenant-a".to_owned(),
            "00000000-0000-4000-8000-000000000003".to_owned(),
            1,
            Arc::new(PendingRequestHandle),
        ).unwrap();
        let worker = adapter(store.clone(), registry);
        let result = timeout(Duration::from_millis(350), worker.poll_once("Bearer worker-token")).await;
        assert!(result.is_err(), "pending stop request unexpectedly completed");
        assert!(store.renewals.load(Ordering::SeqCst) >= 1, "worker did not renew lease during stop request");
        assert!(store.acknowledgements.lock().await.is_empty(), "worker acknowledged before stop request completed");
    }

    #[tokio::test]
    async fn missing_execution_handle_defers_without_false_acknowledgement() {
        let store=Arc::new(TestStore::new(vec![stop_event()]));
        let registry=Arc::new(InMemoryExecutionRegistry::default());
        let report=adapter(store.clone(),registry).poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report,WorkerPollReport{claimed:1,acknowledged:0,deferred:1,deferred_lease_lost:1,..WorkerPollReport::default()});
        assert!(store.acknowledgements.lock().await.is_empty());
    }

    #[tokio::test]
    async fn stale_cancellation_generation_reports_cancelled_reason() {
        let mut event = stop_event();
        event.payload["payload"]["cancellation_generation"] = json!(8);
        let store = Arc::new(TestStore::new(vec![event]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let report = adapter(store.clone(), registry)
            .poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report.deferred, 1);
        assert_eq!(report.deferred_cancelled, 1);
        assert_eq!(report.deferred_lease_lost, 0);
        assert!(store.acknowledgements.lock().await.is_empty());
    }

    #[tokio::test]
    async fn stop_wait_deadline_reports_timeout_without_false_acknowledgement() {
        let store = Arc::new(TestStore::new(vec![stop_event()]));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        registry.register(
            "tenant-a".to_owned(),
            "00000000-0000-4000-8000-000000000003".to_owned(),
            1,
            Arc::new(PendingRequestHandle),
        ).unwrap();
        let worker = adapter(store.clone(), registry).with_limits(1, 300).unwrap();
        let report = worker.poll_once("Bearer worker-token").await.unwrap();
        assert_eq!(report.deferred, 1);
        assert_eq!(report.deferred_timeout, 1);
        assert!(store.renewals.load(Ordering::SeqCst) >= 1);
        assert!(store.acknowledgements.lock().await.is_empty());
    }
}


#[cfg(test)]
mod postgres_integration_tests {
    use super::*;
    use crate::{lifecycle_evidence::LifecycleEvidence, v01::CapabilityGrant};
    use serde_json::json;

    struct PgResolver;
    impl PrincipalResolver for PgResolver {
        fn resolve(&self, headers: &std::collections::BTreeMap<String, String>) -> Result<Option<Principal>, ()> {
            if headers.get("authorization").map(String::as_str) != Some("Bearer pg-worker-token") {
                return Ok(None);
            }
            Ok(Some(Principal {
                principal_id: "pg-worker".to_owned(),
                tenant_id: "tenant-pg".to_owned(),
                expires_at: i64::MAX,
                grants: vec![CapabilityGrant {
                    capability: "jobs.stop".to_owned(),
                    resource_prefix: "/jobs".to_owned(),
                    expires_at: None,
                }],
            }))
        }
    }

    struct PgAuthorizer;
    impl Authorizer for PgAuthorizer {
        fn authorize(&self, principal: &Principal, _route: &str, capability: &str) -> Authorization {
            if principal.grants.iter().any(|grant| grant.capability == capability) {
                Authorization::Allow
            } else {
                Authorization::Deny
            }
        }
    }

    struct PgHandle;
    #[async_trait]
    impl ExecutionHandle for PgHandle {
        async fn request_stop(&self, _generation: i64) -> Result<(), String> {
            Ok(())
        }
        async fn wait_terminated(&self, _generation: i64) -> Result<bool, String> {
            Ok(true)
        }
    }

    #[tokio::test]
    async fn postgres_fake_executor_confirms_termination_before_durable_ack() {
        let Ok(dsn) = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN") else {
            return;
        };
        let store = Arc::new(V01PostgresStore::connect_with_schema(
            &dsn, "e002_v01_worker_adapter_test", 1,
        ).await.expect("connect PostgreSQL worker adapter test store"));
        store.reset_for_testing().await.expect("reset worker adapter test schema");
        let postgres_version = store.server_version_for_testing().await.expect("read PostgreSQL version");
        let mut evidence = LifecycleEvidence::new(
            "authenticated_worker_postgres_stop_lifecycle",
            "e002_v01_worker_adapter_test",
            postgres_version,
        );
        let (job_id, event_id) = store.insert_worker_stop_fixture_for_testing("tenant-pg", 1_000)
            .await.expect("insert durable stop fixture");
        evidence.record("stop_command_created", json!({
            "tenant_id": "tenant-pg",
            "job_id": job_id,
            "event_id": event_id,
            "cancellation_generation": 1
        }));
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        registry.register("tenant-pg".to_owned(), job_id.clone(), 1, Arc::new(PgHandle)).unwrap();
        let worker = AuthenticatedWorkerAdapter::new(
            store.clone(),
            Arc::new(PgResolver),
            Arc::new(PgAuthorizer),
            registry,
        ).with_limits(1, 900).unwrap();
        let report = worker.poll_once("Bearer pg-worker-token").await.expect("poll PostgreSQL stop command");
        assert_eq!(report.claimed, 1);
        assert_eq!(report.acknowledged, 1);
        evidence.record("worker_stop_confirmed", json!({
            "claimed": report.claimed,
            "acknowledged": report.acknowledged,
            "worker_id": "pg-worker",
            "lease_fencing_used": true
        }));
        let state = store.job_state_for_testing("tenant-pg", &job_id).await.expect("read job state");
        assert_eq!(state.as_deref(), Some("cancelled"));
        let counts = store.counts().await.expect("read durable PostgreSQL counts");
        assert_eq!(counts.worker_stop_acks, 1);
        evidence.record("durable_acknowledgement_committed", json!({
            "job_id": job_id,
            "event_id": event_id,
            "job_state": state,
            "worker_stop_acks": counts.worker_stop_acks
        }));
        evidence.flush().expect("flush source-SHA-pinned worker lifecycle evidence");
    }
}
