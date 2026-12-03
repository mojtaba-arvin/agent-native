//! Durable v0.1 job execution host. Only the server-authored
//! `items.rebuild` operation is executable; durable payloads are data, never
//! commands or code.

use std::{collections::BTreeMap, sync::Arc, time::Duration};

use async_trait::async_trait;
use tokio::{sync::watch, task::JoinSet, time::sleep};

use crate::{
    storage::{ClaimedJobEvent, V01PostgresStore},
    v01::{Authorizer, Authorization, PrincipalResolver},
    v01_product::V01CapabilityAuthorizer,
    worker::{AuthenticatedWorkerAdapter, ExecutionHandle, InMemoryExecutionRegistry, WorkerStore},
};

const CLAIM_LIMIT: i64 = 4;
const MAX_ACTIVE_EXECUTIONS: usize = 16;
const LEASE_MILLIS: i64 = 30_000;
const POLL_INTERVAL: Duration = Duration::from_millis(500);

struct RunningExecution {
    cancel: watch::Sender<bool>,
    done: watch::Receiver<bool>,
    store: Arc<V01PostgresStore>,
    tenant_id: String,
    job_id: String,
    execution_generation: i64,
}

#[async_trait]
impl ExecutionHandle for RunningExecution {
    async fn request_stop(&self, cancellation_generation: i64) -> Result<(), String> {
        let current = self.store.current_cancellation_generation(
            &self.tenant_id, &self.job_id, cancellation_generation, self.execution_generation,
        ).await.map_err(|_| "cancellation_generation_lookup_failed".to_owned())?;
        if !current {
            return Err("stale_cancellation_generation".to_owned());
        }
        if *self.done.borrow() {
            return Ok(());
        }
        if self.cancel.send(true).is_ok() || *self.done.borrow() {
            Ok(())
        } else {
            Err("execution_already_terminated".to_owned())
        }
    }

    async fn wait_terminated(&self, _cancellation_generation: i64) -> Result<bool, String> {
        let mut done = self.done.clone();
        loop {
            if *done.borrow() {
                return Ok(true);
            }
            if done.changed().await.is_err() {
                return Ok(true);
            }
        }
    }
}

/// Authenticated, tenant-scoped supervisor for the registered v0.1 operation.
/// The bearer token is resolved by the same verifier and capability authorizer
/// used by the HTTP and stop-command paths.
pub struct JobExecutionSupervisor {
    store: Arc<V01PostgresStore>,
    resolver: Arc<dyn PrincipalResolver>,
    authorizer: Arc<dyn Authorizer>,
    registry: Arc<InMemoryExecutionRegistry>,
    authorization: String,
    poll_interval: Duration,
}

