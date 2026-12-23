//! Durable v0.1 job execution host. Only the server-authored
//! `items.rebuild` operation is executable; durable payloads are data, never
//! commands or code.

use std::{collections::BTreeMap, sync::Arc, time::{Duration, Instant}};

use async_trait::async_trait;
use tokio::{sync::watch, task::JoinSet, time::sleep};

use crate::{
    storage::{ClaimedJobEvent, V01PostgresStore},
    v01::{Authorizer, Authorization, PrincipalResolver},
    v01_product::V01CapabilityAuthorizer,
    worker::{AuthenticatedWorkerAdapter, ExecutionHandle, InMemoryExecutionRegistry, WorkerStore},
    worker_observability::WorkerObservability,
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
    observability: Arc<WorkerObservability>,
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
            observability: Arc::new(WorkerObservability::default()),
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

    pub fn with_observability(mut self, observability: Arc<WorkerObservability>) -> Self {
        self.observability = observability;
        self
    }

    pub fn observability(&self) -> Arc<WorkerObservability> {
        Arc::clone(&self.observability)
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
            match stop_adapter.poll_once(&self.authorization).await {
                Ok(report) => self.observability.observe_cancellation(
                            report.acknowledged,
                            report.deferred_cancelled,
                            report.deferred_lease_lost,
                            report.deferred_timeout,
                            report.deferred_database,
                            0,
                        ),
                Err(_error) => {
                    // Do not log credentials, tenant IDs, job IDs, or payloads.
                    eprintln!("v0.1 worker stop-command poll failed");
                }
            }

            let available = MAX_ACTIVE_EXECUTIONS.saturating_sub(tasks.len());
            if available > 0 {
                let claim_limit = CLAIM_LIMIT.min(available as i64);
                match self.store.claim_jobs(&principal.tenant_id, &worker_id, claim_limit, LEASE_MILLIS).await {
                    Ok(claimed) => {
                        self.observability.observe_claim(claimed.len(), true);
                        for claim in claimed {
                            if claim.event.lease_token > 1 { self.observability.observe_reclaim(); }
                            self.observability.execution_started();
                            let store = Arc::clone(&self.store);
                            let registry = Arc::clone(&self.registry);
                            let tenant_id = principal.tenant_id.clone();
                            let worker = worker_id.clone();
                            let task_shutdown = shutdown.clone();
                            let observability = Arc::clone(&self.observability);
                            tasks.spawn(async move {
                                run_claimed_job(store, registry, tenant_id, worker, claim, task_shutdown, observability).await;
                            });
                        }
                    }
                    Err(_error) => {
                        self.observability.observe_claim(0, false);
                        eprintln!("v0.1 job claim failed");
                    },
                }
            }

            while let Some(result) = tasks.try_join_next() {
                if result.is_err() {
                    self.observability.execution_task_failed();
                    eprintln!("v0.1 worker task join failed");
                }
            }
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
            self.observability.begin_drain();
            // Stop claiming and allow current bounded page transactions to
            // return. Unfinished jobs remain non-terminal and are reclaimed
            // after their leases expire on the next process start.
            while let Some(result) = tasks.join_next().await {
                if result.is_err() { self.observability.execution_task_failed(); }
            }
            self.observability.finish_drain(self.observability.active_executions());
            // A cancellation may have committed just before shutdown. The
            // completed task keeps its handle registered until this final
            // authenticated acknowledgement pass.
            for _ in 0..MAX_ACTIVE_EXECUTIONS {
                match stop_adapter.poll_once(&self.authorization).await {
                    Ok(report) => {
                        self.observability.observe_cancellation(
                            report.acknowledged,
                            report.deferred_cancelled,
                            report.deferred_lease_lost,
                            report.deferred_timeout,
                            report.deferred_database,
                            0,
                        );
                        if report.acknowledged == 0 { break; }
                    }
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
    observability: Arc<WorkerObservability>,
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

    let execution_started = Instant::now();
    let mut execution_succeeded = false;
    loop {
        if *shutdown.borrow() || *cancel_rx.borrow() {
            break;
        }
        let page = store.run_items_rebuild_page(&claim.event, &worker_id, execution_generation).await;
        match page {
            Ok(outcome) if outcome.finished => { execution_succeeded = true; break; },
            Ok(_) => {
                let renewed = store.renew_job_lease(
                    &claim.event.event_id,
                    &tenant_id,
                    &worker_id,
                    claim.event.lease_token,
                    execution_generation,
                    LEASE_MILLIS,
                ).await;
                let lease_renewed = matches!(&renewed, Ok(true));
                observability.observe_lease_renewal(lease_renewed, renewed.is_err());
                if !lease_renewed {
                    break;
                }
                #[cfg(any(test, feature = "e002test"))]
                pause_after_page_for_process_crash_test().await;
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
    observability.execution_finished(execution_started.elapsed(), execution_succeeded);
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


#[cfg(any(test, feature = "e002test"))]
async fn pause_after_page_for_process_crash_test() {
    let Ok(marker) = std::env::var("E002_RUST_CRASH_PAUSE_MARKER") else {
        return;
    };
    let lock = format!("{marker}.lock");
    loop {
        match std::fs::create_dir(&lock) {
            Ok(()) => break,
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                sleep(Duration::from_millis(5)).await;
            }
            Err(_) => panic!("create Rust process-crash marker lock"),
        }
    }
    let count_path = format!("{marker}.count");
    let previous = std::fs::read_to_string(&count_path).unwrap_or_default();
    let count = previous.trim().parse::<u64>().unwrap_or(0) + 1;
    std::fs::write(&count_path, count.to_string())
        .expect("write Rust process-crash marker count");
    std::fs::write(&marker, format!("page-committed:{count}"))
        .expect("write Rust process-crash marker after durable page commit");
    std::fs::remove_dir(&lock).expect("remove Rust process-crash marker lock");

    let limit = std::env::var("E002_CRASH_PAUSE_LIMIT")
        .ok()
        .and_then(|value| value.parse::<u64>().ok())
        .unwrap_or(0);
    if limit > 0 && count > limit {
        return;
    }
    loop {
        sleep(Duration::from_secs(60)).await;
    }
}

#[cfg(test)]
mod postgres_supervisor_tests {
    use super::{InMemoryExecutionRegistry, JobExecutionSupervisor};
    use crate::{
        lifecycle_evidence::LifecycleEvidence,
        storage::V01PostgresStore,
        v01::{CapabilityGrant, Principal, RawRequest},
        v01_product::{V01CapabilityAuthorizer, V01CommandHandler, V01RequestValidator},
        worker::{AuthenticatedWorkerAdapter, ExecutionRegistry, WorkerStore},
    };
    use serde_json::json;
    use std::{
        collections::BTreeMap,
        env,
        process::{Command, Stdio},
        sync::Arc,
        time::{Duration, SystemTime, UNIX_EPOCH},
    };
    use tokio::{sync::watch, time::{sleep, timeout}};
    use tokio_postgres::{Client, NoTls};
    use uuid::Uuid;

    struct WorkerResolver {
        worker_id: String,
    }

    impl crate::v01::PrincipalResolver for WorkerResolver {
        fn resolve(
            &self,
            headers: &BTreeMap<String, String>,
        ) -> Result<Option<Principal>, ()> {
            if headers.get("authorization").map(String::as_str) != Some("Bearer worker-token") {
                return Ok(None);
            }
            Ok(Some(Principal {
                principal_id: self.worker_id.clone(),
                tenant_id: "tenant-a".to_owned(),
                expires_at: i64::MAX,
                grants: vec![
                    CapabilityGrant {
                        capability: "jobs.submit".to_owned(),
                        resource_prefix: "/jobs".to_owned(),
                        expires_at: None,
                    },
                    CapabilityGrant {
                        capability: "jobs.submit".to_owned(),
                        resource_prefix: "/items/rebuild".to_owned(),
                        expires_at: None,
                    },
                    CapabilityGrant {
                        capability: "jobs.stop".to_owned(),
                        resource_prefix: "/jobs".to_owned(),
                        expires_at: None,
                    },
                ],
            }))
        }
    }

    async fn connect_test_database(dsn: &str, schema: &str) -> Client {
        let (client, connection) = tokio_postgres::connect(dsn, NoTls)
            .await
            .expect("connect raw PostgreSQL lifecycle client");
        tokio::spawn(async move {
            if let Err(error) = connection.await {
                eprintln!("raw lifecycle PostgreSQL connection ended: {error}");
            }
        });
        client
            .batch_execute(&format!("SET search_path TO \"{schema}\""))
            .await
            .expect("set lifecycle schema search path");
        client
    }

    async fn seed_items(client: &Client, start: i64, end: i64) {
        client
            .execute(
                "INSERT INTO e002_v01_items(item_id,tenant_id,name,created_at) SELECT gen_random_uuid(),'tenant-a','rust-supervisor-' || value,value FROM generate_series($1::bigint,$2::bigint) AS value",
                &[&start, &end],
            )
            .await
            .expect("seed Rust supervisor items");
    }

    async fn admit_rebuild_job_with_key(
        store: &V01PostgresStore,
        label: &str,
    ) -> (String, String) {
        let idempotency_key = format!("rust-supervisor-{label}-{}", Uuid::new_v4());
        let request = RawRequest {
            method: "POST".to_owned(),
            route: "/items/rebuild".to_owned(),
            capability: "jobs.submit".to_owned(),
            headers: BTreeMap::from([(
                "authorization".to_owned(),
                "Bearer worker-token".to_owned(),
            )]),
            path_parameters: BTreeMap::new(),
            body: b"{}".to_vec(),
            idempotency_operation: Some("jobs.submit".to_owned()),
            idempotency_key: Some(idempotency_key.clone()),
        };
        let response = crate::v01::process_request(
            request,
            &WorkerResolver {
                worker_id: "worker-a".to_owned(),
            },
            &V01CapabilityAuthorizer,
            &V01RequestValidator,
            Arc::new(V01CommandHandler),
            store,
        )
        .await;
        assert_eq!(
            response.status, 202,
            "admit Rust supervisor job through the v0.1 HTTP lifecycle: {:?}",
            response.body
        );
        let job_id = response.body["data"]["id"]
            .as_str()
            .expect("admission returns job id")
            .to_owned();
        (job_id, idempotency_key)
    }

    async fn admit_rebuild_job(store: &V01PostgresStore, label: &str) -> String {
        admit_rebuild_job_with_key(store, label).await.0
    }

    async fn wait_job_state(
        client: &Client,
        schema: &str,
        job_id: &str,
        expected: &str,
        wait: Duration,
    ) -> (String, i64, i64) {
        let result = timeout(wait, async {
            loop {
                let row = client
                    .query_one(
                        &format!(
                            "SELECT state,execution_generation,attempt_count FROM \"{schema}\".e002_jobs WHERE job_id=$1::text::uuid"
                        ),
                        &[&job_id],
                    )
                    .await
                    .expect("read Rust supervisor job state");
                let state: String = row.get(0);
                let generation: i64 = row.get(1);
                let attempts: i64 = row.get(2);
                if state == expected {
                    return (state, generation, attempts);
                }
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await;
        match result {
            Ok(state) => state,
            Err(_) => {
                let row = client
                    .query_one(
                        &format!(
                            "SELECT j.state,j.execution_generation,j.attempt_count,o.lease_owner,o.lease_token,o.lease_until,o.delivered_at FROM \"{schema}\".e002_jobs j JOIN \"{schema}\".e002_outbox o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id WHERE j.job_id=$1::text::uuid"
                        ),
                        &[&job_id],
                    )
                    .await
                    .expect("read Rust supervisor timeout diagnostics");
                let state: String = row.get(0);
                let generation: i64 = row.get(1);
                let attempts: i64 = row.get(2);
                let lease_owner: Option<String> = row.get(3);
                let lease_token: i64 = row.get(4);
                let lease_until: Option<i64> = row.get(5);
                let delivered_at: Option<i64> = row.get(6);
                panic!(
                    "Rust supervisor job state deadline: expected={expected} state={state} generation={generation} attempts={attempts} lease_owner={lease_owner:?} lease_token={lease_token} lease_until={lease_until:?} delivered_at={delivered_at:?}"
                );
            }
        }
    }

    async fn wait_job_progress(client: &Client, schema: &str, job_id: &str) -> i64 {
        timeout(Duration::from_secs(10), async {
            loop {
                let row = client
                    .query_opt(
                        &format!(
                            "SELECT processed_items FROM \"{schema}\".e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"
                        ),
                        &[&job_id],
                    )
                    .await
                    .expect("read Rust rebuild progress");
                if let Some(row) = row {
                    let processed: i64 = row.get(0);
                    if processed > 0 {
                        return processed;
                    }
                }
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .expect("Rust supervisor did not commit a page")
    }

    async fn new_supervisor(
        store: Arc<V01PostgresStore>,
        worker_id: &str,
        registry: Arc<InMemoryExecutionRegistry>,
    ) -> JobExecutionSupervisor {
        JobExecutionSupervisor::new(
            store,
            Arc::new(WorkerResolver {
                worker_id: worker_id.to_owned(),
            }),
            registry,
            "worker-token".to_owned(),
        )
        .expect("construct Rust execution supervisor")
        .with_poll_interval(Duration::from_millis(10))
    }

    #[tokio::test]
    async fn rust_supervisor_process_crash_helper() {
        if env::var("E002_RUST_CRASH_HELPER").ok().as_deref() != Some("1") {
            return;
        }
        let dsn = env::var("E002_RUST_CRASH_DSN").expect("crash helper PostgreSQL DSN");
        let schema = env::var("E002_RUST_CRASH_SCHEMA").expect("crash helper schema");
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, &schema, 4)
                .await
                .expect("connect crash helper Rust supervisor store"),
        );
        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let supervisor = new_supervisor(Arc::clone(&store), "worker-crash", registry).await;
        let (_shutdown_tx, shutdown_rx) = watch::channel(false);
        let _supervisor_task = tokio::spawn(supervisor.run(shutdown_rx));
        // The test-only page hook writes the marker and deliberately blocks
        // the worker after a committed page. The parent test SIGKILLs this
        // entire process to exercise PostgreSQL lease recovery after a crash.
        loop {
            sleep(Duration::from_secs(60)).await;
        }
    }

    #[tokio::test]
    async fn rust_supervisor_process_crash_recovery() {
        let Ok(dsn) = env::var("AGENT_NATIVE_E002_POSTGRES_DSN") else {
            eprintln!("skipping Rust supervisor process-crash evidence: PostgreSQL DSN not configured");
            return;
        };
        let schema = format!(
            "e002_rust_crash_{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        );
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, &schema, 4)
                .await
                .expect("initialize Rust process-crash PostgreSQL schema"),
        );
        let client = connect_test_database(&dsn, &schema).await;
        let postgres_version = store
            .server_version_for_testing()
            .await
            .expect("read Rust process-crash PostgreSQL version");
        let mut evidence = LifecycleEvidence::new(
            "rust_supervisor_process_crash_recovery",
            &schema,
            postgres_version,
        );

        seed_items(&client, 1, 5_250).await;
        let (job_id, idempotency_key) =
            admit_rebuild_job_with_key(&store, "process-crash").await;
        evidence.record("job_admitted", json!({"job_id":job_id,"attempt_count":1}));

        let marker = env::temp_dir().join(format!("e002-rust-crash-{}.marker", Uuid::new_v4()));
        let _ = std::fs::remove_file(&marker);
        let executable = env::current_exe().expect("resolve Rust test executable");
        let mut child = Command::new(executable)
            .arg("rust_supervisor_process_crash_helper")
            .arg("--nocapture")
            .env("E002_RUST_CRASH_HELPER", "1")
            .env("E002_RUST_CRASH_DSN", &dsn)
            .env("E002_RUST_CRASH_SCHEMA", &schema)
            .env("E002_RUST_CRASH_JOB_ID", &job_id)
            .env("E002_RUST_CRASH_PAUSE_MARKER", marker.to_string_lossy().to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("spawn isolated Rust supervisor process");

        let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
        loop {
            if marker.is_file() {
                break;
            }
            if let Some(status) = child.try_wait().expect("poll crash helper process") {
                panic!("crash helper exited before its durable-page marker: {status}");
            }
            if tokio::time::Instant::now() >= deadline {
                let _ = child.kill();
                let _ = child.wait();
                panic!("crash helper did not commit a page before the deadline");
            }
            sleep(Duration::from_millis(10)).await;
        }

        let (state_before, generation_before, attempts_before) =
            wait_job_state(&client, &schema, &job_id, "running", Duration::from_secs(5)).await;
        assert_eq!(state_before, "running");
        assert_eq!(generation_before, 1);
        assert_eq!(attempts_before, 1);
        let processed_before: i64 = client
            .query_one(
                &format!(
                    "SELECT processed_items FROM \"{schema}\".e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"
                ),
                &[&job_id],
            )
            .await
            .expect("read durable pre-crash page cursor")
            .get(0);
        assert!(processed_before > 0 && processed_before < 5_250);
        evidence.record(
            "page_committed_before_process_crash",
            json!({"processed_items":processed_before,"execution_generation":generation_before,"attempt_count":attempts_before}),
        );

        let child_pid = child.id();
        child.kill().expect("SIGKILL Rust worker process");
        let child_status = child.wait().expect("reap killed Rust worker process");
        assert!(!child_status.success(), "crash helper unexpectedly exited cleanly");
        evidence.record(
            "worker_process_killed",
            json!({"worker_pid":child_pid,"kill_confirmed":true,"job_state":"running"}),
        );

        let (state_after_crash, generation_after_crash, attempts_after_crash) =
            wait_job_state(&client, &schema, &job_id, "running", Duration::from_secs(5)).await;
        assert_eq!(state_after_crash, "running");
        assert_eq!(generation_after_crash, generation_before);
        assert_eq!(attempts_after_crash, attempts_before);
        client
            .execute(
                &format!(
                    "UPDATE \"{schema}\".e002_outbox SET lease_until=0,lease_owner=NULL WHERE job_id=$1::text::uuid AND operation_id='jobs.submit' AND delivered_at IS NULL"
                ),
                &[&job_id],
            )
            .await
            .expect("expire lease left by crashed Rust worker");
        evidence.record(
            "crashed_worker_lease_expired",
            json!({"previous_generation":generation_after_crash,"previous_attempt_count":attempts_after_crash}),
        );

        let restart_registry = Arc::new(InMemoryExecutionRegistry::default());
        let restart_supervisor =
            new_supervisor(Arc::clone(&store), "worker-restart", Arc::clone(&restart_registry)).await;
        let (restart_tx, restart_rx) = watch::channel(false);
        let restart_task = tokio::spawn(restart_supervisor.run(restart_rx));
        let (final_state, final_generation, final_attempts) =
            wait_job_state(&client, &schema, &job_id, "completed", Duration::from_secs(90)).await;
        assert_eq!(final_state, "completed");
        assert_eq!(final_generation, generation_before + 1);
        assert_eq!(final_attempts, attempts_before + 1);

        let run = client
            .query_one(
                &format!(
                    "SELECT revision,processed_items,state FROM \"{schema}\".e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"
                ),
                &[&job_id],
            )
            .await
            .expect("read recovered rebuild run");
        let revision: i64 = run.get(0);
        let processed_after: i64 = run.get(1);
        let run_state: String = run.get(2);
        assert_eq!(processed_after, 5_250, "recovery must resume from the durable cursor");
        assert_eq!(run_state, "completed");

        let projection_rows: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_v01_item_catalog_projection WHERE tenant_id='tenant-a' AND revision=$1"
                ),
                &[&revision],
            )
            .await
            .expect("count recovered projection rows")
            .get(0);
        assert_eq!(projection_rows, 5_250, "recovery must not duplicate or omit projection rows");

        let rebuild_runs: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_v01_item_catalog_rebuild_runs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"
                ),
                &[&job_id],
            )
            .await
            .expect("count recovered rebuild runs")
            .get(0);
        assert_eq!(rebuild_runs, 1, "recovery must resume the original rebuild run");

        let delivered_events: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_outbox WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND delivered_at IS NOT NULL"
                ),
                &[&job_id],
            )
            .await
            .expect("count delivered recovered job events")
            .get(0);
        assert_eq!(delivered_events, 1);

        let worker_results: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_worker_job_results WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"
                ),
                &[&job_id],
            )
            .await
            .expect("count recovered worker results")
            .get(0);
        assert_eq!(worker_results, 1);

        evidence.record(
            "lease_reclaimed_after_process_restart",
            json!({"execution_generation":final_generation,"attempt_count":final_attempts}),
        );
        evidence.record(
            "job_completed_after_process_restart",
            json!({"job_state":final_state,"processed_items":processed_after,"projection_rows":projection_rows}),
        );
        evidence.record(
            "recovery_integrity_verified",
            json!({"rebuild_runs":rebuild_runs,"delivered_events":delivered_events,"worker_results":worker_results}),
        );

        let replay_request = RawRequest {
            method: "POST".to_owned(),
            route: "/items/rebuild".to_owned(),
            capability: "jobs.submit".to_owned(),
            headers: BTreeMap::from([(
                "authorization".to_owned(),
                "Bearer worker-token".to_owned(),
            )]),
            path_parameters: BTreeMap::new(),
            body: b"{}".to_vec(),
            idempotency_operation: Some("jobs.submit".to_owned()),
            idempotency_key: Some(idempotency_key),
        };
        let replay_response = crate::v01::process_request(
            replay_request,
            &WorkerResolver {
                worker_id: "worker-replay".to_owned(),
            },
            &V01CapabilityAuthorizer,
            &V01RequestValidator,
            Arc::new(V01CommandHandler),
            store.as_ref(),
        )
        .await;
        assert_eq!(replay_response.status, 202);
        assert_eq!(
            replay_response.body["data"]["id"].as_str(),
            Some(job_id.as_str()),
            "same-key replay after process restart must return the original job"
        );
        let jobs_after_replay: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_jobs WHERE tenant_id='tenant-a' AND operation_id='jobs.submit'"
                ),
                &[],
            )
            .await
            .expect("count jobs after idempotent replay")
            .get(0);
        let outbox_after_replay: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_outbox WHERE tenant_id='tenant-a' AND operation_id='jobs.submit'"
                ),
                &[],
            )
            .await
            .expect("count outbox events after idempotent replay")
            .get(0);
        assert_eq!(jobs_after_replay, 1, "replay must not create another job");
        assert_eq!(outbox_after_replay, 1, "replay must not create another outbox event");
        evidence.record(
            "idempotency_replay_after_process_restart",
            json!({"http_status":replay_response.status,"same_job":true,"jobs":jobs_after_replay,"outbox_events":outbox_after_replay}),
        );

        restart_tx.send(true).expect("signal restarted supervisor shutdown");
        timeout(Duration::from_secs(10), restart_task)
            .await
            .expect("restarted supervisor shutdown must be bounded")
            .expect("restarted supervisor task join")
            .expect("restarted supervisor run");
        evidence.flush().expect("flush Rust process-crash lifecycle evidence");
        let _ = std::fs::remove_file(&marker);
        drop(store);
        client
            .batch_execute(&format!("DROP SCHEMA IF EXISTS \"{schema}\" CASCADE"))
            .await
            .expect("drop Rust process-crash schema");
    }

    #[tokio::test]
    async fn rust_supervisor_postgres_lifecycle() {
        let Ok(dsn) = env::var("AGENT_NATIVE_E002_POSTGRES_DSN") else {
            eprintln!("skipping Rust supervisor lifecycle evidence: PostgreSQL DSN not configured");
            return;
        };
        let schema = format!(
            "e002_rust_supervisor_{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        );
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, &schema, 4)
                .await
                .expect("initialize Rust supervisor PostgreSQL schema"),
        );
        let client = connect_test_database(&dsn, &schema).await;
        let postgres_version = store
            .server_version_for_testing()
            .await
            .expect("read Rust supervisor PostgreSQL version");
        let mut evidence =
            LifecycleEvidence::new("rust_supervisor_postgres_lifecycle", &schema, postgres_version);

        seed_items(&client, 1, 250).await;
        let user_job_id = admit_rebuild_job(&store, "complete").await;
        evidence.record(
            "job_admitted",
            json!({"job_id":user_job_id,"admission":"durable_postgres"}),
        );

        let registry = Arc::new(InMemoryExecutionRegistry::default());
        let supervisor = new_supervisor(Arc::clone(&store), "worker-a", Arc::clone(&registry)).await;
        let (shutdown_tx, shutdown_rx) = watch::channel(false);
        let run_task = tokio::spawn(supervisor.run(shutdown_rx));
        sleep(Duration::from_millis(100)).await;
        if run_task.is_finished() {
            let result = run_task
                .await
                .expect("Rust supervisor task join before first job");
            panic!("Rust supervisor exited before claiming the first job: {result:?}");
        }
        let (_, generation, attempts) =
            wait_job_state(&client, &schema, &user_job_id, "completed", Duration::from_secs(30)).await;
        assert_eq!((generation, attempts), (1, 1));
        let process_identity = crate::process_identity::current_process_identity()
            .expect("read Rust supervisor process identity");
        let persisted_identity = client.query_one(
            &format!("SELECT execution_worker_id,execution_host_id,execution_pid_namespace,execution_boot_id,execution_pid,execution_start_token FROM \"{schema}\".e002_jobs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"),
            &[&user_job_id],
        ).await.expect("read persisted Rust execution process identity");
        let worker_id: String = persisted_identity.get(0);
        let host_id: String = persisted_identity.get(1);
        let namespace_id: String = persisted_identity.get(2);
        let boot_id: String = persisted_identity.get(3);
        let pid: i64 = persisted_identity.get(4);
        let start_token: String = persisted_identity.get(5);
        assert_eq!(worker_id, "worker-a");
        assert_eq!(host_id, process_identity.host_id);
        assert_eq!(namespace_id, process_identity.pid_namespace_id);
        assert_eq!(boot_id, process_identity.boot_id);
        assert_eq!(pid, process_identity.pid as i64);
        assert_eq!(start_token, process_identity.start_token);
        evidence.record("execution_process_identity_persisted", json!({"execution_generation":generation,"pid_namespace_id":namespace_id,"pid":pid,"start_token":start_token}));
        let unregister_deadline = tokio::time::Instant::now() + Duration::from_secs(5);
        while registry.resolve("tenant-a", &user_job_id, generation).is_some()
            && tokio::time::Instant::now() < unregister_deadline
        {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        assert!(
            registry.resolve("tenant-a", &user_job_id, generation).is_none(),
            "successful terminal execution must unregister its exact generation",
        );
        evidence.record(
            "job_completed",
            json!({"execution_generation":generation,"attempt_count":attempts}),
        );
        evidence.record(
            "execution_handle_unregistered",
            json!({"execution_generation":generation}),
        );

        seed_items(&client, 251, 5_250).await;
        let cancel_job_id = admit_rebuild_job(&store, "cancel").await;
        let (_, cancel_generation, _) =
            wait_job_state(&client, &schema, &cancel_job_id, "running", Duration::from_secs(10)).await;
        evidence.record(
            "execution_claimed",
            json!({"job_id":cancel_job_id,"execution_generation":cancel_generation}),
        );
        let event_id = Uuid::new_v4().to_string();
        let command_job_id = Uuid::new_v4().to_string();
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis() as i64;
        let updated = client
            .execute(
                &format!(
                    "UPDATE \"{schema}\".e002_jobs SET state='cancellation_requested',cancellation_generation=1 WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND state='running'"
                ),
                &[&cancel_job_id],
            )
            .await
            .expect("request Rust supervisor cancellation");
        assert_eq!(updated, 1, "cancellation must win the running-state transition");
        let command_payload = json!({
            "job_id": cancel_job_id,
            "cancellation_generation": 1,
            "execution_generation": 1,
            "terminal_state": "cancelled",
            "terminal_reason": "manual_cancellation"
        })
        .to_string();
        let outbox_payload = json!({
            "topic": "jobs.stop",
            "payload": {
                "job_id": cancel_job_id,
                "cancellation_generation": 1,
                "execution_generation": 1,
                "terminal_state": "cancelled",
                "terminal_reason": "manual_cancellation"
            }
        })
        .to_string();
        client
            .execute(
                &format!(
                    "INSERT INTO \"{schema}\".e002_jobs(job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES($1::text::uuid,'tenant-a','jobs.stop',$2,'queued',$3)"
                ),
                &[&command_job_id, &command_payload, &now],
            )
            .await
            .expect("create Rust supervisor stop command job");
        client
            .execute(
                &format!(
                    "INSERT INTO \"{schema}\".e002_outbox(event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES($1::text::uuid,'tenant-a','jobs.stop',$2::text::uuid,$3,$4)"
                ),
                &[&event_id, &command_job_id, &outbox_payload, &now],
            )
            .await
            .expect("create Rust supervisor stop outbox event");
        evidence.record(
            "stop_command_created",
            json!({"job_id":cancel_job_id,"event_id":event_id,"cancellation_generation":1}),
        );
        wait_job_state(
            &client,
            &schema,
            &cancel_job_id,
            "cancelled",
            Duration::from_secs(20),
        )
        .await;
        let acknowledgements: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM \"{schema}\".e002_worker_stop_acks WHERE job_id=$1::text::uuid"
                ),
                &[&cancel_job_id],
            )
            .await
            .expect("read Rust stop acknowledgement")
            .get(0);
        assert_eq!(acknowledgements, 1);
        assert!(
            registry.resolve("tenant-a", &cancel_job_id, cancel_generation).is_none(),
            "cancelled execution must unregister only after durable acknowledgement",
        );
        evidence.record(
            "worker_stop_confirmed",
            json!({"job_id":cancel_job_id,"acknowledged":true}),
        );
        evidence.record(
            "durable_acknowledgement_committed",
            json!({"job_id":cancel_job_id,"acknowledgement_count":acknowledgements,"terminal_state":"cancelled"}),
        );

        let shutdown_job_id = admit_rebuild_job(&store, "shutdown").await;
        let (_, shutdown_generation, shutdown_attempts) =
            wait_job_state(&client, &schema, &shutdown_job_id, "running", Duration::from_secs(10)).await;
        let processed = wait_job_progress(&client, &schema, &shutdown_job_id).await;
        evidence.record(
            "shutdown_job_claimed",
            json!({"job_id":shutdown_job_id,"execution_generation":shutdown_generation,"processed_items":processed}),
        );
        shutdown_tx.send(true).expect("signal Rust supervisor shutdown");
        timeout(Duration::from_secs(10), run_task)
            .await
            .expect("Rust supervisor shutdown must be bounded")
            .expect("Rust supervisor task join")
            .expect("Rust supervisor run");
        let (state, generation_after_shutdown, attempts_after_shutdown) =
            wait_job_state(&client, &schema, &shutdown_job_id, "running", Duration::from_secs(1)).await;
        assert_eq!(state, "running");
        assert_eq!(generation_after_shutdown, shutdown_generation);
        assert_eq!(attempts_after_shutdown, shutdown_attempts);
        assert!(
            registry.resolve("tenant-a", &shutdown_job_id, shutdown_generation).is_none(),
            "joined shutdown task must unregister a non-cancelled generation",
        );
        evidence.record(
            "worker_shutdown_nonterminal",
            json!({"job_state":state,"execution_generation":generation_after_shutdown,"attempt_count":attempts_after_shutdown}),
        );

        client
            .execute(
                &format!(
                    "UPDATE \"{schema}\".e002_outbox SET lease_until=0,lease_owner=NULL WHERE job_id=$1::text::uuid AND operation_id='jobs.submit' AND delivered_at IS NULL"
                ),
                &[&shutdown_job_id],
            )
            .await
            .expect("expire Rust job lease for restart test");
        let restart_registry = Arc::new(InMemoryExecutionRegistry::default());
        let restart_supervisor =
            new_supervisor(Arc::clone(&store), "worker-b", Arc::clone(&restart_registry)).await;
        let (restart_tx, restart_rx) = watch::channel(false);
        let restart_task = tokio::spawn(restart_supervisor.run(restart_rx));
        let (_, reclaimed_generation, reclaimed_attempts) =
            wait_job_state(&client, &schema, &shutdown_job_id, "completed", Duration::from_secs(60)).await;
        assert_eq!(reclaimed_generation, shutdown_generation + 1);
        assert_eq!(reclaimed_attempts, shutdown_attempts + 1);
        timeout(Duration::from_secs(2), async {
            while restart_registry
                .resolve("tenant-a", &shutdown_job_id, reclaimed_generation)
                .is_some()
            {
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .expect("reclaimed completed execution handle must unregister within the bounded cleanup window");
        assert!(
            restart_registry
                .resolve("tenant-a", &shutdown_job_id, reclaimed_generation)
                .is_none(),
            "reclaimed completed execution must unregister its generation",
        );
        evidence.record(
            "lease_reclaimed",
            json!({"execution_generation":reclaimed_generation,"attempt_count":reclaimed_attempts}),
        );
        evidence.record(
            "job_completed_after_restart",
            json!({"execution_generation":reclaimed_generation,"attempt_count":reclaimed_attempts}),
        );
        restart_tx.send(true).expect("signal restarted supervisor shutdown");
        timeout(Duration::from_secs(10), restart_task)
            .await
            .expect("restarted Rust supervisor shutdown must be bounded")
            .expect("restarted Rust supervisor task join")
            .expect("restarted Rust supervisor run");

        // Simulate a replacement worker after the original execution process
        // has exited: persist a cancellation request, point the exact process
        // handle at an absent PID, then let an empty registry invoke the
        // trusted same-host reaper through the authenticated stop adapter.
        let reaper_job_id = admit_rebuild_job(&store, "reaper").await;
        let reaper_claims = store.claim_jobs("tenant-a", "worker-a", 1, 30_000)
            .await.expect("claim reaper proof fixture");
        assert_eq!(reaper_claims.len(), 1);
        assert_eq!(reaper_claims[0].event.job_id, reaper_job_id);
        let reaper_generation = reaper_claims[0].execution_generation;
        client.execute(
            &format!("UPDATE \"{schema}\".e002_jobs SET state='cancellation_requested',cancellation_generation=1,execution_pid=4194303 WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND execution_generation=$2"),
            &[&reaper_job_id,&reaper_generation],
        ).await.expect("mark exact reaper generation cancellation requested");
        let reaper_event_id = Uuid::new_v4().to_string();
        let reaper_command_job_id = Uuid::new_v4().to_string();
        let reaper_now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis() as i64;
        let reaper_payload = json!({
            "job_id":reaper_job_id,"cancellation_generation":1,
            "execution_generation":reaper_generation,
            "terminal_state":"expired","terminal_reason":"deadline_expired"
        }).to_string();
        let reaper_outbox_payload = json!({
            "topic":"jobs.stop",
            "payload":{
                "job_id":reaper_job_id,"cancellation_generation":1,
                "execution_generation":reaper_generation,
                "terminal_state":"expired","terminal_reason":"deadline_expired"
            }
        }).to_string();
        client.execute(
            &format!("INSERT INTO \"{schema}\".e002_jobs(job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES($1::text::uuid,'tenant-a','jobs.stop',$2,'queued',$3)"),
            &[&reaper_command_job_id,&reaper_payload,&reaper_now],
        ).await.expect("insert reaper stop command job");
        client.execute(
            &format!("INSERT INTO \"{schema}\".e002_outbox(event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES($1::text::uuid,'tenant-a','jobs.stop',$2::text::uuid,$3,$4)"),
            &[&reaper_event_id,&reaper_command_job_id,&reaper_outbox_payload,&reaper_now],
        ).await.expect("insert reaper stop outbox event");
        let reaper_adapter = AuthenticatedWorkerAdapter::new(
            Arc::clone(&store) as Arc<dyn WorkerStore>,
            Arc::new(WorkerResolver { worker_id:"worker-reaper".to_owned() }),
            Arc::new(V01CapabilityAuthorizer),
            Arc::new(InMemoryExecutionRegistry::default()),
        );
        let reaper_report = reaper_adapter.poll_once("Bearer worker-token").await
            .expect("authenticated worker reaper poll");
        assert_eq!(reaper_report.acknowledged, 1, "reaper should settle the absent exact process incarnation");
        let reaper_state: String = client.query_one(
            &format!("SELECT state FROM \"{schema}\".e002_jobs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid"),
            &[&reaper_job_id],
        ).await.expect("read reaped job state").get(0);
        assert_eq!(reaper_state,"expired");
        let proof_count: i64 = client.query_one(
            &format!("SELECT COUNT(*) FROM \"{schema}\".e002_v01_reaper_proofs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND execution_generation=$2 AND cancellation_generation=1"),
            &[&reaper_job_id,&reaper_generation],
        ).await.expect("read durable reaper proof").get(0);
        let terminal_count: i64 = client.query_one(
            &format!("SELECT COUNT(*) FROM \"{schema}\".e002_v01_terminal_outbox WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND execution_generation=$2 AND cancellation_generation=1"),
            &[&reaper_job_id,&reaper_generation],
        ).await.expect("read reaper terminal outbox").get(0);
        assert_eq!(proof_count,1);
        assert_eq!(terminal_count,1);
        let proof_json: String = client.query_one(
            &format!("SELECT proof_json FROM \"{schema}\".e002_v01_reaper_proofs WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid AND execution_generation=$2 AND cancellation_generation=1"),
            &[&reaper_job_id,&reaper_generation],
        ).await.expect("read original worker-bound reaper proof").get(0);
        let proof: serde_json::Value = serde_json::from_str(&proof_json).expect("decode reaper proof");
        assert_eq!(proof["original_worker_id"],"worker-a");
        assert_eq!(proof["reaper_worker_id"],"worker-reaper");
        evidence.record("trusted_process_reaper_settled",json!({
            "job_id":reaper_job_id,"execution_generation":reaper_generation,
            "cancellation_generation":1,"proof_count":proof_count,
            "terminal_outbox_count":terminal_count,"terminal_state":reaper_state
        }));

        evidence.flush().expect("flush Rust supervisor lifecycle evidence");
        drop(store);
        client
            .batch_execute(&format!("DROP SCHEMA IF EXISTS \"{schema}\" CASCADE"))
            .await
            .expect("drop Rust supervisor lifecycle schema");
    }
}
