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
use uuid::Uuid;

use crate::{
    storage::{OutboxEvent, StorageResult, V01PostgresStore},
    v01::{Authorization, Authorizer, Principal, PrincipalResolver},
};

const DEFAULT_CLAIM_LIMIT: i64 = 16;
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
}

#[async_trait]
pub trait WorkerStore: Send + Sync {
    async fn claim_stop_commands(
        &self, tenant_id: &str, worker_id: &str, limit: i64,
        lease_millis: i64, now_millis: i64,
    ) -> StorageResult<Vec<OutboxEvent>>;
    async fn renew_stop_lease(
        &self, event_id: &str, tenant_id: &str, worker_id: &str,
        lease_token: i64, lease_millis: i64, now_millis: i64,
    ) -> StorageResult<bool>;
    async fn acknowledge_stop(
        &self, event_id: &str, tenant_id: &str, target_job_id: &str,
        cancellation_generation: i64, worker_id: &str, lease_token: i64,
        acknowledgement_id: &str, now_millis: i64,
    ) -> StorageResult<Value>;
}

#[async_trait]
impl WorkerStore for V01PostgresStore {
    async fn claim_stop_commands(&self, tenant_id: &str, worker_id: &str, limit: i64, lease_millis: i64, now_millis: i64) -> StorageResult<Vec<OutboxEvent>> {
        self.claim_worker_stop_commands(tenant_id, worker_id, limit, lease_millis, now_millis).await
    }

    async fn renew_stop_lease(&self, event_id: &str, tenant_id: &str, worker_id: &str, lease_token: i64, lease_millis: i64, now_millis: i64) -> StorageResult<bool> {
        self.renew_worker_stop_lease(event_id, tenant_id, worker_id, lease_token, lease_millis, now_millis).await
    }

    async fn acknowledge_stop(&self, event_id: &str, tenant_id: &str, target_job_id: &str, cancellation_generation: i64, worker_id: &str, lease_token: i64, acknowledgement_id: &str, now_millis: i64) -> StorageResult<Value> {
        self.acknowledge_worker_stop(event_id, tenant_id, target_job_id, cancellation_generation, worker_id, lease_token, acknowledgement_id, now_millis).await
    }
}

#[async_trait]
pub trait ExecutionHandle: Send + Sync {
    /// Ask the exact execution generation to stop. This is not itself proof of termination.
    async fn request_stop(&self, cancellation_generation: i64) -> Result<(), String>;
    /// Resolve true only after the underlying task/process is terminal and joined/reaped.
    async fn wait_terminated(&self, cancellation_generation: i64) -> Result<bool, String>;
}

pub trait ExecutionRegistry: Send + Sync {
    fn resolve(&self, tenant_id: &str, job_id: &str, cancellation_generation: i64) -> Option<Arc<dyn ExecutionHandle>>;
}

/// Thread-safe registry for active execution handles. Keys include the
/// cancellation generation so a late acknowledgement cannot stop a newer run.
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
        handles.insert((tenant_id, job_id, generation), handle);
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
        self.handles.read().ok()?.get(&(tenant_id.to_owned(), job_id.to_owned(), generation)).cloned()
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
                true => report.acknowledged += 1,
                false => report.deferred += 1,
            }
        }
        Ok(report)
    }

    async fn process_command(&self, principal: &Principal, event: &OutboxEvent) -> Result<bool, WorkerError> {
        if event.operation_id != "jobs.stop" {
            return Err(WorkerError::InvalidCommand);
        }
        let payload = event.payload.get("payload").ok_or(WorkerError::InvalidCommand)?;
        let job_id = payload.get("job_id").and_then(Value::as_str).ok_or(WorkerError::InvalidCommand)?;
        let generation = payload.get("cancellation_generation").and_then(Value::as_i64).filter(|value| *value > 0).ok_or(WorkerError::InvalidCommand)?;
        if self.authorizer.authorize(principal, &format!("/jobs/{job_id}/stop"), "jobs.stop") != Authorization::Allow {
            return Err(WorkerError::Forbidden);
        }
        let Some(handle) = self.registry.resolve(&principal.tenant_id, job_id, generation) else {
            // The execution may be on another process or already gone. Never
            // turn an absent handle into a false terminal acknowledgement.
            return Ok(false);
        };
        handle.request_stop(generation).await.map_err(WorkerError::Execution)?;
        let renew_interval = (Duration::from_millis(self.lease_millis as u64) / 3).max(MIN_RENEW_INTERVAL);
        loop {
            match timeout(renew_interval, handle.wait_terminated(generation)).await {
                Ok(Ok(true)) => break,
                Ok(Ok(false)) | Err(_) => {
                    let renewed = self.store.renew_stop_lease(
                        &event.event_id, &principal.tenant_id, &principal.principal_id,
                        event.lease_token, self.lease_millis, now_millis()?,
                    ).await.map_err(|error| WorkerError::Storage(error.to_string()))?;
                    if !renewed {
                        return Ok(false);
                    }
                }
                Ok(Err(error)) => return Err(WorkerError::Execution(error)),
            }
        }
        let acknowledgement_id = Uuid::new_v4().to_string();
        self.store.acknowledge_stop(
            &event.event_id, &principal.tenant_id, job_id, generation,
            &principal.principal_id, event.lease_token, &acknowledgement_id, now_millis()?,
        ).await.map_err(|error| WorkerError::Storage(error.to_string()))?;
        Ok(true)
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