impl JobExecutionSupervisor {
    pub fn new(
        store: Arc<V01PostgresStore>,
        resolver: Arc<dyn PrincipalResolver>,
        registry: Arc<InMemoryExecutionRegistry>,
        bearer_token: String,
    ) -> Result<Self, &'static str> {
        if bearer_token.trim().is_empty() || bearer_token.contains('\n') || bearer_token.contains('\r') {
            return Err("invalid_worker_bearer_token");
        }
        Ok(Self {
            store,
            resolver,
            authorizer: Arc::new(V01CapabilityAuthorizer),
            registry,
            authorization: format!("Bearer {bearer_token}"),
            poll_interval: POLL_INTERVAL,
        })
    }

    /// Override the poll cadence for deterministic integration tests and
    /// controlled deployments. Production defaults to the fixed 500ms cadence.
    pub fn with_poll_interval(mut self, interval: Duration) -> Self {
        if !interval.is_zero() {
            self.poll_interval = interval;
        }
        self
    }

    fn authenticated_principal(&self) -> Result<crate::v01::Principal, &'static str> {
        let mut headers = BTreeMap::new();
        headers.insert("authorization".to_owned(), self.authorization.clone());
        let principal = self.resolver.resolve(&headers).map_err(|_| "worker_unauthenticated")?
            .ok_or("worker_unauthenticated")?;
        if principal.principal_id.trim().is_empty() || principal.tenant_id.trim().is_empty() {
            return Err("worker_unauthenticated");
        }
        if self.authorizer.authorize(&principal, "/jobs", "jobs.submit") != Authorization::Allow
            || self.authorizer.authorize(&principal, "/jobs", "jobs.stop") != Authorization::Allow
        {
            return Err("worker_capability_denied");
        }
        Ok(principal)
    }

    pub async fn run(self, mut shutdown: watch::Receiver<bool>) -> Result<(), &'static str> {
        let principal = self.authenticated_principal()?;
        let worker_id = principal.principal_id.clone();
        let stop_adapter = AuthenticatedWorkerAdapter::new(
            Arc::clone(&self.store) as Arc<dyn WorkerStore>,
            Arc::clone(&self.resolver),
            Arc::clone(&self.authorizer),
            Arc::clone(&self.registry) as Arc<dyn crate::worker::ExecutionRegistry>,
        );
        let mut tasks = JoinSet::new();
        let mut stopped = false;

        loop {
            if *shutdown.borrow() {
                stopped = true;
                break;
            }

            // Stop commands are processed by the authenticated adapter. It
            // acknowledges only after the exact live handle confirms exit.
            if let Err(_error) = stop_adapter.poll_once(&self.authorization).await {
                // Do not log credentials, tenant IDs, job IDs, or payloads.
                eprintln!("v0.1 worker stop-command poll failed");
            }

            let available = MAX_ACTIVE_EXECUTIONS.saturating_sub(tasks.len());
            if available > 0 {
                let claim_limit = CLAIM_LIMIT.min(available as i64);
                match self.store.claim_jobs(&principal.tenant_id, &worker_id, claim_limit, LEASE_MILLIS).await {
                    Ok(claimed) => {
                        for claim in claimed {
                            let store = Arc::clone(&self.store);
                            let registry = Arc::clone(&self.registry);
                            let tenant_id = principal.tenant_id.clone();
                            let worker = worker_id.clone();
                            let task_shutdown = shutdown.clone();
                            tasks.spawn(async move {
                                run_claimed_job(store, registry, tenant_id, worker, claim, task_shutdown).await;
                            });
                        }
                    }
                    Err(_error) => eprintln!("v0.1 job claim failed"),
                }
            }

            while let Some(result) = tasks.try_join_next() { if result.is_err() { eprintln!("v0.1 worker task join failed"); } }
            tokio::select! {
                _ = sleep(self.poll_interval) => {},
                changed = shutdown.changed() => {
                    if changed.is_err() || *shutdown.borrow() {
                        stopped = true;
                        break;
                    }
                }
            }
        }

        if stopped {
            // Stop claiming and allow current bounded page transactions to
            // return. Unfinished jobs remain non-terminal and are reclaimed
            // after their leases expire on the next process start.
            while tasks.join_next().await.is_some() {}
            // A cancellation may have committed just before shutdown. The
            // completed task keeps its handle registered until this final
            // authenticated acknowledgement pass.
            for _ in 0..MAX_ACTIVE_EXECUTIONS {
                match stop_adapter.poll_once(&self.authorization).await {
                    Ok(report) if report.acknowledged > 0 => {}
                    Ok(_) => break,
                    Err(_error) => {
                        eprintln!("v0.1 worker final stop acknowledgement failed");
                        break;
                    }
                }
            }
        }
        Ok(())
    }
}

async fn run_claimed_job(
    store: Arc<V01PostgresStore>,
    registry: Arc<InMemoryExecutionRegistry>,
    tenant_id: String,
    worker_id: String,
    claim: ClaimedJobEvent,
    shutdown: watch::Receiver<bool>,
) {
    let job_id = claim.event.job_id.clone();
    let execution_generation = claim.execution_generation;
    let (cancel_tx, mut cancel_rx) = watch::channel(false);
    let (done_tx, done_rx) = watch::channel(false);
    let handle = Arc::new(RunningExecution {
        cancel: cancel_tx,
        done: done_rx,
        store: Arc::clone(&store),
        tenant_id: tenant_id.clone(),
        job_id: job_id.clone(),
        execution_generation,
    });

    // Register by the exact durable execution generation so a stop command
    // cannot resolve a stale handle from an earlier claim of the same job.
    if registry.register(tenant_id.clone(), job_id.clone(), execution_generation, handle).is_err() {
        eprintln!("v0.1 execution handle registration failed");
        let _ = done_tx.send(true);
        return;
    }

    loop {
        if *shutdown.borrow() || *cancel_rx.borrow() {
            break;
        }
        let page = store.run_items_rebuild_page(&claim.event, &worker_id, execution_generation).await;
        match page {
            Ok(outcome) if outcome.finished => break,
            Ok(_) => {
                let renewed = store.renew_job_lease(
                    &claim.event.event_id,
                    &tenant_id,
                    &worker_id,
                    claim.event.lease_token,
                    execution_generation,
                    LEASE_MILLIS,
                ).await;
                if !matches!(renewed, Ok(true)) {
                    break;
                }
            }
            Err(_error) => {
                // The durable lease is allowed to expire and be reclaimed.
                // Never manufacture a terminal result from an executor error.
                eprintln!("v0.1 items rebuild page failed");
                break;
            }
        }
    }

    let _ = done_tx.send(true);
    match store.pending_cancellation_generation(&tenant_id, &job_id, execution_generation).await {
        Ok(Some(_)) | Err(_) => {
            // Keep the terminal handle registered until the authenticated stop
            // adapter acknowledges the exact cancellation generation.
        }
        Ok(None) => {
            let _ = registry.unregister(&tenant_id, &job_id, execution_generation);
        }
    }
}
