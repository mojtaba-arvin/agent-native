//! Rust-native PostgreSQL adapter for the shared E-002 durable storage contract.
//! Direct parameterized SQL only; no shelling out to psql or T16-specific routines.

use async_trait::async_trait;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env,
    error::Error,
    io,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    time::{SystemTime, UNIX_EPOCH},
};
use tokio::sync::Mutex;
use tokio_postgres::{Client, NoTls, Row, Transaction};
use uuid::Uuid;

use crate::v01::{
    DurableEffect, DurableStore, FinalAuditRecord, FinalCommitResult, IdempotencyCommit,
    IdempotencyScope, LifecycleCommit, ResourceAuthorization,
};

pub const CANONICALIZATION_VERSION: &str = "json-sort-keys-compact-utf8-v1";
pub type StorageResult<T> = Result<T, Box<dyn Error + Send + Sync>>;
type FaultHook = Arc<dyn Fn(&str) -> bool + Send + Sync>;

#[derive(Debug, Clone)]
pub struct AuditEvent {
    pub request_id: String,
    pub tenant_id: String,
    pub operation_id: String,
    pub decision: String,
    pub reason_code: String,
    pub outcome: Value,
    pub created_at: i64,
}
/// Canonical v0.1 final-audit record, separate from the legacy E-002 event.
#[derive(Debug, Clone)]
pub struct V01AuditEvent {
    pub request_id: String,
    pub principal_id: Option<String>,
    pub tenant_id: Option<String>,
    pub route: Option<String>,
    pub method: Option<String>,
    pub authz_decision: String,
    pub authz_reason_code: Option<String>,
    pub validation_result: String,
    pub validation_error_code: Option<String>,
    pub admission_outcome: String,
    pub execution_outcome: String,
    pub execution_error_code: Option<String>,
    pub http_status: i32,
}

#[derive(Debug, Clone)]
pub struct AdmissionRequest {
    pub tenant_id: String,
    pub operation_id: String,
    pub idempotency_key: String,
    pub payload: Value,
    pub outbox_payload: Value,
    pub audit: AuditEvent,
}
#[derive(Debug, Clone, PartialEq)]
pub struct AdmissionResult {
    pub status: String,
    pub outcome: Value,
}
#[derive(Debug, Clone)]
pub struct IdempotencyRecord {
    pub tenant_id: String,
    pub operation_id: String,
    pub idempotency_key: String,
    pub request_hash: String,
    pub job_id: String,
    pub outcome: Value,
}
#[derive(Debug, Clone)]
pub struct Job {
    pub job_id: String,
    pub tenant_id: String,
    pub operation_id: String,
    pub payload: Value,
    pub state: String,
    pub created_at: i64,
}
#[derive(Debug, Clone)]
pub struct OutboxEvent {
    pub event_id: String,
    pub tenant_id: String,
    pub operation_id: String,
    pub job_id: String,
    pub payload: Value,
    pub created_at: i64,
    pub lease_owner: Option<String>,
    pub lease_token: i64,
    pub lease_until: Option<i64>,
    pub delivered_at: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct ClaimedJobEvent {
    pub event: OutboxEvent,
    pub execution_generation: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RecoveryCounts {
    pub jobs: i64,
    pub outbox: i64,
    pub idempotency: i64,
    pub audit: i64,
    pub consumed_events: i64,
    pub consumer_effects: i64,
}
#[derive(Debug, Clone)]
pub struct Metadata {
    pub engine: String,
    pub engine_version: String,
    pub fsync: String,
    pub synchronous_commit: String,
    pub wal_level: String,
    pub transaction_isolation: String,
    pub canonicalization_version: String,
    pub durability_profile: String,
}

/// A single-connection adapter. The legacy admission path uses PostgreSQL advisory
/// locks; the v0.1 path arbitrates ownership with a unique reservation insert.
/// The mutex only serializes this client's transactions.
pub struct PostgresAdapter {
    client: Mutex<Client>,
    schema: String,
    fault_hook: Option<FaultHook>,
}

impl PostgresAdapter {
    pub async fn connect(dsn: &str) -> StorageResult<Self> {
        Self::connect_options(dsn, "e002_rust", None).await
    }
    pub async fn connect_with_schema(dsn: &str, schema: &str) -> StorageResult<Self> {
        Self::connect_options(dsn, schema, None).await
    }
    pub async fn connect_with_fault_hook<F>(dsn: &str, schema: &str, hook: F) -> StorageResult<Self>
    where
        F: Fn(&str) -> bool + Send + Sync + 'static,
    {
        Self::connect_options(dsn, schema, Some(Arc::new(hook))).await
    }
    async fn connect_options(
        dsn: &str,
        schema: &str,
        fault_hook: Option<FaultHook>,
    ) -> StorageResult<Self> {
        validate_text(dsn, "postgres_dsn")?;
        validate_identifier(schema)?;
        let (client, connection) = tokio_postgres::connect(dsn, NoTls).await?;
        tokio::spawn(async move {
            if let Err(error) = connection.await {
                eprintln!("E-002 Rust PostgreSQL connection task ended: {error}");
            }
        });
        let adapter = Self {
            client: Mutex::new(client),
            schema: schema.to_owned(),
            fault_hook,
        };
        adapter.initialize().await?;
        adapter.ensure_job_execution_schema().await?;
        let meta = adapter.metadata().await?;
        if meta.fsync != "on" || meta.synchronous_commit != "on" {
            return Err(invalid(format!(
                "postgres_durability_profile_required: fsync={} synchronous_commit={}",
                meta.fsync, meta.synchronous_commit
            )));
        }
        Ok(adapter)
    }
    pub async fn ping(&self) -> StorageResult<()> {
        let client = self.client.lock().await;
        client.simple_query("SELECT 1").await?;
        Ok(())
    }

    pub async fn oldest_eligible_job_age_seconds(&self, tenant_id: &str) -> StorageResult<f64> {
        validate_text(tenant_id, "tenant_id")?;
        let client = self.client.lock().await;
        let row = client.query_one(
            &format!("SELECT COALESCE(GREATEST(0, ((EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - MIN(o.created_at)) / 1000.0), 0) FROM {} o JOIN {} j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id WHERE o.tenant_id=$1 AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL AND (o.lease_until IS NULL OR o.lease_until <= (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint) AND j.state IN ('queued','running')", self.table("e002_outbox"), self.table("e002_jobs")),
            &[&tenant_id],
        ).await?;
        Ok(row.get(0))
    }

    fn table(&self, name: &str) -> String {
        format!(
            "{}.{}",
            quote_identifier(&self.schema),
            quote_identifier(name)
        )
    }
    fn fault(&self, stage: &str) -> StorageResult<()> {
        if self.fault_hook.as_ref().is_some_and(|hook| hook(stage)) {
            return Err(invalid(format!("injected_failure:{stage}")));
        }
        Ok(())
    }
    async fn initialize(&self) -> StorageResult<()> {
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        let schema_lock = format!("e002-rust-schema:{}", self.schema);
        tx.query_one(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            &[&schema_lock],
        )
        .await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        tx.batch_execute(&format!(
            "CREATE SCHEMA IF NOT EXISTS {}",
            quote_identifier(&self.schema)
        ))
        .await?;
        let jobs = self.table("e002_jobs");
        let idem = self.table("e002_idempotency_records");
        let reservations = self.table("e002_idempotency_reservations");
        let outbox = self.table("e002_outbox");
        let audit = self.table("e002_audit");
        let consumed = self.table("e002_consumed_events");
        let effects = self.table("e002_consumer_effects");
        let worker_stop_acks = self.table("e002_worker_stop_acks");
        let v01_results = self.table("e002_v01_idempotency_results");
        let trigger_fn = format!(
            "{}.{}",
            quote_identifier(&self.schema),
            quote_identifier("reject_audit_mutation")
        );
        let statements = vec![
            format!("CREATE TABLE IF NOT EXISTS {jobs} (job_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, payload_json TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','running','completed','failed','cancelled','cancellation_requested','expired')), created_at BIGINT NOT NULL, deadline_at BIGINT NOT NULL DEFAULT 0)"),
            format!("CREATE TABLE IF NOT EXISTS {} (item_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL, created_at BIGINT NOT NULL)", self.table("e002_v01_items")),
            format!("CREATE INDEX IF NOT EXISTS e002_v01_items_tenant_name_idx ON {} (tenant_id,name,created_at,item_id)", self.table("e002_v01_items")),
            format!("CREATE TABLE IF NOT EXISTS {idem} (tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL, job_id UUID NOT NULL REFERENCES {jobs}(job_id), outcome_json TEXT NOT NULL, PRIMARY KEY(tenant_id,operation_id,idempotency_key))"),
            format!("CREATE TABLE IF NOT EXISTS {reservations} (tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL, PRIMARY KEY(tenant_id,operation_id,idempotency_key))"),
            format!("CREATE TABLE IF NOT EXISTS {outbox} (event_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, job_id UUID NOT NULL UNIQUE REFERENCES {jobs}(job_id), payload_json TEXT NOT NULL, created_at BIGINT NOT NULL, lease_owner TEXT, lease_token BIGINT NOT NULL DEFAULT 0, lease_until BIGINT, delivered_at BIGINT)"),
            format!("CREATE TABLE IF NOT EXISTS {audit} (sequence BIGSERIAL PRIMARY KEY, event_id UUID NOT NULL UNIQUE, request_id TEXT NOT NULL, tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('allow','deny')), reason_code TEXT NOT NULL, outcome_json TEXT NOT NULL, created_at BIGINT NOT NULL)"),
            format!("CREATE TABLE IF NOT EXISTS {} (sequence BIGSERIAL PRIMARY KEY, schema_version SMALLINT NOT NULL DEFAULT 1 CHECK(schema_version = 1), request_id UUID NOT NULL UNIQUE, principal_id TEXT NULL, tenant_id TEXT NULL, route TEXT NULL, method TEXT NULL, authz_decision TEXT NOT NULL CHECK(authz_decision IN ('allow','deny','error','not_evaluated')), authz_reason_code TEXT NULL, validation_result TEXT NOT NULL CHECK(validation_result IN ('pass','fail','skipped')), validation_error_code TEXT NULL, admission_outcome TEXT NOT NULL CHECK(admission_outcome IN ('admitted','replayed','rejected_parse','rejected_principal','rejected_authz','rejected_validation','rejected_idempotency_conflict','rejected_capacity')), execution_outcome TEXT NOT NULL CHECK(execution_outcome IN ('not_executed','completed','failed')), execution_error_code TEXT NULL, http_status INTEGER NOT NULL CHECK(http_status BETWEEN 100 AND 599), audit_written_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())", self.table("e002_v01_audit")),
            format!("CREATE TABLE IF NOT EXISTS {v01_results} (tenant_id TEXT NOT NULL, operation_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL, response_status INTEGER NOT NULL CHECK(response_status BETWEEN 100 AND 599), response_body_json TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,operation_id,idempotency_key))"),
            format!("CREATE TABLE IF NOT EXISTS {consumed} (consumer TEXT NOT NULL, event_id UUID NOT NULL REFERENCES {outbox}(event_id), consumed_at BIGINT NOT NULL, PRIMARY KEY(consumer,event_id))"),
            format!("CREATE TABLE IF NOT EXISTS {effects} (consumer TEXT NOT NULL, event_id UUID NOT NULL, effect_json TEXT NOT NULL, PRIMARY KEY(consumer,event_id), FOREIGN KEY(consumer,event_id) REFERENCES {consumed}(consumer,event_id))"),
            format!("CREATE TABLE IF NOT EXISTS {worker_stop_acks} (ack_id UUID PRIMARY KEY, event_id UUID NOT NULL UNIQUE REFERENCES {outbox}(event_id), tenant_id TEXT NOT NULL, job_id UUID NOT NULL REFERENCES {jobs}(job_id), cancellation_generation BIGINT NOT NULL CHECK(cancellation_generation > 0), worker_id TEXT NOT NULL, outcome_json TEXT NOT NULL, acknowledged_at BIGINT NOT NULL, UNIQUE(tenant_id,job_id,cancellation_generation))"),
            format!("CREATE TABLE IF NOT EXISTS {} (event_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, job_id UUID NOT NULL REFERENCES {jobs}(job_id), execution_generation BIGINT NOT NULL CHECK(execution_generation >= 0), cancellation_generation BIGINT NOT NULL CHECK(cancellation_generation >= 0), terminal_state TEXT NOT NULL CHECK(terminal_state IN ('completed','failed','cancelled','expired')), terminal_reason TEXT NOT NULL, source_event_id UUID NOT NULL, payload_json TEXT NOT NULL, created_at BIGINT NOT NULL, lease_owner TEXT, lease_token BIGINT NOT NULL DEFAULT 0, lease_until BIGINT, delivered_at BIGINT, UNIQUE(tenant_id,job_id,execution_generation,cancellation_generation))", self.table("e002_v01_terminal_outbox")),
            format!("CREATE OR REPLACE FUNCTION {trigger_fn}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'audit_append_only'; END; $$"),
        ];
        for statement in statements {
            tx.batch_execute(&statement).await?;
        }
        tx.batch_execute(&format!(
            "ALTER TABLE {jobs} ADD COLUMN IF NOT EXISTS cancellation_generation BIGINT NOT NULL DEFAULT 0 CHECK(cancellation_generation >= 0)"
        )).await?;
        // A job generation is independent from the outbox lease token. Reclaim
        // advances both so a fresh lease cannot revive a stale execution.
        tx.batch_execute(&format!(
            "ALTER TABLE {jobs} ADD COLUMN IF NOT EXISTS execution_generation BIGINT NOT NULL DEFAULT 0 CHECK(execution_generation >= 0); ALTER TABLE {jobs} ADD COLUMN IF NOT EXISTS attempt_count BIGINT NOT NULL DEFAULT 0 CHECK(attempt_count >= 0); ALTER TABLE {jobs} ADD COLUMN IF NOT EXISTS deadline_at BIGINT NOT NULL DEFAULT 0"
        )).await?;
        // Evolve the original job-state check for durable cancellation transitions.
        tx.batch_execute(&format!(
            "ALTER TABLE {jobs} DROP CONSTRAINT IF EXISTS e002_jobs_state_check; ALTER TABLE {jobs} ADD CONSTRAINT e002_jobs_state_check CHECK(state IN ('queued','running','completed','failed','cancelled','cancellation_requested','expired'))"
        )).await?;
        tx.batch_execute(&format!(
            "CREATE INDEX IF NOT EXISTS e002_outbox_cancel_claim_idx ON {outbox} (operation_id, delivered_at, lease_until, created_at)"
        )).await?;
        // Backfill reservations for records created before the explicit
        // reservation table existed. Both tables remain transactionally aligned.
        tx.execute(
            &format!("INSERT INTO {reservations} (tenant_id,operation_id,idempotency_key,request_hash) SELECT tenant_id,operation_id,idempotency_key,request_hash FROM {idem} ON CONFLICT DO NOTHING"),
            &[],
        ).await?;
        let v01_audit = self.table("e002_v01_audit");
        // CREATE TABLE IF NOT EXISTS does not evolve an existing audit table.
        // Reinstall the canonical admission-outcome constraint transactionally
        // so upgraded databases accept replay/conflict audit records too.
        tx.batch_execute(&format!(
            "ALTER TABLE {v01_audit} DROP CONSTRAINT IF EXISTS e002_v01_audit_admission_outcome_check; ALTER TABLE {v01_audit} ADD CONSTRAINT e002_v01_audit_admission_outcome_check CHECK(admission_outcome IN ('admitted','replayed','rejected_parse','rejected_principal','rejected_authz','rejected_validation','rejected_idempotency_conflict','rejected_capacity'))"
        )).await?;
        let v01_audit_relation = format!(
            "{}.{}",
            quote_identifier(&self.schema),
            quote_identifier("e002_v01_audit")
        );
        for (name, ddl) in [
            ("e002_v01_audit_no_update", format!("CREATE TRIGGER e002_v01_audit_no_update BEFORE UPDATE ON {v01_audit} FOR EACH ROW EXECUTE FUNCTION {trigger_fn}()")),
            ("e002_v01_audit_no_delete", format!("CREATE TRIGGER e002_v01_audit_no_delete BEFORE DELETE ON {v01_audit} FOR EACH ROW EXECUTE FUNCTION {trigger_fn}()")),
            ("e002_v01_audit_no_truncate", format!("CREATE TRIGGER e002_v01_audit_no_truncate BEFORE TRUNCATE ON {v01_audit} FOR EACH STATEMENT EXECUTE FUNCTION {trigger_fn}()")),
        ] {
            let exists: bool = tx.query_one(
                "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname=$1 AND tgrelid=$2::text::regclass AND NOT tgisinternal)",
                &[&name, &v01_audit_relation],
            ).await?.get(0);
            if !exists { tx.batch_execute(&ddl).await?; }
        }
        let audit_relation = format!(
            "{}.{}",
            quote_identifier(&self.schema),
            quote_identifier("e002_audit")
        );
        for (name, ddl) in [
            ("e002_audit_no_update", format!("CREATE TRIGGER e002_audit_no_update BEFORE UPDATE ON {audit} FOR EACH ROW EXECUTE FUNCTION {trigger_fn}()")),
            ("e002_audit_no_delete", format!("CREATE TRIGGER e002_audit_no_delete BEFORE DELETE ON {audit} FOR EACH ROW EXECUTE FUNCTION {trigger_fn}()")),
            ("e002_audit_no_truncate", format!("CREATE TRIGGER e002_audit_no_truncate BEFORE TRUNCATE ON {audit} FOR EACH STATEMENT EXECUTE FUNCTION {trigger_fn}()")),
        ] {
            let exists: bool = tx.query_one(
                "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname=$1 AND tgrelid=$2::text::regclass AND NOT tgisinternal)",
                &[&name, &audit_relation],
            ).await?.get(0);
            if !exists { tx.batch_execute(&ddl).await?; }
        }
        tx.commit().await?;
        Ok(())
    }
    #[cfg(test)]
    async fn reset_for_testing(&self) -> StorageResult<()> {
        {
            let client = self.client.lock().await;
            client
                .batch_execute(&format!(
                    "DROP SCHEMA IF EXISTS {} CASCADE",
                    quote_identifier(&self.schema)
                ))
                .await?;
        }
        self.initialize().await?;
        self.ensure_job_execution_schema().await
    }
    async fn insert_audit_tx(
        &self,
        tx: &Transaction<'_>,
        event: &AuditEvent,
    ) -> StorageResult<i64> {
        validate_text(&event.request_id, "request_id")?;
        validate_text(&event.tenant_id, "tenant_id")?;
        validate_text(&event.operation_id, "operation_id")?;
        validate_text(&event.reason_code, "reason_code")?;
        if event.decision != "allow" && event.decision != "deny" {
            return Err(invalid("invalid_audit_decision"));
        }
        if event.created_at < 0 {
            return Err(invalid("invalid_audit_timestamp"));
        }
        let event_id = Uuid::new_v4().to_string();
        let outcome = encode_json(&event.outcome)?;
        let sql = format!("INSERT INTO {} (event_id,request_id,tenant_id,operation_id,decision,reason_code,outcome_json,created_at) VALUES ($1::text::uuid,$2,$3,$4,$5,$6,$7,$8) RETURNING sequence", self.table("e002_audit"));
        let row = tx
            .query_one(
                &sql,
                &[
                    &event_id,
                    &event.request_id,
                    &event.tenant_id,
                    &event.operation_id,
                    &event.decision,
                    &event.reason_code,
                    &outcome,
                    &event.created_at,
                ],
            )
            .await?;
        Ok(row.get(0))
    }
    async fn insert_v01_audit_tx(
        &self,
        tx: &Transaction<'_>,
        event: &V01AuditEvent,
    ) -> StorageResult<i64> {
        validate_text(&event.request_id, "request_id")?;
        for (value, field) in [
            (event.authz_decision.as_str(), "authz_decision"),
            (event.validation_result.as_str(), "validation_result"),
            (event.admission_outcome.as_str(), "admission_outcome"),
            (event.execution_outcome.as_str(), "execution_outcome"),
        ] {
            validate_text(value, field)?;
        }
        for (value, field) in [
            (event.principal_id.as_deref(), "principal_id"),
            (event.tenant_id.as_deref(), "tenant_id"),
            (event.route.as_deref(), "route"),
            (event.method.as_deref(), "method"),
            (event.authz_reason_code.as_deref(), "authz_reason_code"),
            (
                event.validation_error_code.as_deref(),
                "validation_error_code",
            ),
            (
                event.execution_error_code.as_deref(),
                "execution_error_code",
            ),
        ] {
            if let Some(value) = value {
                validate_text(value, field)?;
            }
        }
        if event.http_status < 100 || event.http_status > 599 {
            return Err(invalid("invalid_http_status"));
        }
        let sql = format!(
            "INSERT INTO {} (request_id,principal_id,tenant_id,route,method,authz_decision,authz_reason_code,validation_result,validation_error_code,admission_outcome,execution_outcome,execution_error_code,http_status) VALUES ($1::text::uuid,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING sequence",
            self.table("e002_v01_audit")
        );
        let row = tx
            .query_one(
                &sql,
                &[
                    &event.request_id,
                    &event.principal_id,
                    &event.tenant_id,
                    &event.route,
                    &event.method,
                    &event.authz_decision,
                    &event.authz_reason_code,
                    &event.validation_result,
                    &event.validation_error_code,
                    &event.admission_outcome,
                    &event.execution_outcome,
                    &event.execution_error_code,
                    &event.http_status,
                ],
            )
            .await?;
        Ok(row.get(0))
    }

    async fn commit_v01_final_response(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> StorageResult<FinalCommitResult> {
        match effect {
            Some(DurableEffect::JobCancellation {
                tenant_id,
                target_job_id,
            }) => {
                self.commit_v01_job_cancellation(record, tenant_id, target_job_id)
                    .await
            }
            _ => {
                let committed_at = self.commit_v01_final(record, effect).await?;
                Ok(FinalCommitResult {
                    committed_at,
                    status: record.http_status,
                    body: None,
                    state: record.state.clone(),
                })
            }
        }
    }

    async fn commit_v01_job_cancellation(
        &self,
        record: &FinalAuditRecord,
        tenant_id: &str,
        target_job_id: &str,
    ) -> StorageResult<FinalCommitResult> {
        validate_text(tenant_id, "tenant_id")?;
        Uuid::parse_str(target_job_id)
            .map_err(|_| invalid("cancellation_target_job_id_invalid"))?;
        if record.state.tenant_id.as_deref() != Some(tenant_id) {
            return Err(invalid("cancellation_tenant_scope_mismatch"));
        }

        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let target = tx
            .query_opt(
                &format!(
                    "SELECT state,cancellation_generation,execution_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid FOR UPDATE",
                    self.table("e002_jobs")
                ),
                &[&tenant_id, &target_job_id],
            )
            .await?
            .ok_or_else(|| invalid("cancellation_target_not_found"))?;
        let current_state: String = target.get(0);
        let current_generation: i64 = target.get(1);
        let current_execution_generation: i64 = target.get(2);
        let (next_state, next_generation, command_kind) = match current_state.as_str() {
            // Queued work has no live execution handle to stop. Keep the
            // existing durable cancellation consumer path for this case.
            "queued" => ("cancelled", current_generation, "jobs.cancel"),
            // Running work is fenced by a new generation and a dedicated
            // jobs.stop command. Only the authenticated worker adapter may
            // acknowledge it after the exact execution handle is terminal.
            "running" => {
                if current_execution_generation < 1 {
                    return Err(invalid("stop_execution_generation_missing"));
                }
                (
                    "cancellation_requested",
                    current_generation
                        .checked_add(1)
                        .ok_or_else(|| invalid("cancellation_generation_overflow"))?,
                    "jobs.stop",
                )
            }
            // A repeated request reuses the active generation and never
            // creates a second stop command.
            "cancellation_requested" => {
                if current_generation < 1 {
                    return Err(invalid("cancellation_generation_missing"));
                }
                ("cancellation_requested", current_generation, "")
            }
            "completed" | "failed" | "cancelled" => {
                (current_state.as_str(), current_generation, "")
            }
            _ => return Err(invalid("unsupported_cancellation_target_state")),
        };

        if next_state != current_state || next_generation != current_generation {
            let updated = tx
                .execute(
                    &format!(
                        "UPDATE {} SET state=$1,cancellation_generation=$2 WHERE tenant_id=$3 AND job_id=$4::text::uuid AND state=$5 AND cancellation_generation=$6",
                        self.table("e002_jobs")
                    ),
                    &[
                        &next_state,
                        &next_generation,
                        &tenant_id,
                        &target_job_id,
                        &current_state,
                        &current_generation,
                    ],
                )
                .await?;
            if updated != 1 {
                return Err(invalid("cancellation_target_state_changed"));
            }
            self.fault("after_cancellation_target_update")?;
        }

        if command_kind != "" {
            let command_job_id = Uuid::new_v4().to_string();
            let event_id = Uuid::new_v4().to_string();
            let now = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(|_| invalid("system_clock_before_epoch"))?
                .as_millis() as i64;
            let (command_payload, outbox_payload) = if command_kind == "jobs.stop" {
                let payload = json!({
                    "job_id": target_job_id,
                    "cancellation_generation": next_generation,
                    "execution_generation": current_execution_generation,
                    "terminal_state": "cancelled",
                    "terminal_reason": "manual_cancellation"
                });
                (
                    encode_json(&payload)?,
                    encode_json(&json!({"topic":"jobs.stop","payload":payload}))?,
                )
            } else {
                let payload = json!({"job_id":target_job_id});
                (
                    encode_json(&payload)?,
                    encode_json(&json!({"topic":"jobs.cancel","payload":payload}))?,
                )
            };
            tx.execute(
                &format!(
                    "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,$2,$3,$4,'queued',$5)",
                    self.table("e002_jobs")
                ),
                &[&command_job_id, &tenant_id, &command_kind, &command_payload, &now],
            )
            .await?;
            self.fault("after_cancellation_command_job")?;
            tx.execute(
                &format!(
                    "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3,$4::text::uuid,$5,$6)",
                    self.table("e002_outbox")
                ),
                &[
                    &event_id,
                    &tenant_id,
                    &command_kind,
                    &command_job_id,
                    &outbox_payload,
                    &now,
                ],
            )
            .await?;
            self.fault("after_cancellation_outbox")?;
        }

        let mut committed_record = record.clone();
        committed_record.http_status = 200;
        committed_record.state.execution_outcome = "completed";
        self.insert_v01_audit_tx(&tx, &v01_audit_event(&committed_record))
            .await?;
        self.fault("after_cancellation_audit")?;
        let committed_at: String = tx
            .query_one("SELECT clock_timestamp()::text", &[])
            .await?
            .get(0);
        tx.commit().await?;
        Ok(FinalCommitResult {
            committed_at,
            status: 200,
            body: Some(json!({
                "data": {
                    "id": target_job_id,
                    "state": next_state,
                    "cancellation_generation": next_generation,
                }
            })),
            state: committed_record.state,
        })
    }

    async fn commit_v01_final(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> StorageResult<String> {
        if effect.is_some() {
            return Err(invalid(
                "durable_job_effect_requires_idempotency_reservation",
            ));
        }
        let event = v01_audit_event(record);
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        self.insert_v01_audit_tx(&tx, &event).await?;
        let committed_at: String = tx
            .query_one("SELECT clock_timestamp()::text", &[])
            .await?
            .get(0);
        tx.commit().await?;
        Ok(committed_at)
    }

    async fn execute_v01_idempotent(
        &self,
        scope: &IdempotencyScope,
        replay_record: &FinalAuditRecord,
        conflict_record: &FinalAuditRecord,
        execute: Box<dyn FnOnce() -> Result<LifecycleCommit, ()> + Send + 'static>,
    ) -> StorageResult<IdempotencyCommit> {
        validate_text(&scope.tenant_id, "tenant_id")?;
        validate_text(&scope.operation_id, "operation_id")?;
        validate_text(&scope.key, "idempotency_key")?;
        if scope.request_hash.len() != 64
            || !scope
                .request_hash
                .bytes()
                .all(|byte| byte.is_ascii_hexdigit())
        {
            return Err(invalid("invalid_idempotency_request_hash"));
        }

        let reservations = self.table("e002_idempotency_reservations");
        let results = self.table("e002_v01_idempotency_results");
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let reserved = tx
            .execute(
                &format!(
                    "INSERT INTO {reservations} (tenant_id,operation_id,idempotency_key,request_hash) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING"
                ),
                &[&scope.tenant_id, &scope.operation_id, &scope.key, &scope.request_hash],
            )
            .await?;

        if reserved == 0 {
            let row = tx
                .query_opt(
                    &format!(
                        "SELECT request_hash,response_status,response_body_json FROM {results} WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3"
                    ),
                    &[&scope.tenant_id, &scope.operation_id, &scope.key],
                )
                .await?
                .ok_or_else(|| invalid("idempotency_reservation_without_v01_result"))?;
            let prior_hash: String = row.get(0);
            let prior_status: i32 = row.get(1);
            let prior_body: String = row.get(2);
            let committed_at: String = tx
                .query_one("SELECT clock_timestamp()::text", &[])
                .await?
                .get(0);
            if prior_hash == scope.request_hash {
                let mut record = replay_record.clone();
                record.http_status = u16::try_from(prior_status)
                    .map_err(|_| invalid("stored_idempotency_status_invalid"))?;
                let state = record.state.clone();
                let body: Value = serde_json::from_str(&prior_body)?;
                self.insert_v01_audit_tx(&tx, &v01_audit_event(&record))
                    .await?;
                tx.commit().await?;
                return Ok(IdempotencyCommit::Replayed {
                    status: record.http_status,
                    body,
                    state,
                    committed_at,
                });
            }

            let record = conflict_record.clone();
            let state = record.state.clone();
            self.insert_v01_audit_tx(&tx, &v01_audit_event(&record))
                .await?;
            tx.commit().await?;
            return Ok(IdempotencyCommit::Conflict {
                state,
                committed_at,
            });
        }

        if scope.operation_id == "jobs.submit" {
            tx.query_one(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                &[&"e002-global-job-capacity-v1"],
            )
            .await?;
            let counts = tx.query_one(
                &format!(
                    "SELECT COUNT(*) FILTER (WHERE state IN ('queued','running','cancellation_requested')), COUNT(*) FILTER (WHERE state IN ('running','cancellation_requested')) FROM {} WHERE operation_id='jobs.submit'",
                    self.table("e002_jobs")
                ),
                &[],
            ).await?;
            let outstanding: i64 = counts.get(0);
            let running: i64 = counts.get(1);
            if outstanding >= 1000 || running >= 16 {
                tx.execute(
                    &format!("DELETE FROM {} WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3", self.table("e002_idempotency_reservations")),
                    &[&scope.tenant_id, &scope.operation_id, &scope.key],
                ).await?;
                let mut record = replay_record.clone();
                record.state.admission_outcome = "rejected_capacity";
                record.state.execution_outcome = "not_executed";
                record.http_status = 429;
                let state = record.state.clone();
                let body = json!({"error":{"code":"RateLimited","reason":"durable_work_queue_at_capacity"}});
                self.insert_v01_audit_tx(&tx, &v01_audit_event(&record))
                    .await?;
                let committed_at: String = tx
                    .query_one("SELECT clock_timestamp()::text", &[])
                    .await?
                    .get(0);
                tx.commit().await?;
                return Ok(IdempotencyCommit::Executed {
                    status: 429,
                    body,
                    state,
                    committed_at,
                });
            }
        }
        self.fault("after_reservation")?;
        let committed = execute().map_err(|_| invalid("v01_handler_execution_failed"))?;
        if committed.status < 100
            || committed.status > 599
            || committed.record.http_status != committed.status
            || committed.record.state.tenant_id.as_deref() != Some(scope.tenant_id.as_str())
        {
            return Err(invalid("v01_lifecycle_commit_scope_or_status_mismatch"));
        }

        let mut response_body = committed.body.clone();
        if let Some(effect) = committed.effect.as_ref() {
            match effect {
                DurableEffect::ItemCreation {
                    tenant_id,
                    idempotency_key,
                    payload,
                } => {
                    if tenant_id != &scope.tenant_id
                        || idempotency_key != &scope.key
                        || scope.operation_id != "items.create"
                    {
                        return Err(invalid("v01_item_effect_idempotency_scope_mismatch"));
                    }
                    let name = payload
                        .get("name")
                        .and_then(Value::as_str)
                        .ok_or_else(|| invalid("item_name_missing_from_durable_effect"))?;
                    let item_id = Uuid::new_v4().to_string();
                    let now: i64 = tx
                        .query_one(
                            "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                            &[],
                        )
                        .await?
                        .get(0);
                    tx.execute(
                        &format!(
                            "INSERT INTO {} (item_id,tenant_id,name,created_at) VALUES ($1::text::uuid,$2,$3,$4)",
                            self.table("e002_v01_items")
                        ),
                        &[&item_id, &scope.tenant_id, &name, &now],
                    )
                    .await?;
                    if let Some(data) = response_body.get_mut("data").and_then(Value::as_object_mut)
                    {
                        data.insert("id".to_owned(), Value::String(item_id));
                    } else {
                        return Err(invalid("item_response_data_missing"));
                    }
                    self.fault("after_item")?;
                }
                DurableEffect::JobAdmission {
                    tenant_id,
                    operation_id,
                    idempotency_key,
                    payload,
                } => {
                    if tenant_id != &scope.tenant_id
                        || operation_id != &scope.operation_id
                        || !matches!(operation_id.as_str(), "jobs.submit" | "jobs.cancel")
                        || idempotency_key != &scope.key
                    {
                        return Err(invalid("v01_job_effect_idempotency_scope_mismatch"));
                    }
                    let payload_json = encode_json(payload)?;
                    let outbox_payload = json!({
                        "topic": operation_id,
                        "payload": payload,
                    });
                    let outbox_json = encode_json(&outbox_payload)?;
                    let job_id = Uuid::new_v4().to_string();
                    let event_id = Uuid::new_v4().to_string();
                    let now = SystemTime::now()
                        .duration_since(UNIX_EPOCH)
                        .map_err(|_| invalid("system_clock_before_epoch"))?
                        .as_millis() as i64;
                    let deadline_at = if scope.operation_id == "jobs.submit" {
                        now.checked_add(3_600_000)
                            .ok_or_else(|| invalid("job_deadline_overflow"))?
                    } else {
                        0
                    };
                    tx.execute(
                        &format!(
                            "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at,deadline_at) VALUES ($1::text::uuid,$2,$3,$4,'queued',$5,$6)",
                            self.table("e002_jobs")
                        ),
                        &[&job_id, &scope.tenant_id, &scope.operation_id, &payload_json, &now, &deadline_at],
                    )
                    .await?;
                    self.fault("after_job")?;
                    tx.execute(
                        &format!(
                            "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3,$4::text::uuid,$5,$6)",
                            self.table("e002_outbox")
                        ),
                        &[&event_id, &scope.tenant_id, &scope.operation_id, &job_id, &outbox_json, &now],
                    )
                    .await?;
                    self.fault("after_outbox")?;
                    let outcome_json =
                        encode_json(&json!({"job_id":job_id.clone(),"state":"queued"}))?;
                    tx.execute(
                        &format!(
                            "INSERT INTO {} (tenant_id,operation_id,idempotency_key,request_hash,job_id,outcome_json) VALUES ($1,$2,$3,$4,$5::text::uuid,$6)",
                            self.table("e002_idempotency_records")
                        ),
                        &[&scope.tenant_id, &scope.operation_id, &scope.key, &scope.request_hash, &job_id, &outcome_json],
                    )
                    .await?;
                    self.fault("after_idempotency")?;
                    if let Some(data) = response_body.get_mut("data").and_then(Value::as_object_mut)
                    {
                        data.insert("id".to_owned(), Value::String(job_id));
                        data.insert("state".to_owned(), Value::String("queued".to_owned()));
                    }
                }
                DurableEffect::JobCancellation { .. } => {
                    return Err(invalid(
                        "job_cancellation_must_not_use_idempotency_reservation",
                    ));
                }
            }
        }

        let response_body_json = encode_json(&response_body)?;
        tx.execute(
            &format!(
                "INSERT INTO {results} (tenant_id,operation_id,idempotency_key,request_hash,response_status,response_body_json) VALUES ($1,$2,$3,$4,$5,$6)"
            ),
            &[
                &scope.tenant_id,
                &scope.operation_id,
                &scope.key,
                &scope.request_hash,
                &(committed.status as i32),
                &response_body_json,
            ],
        )
        .await?;
        self.insert_v01_audit_tx(&tx, &v01_audit_event(&committed.record))
            .await?;
        self.fault("after_v01_audit")?;
        let committed_at: String = tx
            .query_one("SELECT clock_timestamp()::text", &[])
            .await?
            .get(0);
        let state = committed.record.state.clone();
        let status = committed.status;
        let body = response_body;
        tx.commit().await?;
        self.fault("after_commit")?;
        Ok(IdempotencyCommit::Executed {
            status,
            body,
            state,
            committed_at,
        })
    }

    async fn authorize_v01_resource(
        &self,
        tenant_id: &str,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
    ) -> StorageResult<ResourceAuthorization> {
        let is_job = route == "/jobs/{id}" || route == "/jobs/{id}/cancel";
        let is_item_id = route == "/items/{id}";
        let is_item_name = route == "/items/by-name/{name}";
        if !is_job && !is_item_id && !is_item_name {
            return Ok(ResourceAuthorization::NotApplicable);
        }
        validate_text(tenant_id, "tenant_id")?;
        let client = self.client.lock().await;
        let row = if is_item_name {
            let Some(name) = path_parameters.get("name") else {
                return Ok(ResourceAuthorization::NotFound);
            };
            client
                .query_opt(
                    &format!(
                        "SELECT tenant_id FROM {} WHERE name=$1 ORDER BY (tenant_id=$2) DESC, created_at, item_id LIMIT 1",
                        self.table("e002_v01_items")
                    ),
                    &[name, &tenant_id],
                )
                .await?
        } else {
            let Some(resource_id) = path_parameters.get("id") else {
                return Ok(ResourceAuthorization::NotFound);
            };
            let Ok(_parsed_id) = Uuid::parse_str(resource_id) else {
                return Ok(ResourceAuthorization::NotFound);
            };
            let (table, column) = if is_job {
                (self.table("e002_jobs"), "job_id")
            } else {
                (self.table("e002_v01_items"), "item_id")
            };
            client
                .query_opt(
                    &format!("SELECT tenant_id FROM {table} WHERE {column}=$1::text::uuid"),
                    &[resource_id],
                )
                .await?
        };
        match row {
            None => Ok(ResourceAuthorization::NotFound),
            Some(row) => {
                let owner: String = row.get(0);
                if owner == tenant_id {
                    Ok(ResourceAuthorization::Owned)
                } else {
                    Ok(ResourceAuthorization::TenantMismatch)
                }
            }
        }
    }

    async fn read_v01_resource(
        &self,
        tenant_id: &str,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
    ) -> StorageResult<Option<Value>> {
        validate_text(tenant_id, "tenant_id")?;
        let client = self.client.lock().await;
        match route {
            "/items/{id}" => {
                let Some(item_id) = path_parameters.get("id") else {
                    return Ok(None);
                };
                let Ok(_parsed_id) = Uuid::parse_str(item_id) else {
                    return Ok(None);
                };
                let row = client.query_opt(
                    &format!("SELECT item_id::text,name FROM {} WHERE tenant_id=$1 AND item_id=$2::text::uuid", self.table("e002_v01_items")),
                    &[&tenant_id, &item_id],
                ).await?;
                row.map(|row| {
                    Ok(json!({
                        "id": row.get::<_, String>(0),
                        "name": row.get::<_, String>(1),
                    }))
                })
                .transpose()
            }
            "/items/by-name/{name}" => {
                let Some(name) = path_parameters.get("name") else {
                    return Ok(None);
                };
                let row = client.query_opt(
                    &format!("SELECT item_id::text,name FROM {} WHERE tenant_id=$1 AND name=$2 ORDER BY created_at,item_id LIMIT 1", self.table("e002_v01_items")),
                    &[&tenant_id, &name],
                ).await?;
                row.map(|row| {
                    Ok(json!({
                        "id": row.get::<_, String>(0),
                        "name": row.get::<_, String>(1),
                    }))
                })
                .transpose()
            }
            "/jobs/{id}" => {
                let Some(job_id) = path_parameters.get("id") else {
                    return Ok(None);
                };
                let Ok(_parsed_id) = Uuid::parse_str(job_id) else {
                    return Ok(None);
                };
                let row = client.query_opt(
                    &format!("SELECT job_id::text,state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", self.table("e002_jobs")),
                    &[&tenant_id, &job_id],
                ).await?;
                row.map(|row| {
                    Ok(json!({
                        "id": row.get::<_, String>(0),
                        "state": row.get::<_, String>(1)
                    }))
                })
                .transpose()
            }
            _ => Ok(None),
        }
    }

    pub async fn append_v01_audit(&self, event: V01AuditEvent) -> StorageResult<i64> {
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let sequence = self.insert_v01_audit_tx(&tx, &event).await?;
        tx.commit().await?;
        Ok(sequence)
    }

    pub async fn append_audit(&self, event: AuditEvent) -> StorageResult<i64> {
        self.fault("before_audit_begin")?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        self.fault("before_audit_insert")?;
        let sequence = self.insert_audit_tx(&tx, &event).await?;
        tx.commit().await?;
        self.fault("after_audit_commit")?;
        Ok(sequence)
    }
    pub async fn admit_job(&self, request: AdmissionRequest) -> StorageResult<AdmissionResult> {
        self.admit_job_with_handler(request, || Ok(())).await
    }

    /// Run application work only after the unique PostgreSQL reservation
    /// establishes ownership of this key. The callback runs before durable
    /// admission writes while the same transaction remains open. Replays and
    /// digest conflicts never invoke the callback.
    pub async fn admit_job_with_handler<F>(
        &self,
        request: AdmissionRequest,
        handler: F,
    ) -> StorageResult<AdmissionResult>
    where
        F: FnOnce() -> StorageResult<()>,
    {
        validate_text(&request.tenant_id, "tenant_id")?;
        validate_text(&request.operation_id, "operation_id")?;
        validate_text(&request.idempotency_key, "idempotency_key")?;
        if request.audit.operation_id != request.operation_id
            || request.audit.tenant_id != request.tenant_id
        {
            return Err(invalid("audit_scope_mismatch"));
        }
        if request.audit.created_at < 0 {
            return Err(invalid("invalid_created_at"));
        }
        let payload_json = encode_json(&request.payload)?;
        let outbox_json = encode_json(&request.outbox_payload)?;
        let request_hash = canonical_hash(
            &json!({"operation_id":request.operation_id,"payload":request.payload}),
        )?;
        self.fault("before_begin")?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        // The unique reservation is the cross-process linearization point.
        // A concurrent INSERT for the same key waits for this transaction to
        // commit or roll back; no process-local lock or check-then-act window
        // participates in ownership.
        let reservation_sql = format!(
            "INSERT INTO {} (tenant_id,operation_id,idempotency_key,request_hash) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING",
            self.table("e002_idempotency_reservations")
        );
        let reserved = tx
            .execute(
                &reservation_sql,
                &[
                    &request.tenant_id,
                    &request.operation_id,
                    &request.idempotency_key,
                    &request_hash,
                ],
            )
            .await?;
        if reserved == 0 {
            let lookup = format!("SELECT request_hash,outcome_json FROM {} WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3", self.table("e002_idempotency_records"));
            let row = tx
                .query_opt(
                    &lookup,
                    &[
                        &request.tenant_id,
                        &request.operation_id,
                        &request.idempotency_key,
                    ],
                )
                .await?
                .ok_or_else(|| invalid("idempotency_reservation_without_result"))?;
            let prior_hash: String = row.get(0);
            let prior_outcome: String = row.get(1);
            let (status, outcome, decision, reason) = if prior_hash == request_hash {
                (
                    "replayed",
                    serde_json::from_str::<Value>(&prior_outcome)?,
                    "allow",
                    "IDEMPOTENCY_REPLAY",
                )
            } else {
                (
                    "conflict",
                    json!({"code":"CONFLICT"}),
                    "deny",
                    "IDEMPOTENCY_PAYLOAD_CONFLICT",
                )
            };
            let event = AuditEvent {
                request_id: request.audit.request_id,
                tenant_id: request.tenant_id,
                operation_id: request.operation_id,
                decision: decision.into(),
                reason_code: reason.into(),
                outcome: outcome.clone(),
                created_at: request.audit.created_at,
            };
            self.insert_audit_tx(&tx, &event).await?;
            tx.commit().await?;
            return Ok(AdmissionResult {
                status: status.into(),
                outcome,
            });
        }
        // Only the transaction that inserted the unique reservation reaches
        // the callback. Its effects and the result/audit writes below commit
        // atomically with that reservation.
        self.fault("after_reservation")?;
        handler()?;
        let job_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        let outcome = json!({"job_id":job_id,"state":"queued"});
        let outcome_json = encode_json(&outcome)?;
        let now: i64 = tx
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let deadline_at = if request.operation_id == "jobs.submit" {
            now.checked_add(3_600_000)
                .ok_or_else(|| invalid("job_deadline_overflow"))?
        } else {
            0
        };
        let insert_job = format!("INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at,deadline_at) VALUES ($1::text::uuid,$2,$3,$4,'queued',$5,$6)",self.table("e002_jobs"));
        tx.execute(
            &insert_job,
            &[
                &job_id,
                &request.tenant_id,
                &request.operation_id,
                &payload_json,
                &now,
                &deadline_at,
            ],
        )
        .await?;
        self.fault("after_job")?;
        let insert_outbox = format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3,$4::text::uuid,$5,$6)",self.table("e002_outbox"));
        tx.execute(
            &insert_outbox,
            &[
                &event_id,
                &request.tenant_id,
                &request.operation_id,
                &job_id,
                &outbox_json,
                &now,
            ],
        )
        .await?;
        self.fault("after_outbox")?;
        let insert_idem = format!("INSERT INTO {} (tenant_id,operation_id,idempotency_key,request_hash,job_id,outcome_json) VALUES ($1,$2,$3,$4,$5::text::uuid,$6)",self.table("e002_idempotency_records"));
        tx.execute(
            &insert_idem,
            &[
                &request.tenant_id,
                &request.operation_id,
                &request.idempotency_key,
                &request_hash,
                &job_id,
                &outcome_json,
            ],
        )
        .await?;
        self.fault("after_idempotency")?;
        let event = AuditEvent {
            request_id: request.audit.request_id,
            tenant_id: request.tenant_id,
            operation_id: request.operation_id,
            decision: "allow".into(),
            reason_code: "JOB_ADMITTED".into(),
            outcome: outcome.clone(),
            created_at: now,
        };
        self.insert_audit_tx(&tx, &event).await?;
        self.fault("after_audit")?;
        self.fault("before_commit")?;
        tx.commit().await?;
        self.fault("after_commit")?;
        Ok(AdmissionResult {
            status: "created".into(),
            outcome,
        })
    }
    pub async fn lookup_idempotency(
        &self,
        tenant: &str,
        operation: &str,
        key: &str,
    ) -> StorageResult<Option<IdempotencyRecord>> {
        let sql = format!("SELECT tenant_id,operation_id,idempotency_key,request_hash,job_id::text,outcome_json FROM {} WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3",self.table("e002_idempotency_records"));
        let client = self.client.lock().await;
        let Some(row) = client.query_opt(&sql, &[&tenant, &operation, &key]).await? else {
            return Ok(None);
        };
        let outcome: String = row.get(5);
        Ok(Some(IdempotencyRecord {
            tenant_id: row.get(0),
            operation_id: row.get(1),
            idempotency_key: row.get(2),
            request_hash: row.get(3),
            job_id: row.get(4),
            outcome: serde_json::from_str(&outcome)?,
        }))
    }
    pub async fn read_job(&self, job_id: &str) -> StorageResult<Option<Job>> {
        let sql = format!("SELECT job_id::text,tenant_id,operation_id,payload_json,state,created_at FROM {} WHERE job_id=$1::text::uuid",self.table("e002_jobs"));
        let client = self.client.lock().await;
        let Some(row) = client.query_opt(&sql, &[&job_id]).await? else {
            return Ok(None);
        };
        let payload: String = row.get(3);
        Ok(Some(Job {
            job_id: row.get(0),
            tenant_id: row.get(1),
            operation_id: row.get(2),
            payload: serde_json::from_str(&payload)?,
            state: row.get(4),
            created_at: row.get(5),
        }))
    }
    fn outbox_from_row(row: &Row) -> StorageResult<OutboxEvent> {
        let payload: String = row.get(4);
        Ok(OutboxEvent {
            event_id: row.get(0),
            tenant_id: row.get(1),
            operation_id: row.get(2),
            job_id: row.get(3),
            payload: serde_json::from_str(&payload)?,
            created_at: row.get(5),
            lease_owner: row.get(6),
            lease_token: row.get(7),
            lease_until: row.get(8),
            delivered_at: row.get(9),
        })
    }
    pub async fn read_outbox_for_job(&self, job_id: &str) -> StorageResult<Option<OutboxEvent>> {
        let sql = format!("SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE job_id=$1::text::uuid",self.table("e002_outbox"));
        let client = self.client.lock().await;
        let Some(row) = client.query_opt(&sql, &[&job_id]).await? else {
            return Ok(None);
        };
        Ok(Some(Self::outbox_from_row(&row)?))
    }
    pub async fn read_outbox(&self, event_id: &str) -> StorageResult<Option<OutboxEvent>> {
        let sql = format!("SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid",self.table("e002_outbox"));
        let client = self.client.lock().await;
        let Some(row) = client.query_opt(&sql, &[&event_id]).await? else {
            return Ok(None);
        };
        Ok(Some(Self::outbox_from_row(&row)?))
    }
    pub async fn claim_outbox(
        &self,
        consumer: &str,
        limit: i64,
        lease_seconds: i64,
        now: i64,
    ) -> StorageResult<Vec<OutboxEvent>> {
        validate_text(consumer, "consumer")?;
        if !(1..=1000).contains(&limit) || lease_seconds < 1 || now < 0 {
            return Err(invalid("invalid_outbox_claim"));
        }
        let lease_until = now
            .checked_add(lease_seconds)
            .ok_or_else(|| invalid("outbox_lease_overflow"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let select = format!("SELECT event_id::text FROM {} WHERE delivered_at IS NULL AND (lease_until IS NULL OR lease_until <= $1) ORDER BY created_at,event_id LIMIT $2 FOR UPDATE SKIP LOCKED",self.table("e002_outbox"));
        let ids: Vec<String> = tx
            .query(&select, &[&now, &limit])
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let update = format!("UPDATE {} SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2 WHERE event_id=$3::text::uuid AND delivered_at IS NULL",self.table("e002_outbox"));
        let read = format!("SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid",self.table("e002_outbox"));
        let mut result = Vec::with_capacity(ids.len());
        for id in ids {
            tx.execute(&update, &[&consumer, &lease_until, &id]).await?;
            result.push(Self::outbox_from_row(&tx.query_one(&read, &[&id]).await?)?);
        }
        tx.commit().await?;
        Ok(result)
    }
    /// Claim only durable v0.1 jobs.submit events. The outbox lease token is
    /// the fencing token; queued jobs and expired running jobs are eligible,
    /// while cancellation-requested jobs are never reclaimed as ordinary work.
    pub async fn claim_job_events(
        &self,
        tenant_id: &str,
        worker_id: &str,
        limit: i64,
        lease_millis: i64,
    ) -> StorageResult<Vec<ClaimedJobEvent>> {
        validate_text(tenant_id, "tenant_id")?;
        validate_text(worker_id, "worker_id")?;
        if !(1..=64).contains(&limit) || lease_millis < 300 {
            return Err(invalid("invalid_job_claim"));
        }
        let process_identity = crate::process_identity::current_process_identity()
            .map_err(|_| invalid("execution_process_identity_unavailable"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        tx.query_one(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            &[&"e002-global-job-capacity-v1"],
        )
        .await?;
        let now_millis: i64 = tx
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);

        // Queued jobs have no live execution to stop. Expire them atomically
        // with their submit outbox acknowledgement and one terminal audit row.
        let expired_sql = format!(
            "SELECT j.job_id::text,j.tenant_id,o.event_id::text,j.deadline_at FROM {} j JOIN {} o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id WHERE j.operation_id='jobs.submit' AND j.state='queued' AND j.deadline_at>0 AND j.deadline_at<=$1 AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL ORDER BY j.deadline_at,j.job_id FOR UPDATE OF j,o SKIP LOCKED",
            self.table("e002_jobs"), self.table("e002_outbox")
        );
        let expired_rows = tx.query(&expired_sql, &[&now_millis]).await?;
        for row in expired_rows {
            let job_id: String = row.get(0);
            let expired_tenant: String = row.get(1);
            let event_id: String = row.get(2);
            let deadline_at: i64 = row.get(3);
            let updated = tx.execute(
                &format!("UPDATE {} SET state='expired' WHERE tenant_id=$1 AND job_id=$2::text::uuid AND state='queued' AND deadline_at<=$3", self.table("e002_jobs")),
                &[&expired_tenant,&job_id,&now_millis],
            ).await?;
            if updated != 1 {
                return Err(invalid("queued_job_expiry_race"));
            }
            let acked = tx.execute(
                &format!("UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND tenant_id=$3 AND delivered_at IS NULL", self.table("e002_outbox")),
                &[&now_millis,&event_id,&expired_tenant],
            ).await?;
            if acked != 1 {
                return Err(invalid("queued_job_expiry_outbox_race"));
            }
            let audit_id = Uuid::new_v4().to_string();
            let details = json!({"job_id":job_id,"event_id":event_id,"outcome":"expired","deadline_at":deadline_at});
            tx.execute(
                &format!("INSERT INTO {} (event_id,request_id,tenant_id,operation_id,decision,reason_code,outcome_json,created_at) VALUES ($1::text::uuid,$2,$3,'jobs.submit','allow','JOB_EXPIRED',$4,$5)", self.table("e002_audit")),
                &[&audit_id,&format!("deadline-expired-{event_id}"),&expired_tenant,&details.to_string(),&now_millis],
            ).await?;
            let terminal_event_id = Uuid::new_v4().to_string();
            let terminal_payload = json!({"job_id":job_id,"execution_generation":0,"cancellation_generation":0,"terminal_state":"expired","terminal_reason":"deadline_expired","source_event_id":event_id});
            tx.execute(
                &format!("INSERT INTO {} (event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,source_event_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3::text::uuid,0,0,'expired','deadline_expired',$4::text::uuid,$5,$6)", self.table("e002_v01_terminal_outbox")),
                &[&terminal_event_id,&expired_tenant,&job_id,&event_id,&encode_json(&terminal_payload)?,&now_millis],
            ).await?;
        }
        // Running deadline expiry and retry exhaustion require an exact-generation
        // stop command. Lease expiry alone never terminalizes a running job.
        let stop_sql = format!(
            "SELECT j.job_id::text,j.tenant_id,j.cancellation_generation,j.execution_generation,j.attempt_count,j.deadline_at,CASE WHEN j.deadline_at>0 AND j.deadline_at<=$1 THEN 'expired' ELSE 'failed' END,CASE WHEN j.deadline_at>0 AND j.deadline_at<=$1 THEN 'deadline_expired' ELSE 'retry_exhausted' END FROM {} j JOIN {} o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id WHERE j.operation_id='jobs.submit' AND j.state='running' AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL AND ((j.deadline_at>0 AND j.deadline_at<=$1) OR (j.attempt_count>=3 AND (o.lease_until IS NULL OR o.lease_until<=$1))) ORDER BY CASE WHEN j.deadline_at>0 AND j.deadline_at<=$1 THEN 0 ELSE 1 END,j.deadline_at,j.job_id LIMIT 64 FOR UPDATE OF j,o SKIP LOCKED",
            self.table("e002_jobs"), self.table("e002_outbox")
        );
        let terminal_candidates = tx.query(&stop_sql, &[&now_millis]).await?;
        for row in terminal_candidates {
            let job_id: String = row.get(0);
            let terminal_tenant: String = row.get(1);
            let cancellation_generation: i64 = row.get(2);
            let execution_generation: i64 = row.get(3);
            let attempt_count: i64 = row.get(4);
            let deadline_at: i64 = row.get(5);
            let terminal_state: String = row.get(6);
            let terminal_reason: String = row.get(7);
            let next_generation = cancellation_generation
                .checked_add(1)
                .filter(|value| *value > 0)
                .ok_or_else(|| invalid("cancellation_generation_overflow"))?;
            let updated = tx.execute(
                &format!("UPDATE {} SET state='cancellation_requested',cancellation_generation=$1 WHERE tenant_id=$2 AND job_id=$3::text::uuid AND state='running' AND cancellation_generation=$4 AND execution_generation=$5", self.table("e002_jobs")),
                &[&next_generation,&terminal_tenant,&job_id,&cancellation_generation,&execution_generation],
            ).await?;
            if updated != 1 {
                return Err(invalid("running_job_terminal_request_race"));
            }
            let command_job_id = Uuid::new_v4().to_string();
            let stop_event_id = Uuid::new_v4().to_string();
            let command_payload = json!({
                "job_id": job_id,
                "cancellation_generation": next_generation,
                "execution_generation": execution_generation,
                "terminal_state": terminal_state,
                "terminal_reason": terminal_reason,
            });
            let command_payload_json = encode_json(&command_payload)?;
            let outbox_payload = json!({"topic":"jobs.stop","payload":command_payload});
            let outbox_payload_json = encode_json(&outbox_payload)?;
            tx.execute(
                &format!("INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3,'queued',$4)", self.table("e002_jobs")),
                &[&command_job_id,&terminal_tenant,&command_payload_json,&now_millis],
            ).await?;
            tx.execute(
                &format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3::text::uuid,$4,$5)", self.table("e002_outbox")),
                &[&stop_event_id,&terminal_tenant,&command_job_id,&outbox_payload_json,&now_millis],
            ).await?;
            let audit_id = Uuid::new_v4().to_string();
            let audit_reason = if terminal_state == "expired" {
                "JOB_DEADLINE_STOP_REQUESTED"
            } else {
                "JOB_RETRY_EXHAUSTED_STOP_REQUESTED"
            };
            let details = json!({"job_id":job_id,"event_id":stop_event_id,"execution_generation":execution_generation,"cancellation_generation":next_generation,"attempt_count":attempt_count,"deadline_at":deadline_at,"terminal_state":terminal_state,"terminal_reason":terminal_reason});
            tx.execute(
                &format!("INSERT INTO {} (event_id,request_id,tenant_id,operation_id,decision,reason_code,outcome_json,created_at) VALUES ($1::text::uuid,$2,$3,'jobs.submit','allow',$4,$5,$6)", self.table("e002_audit")),
                &[&audit_id,&format!("termination-request-{stop_event_id}"),&terminal_tenant,&audit_reason,&details.to_string(),&now_millis],
            ).await?;
        }

        let counts = tx.query_one(
            &format!(
                "SELECT COUNT(DISTINCT j.job_id) FILTER (WHERE j.state IN ('running','cancellation_requested')), COUNT(DISTINCT j.job_id) FILTER (WHERE j.state='running' AND o.event_id IS NOT NULL AND o.delivered_at IS NULL AND (o.lease_until IS NULL OR o.lease_until <= $1)) FROM {} j LEFT JOIN {} o ON o.job_id=j.job_id AND o.tenant_id=j.tenant_id AND o.operation_id='jobs.submit' WHERE j.operation_id='jobs.submit'",
                self.table("e002_jobs"), self.table("e002_outbox")
            ),
            &[&now_millis],
        ).await?;
        let running: i64 = counts.get(0);
        let expired_running: i64 = counts.get(1);
        let free_slots = (16_i64 - running).max(0);
        let claim_limit = limit.min(free_slots + expired_running);
        if claim_limit == 0 {
            tx.commit().await?;
            return Ok(Vec::new());
        }
        let lease_until = now_millis
            .checked_add(lease_millis)
            .ok_or_else(|| invalid("job_lease_overflow"))?;
        let select = format!(
            "SELECT o.event_id::text FROM {} o JOIN {} j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id WHERE o.tenant_id=$1 AND o.operation_id='jobs.submit' AND o.delivered_at IS NULL AND (o.lease_until IS NULL OR o.lease_until <= $2) AND j.state IN ('queued','running') AND (j.state='queued' OR (j.state='running' AND j.attempt_count < 3)) AND (j.state='running' OR $4::bigint < 16) ORDER BY CASE WHEN j.state='running' THEN 0 ELSE 1 END,o.created_at,o.event_id LIMIT $3::bigint FOR UPDATE OF j,o SKIP LOCKED",
            self.table("e002_outbox"), self.table("e002_jobs")
        );
        let ids: Vec<String> = tx
            .query(&select, &[&tenant_id, &now_millis, &claim_limit, &running])
            .await?
            .iter()
            .map(|row| row.get(0))
            .collect();
        let lease = format!(
            "UPDATE {} SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2 WHERE event_id=$3::text::uuid AND tenant_id=$4 AND operation_id='jobs.submit' AND delivered_at IS NULL",
            self.table("e002_outbox")
        );
        let start = format!(
            "UPDATE {} SET state='running',execution_generation=execution_generation+1,attempt_count=attempt_count+1,execution_host_id=$3,execution_pid_namespace=$4,execution_boot_id=$5,execution_pid=$6,execution_start_token=$7,execution_worker_id=$8 WHERE job_id=(SELECT job_id FROM {} WHERE event_id=$1::text::uuid AND tenant_id=$2) AND tenant_id=$2 AND state IN ('queued','running') RETURNING execution_generation",
            self.table("e002_jobs"), self.table("e002_outbox")
        );
        let read = format!(
            "SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid AND tenant_id=$2",
            self.table("e002_outbox")
        );
        let mut claimed = Vec::with_capacity(ids.len());
        for id in ids {
            tx.execute(&lease, &[&worker_id, &lease_until, &id, &tenant_id])
                .await?;
            let execution_generation: i64 = tx
                .query_one(
                    &start,
                    &[
                        &id,
                        &tenant_id,
                        &process_identity.host_id,
                        &process_identity.pid_namespace_id,
                        &process_identity.boot_id,
                        &(process_identity.pid as i64),
                        &process_identity.start_token,
                        &worker_id,
                    ],
                )
                .await?
                .get(0);
            let event = Self::outbox_from_row(&tx.query_one(&read, &[&id, &tenant_id]).await?)?;
            claimed.push(ClaimedJobEvent {
                event,
                execution_generation,
            });
        }
        tx.commit().await?;
        Ok(claimed)
    }

    pub async fn renew_job_lease(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        execution_generation: i64,
        lease_millis: i64,
    ) -> StorageResult<bool> {
        if lease_token < 1 || execution_generation < 1 || lease_millis < 300 {
            return Err(invalid("invalid_job_lease_renewal"));
        }
        let event_uuid = Uuid::parse_str(event_id)
            .map_err(|_| invalid("invalid_job_event_id"))?
            .to_string();
        let sql = format!(
            "UPDATE {} o SET lease_until=((EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint + $1) FROM {} j WHERE o.event_id=$2::text::uuid AND o.tenant_id=$3 AND o.lease_owner=$4 AND o.lease_token=$5 AND o.lease_until>((EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint) AND o.delivered_at IS NULL AND o.operation_id='jobs.submit' AND j.job_id=o.job_id AND j.tenant_id=o.tenant_id AND j.state='running' AND j.execution_generation=$6",
            self.table("e002_outbox"), self.table("e002_jobs")
        );
        let client = self.client.lock().await;
        Ok(client
            .execute(
                &sql,
                &[
                    &lease_millis,
                    &event_uuid,
                    &tenant_id,
                    &worker_id,
                    &lease_token,
                    &execution_generation,
                ],
            )
            .await?
            == 1)
    }

    /// Commit a terminal outcome only while the caller still owns the live
    /// outbox lease and the job remains running. Cancellation wins the race.
    pub async fn finish_job(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        execution_generation: i64,
        outcome: &str,
    ) -> StorageResult<bool> {
        if lease_token < 1 || execution_generation < 1 || !matches!(outcome, "completed" | "failed")
        {
            return Err(invalid("invalid_job_terminal_outcome"));
        }
        let event_uuid = Uuid::parse_str(event_id)
            .map_err(|_| invalid("invalid_job_event_id"))?
            .to_string();
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let now_millis: i64 = tx
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let event_sql = format!(
            "SELECT o.job_id::text FROM {} o JOIN {} j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id WHERE o.event_id=$1::text::uuid AND o.tenant_id=$2 AND o.operation_id='jobs.submit' AND o.lease_owner=$3 AND o.lease_token=$4 AND o.lease_until>$5 AND o.delivered_at IS NULL AND j.execution_generation=$6 AND j.state='running' FOR UPDATE OF o,j",
            self.table("e002_outbox"), self.table("e002_jobs")
        );
        let job_id: String = match tx
            .query_opt(
                &event_sql,
                &[
                    &event_uuid,
                    &tenant_id,
                    &worker_id,
                    &lease_token,
                    &now_millis,
                    &execution_generation,
                ],
            )
            .await?
        {
            Some(row) => row.get(0),
            None => {
                tx.rollback().await?;
                return Ok(false);
            }
        };
        let update_job = format!(
            "UPDATE {} SET state=$1 WHERE job_id=$2::text::uuid AND tenant_id=$3 AND execution_generation=$4 AND state='running'",
            self.table("e002_jobs")
        );
        if tx
            .execute(
                &update_job,
                &[&outcome, &job_id, &tenant_id, &execution_generation],
            )
            .await?
            != 1
        {
            tx.rollback().await?;
            return Ok(false);
        }
        let mark = format!(
            "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL",
            self.table("e002_outbox")
        );
        if tx
            .execute(
                &mark,
                &[
                    &now_millis,
                    &event_uuid,
                    &tenant_id,
                    &worker_id,
                    &lease_token,
                ],
            )
            .await?
            != 1
        {
            tx.rollback().await?;
            return Ok(false);
        }
        let audit_id = Uuid::new_v4().to_string();
        let audit = format!(
            "INSERT INTO {} (event_id,request_id,tenant_id,operation_id,decision,reason_code,outcome_json,created_at) VALUES ($1::text::uuid,$2,$3,'jobs.submit','allow',$4,$5,$6)",
            self.table("e002_audit")
        );
        let details = json!({"job_id":job_id,"event_id":event_id,"worker_id":worker_id,"outcome":outcome,"lease_token":lease_token,"execution_generation":execution_generation});
        tx.execute(
            &audit,
            &[
                &audit_id,
                &format!("worker-{event_id}"),
                &tenant_id,
                &format!("JOB_{}", outcome.to_ascii_uppercase()),
                &details.to_string(),
                &now_millis,
            ],
        )
        .await?;
        let terminal_event_id = Uuid::new_v4().to_string();
        let terminal_reason = if outcome == "completed" {
            "completed"
        } else {
            "execution_failed"
        };
        let terminal_payload = json!({"job_id":job_id,"execution_generation":execution_generation,"cancellation_generation":0,"terminal_state":outcome,"terminal_reason":terminal_reason,"source_event_id":event_uuid});
        tx.execute(
            &format!("INSERT INTO {} (event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,source_event_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3::text::uuid,$4,0,$5,$6,$7::text::uuid,$8,$9)", self.table("e002_v01_terminal_outbox")),
            &[&terminal_event_id,&tenant_id,&job_id,&execution_generation,&outcome,&terminal_reason,&event_uuid,&encode_json(&terminal_payload)?,&now_millis],
        ).await?;
        tx.commit().await?;
        Ok(true)
    }

    async fn claim_cancellation_outbox(
        &self,
        consumer: &str,
        limit: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<Vec<OutboxEvent>> {
        validate_text(consumer, "consumer")?;
        if !(1..=1000).contains(&limit) || lease_millis < 1 || now_millis < 0 {
            return Err(invalid("invalid_cancellation_outbox_claim"));
        }
        let lease_until = now_millis
            .checked_add(lease_millis)
            .ok_or_else(|| invalid("cancellation_lease_overflow"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let select = format!(
            "SELECT event_id::text FROM {} WHERE operation_id='jobs.cancel' AND delivered_at IS NULL AND (lease_until IS NULL OR lease_until <= $1) ORDER BY created_at,event_id LIMIT $2 FOR UPDATE SKIP LOCKED",
            self.table("e002_outbox")
        );
        let ids: Vec<String> = tx
            .query(&select, &[&now_millis, &limit])
            .await?
            .iter()
            .map(|row| row.get(0))
            .collect();
        let update = format!(
            "UPDATE {} SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2 WHERE event_id=$3::text::uuid AND delivered_at IS NULL",
            self.table("e002_outbox")
        );
        let read = format!(
            "SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid",
            self.table("e002_outbox")
        );
        let mut events = Vec::with_capacity(ids.len());
        for id in ids {
            tx.execute(&update, &[&consumer, &lease_until, &id]).await?;
            events.push(Self::outbox_from_row(&tx.query_one(&read, &[&id]).await?)?);
        }
        tx.commit().await?;
        Ok(events)
    }

    async fn apply_cancellation_event(
        &self,
        event: &OutboxEvent,
        consumer: &str,
        now_millis: i64,
    ) -> StorageResult<Value> {
        if event.operation_id != "jobs.cancel" {
            return Err(invalid("unexpected_cancellation_operation"));
        }
        let target_job_id = event
            .payload
            .get("payload")
            .and_then(|payload| payload.get("job_id"))
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("cancellation_target_job_id_missing"))?;
        Uuid::parse_str(target_job_id)
            .map_err(|_| invalid("cancellation_target_job_id_invalid"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;

        let consumed = tx.execute(
            &format!(
                "INSERT INTO {} (consumer,event_id,consumed_at) VALUES ($1,$2::text::uuid,$3) ON CONFLICT (consumer,event_id) DO NOTHING",
                self.table("e002_consumed_events")
            ),
            &[&consumer, &event.event_id, &now_millis],
        ).await?;
        if consumed == 0 {
            let previous: String = tx
                .query_one(
                    &format!(
                        "SELECT effect_json FROM {} WHERE consumer=$1 AND event_id=$2::text::uuid",
                        self.table("e002_consumer_effects")
                    ),
                    &[&consumer, &event.event_id],
                )
                .await?
                .get(0);
            let acked = tx.execute(
                &format!(
                    "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND lease_owner=$3 AND lease_token=$4 AND delivered_at IS NULL",
                    self.table("e002_outbox")
                ),
                &[&now_millis, &event.event_id, &consumer, &event.lease_token],
            ).await?;
            if acked != 1 {
                return Err(invalid("cancellation_outbox_lease_lost_before_ack"));
            }
            tx.commit().await?;
            return Ok(serde_json::from_str(&previous)?);
        }

        let target = tx
            .query_opt(
                &format!(
                    "SELECT state,cancellation_generation,execution_generation FROM {} WHERE job_id=$1::text::uuid AND tenant_id=$2 FOR UPDATE",
                    self.table("e002_jobs")
                ),
                &[&target_job_id, &event.tenant_id],
            )
            .await?;
        let mut target_execution_generation: Option<i64> = None;
        let (
            target_state,
            http_status,
            admission_outcome,
            validation_error,
            execution_outcome,
            stop_generation,
        ) = match target {
            None => (
                None,
                404,
                "rejected_validation",
                Some("JOB_NOT_FOUND"),
                "not_executed",
                None,
            ),
            Some(row) => {
                let current: String = row.get(0);
                let current_generation: i64 = row.get(1);
                let current_execution_generation: i64 = row.get(2);
                target_execution_generation = Some(current_execution_generation);
                match current.as_str() {
                    "queued" => (Some(current), 409, "admitted", None, "not_executed", None),
                    "running" => {
                        if current_execution_generation < 1 {
                            return Err(invalid("stop_execution_generation_missing"));
                        }
                        let next_generation = current_generation
                            .checked_add(1)
                            .ok_or_else(|| invalid("cancellation_generation_overflow"))?;
                        tx.execute(
                            &format!(
                                "UPDATE {} SET state='cancellation_requested',cancellation_generation=$3 WHERE job_id=$1::text::uuid AND tenant_id=$2",
                                self.table("e002_jobs")
                            ),
                            &[&target_job_id, &event.tenant_id, &next_generation],
                        )
                        .await?;
                        self.fault("after_cancellation_state")?;
                        (
                            Some("cancellation_requested".to_owned()),
                            202,
                            "admitted",
                            None,
                            "completed",
                            Some(next_generation),
                        )
                    }
                    "cancellation_requested" => {
                        let generation = if current_generation == 0 {
                            let next_generation = 1_i64;
                            tx.execute(
                                &format!(
                                    "UPDATE {} SET cancellation_generation=$3 WHERE job_id=$1::text::uuid AND tenant_id=$2",
                                    self.table("e002_jobs")
                                ),
                                &[&target_job_id, &event.tenant_id, &next_generation],
                            )
                            .await?;
                            next_generation
                        } else {
                            current_generation
                        };
                        (
                            Some(current),
                            202,
                            "admitted",
                            None,
                            "completed",
                            Some(generation),
                        )
                    }
                    "cancelled" => (Some(current), 200, "admitted", None, "completed", None),
                    "completed" | "failed" => {
                        (Some(current), 409, "admitted", None, "completed", None)
                    }
                    _ => return Err(invalid("unsupported_cancellation_target_state")),
                }
            }
        };

        let mut worker_stop_event_id = None;
        if let Some(generation) = stop_generation {
            let stop_execution_generation = target_execution_generation
                .filter(|value| *value > 0)
                .ok_or_else(|| invalid("stop_execution_generation_missing"))?;
            let existing: Option<String> = tx
                .query_opt(
                    &format!(
                        "SELECT event_id::text FROM {} WHERE operation_id='jobs.stop' AND tenant_id=$1 AND payload_json::jsonb->'payload'->>'job_id'=$2 AND payload_json::jsonb->'payload'->>'cancellation_generation'=$3 AND payload_json::jsonb->'payload'->>'execution_generation'=$4 ORDER BY created_at,event_id LIMIT 1",
                        self.table("e002_outbox")
                    ),
                    &[&event.tenant_id, &target_job_id, &generation.to_string(), &stop_execution_generation.to_string()],
                )
                .await?
                .map(|row| row.get(0));
            if let Some(event_id) = existing {
                worker_stop_event_id = Some(event_id);
            } else {
                let command_job_id = Uuid::new_v4().to_string();
                let stop_event_id = Uuid::new_v4().to_string();
                let command_payload = json!({
                    "job_id": target_job_id,
                    "cancellation_generation": generation,
                    "execution_generation": stop_execution_generation,
                    "terminal_state": "cancelled",
                    "terminal_reason": "manual_cancellation",
                });
                let command_payload_json = encode_json(&command_payload)?;
                let outbox_payload = json!({
                    "topic": "jobs.stop",
                    "payload": command_payload,
                });
                let outbox_payload_json = encode_json(&outbox_payload)?;
                tx.execute(
                    &format!(
                        "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3,'queued',$4)",
                        self.table("e002_jobs")
                    ),
                    &[&command_job_id, &event.tenant_id, &command_payload_json, &now_millis],
                )
                .await?;
                self.fault("after_worker_stop_command_job")?;
                tx.execute(
                    &format!(
                        "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3::text::uuid,$4,$5)",
                        self.table("e002_outbox")
                    ),
                    &[&stop_event_id, &event.tenant_id, &command_job_id, &outbox_payload_json, &now_millis],
                )
                .await?;
                self.fault("after_worker_stop_outbox")?;
                worker_stop_event_id = Some(stop_event_id);
            }
        }

        let result = if http_status == 404 {
            "not_found"
        } else if target_state.as_deref() == Some("queued") {
            "not_cancelled"
        } else if http_status == 409 {
            "terminal_conflict"
        } else if target_state.as_deref() == Some("cancelled") {
            "already_cancelled"
        } else {
            "applied"
        };
        let effect = json!({
            "event_id": event.event_id,
            "command_job_id": event.job_id,
            "target_job_id": target_job_id,
            "tenant_id": event.tenant_id,
            "target_state": target_state,
            "http_status": http_status,
            "result": result,
            "worker_stop_event_id": worker_stop_event_id,
            "cancellation_generation": stop_generation,
        });
        let audit = V01AuditEvent {
            request_id: Uuid::new_v4().to_string(),
            principal_id: Some("system:cancellation-consumer".to_owned()),
            tenant_id: Some(event.tenant_id.clone()),
            route: Some("/jobs/{id}/cancel".to_owned()),
            method: Some("POST".to_owned()),
            authz_decision: "allow".to_owned(),
            authz_reason_code: Some("CANCELLATION_CONSUMER".to_owned()),
            validation_result: if validation_error.is_some() {
                "fail"
            } else {
                "pass"
            }
            .to_owned(),
            validation_error_code: validation_error.map(str::to_owned),
            admission_outcome: admission_outcome.to_owned(),
            execution_outcome: execution_outcome.to_owned(),
            execution_error_code: None,
            http_status,
        };
        self.insert_v01_audit_tx(&tx, &audit).await?;
        self.fault("after_cancellation_audit")?;
        tx.execute(
            &format!(
                "INSERT INTO {} (consumer,event_id,effect_json) VALUES ($1,$2::text::uuid,$3)",
                self.table("e002_consumer_effects")
            ),
            &[&consumer, &event.event_id, &encode_json(&effect)?],
        )
        .await?;
        self.fault("after_cancellation_effect")?;
        tx.execute(
            &format!(
                "UPDATE {} SET state='completed' WHERE job_id=$1::text::uuid AND tenant_id=$2",
                self.table("e002_jobs")
            ),
            &[&event.job_id, &event.tenant_id],
        )
        .await?;
        self.fault("before_cancellation_ack")?;
        let acked = tx.execute(
            &format!(
                "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND lease_owner=$3 AND lease_token=$4 AND delivered_at IS NULL",
                self.table("e002_outbox")
            ),
            &[&now_millis, &event.event_id, &consumer, &event.lease_token],
        ).await?;
        if acked != 1 {
            return Err(invalid("cancellation_outbox_lease_lost_before_ack"));
        }
        tx.commit().await?;
        Ok(effect)
    }

    async fn claim_worker_stop_outbox(
        &self,
        tenant_id: &str,
        worker_id: &str,
        limit: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<Vec<OutboxEvent>> {
        validate_text(tenant_id, "tenant_id")?;
        validate_text(worker_id, "worker_id")?;
        if !(1..=1000).contains(&limit) || lease_millis < 1 || now_millis < 0 {
            return Err(invalid("invalid_worker_stop_outbox_claim"));
        }
        let lease_until = now_millis
            .checked_add(lease_millis)
            .ok_or_else(|| invalid("worker_stop_lease_overflow"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let select = format!(
            "SELECT event_id::text FROM {} WHERE operation_id='jobs.stop' AND tenant_id=$1 AND delivered_at IS NULL AND (lease_until IS NULL OR lease_until <= $2) ORDER BY created_at,event_id LIMIT $3 FOR UPDATE SKIP LOCKED",
            self.table("e002_outbox")
        );
        let ids: Vec<String> = tx
            .query(&select, &[&tenant_id, &now_millis, &limit])
            .await?
            .iter()
            .map(|row| row.get(0))
            .collect();
        let update = format!(
            "UPDATE {} SET lease_owner=$1,lease_token=lease_token+1,lease_until=$2 WHERE event_id=$3::text::uuid AND tenant_id=$4 AND delivered_at IS NULL",
            self.table("e002_outbox")
        );
        let read = format!(
            "SELECT event_id::text,tenant_id,operation_id,job_id::text,payload_json,created_at,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid",
            self.table("e002_outbox")
        );
        let mut events = Vec::with_capacity(ids.len());
        for id in ids {
            tx.execute(&update, &[&worker_id, &lease_until, &id, &tenant_id])
                .await?;
            events.push(Self::outbox_from_row(&tx.query_one(&read, &[&id]).await?)?);
        }
        tx.commit().await?;
        Ok(events)
    }

    async fn renew_worker_stop_lease(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<bool> {
        validate_text(event_id, "worker_stop_event_id")?;
        validate_text(tenant_id, "tenant_id")?;
        validate_text(worker_id, "worker_id")?;
        Uuid::parse_str(event_id).map_err(|_| invalid("worker_stop_event_id_invalid"))?;
        if lease_token < 1 || lease_millis < 1 || now_millis < 0 {
            return Err(invalid("invalid_worker_stop_lease_renewal"));
        }
        let lease_until = now_millis
            .checked_add(lease_millis)
            .ok_or_else(|| invalid("worker_stop_lease_overflow"))?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let updated = tx
            .execute(
                &format!(
                    "UPDATE {} SET lease_until=$1 WHERE event_id=$2::text::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$6 AND delivered_at IS NULL",
                    self.table("e002_outbox")
                ),
                &[&lease_until, &event_id, &tenant_id, &worker_id, &lease_token, &now_millis],
            )
            .await?;
        tx.commit().await?;
        Ok(updated == 1)
    }

    async fn reap_worker_stop_command(
        &self,
        event_id: &str,
        tenant_id: &str,
        target_job_id: &str,
        cancellation_generation: i64,
        worker_id: &str,
        lease_token: i64,
        now_millis: i64,
    ) -> StorageResult<Value> {
        validate_text(event_id, "worker_stop_event_id")?;
        validate_text(tenant_id, "tenant_id")?;
        validate_text(worker_id, "worker_id")?;
        Uuid::parse_str(event_id).map_err(|_| invalid("worker_stop_event_id_invalid"))?;
        Uuid::parse_str(target_job_id).map_err(|_| invalid("worker_stop_target_job_id_invalid"))?;
        if cancellation_generation < 1 || lease_token < 1 || now_millis < 0 {
            return Err(invalid("worker_reaper_fields_invalid"));
        }

        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let db_now: i64 = tx
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let event = tx
            .query_opt(
                &format!(
                    "SELECT tenant_id,operation_id,job_id::text,payload_json,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid FOR UPDATE",
                    self.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?
            .ok_or_else(|| invalid("worker_reaper_event_not_found"))?;
        let event_tenant: String = event.get(0);
        let operation_id: String = event.get(1);
        let command_job_id: String = event.get(2);
        let payload_json: String = event.get(3);
        let lease_owner: Option<String> = event.get(4);
        let current_lease_token: i64 = event.get(5);
        let lease_until: Option<i64> = event.get(6);
        let delivered_at: Option<i64> = event.get(7);
        if operation_id != "jobs.stop" || event_tenant != tenant_id {
            return Err(invalid("worker_reaper_stop_target_mismatch"));
        }

        let payload: Value = serde_json::from_str(&payload_json)?;
        let payload_root = payload
            .get("payload")
            .ok_or_else(|| invalid("worker_reaper_payload_missing"))?;
        let payload_job = payload_root
            .get("job_id")
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_reaper_payload_job_missing"))?;
        let payload_cancel = payload_root
            .get("cancellation_generation")
            .and_then(Value::as_i64)
            .ok_or_else(|| invalid("worker_reaper_payload_generation_missing"))?;
        let execution_generation = payload_root
            .get("execution_generation")
            .and_then(Value::as_i64)
            .filter(|value| *value > 0)
            .ok_or_else(|| invalid("worker_reaper_execution_generation_missing"))?;
        let terminal_state = payload_root
            .get("terminal_state")
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_reaper_terminal_state_missing"))?;
        let terminal_reason = payload_root
            .get("terminal_reason")
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_reaper_terminal_reason_missing"))?;
        if payload_job != target_job_id
            || payload_cancel != cancellation_generation
            || !matches!(
                (terminal_state, terminal_reason),
                ("cancelled", "manual_cancellation")
                    | ("expired", "deadline_expired")
                    | ("failed", "retry_exhausted")
            )
        {
            return Err(invalid("worker_reaper_payload_invalid"));
        }

        if let Some(prior) = tx
            .query_opt(
                &format!(
                    "SELECT proof_json FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid AND execution_generation=$3 AND cancellation_generation=$4 AND stop_event_id=$5::text::uuid",
                    self.table("e002_v01_reaper_proofs")
                ),
                &[
                    &tenant_id,
                    &target_job_id,
                    &execution_generation,
                    &cancellation_generation,
                    &event_id,
                ],
            )
            .await?
        {
            let encoded: String = prior.get(0);
            let proof: Value = serde_json::from_str(&encoded)?;
            tx.commit().await?;
            return Ok(json!({
                "result": "replayed",
                "replayed": true,
                "termination_proof": proof
            }));
        }
        if lease_owner.as_deref() != Some(worker_id)
            || current_lease_token != lease_token
            || lease_until.is_none_or(|until| until <= db_now)
            || delivered_at.is_some()
        {
            return Err(invalid("worker_reaper_stop_lease_lost"));
        }

        let job = tx
            .query_opt(
                &format!(
                    "SELECT state,cancellation_generation,execution_generation,execution_worker_id,execution_host_id,execution_pid_namespace,execution_boot_id,execution_pid,execution_start_token FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid FOR UPDATE",
                    self.table("e002_jobs")
                ),
                &[&tenant_id, &target_job_id],
            )
            .await?
            .ok_or_else(|| invalid("worker_reaper_job_not_found"))?;
        let state: String = job.get(0);
        let current_cancel: i64 = job.get(1);
        let current_execution: i64 = job.get(2);
        let original_worker_id: Option<String> = job.get(3);
        let host_id: Option<String> = job.get(4);
        let namespace_id: Option<String> = job.get(5);
        let boot_id: Option<String> = job.get(6);
        let pid: Option<i64> = job.get(7);
        let start_token: Option<String> = job.get(8);
        if state != "cancellation_requested"
            || current_cancel != cancellation_generation
            || current_execution != execution_generation
        {
            return Err(invalid("worker_reaper_job_generation_stale"));
        }
        let original_worker_id = original_worker_id
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| invalid("worker_reaper_original_worker_identity_missing"))?;
        let stored_pid = pid.ok_or_else(|| invalid("worker_reaper_process_identity_missing"))?;
        if !(1..=4_194_304).contains(&stored_pid) {
            return Err(invalid("worker_reaper_process_identity_pid_invalid"));
        }
        let expected = crate::process_identity::ProcessIdentity {
            host_id: host_id.ok_or_else(|| invalid("worker_reaper_process_identity_missing"))?,
            pid_namespace_id: namespace_id
                .ok_or_else(|| invalid("worker_reaper_process_identity_missing"))?,
            boot_id: boot_id.ok_or_else(|| invalid("worker_reaper_process_identity_missing"))?,
            pid: stored_pid as i32,
            start_token: start_token
                .ok_or_else(|| invalid("worker_reaper_process_identity_missing"))?,
        };
        let observer = crate::process_identity::current_process_identity()
            .map_err(|_| invalid("worker_reaper_observer_identity_unavailable"))?;
        let observation =
            crate::process_identity::inspect_process_incarnation("/proc", &expected, &observer)
                .map_err(|_| invalid("worker_reaper_process_probe_failed"))?;
        let observation_name = match observation {
            crate::process_identity::TerminationObservation::ProcessLive => {
                return Err(invalid("worker_reaper_process_still_live"));
            }
            crate::process_identity::TerminationObservation::ProcessAbsent => "process_absent",
            crate::process_identity::TerminationObservation::PidReused => "pid_reused",
            crate::process_identity::TerminationObservation::HostRebooted => "host_rebooted",
        };

        let proof_id = Uuid::new_v4().to_string();
        let proof = json!({
            "proof_id": proof_id,
            "proof_type": "linux_procfs_process_incarnation",
            "tenant_id": tenant_id,
            "job_id": target_job_id,
            "execution_generation": execution_generation,
            "cancellation_generation": cancellation_generation,
            "stop_event_id": event_id,
            "worker_id": original_worker_id,
            "original_worker_id": original_worker_id,
            "reaper_worker_id": worker_id,
            "host_id": expected.host_id,
            "pid_namespace_id": expected.pid_namespace_id,
            "boot_id": expected.boot_id,
            "pid": expected.pid,
            "start_token": expected.start_token,
            "observer_host_id": observer.host_id,
            "observer_pid_namespace_id": observer.pid_namespace_id,
            "observer_boot_id": observer.boot_id,
            "observation": observation_name,
            "observed_at": db_now
        });
        tx.execute(
            &format!(
                "INSERT INTO {} (proof_id,tenant_id,job_id,execution_generation,cancellation_generation,stop_event_id,worker_id,reaper_worker_id,host_id,pid_namespace_id,boot_id,pid,start_token,observation,observed_at,proof_json) VALUES ($1::text::uuid,$2,$3::text::uuid,$4,$5,$6::text::uuid,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)",
                self.table("e002_v01_reaper_proofs")
            ),
            &[
                &proof_id,
                &tenant_id,
                &target_job_id,
                &execution_generation,
                &cancellation_generation,
                &event_id,
                &original_worker_id,
                &worker_id,
                &expected.host_id,
                &expected.pid_namespace_id,
                &expected.boot_id,
                &(expected.pid as i64),
                &expected.start_token,
                &observation_name,
                &db_now,
                &encode_json(&proof)?,
            ],
        )
        .await?;

        let acknowledgement_id = Uuid::new_v4().to_string();
        let outcome = json!({
            "event_id": event_id,
            "acknowledgement_id": acknowledgement_id,
            "tenant_id": tenant_id,
            "job_id": target_job_id,
            "execution_generation": execution_generation,
            "cancellation_generation": cancellation_generation,
            "worker_id": worker_id,
            "terminal_state": terminal_state,
            "terminal_reason": terminal_reason,
            "termination_confirmed": true,
            "termination_proof": proof,
            "replayed": false
        });
        tx.execute(
            &format!(
                "INSERT INTO {} (ack_id,event_id,tenant_id,job_id,cancellation_generation,worker_id,outcome_json,acknowledged_at) VALUES ($1::text::uuid,$2::text::uuid,$3,$4::text::uuid,$5,$6,$7,$8)",
                self.table("e002_worker_stop_acks")
            ),
            &[
                &acknowledgement_id,
                &event_id,
                &tenant_id,
                &target_job_id,
                &cancellation_generation,
                &worker_id,
                &encode_json(&outcome)?,
                &db_now,
            ],
        )
        .await?;
        let updated = tx
            .execute(
                &format!(
                    "UPDATE {} SET state=$1 WHERE tenant_id=$2 AND job_id=$3::text::uuid AND state='cancellation_requested' AND cancellation_generation=$4 AND execution_generation=$5",
                    self.table("e002_jobs")
                ),
                &[
                    &terminal_state,
                    &tenant_id,
                    &target_job_id,
                    &cancellation_generation,
                    &execution_generation,
                ],
            )
            .await?;
        if updated != 1 {
            return Err(invalid("worker_reaper_job_transition_race"));
        }

        let terminal_event_id = Uuid::new_v4().to_string();
        let terminal_payload = json!({
            "job_id": target_job_id,
            "execution_generation": execution_generation,
            "cancellation_generation": cancellation_generation,
            "terminal_state": terminal_state,
            "terminal_reason": terminal_reason,
            "source_event_id": event_id,
            "reaper_proof_id": proof_id
        });
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,source_event_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3::text::uuid,$4,$5,$6,$7,$8::text::uuid,$9,$10)",
                self.table("e002_v01_terminal_outbox")
            ),
            &[
                &terminal_event_id,
                &tenant_id,
                &target_job_id,
                &execution_generation,
                &cancellation_generation,
                &terminal_state,
                &terminal_reason,
                &event_id,
                &encode_json(&terminal_payload)?,
                &db_now,
            ],
        )
        .await?;
        let submit_acked = tx
            .execute(
                &format!(
                    "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE tenant_id=$2 AND job_id=$3::text::uuid AND operation_id='jobs.submit' AND delivered_at IS NULL",
                    self.table("e002_outbox")
                ),
                &[&db_now, &tenant_id, &target_job_id],
            )
            .await?;
        if submit_acked != 1 {
            return Err(invalid("worker_reaper_submit_outbox_not_acknowledged"));
        }

        let audit = V01AuditEvent {
            request_id: acknowledgement_id.clone(),
            principal_id: Some(format!("worker:{worker_id}")),
            tenant_id: Some(tenant_id.to_owned()),
            route: None,
            method: None,
            authz_decision: "allow".to_owned(),
            authz_reason_code: Some(
                match terminal_reason {
                    "deadline_expired" => "JOB_EXPIRED",
                    "retry_exhausted" => "JOB_FAILED_RETRY_EXHAUSTED",
                    _ => "WORKER_TERMINATED",
                }
                .to_owned(),
            ),
            validation_result: "pass".to_owned(),
            validation_error_code: None,
            admission_outcome: "admitted".to_owned(),
            execution_outcome: if terminal_state == "cancelled" {
                "completed"
            } else {
                "failed"
            }
            .to_owned(),
            execution_error_code: None,
            http_status: 200,
        };
        self.insert_v01_audit_tx(&tx, &audit).await?;

        let command_completed = tx
            .execute(
                &format!(
                    "UPDATE {} SET state='completed' WHERE tenant_id=$1 AND job_id=$2::text::uuid AND operation_id='jobs.stop' AND state='queued'",
                    self.table("e002_jobs")
                ),
                &[&tenant_id, &command_job_id],
            )
            .await?;
        if command_completed != 1 {
            return Err(invalid("worker_reaper_command_state_changed"));
        }
        let acked = tx
            .execute(
                &format!(
                    "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL",
                    self.table("e002_outbox")
                ),
                &[&db_now, &event_id, &tenant_id, &worker_id, &lease_token],
            )
            .await?;
        if acked != 1 {
            return Err(invalid("worker_reaper_outbox_lease_lost"));
        }

        tx.commit().await?;
        Ok(outcome)
    }

    async fn acknowledge_worker_stop(
        &self,
        event_id: &str,
        tenant_id: &str,
        target_job_id: &str,
        cancellation_generation: i64,
        worker_id: &str,
        lease_token: i64,
        acknowledgement_id: &str,
        now_millis: i64,
    ) -> StorageResult<Value> {
        validate_text(event_id, "worker_stop_event_id")?;
        validate_text(tenant_id, "tenant_id")?;
        validate_text(worker_id, "worker_id")?;
        Uuid::parse_str(event_id).map_err(|_| invalid("worker_stop_event_id_invalid"))?;
        Uuid::parse_str(target_job_id).map_err(|_| invalid("worker_stop_target_job_id_invalid"))?;
        Uuid::parse_str(acknowledgement_id)
            .map_err(|_| invalid("worker_stop_acknowledgement_id_invalid"))?;
        if cancellation_generation < 1 || lease_token < 1 || now_millis < 0 {
            return Err(invalid("worker_stop_acknowledgement_fields_invalid"));
        }

        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;

        let event = tx
            .query_opt(
                &format!(
                    "SELECT tenant_id,operation_id,job_id::text,payload_json,lease_owner,lease_token,lease_until,delivered_at FROM {} WHERE event_id=$1::text::uuid FOR UPDATE",
                    self.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?
            .ok_or_else(|| invalid("worker_stop_event_not_found"))?;
        let event_tenant: String = event.get(0);
        let operation_id: String = event.get(1);
        let command_job_id: String = event.get(2);
        let payload_json: String = event.get(3);
        let lease_owner: Option<String> = event.get(4);
        let current_lease_token: i64 = event.get(5);
        let lease_until: Option<i64> = event.get(6);
        let delivered_at: Option<i64> = event.get(7);

        let existing = tx
            .query_opt(
                &format!(
                    "SELECT event_id::text,tenant_id,job_id::text,cancellation_generation,worker_id,outcome_json FROM {} WHERE ack_id=$1::text::uuid",
                    self.table("e002_worker_stop_acks")
                ),
                &[&acknowledgement_id],
            )
            .await?;
        if let Some(row) = existing {
            let prior_event: String = row.get(0);
            let prior_tenant: String = row.get(1);
            let prior_job: String = row.get(2);
            let prior_generation: i64 = row.get(3);
            let prior_worker: String = row.get(4);
            if prior_event != event_id
                || prior_tenant != tenant_id
                || prior_job != target_job_id
                || prior_generation != cancellation_generation
                || prior_worker != worker_id
            {
                return Err(invalid("worker_stop_acknowledgement_id_conflict"));
            }
            let encoded: String = row.get(5);
            let mut outcome: Value = serde_json::from_str(&encoded)?;
            outcome["replayed"] = Value::Bool(true);
            tx.commit().await?;
            return Ok(outcome);
        }
        if operation_id != "jobs.stop" {
            return Err(invalid("unexpected_worker_stop_operation"));
        }
        if event_tenant != tenant_id {
            return Err(invalid("worker_stop_tenant_mismatch"));
        }
        if lease_owner.as_deref() != Some(worker_id)
            || current_lease_token != lease_token
            || lease_until.is_none_or(|until| until <= now_millis)
            || delivered_at.is_some()
        {
            return Err(invalid("worker_stop_lease_lost"));
        }

        let payload: Value = serde_json::from_str(&payload_json)?;
        let payload_job = payload
            .get("payload")
            .and_then(|value| value.get("job_id"))
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_stop_payload_job_missing"))?;
        let payload_generation = payload
            .get("payload")
            .and_then(|value| value.get("cancellation_generation"))
            .and_then(Value::as_i64)
            .ok_or_else(|| invalid("worker_stop_payload_generation_missing"))?;
        let payload_execution_generation = payload
            .get("payload")
            .and_then(|value| value.get("execution_generation"))
            .and_then(Value::as_i64)
            .filter(|value| *value > 0)
            .ok_or_else(|| invalid("worker_stop_payload_execution_generation_missing"))?;
        let terminal_state = payload
            .get("payload")
            .and_then(|value| value.get("terminal_state"))
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_stop_payload_terminal_state_missing"))?;
        let terminal_reason = payload
            .get("payload")
            .and_then(|value| value.get("terminal_reason"))
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("worker_stop_payload_terminal_reason_missing"))?;
        let valid_terminal_intent = matches!(
            (terminal_state, terminal_reason),
            ("cancelled", "manual_cancellation")
                | ("expired", "deadline_expired")
                | ("failed", "retry_exhausted")
        );
        if !valid_terminal_intent {
            return Err(invalid("worker_stop_payload_terminal_intent_invalid"));
        }
        if payload_job != target_job_id || payload_generation != cancellation_generation {
            return Err(invalid("worker_stop_target_mismatch"));
        }

        let target = tx
            .query_opt(
                &format!(
                    "SELECT state,cancellation_generation,execution_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid FOR UPDATE",
                    self.table("e002_jobs")
                ),
                &[&tenant_id, &target_job_id],
            )
            .await?
            .ok_or_else(|| invalid("worker_stop_target_not_found"))?;
        let state: String = target.get(0);
        let current_generation: i64 = target.get(1);
        let current_execution_generation: i64 = target.get(2);
        if state != "cancellation_requested" {
            return Err(invalid("worker_stop_target_not_cancellation_requested"));
        }
        if current_generation != cancellation_generation {
            return Err(invalid("worker_stop_generation_stale"));
        }
        if current_execution_generation != payload_execution_generation {
            return Err(invalid("worker_stop_execution_generation_stale"));
        }

        let outcome = json!({
            "event_id": event_id,
            "acknowledgement_id": acknowledgement_id,
            "tenant_id": tenant_id,
            "job_id": target_job_id,
            "cancellation_generation": cancellation_generation,
            "execution_generation": payload_execution_generation,
            "worker_id": worker_id,
            "target_state": terminal_state,
            "terminal_reason": terminal_reason,
            "result": "acknowledged",
            "replayed": false,
        });
        tx.execute(
            &format!(
                "INSERT INTO {} (ack_id,event_id,tenant_id,job_id,cancellation_generation,worker_id,outcome_json,acknowledged_at) VALUES ($1::text::uuid,$2::text::uuid,$3,$4::text::uuid,$5,$6,$7,$8)",
                self.table("e002_worker_stop_acks")
            ),
            &[
                &acknowledgement_id,
                &event_id,
                &tenant_id,
                &target_job_id,
                &cancellation_generation,
                &worker_id,
                &encode_json(&outcome)?,
                &now_millis,
            ],
        )
        .await?;
        let updated = tx
            .execute(
                &format!(
                    "UPDATE {} SET state=$1 WHERE tenant_id=$2 AND job_id=$3::text::uuid AND state='cancellation_requested' AND cancellation_generation=$4",
                    self.table("e002_jobs")
                ),
                &[&terminal_state, &tenant_id, &target_job_id, &cancellation_generation],
            )
            .await?;
        if updated != 1 {
            return Err(invalid("worker_stop_target_state_changed"));
        }
        let terminal_event_id = Uuid::new_v4().to_string();
        let terminal_payload = json!({"job_id":target_job_id,"execution_generation":payload_execution_generation,"cancellation_generation":cancellation_generation,"terminal_state":terminal_state,"terminal_reason":terminal_reason,"source_event_id":event_id});
        tx.execute(
            &format!("INSERT INTO {} (event_id,tenant_id,job_id,execution_generation,cancellation_generation,terminal_state,terminal_reason,source_event_id,payload_json,created_at) VALUES ($1::text::uuid,$2,$3::text::uuid,$4,$5,$6,$7,$8::text::uuid,$9,$10)", self.table("e002_v01_terminal_outbox")),
            &[&terminal_event_id,&tenant_id,&target_job_id,&payload_execution_generation,&cancellation_generation,&terminal_state,&terminal_reason,&event_id,&encode_json(&terminal_payload)?,&now_millis],
        ).await?;
        self.fault("after_worker_stop_state")?;
        let submit_acked = tx.execute(
            &format!("UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE tenant_id=$2 AND job_id=$3::text::uuid AND operation_id=(SELECT operation_id FROM {} WHERE tenant_id=$2 AND job_id=$3::text::uuid) AND delivered_at IS NULL", self.table("e002_outbox"), self.table("e002_jobs")),
            &[&now_millis,&tenant_id,&target_job_id],
        ).await?;
        if submit_acked != 1 {
            return Err(invalid("worker_stop_submit_outbox_not_acknowledged"));
        }

        let audit = V01AuditEvent {
            request_id: acknowledgement_id.to_owned(),
            principal_id: Some(format!("worker:{worker_id}")),
            tenant_id: Some(tenant_id.to_owned()),
            route: None,
            method: None,
            authz_decision: "allow".to_owned(),
            authz_reason_code: Some(
                match terminal_reason {
                    "deadline_expired" => "JOB_EXPIRED",
                    "retry_exhausted" => "JOB_FAILED_RETRY_EXHAUSTED",
                    _ => "WORKER_STOP_ACKNOWLEDGED",
                }
                .to_owned(),
            ),
            validation_result: "pass".to_owned(),
            validation_error_code: None,
            admission_outcome: "admitted".to_owned(),
            execution_outcome: if terminal_state == "cancelled" {
                "completed"
            } else {
                "failed"
            }
            .to_owned(),
            execution_error_code: None,
            http_status: 200,
        };
        self.insert_v01_audit_tx(&tx, &audit).await?;
        self.fault("after_worker_stop_audit")?;

        let command_completed = tx
            .execute(
                &format!(
                    "UPDATE {} SET state='completed' WHERE tenant_id=$1 AND job_id=$2::text::uuid AND operation_id='jobs.stop' AND state='queued'",
                    self.table("e002_jobs")
                ),
                &[&tenant_id, &command_job_id],
            )
            .await?;
        if command_completed != 1 {
            return Err(invalid("worker_stop_command_job_state_changed"));
        }
        self.fault("after_worker_stop_command_completion")?;

        let acked = tx
            .execute(
                &format!(
                    "UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND operation_id='jobs.stop' AND lease_owner=$3 AND lease_token=$4 AND lease_until>$1 AND delivered_at IS NULL",
                    self.table("e002_outbox")
                ),
                &[&now_millis, &event_id, &worker_id, &lease_token],
            )
            .await?;
        if acked != 1 {
            return Err(invalid("worker_stop_outbox_lease_lost_before_ack"));
        }
        self.fault("before_worker_stop_outbox_ack")?;
        tx.commit().await?;
        Ok(outcome)
    }

    pub async fn ack_outbox(
        &self,
        event_id: &str,
        consumer: &str,
        lease_token: i64,
        now: i64,
    ) -> StorageResult<bool> {
        validate_text(event_id, "event_id")?;
        validate_text(consumer, "consumer")?;
        if lease_token < 1 || now < 0 {
            return Err(invalid("invalid_outbox_ack"));
        }
        let sql=format!("UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND lease_owner=$3 AND lease_token=$4 AND lease_until>$1 AND delivered_at IS NULL",self.table("e002_outbox"));
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let changed = tx
            .execute(&sql, &[&now, &event_id, &consumer, &lease_token])
            .await?;
        tx.commit().await?;
        Ok(changed == 1)
    }
    pub async fn apply_consumer_effect(
        &self,
        consumer: &str,
        event_id: &str,
        effect: &Value,
        now: i64,
    ) -> StorageResult<bool> {
        validate_text(consumer, "consumer")?;
        validate_text(event_id, "event_id")?;
        if now < 0 {
            return Err(invalid("invalid_consumer_timestamp"));
        }
        let effect_json = encode_json(effect)?;
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let insert=format!("INSERT INTO {} (consumer,event_id,consumed_at) VALUES ($1,$2::text::uuid,$3) ON CONFLICT (consumer,event_id) DO NOTHING",self.table("e002_consumed_events"));
        let changed = tx.execute(&insert, &[&consumer, &event_id, &now]).await?;
        if changed == 0 {
            let read = format!(
                "SELECT effect_json FROM {} WHERE consumer=$1 AND event_id=$2::text::uuid",
                self.table("e002_consumer_effects")
            );
            let row = tx.query_one(&read, &[&consumer, &event_id]).await?;
            let previous: String = row.get(0);
            if previous != effect_json {
                return Err(invalid("consumer_effect_payload_conflict"));
            }
            tx.commit().await?;
            return Ok(false);
        }
        let effect_sql = format!(
            "INSERT INTO {} (consumer,event_id,effect_json) VALUES ($1,$2::text::uuid,$3)",
            self.table("e002_consumer_effects")
        );
        tx.execute(&effect_sql, &[&consumer, &event_id, &effect_json])
            .await?;
        tx.commit().await?;
        Ok(true)
    }
    pub async fn recover(&self) -> StorageResult<RecoveryCounts> {
        let client = self.client.lock().await;
        let count = |name: &str| format!("SELECT COUNT(*) FROM {}", self.table(name));
        Ok(RecoveryCounts {
            jobs: client.query_one(&count("e002_jobs"), &[]).await?.get(0),
            outbox: client.query_one(&count("e002_outbox"), &[]).await?.get(0),
            idempotency: client
                .query_one(&count("e002_idempotency_records"), &[])
                .await?
                .get(0),
            audit: client.query_one(&count("e002_audit"), &[]).await?.get(0),
            consumed_events: client
                .query_one(&count("e002_consumed_events"), &[])
                .await?
                .get(0),
            consumer_effects: client
                .query_one(&count("e002_consumer_effects"), &[])
                .await?
                .get(0),
        })
    }
    pub async fn metadata(&self) -> StorageResult<Metadata> {
        let client = self.client.lock().await;
        let engine_version: String = client.query_one("SHOW server_version", &[]).await?.get(0);
        let fsync: String = client.query_one("SHOW fsync", &[]).await?.get(0);
        let synchronous_commit: String = client
            .query_one("SHOW synchronous_commit", &[])
            .await?
            .get(0);
        let wal_level: String = client.query_one("SHOW wal_level", &[]).await?.get(0);
        let transaction_isolation: String = client
            .query_one("SHOW transaction_isolation", &[])
            .await?
            .get(0);
        Ok(Metadata {
            engine: "postgresql".into(),
            engine_version,
            fsync,
            synchronous_commit,
            wal_level,
            transaction_isolation,
            canonicalization_version: CANONICALIZATION_VERSION.into(),
            durability_profile: "fsync=on + synchronous_commit=on".into(),
        })
    }
}

fn v01_audit_event(record: &FinalAuditRecord) -> V01AuditEvent {
    V01AuditEvent {
        request_id: record.state.request_id.clone(),
        principal_id: record.state.principal_id.clone(),
        tenant_id: record.state.tenant_id.clone(),
        route: record.state.route.clone(),
        method: record.state.method.clone(),
        authz_decision: record.state.authz_decision.to_owned(),
        authz_reason_code: record.authz_reason_code.clone(),
        validation_result: record.state.validation_result.to_owned(),
        validation_error_code: record.validation_error_code.clone(),
        admission_outcome: record.state.admission_outcome.to_owned(),
        execution_outcome: record.state.execution_outcome.to_owned(),
        execution_error_code: record.execution_error_code.clone(),
        http_status: record.http_status as i32,
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct V01StorageCounts {
    pub items: i64,
    pub jobs: i64,
    pub cancellation_generation_total: i64,
    pub outbox: i64,
    pub idempotency_records: i64,
    pub idempotency_reservations: i64,
    pub idempotency_results: i64,
    pub audit: i64,
    pub consumed_events: i64,
    pub consumer_effects: i64,
    pub worker_stop_acks: i64,
}

pub struct V01PostgresStore {
    adapters: Vec<Arc<PostgresAdapter>>,
    cursor: AtomicUsize,
}

impl V01PostgresStore {
    pub async fn connect_from_env() -> StorageResult<Self> {
        let dsn = env::var("AGENT_NATIVE_E002_POSTGRES_DSN")
            .map_err(|_| invalid("AGENT_NATIVE_E002_POSTGRES_DSN is required"))?;
        let pool_size = env::var("AGENT_NATIVE_V01_POSTGRES_POOL_SIZE")
            .ok()
            .map(|value| value.parse::<usize>())
            .transpose()
            .map_err(|_| invalid("invalid_v01_postgres_pool_size"))?
            .unwrap_or(16);
        let schema =
            env::var("AGENT_NATIVE_E002_POSTGRES_SCHEMA").unwrap_or_else(|_| "e002_v01".to_owned());
        Self::connect_with_schema(&dsn, &schema, pool_size).await
    }

    pub async fn connect_with_schema(
        dsn: &str,
        schema: &str,
        pool_size: usize,
    ) -> StorageResult<Self> {
        if !(1..=64).contains(&pool_size) {
            return Err(invalid("v01_postgres_pool_size_out_of_range"));
        }
        let mut adapters = Vec::with_capacity(pool_size);
        for _ in 0..pool_size {
            let adapter = PostgresAdapter::connect_with_schema(dsn, schema).await?;
            adapter.ensure_job_execution_schema().await?;
            adapters.push(Arc::new(adapter));
        }
        Ok(Self {
            adapters,
            cursor: AtomicUsize::new(0),
        })
    }

    pub async fn connect_with_fault_hook<F>(dsn: &str, schema: &str, hook: F) -> StorageResult<Self>
    where
        F: Fn(&str) -> bool + Send + Sync + 'static,
    {
        let adapter = PostgresAdapter::connect_with_fault_hook(dsn, schema, hook).await?;
        Ok(Self {
            adapters: vec![Arc::new(adapter)],
            cursor: AtomicUsize::new(0),
        })
    }

    fn next_adapter(&self) -> &PostgresAdapter {
        let index = self.cursor.fetch_add(1, Ordering::Relaxed) % self.adapters.len();
        self.adapters[index].as_ref()
    }

    pub fn pool_size(&self) -> usize {
        self.adapters.len()
    }

    pub async fn ping(&self) -> StorageResult<()> {
        self.next_adapter().ping().await
    }

    pub async fn oldest_eligible_job_age_seconds(&self, tenant_id: &str) -> StorageResult<f64> {
        self.next_adapter()
            .oldest_eligible_job_age_seconds(tenant_id)
            .await
    }

    pub async fn claim_jobs(
        &self,
        tenant_id: &str,
        worker_id: &str,
        limit: i64,
        lease_millis: i64,
    ) -> StorageResult<Vec<ClaimedJobEvent>> {
        self.next_adapter()
            .claim_job_events(tenant_id, worker_id, limit, lease_millis)
            .await
    }

    pub async fn renew_job_lease(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        execution_generation: i64,
        lease_millis: i64,
    ) -> StorageResult<bool> {
        self.next_adapter()
            .renew_job_lease(
                event_id,
                tenant_id,
                worker_id,
                lease_token,
                execution_generation,
                lease_millis,
            )
            .await
    }

    pub async fn finish_job(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        execution_generation: i64,
        outcome: &str,
    ) -> StorageResult<bool> {
        self.next_adapter()
            .finish_job(
                event_id,
                tenant_id,
                worker_id,
                lease_token,
                execution_generation,
                outcome,
            )
            .await
    }

    pub async fn claim_worker_stop_commands(
        &self,
        tenant_id: &str,
        worker_id: &str,
        limit: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<Vec<OutboxEvent>> {
        self.next_adapter()
            .claim_worker_stop_outbox(tenant_id, worker_id, limit, lease_millis, now_millis)
            .await
    }

    pub async fn renew_worker_stop_lease(
        &self,
        event_id: &str,
        tenant_id: &str,
        worker_id: &str,
        lease_token: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<bool> {
        self.next_adapter()
            .renew_worker_stop_lease(
                event_id,
                tenant_id,
                worker_id,
                lease_token,
                lease_millis,
                now_millis,
            )
            .await
    }

    pub async fn reap_worker_stop_command(
        &self,
        event_id: &str,
        tenant_id: &str,
        target_job_id: &str,
        cancellation_generation: i64,
        worker_id: &str,
        lease_token: i64,
        now_millis: i64,
    ) -> StorageResult<Value> {
        self.next_adapter()
            .reap_worker_stop_command(
                event_id,
                tenant_id,
                target_job_id,
                cancellation_generation,
                worker_id,
                lease_token,
                now_millis,
            )
            .await
    }

    pub async fn acknowledge_worker_stop(
        &self,
        event_id: &str,
        tenant_id: &str,
        target_job_id: &str,
        cancellation_generation: i64,
        worker_id: &str,
        lease_token: i64,
        acknowledgement_id: &str,
        now_millis: i64,
    ) -> StorageResult<Value> {
        self.next_adapter()
            .acknowledge_worker_stop(
                event_id,
                tenant_id,
                target_job_id,
                cancellation_generation,
                worker_id,
                lease_token,
                acknowledgement_id,
                now_millis,
            )
            .await
    }

    pub async fn consume_cancellation_commands(
        &self,
        consumer: &str,
        limit: i64,
        lease_millis: i64,
        now_millis: i64,
    ) -> StorageResult<Vec<Value>> {
        validate_text(consumer, "consumer")?;
        if !(1..=1000).contains(&limit) {
            return Err(invalid("invalid_cancellation_batch_limit"));
        }
        let adapter = self.next_adapter();
        let events = adapter
            .claim_cancellation_outbox(consumer, limit, lease_millis, now_millis)
            .await?;
        let mut outcomes = Vec::with_capacity(events.len());
        for event in events {
            outcomes.push(
                adapter
                    .apply_cancellation_event(&event, consumer, now_millis)
                    .await?,
            );
        }
        Ok(outcomes)
    }

    #[cfg(test)]
    #[cfg(test)]
    #[cfg(test)]
    pub async fn insert_worker_stop_fixture_for_testing(
        &self,
        tenant_id: &str,
        now_millis: i64,
    ) -> StorageResult<(String, String)> {
        validate_text(tenant_id, "tenant_id")?;
        if now_millis < 0 {
            return Err(invalid("worker_fixture_timestamp_invalid"));
        }
        let target_job_id = Uuid::new_v4().to_string();
        let submit_event_id = Uuid::new_v4().to_string();
        let command_job_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        let command_payload = encode_json(&json!({
            "job_id": target_job_id,
            "cancellation_generation": 1,
            "execution_generation": 1,
            "terminal_state": "cancelled",
            "terminal_reason": "manual_cancellation"
        }))?;
        let outbox_payload = encode_json(&json!({
            "topic": "jobs.stop",
            "payload": {
                "job_id": target_job_id,
                "cancellation_generation": 1,
                "execution_generation": 1,
                "terminal_state": "cancelled",
                "terminal_reason": "manual_cancellation"
            }
        }))?;
        let adapter = self.next_adapter();
        let mut client = adapter.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at,cancellation_generation,execution_generation) VALUES ($1::text::uuid,$2,'jobs.submit','{{}}','cancellation_requested',$3,1,1)",
                adapter.table("e002_jobs")
            ),
            &[&target_job_id, &tenant_id, &now_millis],
        )
        .await?;
        tx.execute(
            &format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.submit',$3::text::uuid,'{{}}',$4)", adapter.table("e002_outbox")),
            &[&submit_event_id,&tenant_id,&target_job_id,&now_millis],
        ).await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3,'queued',$4)",
                adapter.table("e002_jobs")
            ),
            &[&command_job_id, &tenant_id, &command_payload, &now_millis],
        )
        .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.stop',$3::text::uuid,$4,$5)",
                adapter.table("e002_outbox")
            ),
            &[&event_id, &tenant_id, &command_job_id, &outbox_payload, &now_millis],
        )
        .await?;
        tx.commit().await?;
        Ok((target_job_id, event_id))
    }

    pub async fn set_job_state_for_testing(
        &self,
        tenant_id: &str,
        job_id: &str,
        state: &str,
    ) -> StorageResult<()> {
        validate_text(tenant_id, "tenant_id")?;
        Uuid::parse_str(job_id).map_err(|_| invalid("job_id_invalid"))?;
        if !matches!(
            state,
            "queued" | "running" | "cancellation_requested" | "completed" | "failed" | "cancelled"
        ) {
            return Err(invalid("job_state_invalid"));
        }
        let adapter = self.next_adapter();
        let client = adapter.client.lock().await;
        let updated = client
            .execute(
                &format!(
                    "UPDATE {} SET state=$1,cancellation_generation=CASE WHEN $1='cancellation_requested' AND cancellation_generation=0 THEN 1 ELSE cancellation_generation END,execution_generation=CASE WHEN $1='running' AND execution_generation=0 THEN 1 ELSE execution_generation END WHERE tenant_id=$2 AND job_id=$3::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&state, &tenant_id, &job_id],
            )
            .await?;
        if updated != 1 {
            return Err(invalid("job_not_found"));
        }
        Ok(())
    }

    #[cfg(test)]
    pub async fn job_state_for_testing(
        &self,
        tenant_id: &str,
        job_id: &str,
    ) -> StorageResult<Option<String>> {
        validate_text(tenant_id, "tenant_id")?;
        Uuid::parse_str(job_id).map_err(|_| invalid("job_id_invalid"))?;
        let adapter = self.next_adapter();
        let client = adapter.client.lock().await;
        let row = client
            .query_opt(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&tenant_id, &job_id],
            )
            .await?;
        Ok(row.map(|row| row.get(0)))
    }

    #[cfg(test)]
    pub async fn server_version_for_testing(&self) -> StorageResult<String> {
        let adapter = self.next_adapter();
        let client = adapter.client.lock().await;
        let version: String = client.query_one("SHOW server_version", &[]).await?.get(0);
        Ok(version)
    }

    pub async fn counts(&self) -> StorageResult<V01StorageCounts> {
        let adapter = self.next_adapter();
        let client = adapter.client.lock().await;
        let count = |name: &str| format!("SELECT COUNT(*) FROM {}", adapter.table(name));
        Ok(V01StorageCounts {
            items: client
                .query_one(&count("e002_v01_items"), &[])
                .await?
                .get(0),
            jobs: client.query_one(&count("e002_jobs"), &[]).await?.get(0),
            cancellation_generation_total: client
                .query_one(
                    &format!(
                        "SELECT COALESCE(SUM(cancellation_generation), 0)::bigint FROM {}",
                        adapter.table("e002_jobs")
                    ),
                    &[],
                )
                .await?
                .get(0),
            outbox: client.query_one(&count("e002_outbox"), &[]).await?.get(0),
            idempotency_records: client
                .query_one(&count("e002_idempotency_records"), &[])
                .await?
                .get(0),
            idempotency_reservations: client
                .query_one(&count("e002_idempotency_reservations"), &[])
                .await?
                .get(0),
            idempotency_results: client
                .query_one(&count("e002_v01_idempotency_results"), &[])
                .await?
                .get(0),
            audit: client
                .query_one(&count("e002_v01_audit"), &[])
                .await?
                .get(0),
            consumed_events: client
                .query_one(&count("e002_consumed_events"), &[])
                .await?
                .get(0),
            consumer_effects: client
                .query_one(&count("e002_consumer_effects"), &[])
                .await?
                .get(0),
            worker_stop_acks: client
                .query_one(&count("e002_worker_stop_acks"), &[])
                .await?
                .get(0),
        })
    }

    #[cfg(test)]
    pub async fn reset_for_testing(&self) -> StorageResult<()> {
        for adapter in &self.adapters {
            adapter.reset_for_testing().await?;
        }
        Ok(())
    }
}

#[async_trait]
impl DurableStore for V01PostgresStore {
    async fn commit_final(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> Result<String, ()> {
        self.next_adapter()
            .commit_v01_final(record, effect)
            .await
            .map_err(|_| ())
    }

    async fn commit_final_response(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> Result<FinalCommitResult, ()> {
        self.next_adapter()
            .commit_v01_final_response(record, effect)
            .await
            .map_err(|_| ())
    }

    async fn execute_idempotent(
        &self,
        scope: &IdempotencyScope,
        replay_record: &FinalAuditRecord,
        conflict_record: &FinalAuditRecord,
        execute: Box<dyn FnOnce() -> Result<LifecycleCommit, ()> + Send + 'static>,
    ) -> Result<IdempotencyCommit, ()> {
        self.next_adapter()
            .execute_v01_idempotent(scope, replay_record, conflict_record, execute)
            .await
            .map_err(|_| ())
    }

    async fn authorize_resource(
        &self,
        tenant_id: &str,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
    ) -> Result<ResourceAuthorization, ()> {
        self.next_adapter()
            .authorize_v01_resource(tenant_id, route, path_parameters)
            .await
            .map_err(|_| ())
    }

    async fn read_resource(
        &self,
        tenant_id: &str,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
    ) -> Result<Option<Value>, ()> {
        self.next_adapter()
            .read_v01_resource(tenant_id, route, path_parameters)
            .await
            .map_err(|_| ())
    }
}

fn invalid(message: impl Into<String>) -> Box<dyn Error + Send + Sync> {
    Box::new(io::Error::new(io::ErrorKind::InvalidInput, message.into()))
}
fn validate_text(value: &str, name: &str) -> StorageResult<()> {
    if value.trim().is_empty() || value.len() > 512 {
        Err(invalid(format!("invalid_{name}")))
    } else {
        Ok(())
    }
}
fn validate_identifier(value: &str) -> StorageResult<()> {
    let mut chars = value.chars();
    let first = chars.next().is_some_and(|c| c.is_ascii_lowercase());
    if !first
        || !chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_')
        || value.len() > 63
    {
        Err(invalid("invalid_schema"))
    } else {
        Ok(())
    }
}
fn quote_identifier(value: &str) -> String {
    format!("\"{}\"", value.replace('"', "\"\""))
}
fn encode_json(value: &Value) -> StorageResult<String> {
    if !value.is_object() {
        return Err(invalid("json_value_must_be_object"));
    }
    Ok(serde_json::to_string(value)?)
}
fn canonical_hash(value: &Value) -> StorageResult<String> {
    let encoded = serde_json::to_vec(value)?;
    let mut hash = Sha256::new();
    hash.update(CANONICALIZATION_VERSION.as_bytes());
    hash.update([0]);
    hash.update(encoded);
    Ok(format!("{:x}", hash.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{lifecycle_evidence::LifecycleEvidence, v01::RequestState};
    use std::{
        process::Command,
        sync::atomic::{AtomicBool, Ordering},
    };
    const SCHEMA: &str = "e002_rust_test";
    static TEST_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

    async fn lifecycle_trace(
        store: &V01PostgresStore,
        test_name: &str,
        schema_name: &str,
    ) -> StorageResult<LifecycleEvidence> {
        let postgres_version = store.server_version_for_testing().await?;
        Ok(LifecycleEvidence::new(
            test_name,
            schema_name,
            postgres_version,
        ))
    }
    async fn open(reset: bool) -> StorageResult<PostgresAdapter> {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN")
            .map_err(|_| invalid("AGENT_NATIVE_E002_POSTGRES_DSN is required"))?;
        let adapter = PostgresAdapter::connect_with_schema(&dsn, SCHEMA).await?;
        if reset {
            adapter.reset_for_testing().await?;
        }
        Ok(adapter)
    }
    async fn insert_cancellation_fixture(
        store: &V01PostgresStore,
        tenant_id: &str,
        target_state: Option<&str>,
        now: i64,
    ) -> StorageResult<(String, String, String)> {
        let adapter = store.adapters[0].as_ref();
        let target_id = Uuid::new_v4().to_string();
        let submit_event_id = Uuid::new_v4().to_string();
        let command_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        let mut client = adapter.client.lock().await;
        let tx = client.transaction().await?;
        if let Some(state) = target_state {
            tx.execute(
                &format!(
                    "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,execution_generation,created_at) VALUES ($1::text::uuid,$2,'jobs.submit','{{}}',$3,1,$4)",
                    adapter.table("e002_jobs")
                ),
                &[&target_id, &tenant_id, &state, &now],
            )
            .await?;
            tx.execute(
                &format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.submit',$3::text::uuid,'{{}}',$4)", adapter.table("e002_outbox")),
                &[&submit_event_id,&tenant_id,&target_id,&now],
            ).await?;
        }
        let command_payload = encode_json(&json!({"job_id":target_id}))?;
        let outbox_payload = encode_json(&json!({
            "topic":"jobs.cancel",
            "payload":{"job_id":target_id}
        }))?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,$2,'jobs.cancel',$3,'queued',$4)",
                adapter.table("e002_jobs")
            ),
            &[&command_id, &tenant_id, &command_payload, &now],
        )
        .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,$2,'jobs.cancel',$3::text::uuid,$4,$5)",
                adapter.table("e002_outbox")
            ),
            &[&event_id, &tenant_id, &command_id, &outbox_payload, &now],
        )
        .await?;
        tx.commit().await?;
        Ok((target_id, command_id, event_id))
    }

    fn request(id: &str, tenant: &str, operation: &str, key: &str, name: &str) -> AdmissionRequest {
        AdmissionRequest {
            tenant_id: tenant.into(),
            operation_id: operation.into(),
            idempotency_key: key.into(),
            payload: json!({"name":name}),
            outbox_payload: json!({"topic":"job.created","name":name}),
            audit: AuditEvent {
                request_id: id.into(),
                tenant_id: tenant.into(),
                operation_id: operation.into(),
                decision: "allow".into(),
                reason_code: "AUTHORIZED".into(),
                outcome: json!({"name":name}),
                created_at: 100,
            },
        }
    }
    #[tokio::test]
    async fn test_claim_expires_overdue_queued_job_atomically() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let admitted = a
            .admit_job(request(
                "queued-deadline-expiry",
                "tenant-a",
                "jobs.submit",
                "queued-deadline-expiry-key",
                "rebuild",
            ))
            .await?;
        let job_id = admitted.outcome["job_id"].as_str().unwrap();
        {
            let client = a.client.lock().await;
            let deadline_row = client.query_one(
                &format!("SELECT deadline_at,(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint FROM {} WHERE job_id=$1::text::uuid", a.table("e002_jobs")),
                &[&job_id],
            ).await?;
            let deadline_at: i64 = deadline_row.get(0);
            let database_now: i64 = deadline_row.get(1);
            assert!(
                deadline_at > database_now,
                "job deadline must be based on admission time, not historical audit time"
            );
        }
        let event = a.read_outbox_for_job(job_id).await?.unwrap();
        {
            let client = a.client.lock().await;
            client
                .execute(
                    &format!(
                        "UPDATE {} SET deadline_at=1 WHERE job_id=$1::text::uuid",
                        a.table("e002_jobs")
                    ),
                    &[&job_id],
                )
                .await?;
        }
        let claimed = a.claim_job_events("tenant-a", "worker-a", 1, 300).await?;
        assert!(claimed.is_empty(), "overdue queued job must not be claimed");
        let client = a.client.lock().await;
        let state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    a.table("e002_jobs")
                ),
                &[&job_id],
            )
            .await?
            .get(0);
        let delivered: Option<i64> = client
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    a.table("e002_outbox")
                ),
                &[&event.event_id],
            )
            .await?
            .get(0);
        let audits: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE request_id=$1",
                    a.table("e002_audit")
                ),
                &[&format!("deadline-expired-{}", event.event_id)],
            )
            .await?
            .get(0);
        assert_eq!(state, "expired");
        assert!(delivered.is_some());
        assert_eq!(audits, 1);
        let terminal = client.query_one(
            &format!("SELECT terminal_state,terminal_reason,source_event_id::text,execution_generation,cancellation_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", a.table("e002_v01_terminal_outbox")),
            &[&"tenant-a",&job_id],
        ).await?;
        let terminal_state: String = terminal.get(0);
        let terminal_reason: String = terminal.get(1);
        let source_event_id: String = terminal.get(2);
        let execution_generation: i64 = terminal.get(3);
        let cancellation_generation: i64 = terminal.get(4);
        assert_eq!(terminal_state, "expired");
        assert_eq!(terminal_reason, "deadline_expired");
        assert_eq!(source_event_id, event.event_id);
        assert_eq!(execution_generation, 0);
        assert_eq!(cancellation_generation, 0);
        Ok(())
    }

    #[tokio::test]
    async fn test_append_audit_durable() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let n = a
            .append_audit(AuditEvent {
                request_id: "audit-1".into(),
                tenant_id: "tenant-a".into(),
                operation_id: "catalog.read".into(),
                decision: "allow".into(),
                reason_code: "AUTHORIZED".into(),
                outcome: json!({"id":"1"}),
                created_at: 100,
            })
            .await?;
        assert!(n > 0);
        let audit = a.table("e002_audit");
        {
            let client = a.client.lock().await;
            assert!(client
                .execute(&format!("UPDATE {audit} SET reason_code='tampered'"), &[])
                .await
                .is_err());
            assert!(client
                .execute(&format!("DELETE FROM {audit}"), &[])
                .await
                .is_err());
            assert!(client
                .execute(&format!("TRUNCATE {audit}"), &[])
                .await
                .is_err());
        }
        drop(a);
        let reopened = open(false).await?;
        assert_eq!(reopened.recover().await?.audit, 1);
        Ok(())
    }
    #[tokio::test]
    async fn test_atomic_job_outbox_idempotency_audit_commit() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let r = a
            .admit_job(request("admit", "tenant-a", "jobs.create", "key", "lamp"))
            .await?;
        assert_eq!(r.status, "created");
        let id = r.outcome["job_id"].as_str().unwrap();
        assert_eq!(a.read_job(id).await?.unwrap().state, "queued");
        assert_eq!(a.read_outbox_for_job(id).await?.unwrap().job_id, id);
        assert_eq!(
            a.lookup_idempotency("tenant-a", "jobs.create", "key")
                .await?
                .unwrap()
                .job_id,
            id
        );
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency, c.audit), (1, 1, 1, 1));
        let m = a.metadata().await?;
        assert_eq!(m.fsync, "on");
        assert_eq!(m.synchronous_commit, "on");
        assert_eq!(m.transaction_isolation, "read committed");
        assert!(!m.engine_version.is_empty());
        assert!(!m.wal_level.is_empty());
        Ok(())
    }
    #[tokio::test]
    async fn test_rollback_after_each_logical_write() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn =
            std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").map_err(|_| invalid("missing DSN"))?;
        for (i, stage) in [
            "after_reservation",
            "after_job",
            "after_outbox",
            "after_idempotency",
            "after_audit",
            "before_commit",
        ]
        .iter()
        .enumerate()
        {
            let schema = format!("e002_rust_fault_{i}");
            let target = (*stage).to_owned();
            let a = PostgresAdapter::connect_with_fault_hook(&dsn, &schema, move |s| {
                s == target.as_str()
            })
            .await?;
            a.reset_for_testing().await?;
            assert!(a
                .admit_job(request("fault", "tenant-a", "jobs.create", "key", "lamp"))
                .await
                .is_err());
            let c = a.recover().await?;
            assert_eq!(
                (c.jobs, c.outbox, c.idempotency, c.audit),
                (0, 0, 0, 0),
                "fault at {stage}"
            );
            let client = a.client.lock().await;
            let reservation_count: i64 = client
                .query_one(
                    &format!(
                        "SELECT COUNT(*) FROM {}",
                        a.table("e002_idempotency_reservations")
                    ),
                    &[],
                )
                .await?
                .get(0);
            assert_eq!(
                reservation_count, 0,
                "reservation must roll back at {stage}"
            );
        }
        Ok(())
    }
    #[tokio::test]
    async fn test_idempotency_replay_skips_handler_execution() -> StorageResult<()> {
        use std::sync::atomic::{AtomicUsize, Ordering};
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let calls = AtomicUsize::new(0);
        let first = a
            .admit_job_with_handler(
                request("first", "tenant-a", "jobs.create", "handler-once", "lamp"),
                || {
                    calls.fetch_add(1, Ordering::SeqCst);
                    Ok(())
                },
            )
            .await?;
        let replay = a
            .admit_job_with_handler(
                request("replay", "tenant-a", "jobs.create", "handler-once", "lamp"),
                || {
                    calls.fetch_add(1, Ordering::SeqCst);
                    Ok(())
                },
            )
            .await?;
        assert_eq!(first.status, "created");
        assert_eq!(replay.status, "replayed");
        assert_eq!(replay.outcome, first.outcome);
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let counts = a.recover().await?;
        assert_eq!((counts.jobs, counts.outbox, counts.idempotency), (1, 1, 1));
        Ok(())
    }

    #[tokio::test]
    async fn test_same_key_replay_and_different_hash_conflict() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let x = a
            .admit_job(request("one", "tenant-a", "jobs.create", "same", "lamp"))
            .await?;
        let y = a
            .admit_job(request("retry", "tenant-a", "jobs.create", "same", "lamp"))
            .await?;
        let z = a
            .admit_job(request(
                "conflict",
                "tenant-a",
                "jobs.create",
                "same",
                "desk",
            ))
            .await?;
        assert_eq!(x.status, "created");
        assert_eq!(y.status, "replayed");
        assert_eq!(x.outcome, y.outcome);
        assert_eq!(z.status, "conflict");
        let tenant_scope = a
            .admit_job(request(
                "tenant-reuse",
                "tenant-b",
                "jobs.create",
                "same",
                "lamp",
            ))
            .await?;
        let operation_scope = a
            .admit_job(request(
                "operation-reuse",
                "tenant-a",
                "catalog.create",
                "same",
                "lamp",
            ))
            .await?;
        assert_eq!(tenant_scope.status, "created");
        assert_eq!(operation_scope.status, "created");
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency, c.audit), (3, 3, 3, 5));
        assert_ne!(tenant_scope.outcome, operation_scope.outcome);
        Ok(())
    }
    #[tokio::test]
    async fn test_concurrent_different_hashes_audit_every_attempt() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn =
            std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").map_err(|_| invalid("missing DSN"))?;
        let setup = open(true).await?;
        drop(setup);
        let mut adapters = Vec::with_capacity(32);
        for _ in 0..32 {
            adapters.push(PostgresAdapter::connect_with_schema(&dsn, SCHEMA).await?);
        }
        let mut tasks = Vec::new();
        let start = Arc::new(tokio::sync::Barrier::new(32));
        for (i, adapter) in adapters.into_iter().enumerate() {
            let start = Arc::clone(&start);
            tasks.push(tokio::spawn(async move {
                start.wait().await;
                adapter
                    .admit_job(request(
                        &format!("race-{i}"),
                        "tenant-a",
                        "jobs.create",
                        "different-hash-key",
                        &format!("item-{i}"),
                    ))
                    .await
            }));
        }
        let mut winner = None;
        let mut conflicts = 0;
        for task in tasks {
            let result = task.await.map_err(|e| invalid(e.to_string()))??;
            match result.status.as_str() {
                "created" => {
                    if winner.replace(result).is_some() {
                        return Err(invalid("multiple conflicting-hash requests were created"));
                    }
                }
                "conflict" => conflicts += 1,
                other => {
                    return Err(invalid(format!(
                        "unexpected conflicting-hash result: {other}"
                    )))
                }
            }
        }
        assert_eq!(conflicts, 31);
        let created = winner.ok_or_else(|| invalid("no conflicting-hash request won"))?;
        let reopened = open(false).await?;
        let record = reopened
            .lookup_idempotency("tenant-a", "jobs.create", "different-hash-key")
            .await?
            .ok_or_else(|| invalid("winning idempotency record missing"))?;
        assert_eq!(record.outcome, created.outcome);
        let counts = reopened.recover().await?;
        assert_eq!(
            (counts.jobs, counts.outbox, counts.idempotency, counts.audit),
            (1, 1, 1, 32)
        );
        Ok(())
    }
    #[tokio::test]
    async fn test_concurrent_same_key_admission_is_linearizable() -> StorageResult<()> {
        use std::sync::atomic::{AtomicUsize, Ordering};
        let _guard = TEST_LOCK.lock().await;
        let dsn =
            std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").map_err(|_| invalid("missing DSN"))?;
        let setup = open(true).await?;
        drop(setup);
        let mut adapters = Vec::with_capacity(32);
        for _ in 0..32 {
            adapters.push(PostgresAdapter::connect_with_schema(&dsn, SCHEMA).await?);
        }
        let calls = Arc::new(AtomicUsize::new(0));
        let mut tasks = Vec::new();
        for (i, a) in adapters.into_iter().enumerate() {
            let handler_calls = Arc::clone(&calls);
            tasks.push(tokio::spawn(async move {
                a.admit_job_with_handler(
                    request(
                        &format!("race-{i}"),
                        "tenant-a",
                        "jobs.create",
                        "race-key",
                        "lamp",
                    ),
                    move || {
                        handler_calls.fetch_add(1, Ordering::SeqCst);
                        Ok(())
                    },
                )
                .await
            }));
        }
        let (mut created, mut replayed) = (0, 0);
        for t in tasks {
            match t
                .await
                .map_err(|e| invalid(e.to_string()))??
                .status
                .as_str()
            {
                "created" => created += 1,
                "replayed" => replayed += 1,
                other => return Err(invalid(format!("unexpected {other}"))),
            }
        }
        assert_eq!((created, replayed), (1, 31));
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let a = open(false).await?;
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency, c.audit), (1, 1, 1, 32));
        Ok(())
    }
    #[tokio::test]
    async fn test_audit_unavailable_fails_closed() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let audit = a.table("e002_audit");
        let f = format!(
            "{}.{}",
            quote_identifier(SCHEMA),
            quote_identifier("reject_audit_insert")
        );
        {
            let c = a.client.lock().await;
            c.batch_execute(&format!("CREATE OR REPLACE FUNCTION {f}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'audit_unavailable'; END; $$; CREATE TRIGGER reject_audit_insert BEFORE INSERT ON {audit} FOR EACH ROW EXECUTE FUNCTION {f}();")).await?;
        }
        assert!(a
            .admit_job(request("down", "tenant-a", "jobs.create", "key", "lamp"))
            .await
            .is_err());
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency), (0, 0, 0));
        Ok(())
    }
    #[tokio::test]
    async fn crash_after_commit_child() -> StorageResult<()> {
        if std::env::var_os("AGENT_NATIVE_E002_CRASH_CHILD").is_none() {
            return Ok(());
        }
        let dsn =
            std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").map_err(|_| invalid("missing DSN"))?;
        let once = Arc::new(AtomicBool::new(true));
        let gate = once.clone();
        let a = PostgresAdapter::connect_with_fault_hook(&dsn, SCHEMA, move |s| {
            s == "after_commit" && gate.swap(false, Ordering::SeqCst)
        })
        .await?;
        assert!(a
            .admit_job(request(
                "crash-child",
                "tenant-a",
                "jobs.create",
                "crash-key",
                "lamp"
            ))
            .await
            .is_err());
        std::process::exit(86);
    }
    #[tokio::test]
    async fn test_crash_after_commit_before_response_reconciles() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let setup = open(true).await?;
        drop(setup);
        let executable = std::env::current_exe()?;
        let status = Command::new(executable)
            .arg("--exact")
            .arg("storage::tests::crash_after_commit_child")
            .arg("--nocapture")
            .env("AGENT_NATIVE_E002_CRASH_CHILD", "1")
            .status()?;
        assert_eq!(
            status.code(),
            Some(86),
            "child must terminate after durable commit and before response"
        );
        let a = open(false).await?;
        assert_eq!(
            a.admit_job(request(
                "retry",
                "tenant-a",
                "jobs.create",
                "crash-key",
                "lamp"
            ))
            .await?
            .status,
            "replayed"
        );
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency, c.audit), (1, 1, 1, 2));
        Ok(())
    }
    #[tokio::test]
    async fn test_outbox_lease_expiry_and_owner_fencing() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let r = a
            .admit_job(request("outbox", "tenant-a", "jobs.create", "key", "lamp"))
            .await?;
        let id = r.outcome["job_id"].as_str().unwrap();
        let event = a.read_outbox_for_job(id).await?.unwrap().event_id;
        let first = a.claim_outbox("worker-a", 1, 10, 100).await?.pop().unwrap();
        let second = a.claim_outbox("worker-b", 1, 10, 111).await?.pop().unwrap();
        assert!(second.lease_token > first.lease_token);
        assert!(
            !a.ack_outbox(&event, "worker-a", first.lease_token, 112)
                .await?
        );
        assert!(
            a.ack_outbox(&event, "worker-b", second.lease_token, 112)
                .await?
        );
        Ok(())
    }
    #[tokio::test]
    async fn test_publish_before_ack_crash_redelivery_deduplicates_effect() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let admission = a
            .admit_job(request(
                "publish-before-ack",
                "tenant-a",
                "jobs.create",
                "publish-before-ack-key",
                "lamp",
            ))
            .await?;
        let job_id = admission.outcome["job_id"]
            .as_str()
            .ok_or_else(|| invalid("missing admitted job id"))?
            .to_string();
        let event = a
            .read_outbox_for_job(&job_id)
            .await?
            .ok_or_else(|| invalid("outbox event missing"))?;
        let first = a.claim_outbox("relay-a", 1, 5, 100).await?;
        assert_eq!(first.len(), 1);
        let effect = json!({"inventory_delta": -1, "sku": "lamp"});
        assert!(
            a.apply_consumer_effect("inventory", &event.event_id, &effect, 101)
                .await?
        );

        // Simulate relay process death after the consumer transaction commits but before ack.
        drop(a);
        let restarted = open(false).await?;
        let second = restarted.claim_outbox("relay-b", 1, 5, 106).await?;
        assert_eq!(second.len(), 1);
        assert!(second[0].lease_token > first[0].lease_token);
        assert!(
            !restarted
                .apply_consumer_effect("inventory", &event.event_id, &effect, 107)
                .await?
        );
        assert!(
            restarted
                .ack_outbox(&event.event_id, "relay-b", second[0].lease_token, 108)
                .await?
        );
        assert!(restarted
            .claim_outbox("relay-c", 1, 5, 109)
            .await?
            .is_empty());
        let counts = restarted.recover().await?;
        assert_eq!(
            (
                counts.outbox,
                counts.consumed_events,
                counts.consumer_effects
            ),
            (1, 1, 1)
        );
        Ok(())
    }

    #[tokio::test]
    async fn v01_job_claim_stops_after_three_actual_execution_starts() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let adapter = open(true).await?;
        let job_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        {
            let client = adapter.client.lock().await;
            client.execute(
                &format!("INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit','{{}}','queued',100)", adapter.table("e002_jobs")),
                &[&job_id],
            ).await?;
            client.execute(
                &format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit',$2::text::uuid,'{{}}',100)", adapter.table("e002_outbox")),
                &[&event_id, &job_id],
            ).await?;
        }
        for attempt in 1..=3 {
            let claimed = adapter
                .claim_job_events("tenant-a", &format!("worker-{attempt}"), 1, 30_000)
                .await?;
            assert_eq!(claimed.len(), 1, "attempt {attempt} should be claimable");
            assert_eq!(claimed[0].execution_generation, attempt);
            adapter.client.lock().await.execute(
                &format!("UPDATE {} SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1::text::uuid", adapter.table("e002_outbox")),
                &[&event_id],
            ).await?;
        }
        assert!(adapter
            .claim_job_events("tenant-a", "worker-four", 1, 30_000)
            .await?
            .is_empty());
        let row = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state,attempt_count FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&job_id],
            )
            .await?;
        let state: String = row.get(0);
        let attempts: i64 = row.get(1);
        assert_eq!(
            state, "cancellation_requested",
            "the third expired execution must request exact-generation stop"
        );
        assert_eq!(
            attempts, 3,
            "the fourth actual execution start must be prevented"
        );
        let now: i64 = adapter
            .client
            .lock()
            .await
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let stop_event = adapter
            .claim_worker_stop_outbox("tenant-a", "worker-stop", 1, 30_000, now)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("retry_exhaustion_stop_event_missing"))?;
        assert_eq!(stop_event.payload["payload"]["terminal_state"], "failed");
        assert_eq!(
            stop_event.payload["payload"]["terminal_reason"],
            "retry_exhausted"
        );
        assert_eq!(stop_event.payload["payload"]["execution_generation"], 3);
        let cancellation_generation = stop_event.payload["payload"]["cancellation_generation"]
            .as_i64()
            .ok_or_else(|| invalid("retry_exhaustion_cancellation_generation_missing"))?;
        let ack_id = Uuid::new_v4().to_string();
        let accepted = adapter
            .acknowledge_worker_stop(
                &stop_event.event_id,
                "tenant-a",
                &job_id,
                cancellation_generation,
                "worker-stop",
                stop_event.lease_token,
                &ack_id,
                now + 1,
            )
            .await?;
        assert_eq!(accepted["target_state"], "failed");
        let final_state: String = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&job_id],
            )
            .await?
            .get(0);
        assert_eq!(final_state, "failed");
        let submit_delivered: Option<i64> = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?
            .get(0);
        assert!(
            submit_delivered.is_some(),
            "terminal settlement must acknowledge the original submit outbox"
        );
        Ok(())
    }

    #[tokio::test]
    async fn v01_running_deadline_requests_exact_generation_stop_and_settles_expired(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let adapter = open(true).await?;
        let admitted = adapter
            .admit_job(request(
                "running-deadline-expiry",
                "tenant-a",
                "jobs.submit",
                "running-deadline-expiry-key",
                "rebuild",
            ))
            .await?;
        let job_id = admitted.outcome["job_id"]
            .as_str()
            .ok_or_else(|| invalid("missing_job_id"))?
            .to_owned();
        let event = adapter
            .read_outbox_for_job(&job_id)
            .await?
            .ok_or_else(|| invalid("submit_outbox_missing"))?;
        {
            let client = adapter.client.lock().await;
            client.execute(
                &format!("UPDATE {} SET state='running',execution_generation=1,attempt_count=1,deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::text::uuid", adapter.table("e002_jobs")),
                &[&"tenant-a",&job_id],
            ).await?;
        }
        assert!(adapter
            .claim_job_events("tenant-a", "worker-b", 1, 30_000)
            .await?
            .is_empty());
        let target = adapter.client.lock().await.query_one(
            &format!("SELECT state,cancellation_generation,execution_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", adapter.table("e002_jobs")),
            &[&"tenant-a",&job_id],
        ).await?;
        let state: String = target.get(0);
        let cancellation_generation: i64 = target.get(1);
        let execution_generation: i64 = target.get(2);
        assert_eq!(state, "cancellation_requested");
        assert_eq!(cancellation_generation, 1);
        assert_eq!(execution_generation, 1);
        let now: i64 = adapter
            .client
            .lock()
            .await
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let stop_event = adapter
            .claim_worker_stop_outbox("tenant-a", "worker-stop", 1, 30_000, now)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("deadline_stop_event_missing"))?;
        assert_eq!(stop_event.payload["payload"]["terminal_state"], "expired");
        assert_eq!(
            stop_event.payload["payload"]["terminal_reason"],
            "deadline_expired"
        );
        assert_eq!(stop_event.payload["payload"]["execution_generation"], 1);
        let ack_id = Uuid::new_v4().to_string();
        let accepted = adapter
            .acknowledge_worker_stop(
                &stop_event.event_id,
                "tenant-a",
                &job_id,
                cancellation_generation,
                "worker-stop",
                stop_event.lease_token,
                &ack_id,
                now + 1,
            )
            .await?;
        assert_eq!(accepted["target_state"], "expired");
        let final_state: String = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&"tenant-a", &job_id],
            )
            .await?
            .get(0);
        assert_eq!(final_state, "expired");
        let submit_delivered: Option<i64> = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event.event_id],
            )
            .await?
            .get(0);
        assert!(submit_delivered.is_some());
        let terminal = adapter.client.lock().await.query_one(
            &format!("SELECT terminal_state,terminal_reason,source_event_id::text,execution_generation,cancellation_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", adapter.table("e002_v01_terminal_outbox")),
            &[&"tenant-a",&job_id],
        ).await?;
        let terminal_state: String = terminal.get(0);
        let terminal_reason: String = terminal.get(1);
        let source_event_id: String = terminal.get(2);
        let execution_generation: i64 = terminal.get(3);
        let cancellation_generation: i64 = terminal.get(4);
        assert_eq!(terminal_state, "expired");
        assert_eq!(terminal_reason, "deadline_expired");
        assert_eq!(source_event_id, stop_event.event_id);
        assert_eq!(execution_generation, 1);
        assert_eq!(cancellation_generation, 1);
        Ok(())
    }

    #[tokio::test]
    async fn v01_completion_deadline_race_is_fenced_by_first_commit() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let adapter = open(true).await?;

        // Completion commits first: a later deadline sweep must not request stop.
        let completed_admission = adapter
            .admit_job(request(
                "completion-before-deadline",
                "tenant-a",
                "jobs.submit",
                "completion-before-deadline-key",
                "rebuild",
            ))
            .await?;
        let completed_job_id = completed_admission.outcome["job_id"]
            .as_str()
            .ok_or_else(|| invalid("completion_race_job_id_missing"))?
            .to_owned();
        let completed_claim = adapter
            .claim_job_events("tenant-a", "worker-a", 1, 30_000)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("completion_race_claim_missing"))?;
        assert_eq!(completed_claim.execution_generation, 1);
        {
            let client = adapter.client.lock().await;
            client
                .execute(
                    &format!(
                        "UPDATE {} SET deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                        adapter.table("e002_jobs")
                    ),
                    &[&"tenant-a", &completed_job_id],
                )
                .await?;
        }
        assert!(
            adapter
                .finish_job(
                    &completed_claim.event.event_id,
                    "tenant-a",
                    "worker-a",
                    completed_claim.event.lease_token,
                    completed_claim.execution_generation,
                    "completed",
                )
                .await?
        );
        assert!(adapter
            .claim_job_events("tenant-a", "worker-b", 1, 30_000)
            .await?
            .is_empty());
        let completed_state: String = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&"tenant-a", &completed_job_id],
            )
            .await?
            .get(0);
        assert_eq!(completed_state, "completed");
        let completed_terminal = adapter.client.lock().await.query_one(
            &format!("SELECT terminal_state,terminal_reason,source_event_id::text,execution_generation,cancellation_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", adapter.table("e002_v01_terminal_outbox")),
            &[&"tenant-a",&completed_job_id],
        ).await?;
        let completed_terminal_state: String = completed_terminal.get(0);
        let completed_terminal_reason: String = completed_terminal.get(1);
        let completed_source_event_id: String = completed_terminal.get(2);
        let completed_execution_generation: i64 = completed_terminal.get(3);
        let completed_cancellation_generation: i64 = completed_terminal.get(4);
        assert_eq!(completed_terminal_state, "completed");
        assert_eq!(completed_terminal_reason, "completed");
        assert_eq!(completed_source_event_id, completed_claim.event.event_id);
        assert_eq!(completed_execution_generation, 1);
        assert_eq!(completed_cancellation_generation, 0);
        let completed_stop_commands = adapter
            .claim_worker_stop_outbox("tenant-a", "worker-stop", 1, 30_000, 0)
            .await?;
        assert!(completed_stop_commands.is_empty());

        // Deadline commits first: completion is fenced until the exact stop ack.
        let expired_admission = adapter
            .admit_job(request(
                "deadline-before-completion",
                "tenant-a",
                "jobs.submit",
                "deadline-before-completion-key",
                "rebuild",
            ))
            .await?;
        let expired_job_id = expired_admission.outcome["job_id"]
            .as_str()
            .ok_or_else(|| invalid("deadline_race_job_id_missing"))?
            .to_owned();
        let expired_claim = adapter
            .claim_job_events("tenant-a", "worker-a", 1, 30_000)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("deadline_race_claim_missing"))?;
        assert_eq!(expired_claim.execution_generation, 1);
        {
            let client = adapter.client.lock().await;
            client
                .execute(
                    &format!(
                        "UPDATE {} SET deadline_at=1 WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                        adapter.table("e002_jobs")
                    ),
                    &[&"tenant-a", &expired_job_id],
                )
                .await?;
        }
        assert!(adapter
            .claim_job_events("tenant-a", "worker-b", 1, 30_000)
            .await?
            .is_empty());
        assert!(
            !adapter
                .finish_job(
                    &expired_claim.event.event_id,
                    "tenant-a",
                    "worker-a",
                    expired_claim.event.lease_token,
                    expired_claim.execution_generation,
                    "completed",
                )
                .await?
        );
        let cancellation_state: String = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&"tenant-a", &expired_job_id],
            )
            .await?
            .get(0);
        assert_eq!(cancellation_state, "cancellation_requested");

        let now: i64 = adapter
            .client
            .lock()
            .await
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let stop_event = adapter
            .claim_worker_stop_outbox("tenant-a", "worker-stop", 1, 30_000, now)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("deadline_race_stop_event_missing"))?;
        assert_eq!(stop_event.payload["payload"]["terminal_state"], "expired");
        assert_eq!(
            stop_event.payload["payload"]["terminal_reason"],
            "deadline_expired"
        );
        assert_eq!(
            stop_event.payload["payload"]["execution_generation"],
            expired_claim.execution_generation
        );
        let ack_id = Uuid::new_v4().to_string();
        let accepted = adapter
            .acknowledge_worker_stop(
                &stop_event.event_id,
                "tenant-a",
                &expired_job_id,
                1,
                "worker-stop",
                stop_event.lease_token,
                &ack_id,
                now + 1,
            )
            .await?;
        assert_eq!(accepted["target_state"], "expired");
        let expired_state: String = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&"tenant-a", &expired_job_id],
            )
            .await?
            .get(0);
        assert_eq!(expired_state, "expired");
        Ok(())
    }

    #[tokio::test]
    async fn v01_job_claim_reclaim_fences_stale_worker_and_commits_terminal_audit(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let adapter = open(true).await?;
        let job_uuid = Uuid::new_v4();
        let event_uuid = Uuid::new_v4();
        let job_id = job_uuid.to_string();
        let event_id = event_uuid.to_string();
        {
            let client = adapter.client.lock().await;
            client.execute(
                &format!("INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit','{{}}','queued',100)", adapter.table("e002_jobs")),
                &[&job_id],
            ).await?;
            client.execute(
                &format!("INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit',$2::text::uuid,'{{}}',100)", adapter.table("e002_outbox")),
                &[&event_id, &job_id],
            ).await?;
        }
        let first = adapter
            .claim_job_events("tenant-a", "worker-a", 1, 30_000)
            .await?;
        assert_eq!(first.len(), 1);
        assert_eq!(first[0].event.lease_token, 1);
        assert_eq!(first[0].execution_generation, 1);
        assert!(
            adapter
                .renew_job_lease(
                    &event_id,
                    "tenant-a",
                    "worker-a",
                    first[0].event.lease_token,
                    first[0].execution_generation,
                    30_000
                )
                .await?
        );
        assert!(adapter
            .claim_job_events("tenant-b", "worker-b", 1, 30_000)
            .await?
            .is_empty());
        assert!(adapter
            .claim_job_events("tenant-a", "worker-b", 1, 30_000)
            .await?
            .is_empty());
        {
            let client = adapter.client.lock().await;
            client.execute(
                &format!("UPDATE {} SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1::text::uuid", adapter.table("e002_outbox")),
                &[&event_id],
            ).await?;
        }
        let reclaimed = adapter
            .claim_job_events("tenant-a", "worker-b", 1, 30_000)
            .await?;
        assert_eq!(reclaimed.len(), 1);
        assert!(reclaimed[0].event.lease_token > first[0].event.lease_token);
        assert!(reclaimed[0].execution_generation > first[0].execution_generation);
        let attempts: i64 = adapter
            .client
            .lock()
            .await
            .query_one(
                &format!(
                    "SELECT attempt_count FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&job_id],
            )
            .await?
            .get(0);
        assert_eq!(attempts, 2);
        assert!(
            !adapter
                .renew_job_lease(
                    &event_id,
                    "tenant-a",
                    "worker-b",
                    reclaimed[0].event.lease_token,
                    first[0].execution_generation,
                    30_000
                )
                .await?
        );
        assert!(
            !adapter
                .renew_job_lease(
                    &event_id,
                    "tenant-a",
                    "worker-a",
                    first[0].event.lease_token,
                    first[0].execution_generation,
                    30_000
                )
                .await?
        );
        assert!(
            !adapter
                .finish_job(
                    &event_id,
                    "tenant-a",
                    "worker-a",
                    first[0].event.lease_token,
                    first[0].execution_generation,
                    "completed"
                )
                .await?
        );
        assert!(
            adapter
                .finish_job(
                    &event_id,
                    "tenant-a",
                    "worker-b",
                    reclaimed[0].event.lease_token,
                    reclaimed[0].execution_generation,
                    "completed"
                )
                .await?
        );
        let job = adapter
            .read_job(&job_id)
            .await?
            .expect("job remains durable");
        assert_eq!(job.state, "completed");
        let event = adapter
            .read_outbox(&event_id)
            .await?
            .expect("outbox remains durable");
        assert!(event.delivered_at.is_some());
        let client = adapter.client.lock().await;
        let audit_count: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE request_id=$1",
                    adapter.table("e002_audit")
                ),
                &[&format!("worker-{event_id}")],
            )
            .await?
            .get(0);
        assert_eq!(audit_count, 1);
        Ok(())
    }

    #[tokio::test]
    async fn test_consumer_deduplicates_local_effect() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let r = a
            .admit_job(request("effect", "tenant-a", "jobs.create", "key", "lamp"))
            .await?;
        let id = r.outcome["job_id"].as_str().unwrap();
        let event = a.read_outbox_for_job(id).await?.unwrap().event_id;
        assert!(
            a.apply_consumer_effect("indexer", &event, &json!({"indexed":id}), 100)
                .await?
        );
        assert!(
            !a.apply_consumer_effect("indexer", &event, &json!({"indexed":id}), 101)
                .await?
        );
        assert!(a
            .apply_consumer_effect("indexer", &event, &json!({"indexed":"different"}), 102)
            .await
            .is_err());
        let c = a.recover().await?;
        assert_eq!((c.consumed_events, c.consumer_effects), (1, 1));
        Ok(())
    }
    #[tokio::test]
    async fn test_recover_committed_state() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let a = open(true).await?;
        let r = a
            .admit_job(request("recover", "tenant-a", "jobs.create", "key", "desk"))
            .await?;
        let id = r.outcome["job_id"].as_str().unwrap();
        let c = a.recover().await?;
        assert_eq!((c.jobs, c.outbox, c.idempotency, c.audit), (1, 1, 1, 1));
        assert_eq!(a.read_job(id).await?.unwrap().payload["name"], "desk");
        Ok(())
    }

    fn v01_scope() -> IdempotencyScope {
        IdempotencyScope {
            tenant_id: "tenant-a".to_owned(),
            operation_id: "jobs.submit".to_owned(),
            key: "v01-key-1".to_owned(),
            request_hash: "a".repeat(64),
        }
    }

    fn v01_record(
        request_id: &str,
        admission_outcome: &'static str,
        execution_outcome: &'static str,
        http_status: u16,
    ) -> FinalAuditRecord {
        FinalAuditRecord {
            state: RequestState {
                request_id: request_id.to_owned(),
                principal_id: Some("principal-a".to_owned()),
                tenant_id: Some("tenant-a".to_owned()),
                route: Some("/items/rebuild".to_owned()),
                method: Some("POST".to_owned()),
                authz_decision: "allow",
                validation_result: "pass",
                admission_outcome,
                execution_outcome,
                audit_written_at: None,
            },
            authz_reason_code: Some("AUTHORIZED".to_owned()),
            validation_error_code: None,
            execution_error_code: None,
            http_status,
        }
    }

    fn v01_lifecycle_commit() -> LifecycleCommit {
        LifecycleCommit {
            status: 202,
            body: json!({"data":{"state":"queued"}}),
            record: v01_record(
                "00000000-0000-4000-8000-000000000001",
                "admitted",
                "completed",
                202,
            ),
            effect: Some(DurableEffect::JobAdmission {
                tenant_id: "tenant-a".to_owned(),
                operation_id: "jobs.submit".to_owned(),
                idempotency_key: "v01-key-1".to_owned(),
                payload: json!({"name":"lamp"}),
            }),
        }
    }

    fn v01_replay_record() -> FinalAuditRecord {
        v01_record(
            "00000000-0000-4000-8000-000000000002",
            "replayed",
            "not_executed",
            200,
        )
    }

    fn v01_conflict_record() -> FinalAuditRecord {
        v01_record(
            "00000000-0000-4000-8000-000000000003",
            "rejected_idempotency_conflict",
            "not_executed",
            409,
        )
    }

    fn postgres_dsn() -> StorageResult<String> {
        std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN")
            .map_err(|_| invalid("AGENT_NATIVE_E002_POSTGRES_DSN is required"))
    }

    #[tokio::test]
    async fn v01_postgres_global_capacity_replays_before_rejecting_new_work() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store = V01PostgresStore::connect_with_schema(&dsn, "e002_v01_capacity", 2).await?;
        store.reset_for_testing().await?;
        let scope = v01_scope();
        let first = store
            .execute_idempotent(
                &scope,
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(|| Ok(v01_lifecycle_commit())),
            )
            .await
            .map_err(|_| invalid("capacity_initial_admission_failed"))?;
        assert!(matches!(
            first,
            IdempotencyCommit::Executed { status: 202, .. }
        ));

        let adapter = store.adapters[0].as_ref();
        {
            let mut client = adapter.client.lock().await;
            let tx = client.transaction().await?;
            for _ in 0..999 {
                let job_id = Uuid::new_v4().to_string();
                tx.execute(
                    &format!("INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at,deadline_at) VALUES ($1::text::uuid,'other-tenant','jobs.submit','{{}}','queued',1000,3601000)", adapter.table("e002_jobs")),
                    &[&job_id],
                ).await?;
            }
            tx.commit().await?;
        }

        let replay = store
            .execute_idempotent(
                &scope,
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(|| panic!("capacity check must not execute a replayed handler")),
            )
            .await
            .map_err(|_| invalid("capacity_replay_failed"))?;
        assert!(matches!(
            replay,
            IdempotencyCommit::Replayed { status: 202, .. }
        ));

        let mut unique_scope = scope.clone();
        unique_scope.tenant_id = "tenant-b".to_owned();
        unique_scope.key = "capacity-key-2".to_owned();
        unique_scope.request_hash = "b".repeat(64);
        let mut replay_record = v01_replay_record();
        replay_record.state.tenant_id = Some("tenant-b".to_owned());
        let mut conflict_record = v01_conflict_record();
        conflict_record.state.tenant_id = Some("tenant-b".to_owned());
        replay_record.state.request_id = "00000000-0000-4000-8000-000000000004".to_owned();
        let rejected = store
            .execute_idempotent(
                &unique_scope,
                &replay_record,
                &conflict_record,
                Box::new(|| panic!("a new handler must not run when global capacity is full")),
            )
            .await
            .map_err(|_| invalid("capacity_rejection_failed"))?;
        match rejected {
            IdempotencyCommit::Executed {
                status,
                body,
                state,
                ..
            } => {
                assert_eq!(status, 429);
                assert_eq!(body["error"]["code"], "RateLimited");
                assert_eq!(body["error"]["reason"], "durable_work_queue_at_capacity");
                assert_eq!(state.admission_outcome, "rejected_capacity");
                assert_eq!(state.execution_outcome, "not_executed");
            }
            other => panic!("unexpected capacity result: {other:?}"),
        }
        let counts = adapter.recover().await?;
        assert_eq!(
            (counts.jobs, counts.outbox, counts.idempotency),
            (1000, 1, 1)
        );
        let reservation_count: i64 = {
            let client = adapter.client.lock().await;
            client.query_one(
                &format!("SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-b' AND idempotency_key='capacity-key-2'", adapter.table("e002_idempotency_reservations")),
                &[],
            ).await?.get(0)
        };
        assert_eq!(
            reservation_count, 0,
            "capacity rejection must not strand an idempotency reservation"
        );
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_global_running_limit_blocks_cross_tenant_claims_and_allows_reclaim(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store = V01PostgresStore::connect_with_schema(&dsn, "e002_v01_global_claim", 2).await?;
        store.reset_for_testing().await?;

        for index in 0..16 {
            let tenant = "tenant-a";
            let key = format!("global-running-key-{index}");
            let mut scope = v01_scope();
            scope.tenant_id = tenant.to_owned();
            scope.key = key.clone();
            let mut lifecycle = v01_lifecycle_commit();
            lifecycle.record.state.request_id = Uuid::new_v4().to_string();
            lifecycle.record.state.tenant_id = Some(tenant.to_owned());
            if let Some(DurableEffect::JobAdmission {
                tenant_id,
                idempotency_key,
                ..
            }) = lifecycle.effect.as_mut()
            {
                *tenant_id = tenant.to_owned();
                *idempotency_key = key;
            }
            store
                .execute_idempotent(
                    &scope,
                    &v01_replay_record(),
                    &v01_conflict_record(),
                    Box::new(move || Ok(lifecycle)),
                )
                .await
                .map_err(|_| invalid("global_claim_fixture_admission_failed"))?;
        }

        let mut queued_scope = v01_scope();
        queued_scope.tenant_id = "tenant-b".to_owned();
        queued_scope.key = "global-running-queued-key".to_owned();
        let mut queued_lifecycle = v01_lifecycle_commit();
        queued_lifecycle.record.state.request_id = Uuid::new_v4().to_string();
        queued_lifecycle.record.state.tenant_id = Some("tenant-b".to_owned());
        if let Some(DurableEffect::JobAdmission {
            tenant_id,
            idempotency_key,
            ..
        }) = queued_lifecycle.effect.as_mut()
        {
            *tenant_id = "tenant-b".to_owned();
            *idempotency_key = queued_scope.key.clone();
        }
        store
            .execute_idempotent(
                &queued_scope,
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(move || Ok(queued_lifecycle)),
            )
            .await
            .map_err(|_| invalid("global_claim_queued_admission_failed"))?;
        let adapter = store.adapters[0].as_ref();
        let claimed = adapter
            .claim_job_events("tenant-a", "worker-a", 16, 30_000)
            .await?;
        assert_eq!(
            claimed.len(),
            16,
            "first tenant should fill the global running limit"
        );
        let blocked = adapter
            .claim_job_events("tenant-b", "worker-b", 1, 30_000)
            .await?;
        assert!(
            blocked.is_empty(),
            "another tenant must not exceed the global running limit"
        );

        let mut rejected_scope = v01_scope();
        rejected_scope.tenant_id = "tenant-c".to_owned();
        rejected_scope.key = "global-running-rejected-key".to_owned();
        let mut rejected_record = v01_record(
            "00000000-0000-4000-8000-000000000005",
            "replayed",
            "not_executed",
            200,
        );
        rejected_record.state.tenant_id = Some("tenant-c".to_owned());
        let mut rejected_conflict = v01_conflict_record();
        rejected_conflict.state.tenant_id = Some("tenant-c".to_owned());
        let rejected = store
            .execute_idempotent(
                &rejected_scope,
                &rejected_record,
                &rejected_conflict,
                Box::new(|| panic!("new admission must not execute at the global running limit")),
            )
            .await
            .map_err(|_| invalid("global_running_admission_rejection_failed"))?;
        match rejected {
            IdempotencyCommit::Executed {
                status,
                body,
                state,
                ..
            } => {
                assert_eq!(status, 429);
                assert_eq!(body["error"]["code"], "RateLimited");
                assert_eq!(body["error"]["reason"], "durable_work_queue_at_capacity");
                assert_eq!(state.admission_outcome, "rejected_capacity");
            }
            other => panic!("unexpected global running admission result: {other:?}"),
        }
        let reservation_count: i64 = {
            let client = adapter.client.lock().await;
            client.query_one(
                &format!("SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-c' AND idempotency_key='global-running-rejected-key'", adapter.table("e002_idempotency_reservations")),
                &[],
            ).await?.get(0)
        };
        assert_eq!(
            reservation_count, 0,
            "running-cap rejection must not strand a reservation"
        );

        let expired = claimed[0].event.event_id.clone();
        {
            let mut client = adapter.client.lock().await;
            let tx = client.transaction().await?;
            tx.execute(
                &format!("UPDATE {} SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - 1 WHERE event_id=$1::text::uuid AND tenant_id='tenant-a'", adapter.table("e002_outbox")),
                &[&expired],
            ).await?;
            tx.commit().await?;
        }
        let reclaimed = adapter
            .claim_job_events("tenant-a", "worker-c", 1, 30_000)
            .await?;
        assert_eq!(
            reclaimed.len(),
            1,
            "an expired running lease must remain reclaimable at capacity"
        );
        assert_eq!(reclaimed[0].event.event_id, expired);
        assert!(reclaimed[0].execution_generation > claimed[0].execution_generation);
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_reservation_replay_conflict_and_job_effect_are_atomic(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_lifecycle_test", 4).await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_postgres_reservation_replay_conflict_and_job_effect_are_atomic",
            "e002_v01_lifecycle_test",
        )
        .await?;
        let calls = Arc::new(AtomicUsize::new(0));
        let scope = v01_scope();
        let replay_record = v01_replay_record();
        let conflict_record = v01_conflict_record();

        let calls_first = Arc::clone(&calls);
        let first = store
            .execute_idempotent(
                &scope,
                &replay_record,
                &conflict_record,
                Box::new(move || {
                    calls_first.fetch_add(1, Ordering::SeqCst);
                    Ok(v01_lifecycle_commit())
                }),
            )
            .await
            .unwrap();
        let calls_replay = Arc::clone(&calls);
        let replay = store
            .execute_idempotent(
                &scope,
                &replay_record,
                &conflict_record,
                Box::new(move || {
                    calls_replay.fetch_add(1, Ordering::SeqCst);
                    Ok(v01_lifecycle_commit())
                }),
            )
            .await
            .unwrap();

        let mut conflict_scope = scope.clone();
        conflict_scope.request_hash = "b".repeat(64);
        let calls_conflict = Arc::clone(&calls);
        let conflict = store
            .execute_idempotent(
                &conflict_scope,
                &replay_record,
                &conflict_record,
                Box::new(move || {
                    calls_conflict.fetch_add(1, Ordering::SeqCst);
                    Ok(v01_lifecycle_commit())
                }),
            )
            .await
            .unwrap();

        match first {
            IdempotencyCommit::Executed { status, body, .. } => {
                assert_eq!(status, 202);
                assert_eq!(body["data"]["state"], "queued");
                assert!(body["data"]["id"].as_str().is_some());
                trace.record(
                    "first_commit",
                    json!({
                        "http_status": status,
                        "job_id": body["data"]["id"],
                        "job_state": body["data"]["state"],
                    }),
                );
            }
            other => panic!("expected executed owner, got {other:?}"),
        }
        match replay {
            IdempotencyCommit::Replayed {
                status,
                body,
                state,
                ..
            } => {
                assert_eq!(status, 202);
                assert_eq!(body["data"]["state"], "queued");
                assert_eq!(state.admission_outcome, "replayed");
                assert_eq!(state.execution_outcome, "not_executed");
                trace.record(
                    "idempotency_replay",
                    json!({
                        "http_status": status,
                        "admission_outcome": state.admission_outcome,
                        "execution_outcome": state.execution_outcome,
                        "job_id": body["data"]["id"],
                    }),
                );
            }
            other => panic!("expected replay, got {other:?}"),
        }
        match conflict {
            IdempotencyCommit::Conflict { state, .. } => {
                assert_eq!(state.admission_outcome, "rejected_idempotency_conflict");
                trace.record(
                    "idempotency_conflict",
                    json!({
                        "admission_outcome": state.admission_outcome,
                        "handler_calls": calls.load(Ordering::SeqCst),
                    }),
                );
            }
            other => panic!("expected conflict, got {other:?}"),
        }
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let counts = store.counts().await?;
        assert_eq!(
            counts,
            V01StorageCounts {
                jobs: 1,
                outbox: 1,
                idempotency_records: 1,
                idempotency_reservations: 1,
                idempotency_results: 1,
                audit: 3,
                items: 0,
                consumed_events: 0,
                consumer_effects: 0,
                worker_stop_acks: 0,
                cancellation_generation_total: 0,
            }
        );
        trace.record(
            "durable_snapshot",
            json!({
                "handler_calls": calls.load(Ordering::SeqCst),
                "jobs": counts.jobs,
                "outbox": counts.outbox,
                "idempotency_records": counts.idempotency_records,
                "audit": counts.audit,
            }),
        );
        trace.flush().expect("write PostgreSQL lifecycle evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_resource_guard_distinguishes_owner_from_tenant_mismatch(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store = V01PostgresStore::connect_with_schema(&dsn, "e002_v01_tenant_guard", 2).await?;
        store.reset_for_testing().await?;
        let result = store
            .execute_idempotent(
                &v01_scope(),
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(|| Ok(v01_lifecycle_commit())),
            )
            .await
            .unwrap();
        let job_id = match result {
            IdempotencyCommit::Executed { body, .. } => {
                body["data"]["id"].as_str().unwrap().to_owned()
            }
            other => panic!("expected job admission, got {other:?}"),
        };
        let mut path = std::collections::BTreeMap::new();
        path.insert("id".to_owned(), job_id);
        assert_eq!(
            store
                .authorize_resource("tenant-a", "/jobs/{id}/cancel", &path)
                .await
                .unwrap(),
            ResourceAuthorization::Owned
        );
        assert_eq!(
            store
                .authorize_resource("tenant-b", "/jobs/{id}/cancel", &path)
                .await
                .unwrap(),
            ResourceAuthorization::TenantMismatch
        );
        let mut missing = std::collections::BTreeMap::new();
        missing.insert("id".to_owned(), Uuid::new_v4().to_string());
        assert_eq!(
            store
                .authorize_resource("tenant-a", "/jobs/{id}", &missing)
                .await
                .unwrap(),
            ResourceAuthorization::NotFound
        );
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_rolls_back_reservation_job_outbox_idempotency_and_audit_at_each_fault(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        for (index, fault_point) in [
            "after_reservation",
            "after_job",
            "after_outbox",
            "after_idempotency",
            "after_v01_audit",
        ]
        .iter()
        .enumerate()
        {
            let schema = format!("e002_v01_fault_{index}");
            let target = (*fault_point).to_owned();
            let store = V01PostgresStore::connect_with_fault_hook(&dsn, &schema, move |stage| {
                stage == target.as_str()
            })
            .await?;
            store.reset_for_testing().await?;
            let mut trace = lifecycle_trace(&store, "v01_postgres_rolls_back_reservation_job_outbox_idempotency_and_audit_at_each_fault", &schema).await?;
            let calls = Arc::new(AtomicUsize::new(0));
            let calls_for_handler = Arc::clone(&calls);
            let result = store
                .execute_idempotent(
                    &v01_scope(),
                    &v01_replay_record(),
                    &v01_conflict_record(),
                    Box::new(move || {
                        calls_for_handler.fetch_add(1, Ordering::SeqCst);
                        Ok(v01_lifecycle_commit())
                    }),
                )
                .await;
            assert!(result.is_err(), "fault point {fault_point} must fail");
            let counts = store.counts().await?;
            assert_eq!(
                counts,
                V01StorageCounts::default(),
                "all durable records must roll back at {fault_point}"
            );
            trace.record(
                "precommit_rollback",
                json!({
                    "fault_point": fault_point,
                    "handler_calls": calls.load(Ordering::SeqCst),
                    "jobs": counts.jobs,
                    "outbox": counts.outbox,
                    "idempotency_records": counts.idempotency_records,
                    "audit": counts.audit,
                    "rolled_back": true,
                }),
            );
            trace.flush().expect("write PostgreSQL rollback evidence");
            if *fault_point == "after_reservation" {
                assert_eq!(calls.load(Ordering::SeqCst), 0);
            } else {
                assert_eq!(calls.load(Ordering::SeqCst), 1);
            }
        }
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_crash_after_commit_replays_without_reexecuting_handler(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_fault_hook(&dsn, "e002_v01_after_commit", |stage| {
                stage == "after_commit"
            })
            .await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_postgres_crash_after_commit_replays_without_reexecuting_handler",
            "e002_v01_after_commit",
        )
        .await?;
        let calls = Arc::new(AtomicUsize::new(0));
        let calls_for_handler = Arc::clone(&calls);
        assert!(store
            .execute_idempotent(
                &v01_scope(),
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(move || {
                    calls_for_handler.fetch_add(1, Ordering::SeqCst);
                    Ok(v01_lifecycle_commit())
                }),
            )
            .await
            .is_err());
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let committed_counts = store.counts().await?;
        assert_eq!(committed_counts.jobs, 1);
        trace.record(
            "commit_before_response_crash",
            json!({
                "handler_calls": calls.load(Ordering::SeqCst),
                "jobs": committed_counts.jobs,
                "audit": committed_counts.audit,
                "outbox": committed_counts.outbox,
                "response_observed": false,
            }),
        );

        // Re-open without the crash hook to simulate a process restart.
        let reopened =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_after_commit", 2).await?;
        let replay = reopened
            .execute_idempotent(
                &v01_scope(),
                &v01_replay_record(),
                &v01_conflict_record(),
                Box::new(|| panic!("committed request must not execute handler again")),
            )
            .await
            .unwrap();
        let replayed = matches!(replay, IdempotencyCommit::Replayed { status: 202, .. });
        assert!(replayed);
        let recovered_counts = reopened.counts().await?;
        assert_eq!(recovered_counts.audit, 2);
        trace.record(
            "replay_after_restart",
            json!({
                "replayed": replayed,
                "handler_calls": calls.load(Ordering::SeqCst),
                "jobs": recovered_counts.jobs,
                "audit": recovered_counts.audit,
                "outbox": recovered_counts.outbox,
            }),
        );
        trace
            .flush()
            .expect("write PostgreSQL crash recovery evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_concurrent_duplicate_requests_invoke_one_handler() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            Arc::new(V01PostgresStore::connect_with_schema(&dsn, "e002_v01_concurrent", 16).await?);
        store.reset_for_testing().await?;
        let calls = Arc::new(AtomicUsize::new(0));
        let mut tasks = Vec::new();
        for index in 0..32 {
            let store = Arc::clone(&store);
            let calls = Arc::clone(&calls);
            tasks.push(tokio::spawn(async move {
                let request_id = format!("00000000-0000-4000-8000-{index:012x}");
                let mut commit = v01_lifecycle_commit();
                commit.record.state.request_id = request_id;
                let mut replay_record = v01_replay_record();
                replay_record.state.request_id = format!("00000000-0000-4000-8001-{index:012x}");
                store
                    .execute_idempotent(
                        &v01_scope(),
                        &replay_record,
                        &v01_conflict_record(),
                        Box::new(move || {
                            calls.fetch_add(1, Ordering::SeqCst);
                            Ok(commit)
                        }),
                    )
                    .await
            }));
        }
        let mut executed = 0;
        let mut replayed = 0;
        for task in tasks {
            match task
                .await
                .map_err(|error| invalid(error.to_string()))?
                .map_err(|_| invalid("v01 idempotency task failed"))?
            {
                IdempotencyCommit::Executed { .. } => executed += 1,
                IdempotencyCommit::Replayed { .. } => replayed += 1,
                IdempotencyCommit::Conflict { .. } => return Err(invalid("unexpected conflict")),
            }
        }
        assert_eq!((executed, replayed), (1, 31));
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let counts = store.counts().await?;
        assert_eq!(
            (
                counts.jobs,
                counts.outbox,
                counts.idempotency_records,
                counts.audit
            ),
            (1, 1, 1, 32)
        );
        Ok(())
    }

    #[tokio::test]
    async fn v01_cancellation_consumer_commits_state_audit_effect_and_ack_together(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_cancel_atomic", 1).await?;
        store.reset_for_testing().await?;
        let now = 1_000_i64;
        let (target_id, command_id, event_id) =
            insert_cancellation_fixture(&store, "tenant-a", Some("queued"), now).await?;

        let results = store
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 1)
            .await?;
        assert_eq!(results.len(), 1);
        assert_eq!(results[0]["target_state"], "queued");
        assert_eq!(results[0]["http_status"], 409);
        assert_eq!(results[0]["result"], "not_cancelled");

        let adapter = store.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        let target_state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&target_id],
            )
            .await?
            .get(0);
        let command_state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&command_id],
            )
            .await?
            .get(0);
        let outbox_row = client
            .query_one(
                &format!(
                    "SELECT delivered_at,lease_owner FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?;
        let delivered_at: Option<i64> = outbox_row.get(0);
        let lease_owner: Option<String> = outbox_row.get(1);
        assert_eq!(target_state, "queued");
        assert_eq!(command_state, "completed");
        assert!(delivered_at.is_some());
        assert!(lease_owner.is_none());
        drop(client);

        let counts = store.counts().await?;
        assert_eq!(
            (
                counts.audit,
                counts.consumed_events,
                counts.consumer_effects
            ),
            (1, 1, 1)
        );
        assert!(store
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 40_000)
            .await?
            .is_empty());
        Ok(())
    }

    #[tokio::test]
    async fn v01_cancellation_consumer_returns_stable_running_terminal_and_missing_results(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_cancel_outcomes", 1).await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_cancellation_consumer_returns_stable_running_terminal_and_missing_results",
            "e002_v01_cancel_outcomes",
        )
        .await?;
        let now = 2_000_i64;
        let (running_id, _, _) =
            insert_cancellation_fixture(&store, "tenant-a", Some("running"), now).await?;
        let (terminal_id, _, _) =
            insert_cancellation_fixture(&store, "tenant-a", Some("completed"), now + 1).await?;
        let (missing_id, _, _) =
            insert_cancellation_fixture(&store, "tenant-a", None, now + 2).await?;

        let results = store
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 3)
            .await?;
        assert_eq!(results.len(), 3);
        let by_target: std::collections::BTreeMap<String, Value> = results
            .into_iter()
            .map(|result| (result["target_job_id"].as_str().unwrap().to_owned(), result))
            .collect();
        assert_eq!(
            by_target[&running_id]["target_state"],
            "cancellation_requested"
        );
        assert_eq!(by_target[&running_id]["http_status"], 202);
        let stop_events = store
            .claim_worker_stop_commands("tenant-a", "stop-worker", 10, 30_000, now + 4)
            .await?;
        assert_eq!(stop_events.len(), 1);
        assert_eq!(stop_events[0].tenant_id, "tenant-a");
        assert_eq!(stop_events[0].payload["payload"]["job_id"], running_id);
        assert_eq!(
            stop_events[0].payload["payload"]["cancellation_generation"],
            1
        );
        assert_eq!(by_target[&terminal_id]["target_state"], "completed");
        assert_eq!(by_target[&terminal_id]["http_status"], 409);
        assert_eq!(by_target[&missing_id]["target_state"], Value::Null);
        assert_eq!(by_target[&missing_id]["http_status"], 404);
        let counts = store.counts().await?;
        assert_eq!(
            (
                counts.audit,
                counts.consumed_events,
                counts.consumer_effects
            ),
            (3, 3, 3)
        );
        trace.record("cancellation_consumer_delivery", json!({
            "running_job_id": running_id,
            "running_state": by_target[&running_id]["target_state"],
            "running_status": by_target[&running_id]["http_status"],
            "stop_event_id": stop_events[0].event_id,
            "stop_lease_token": stop_events[0].lease_token,
            "cancellation_generation": stop_events[0].payload["payload"]["cancellation_generation"],
            "terminal_job_id": terminal_id,
            "terminal_status": by_target[&terminal_id]["http_status"],
            "missing_job_id": missing_id,
            "missing_status": by_target[&missing_id]["http_status"],
            "audit": counts.audit,
            "consumed_events": counts.consumed_events,
            "consumer_effects": counts.consumer_effects,
        }));
        trace.flush().expect("write cancellation consumer evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_cancellation_consumer_never_mutates_a_cross_tenant_target() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_cancel_tenant_isolation", 1)
                .await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_cancellation_consumer_never_mutates_a_cross_tenant_target",
            "e002_v01_cancel_tenant_isolation",
        )
        .await?;
        let adapter = store.adapters[0].as_ref();
        let target_id = Uuid::new_v4().to_string();
        let command_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        let now = 4_000_i64;
        let mut client = adapter.client.lock().await;
        let tx = client.transaction().await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-b','jobs.submit','{{}}','queued',$2)",
                adapter.table("e002_jobs")
            ),
            &[&target_id, &now],
        )
        .await?;
        let command_payload = encode_json(&json!({"job_id":target_id}))?;
        let outbox_payload = encode_json(&json!({
            "topic":"jobs.cancel",
            "payload":{"job_id":target_id}
        }))?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.cancel',$2,'queued',$3)",
                adapter.table("e002_jobs")
            ),
            &[&command_id, &command_payload, &now],
        )
        .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.cancel',$2::text::uuid,$3,$4)",
                adapter.table("e002_outbox")
            ),
            &[&event_id, &command_id, &outbox_payload, &now],
        )
        .await?;
        tx.commit().await?;
        drop(client);

        let outcomes = store
            .consume_cancellation_commands("tenant-a-worker", 10, 30_000, now + 1)
            .await?;
        assert_eq!(outcomes.len(), 1);
        assert_eq!(outcomes[0]["http_status"], 404);
        assert_eq!(outcomes[0]["target_state"], Value::Null);
        assert_eq!(
            store.job_state_for_testing("tenant-b", &target_id).await?,
            Some("queued".to_owned())
        );
        let counts = store.counts().await?;
        assert_eq!(
            (
                counts.audit,
                counts.consumed_events,
                counts.consumer_effects
            ),
            (1, 1, 1)
        );
        trace.record(
            "cross_tenant_denial",
            json!({
                "command_tenant": "tenant-a",
                "target_tenant": "tenant-b",
                "target_job_id": target_id,
                "http_status": outcomes[0]["http_status"],
                "target_state_after": "queued",
                "audit": counts.audit,
                "consumed_events": counts.consumed_events,
                "consumer_effects": counts.consumer_effects,
            }),
        );
        trace.flush().expect("write cross-tenant denial evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_cancellation_consumer_crash_before_ack_rolls_back_and_retries_after_restart(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let schema = "e002_v01_cancel_restart";
        let failing = V01PostgresStore::connect_with_fault_hook(&dsn, schema, |stage| {
            stage == "before_cancellation_ack"
        })
        .await?;
        failing.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &failing,
            "v01_cancellation_consumer_crash_before_ack_rolls_back_and_retries_after_restart",
            schema,
        )
        .await?;
        let now = 3_000_i64;
        let (target_id, _, event_id) =
            insert_cancellation_fixture(&failing, "tenant-a", Some("running"), now).await?;
        assert!(failing
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 1)
            .await
            .is_err());

        let adapter = failing.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        let target_state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&target_id],
            )
            .await?
            .get(0);
        let outbox_row = client
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?;
        let delivered_at: Option<i64> = outbox_row.get(0);
        assert_eq!(target_state, "running");
        assert!(delivered_at.is_none());
        drop(client);
        let failed_counts = failing.counts().await?;
        assert_eq!(
            (
                failed_counts.audit,
                failed_counts.consumed_events,
                failed_counts.consumer_effects
            ),
            (0, 0, 0)
        );
        trace.record(
            "consumer_crash_rollback",
            json!({
                "target_job_id": target_id,
                "target_state_after_failure": target_state,
                "cancel_event_id": event_id,
                "outbox_delivered": delivered_at.is_some(),
                "audit": failed_counts.audit,
                "consumed_events": failed_counts.consumed_events,
                "consumer_effects": failed_counts.consumer_effects,
            }),
        );

        let restarted = V01PostgresStore::connect_with_schema(&dsn, schema, 1).await?;
        let retried = restarted
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 31_002)
            .await?;
        assert_eq!(retried.len(), 1);
        assert_eq!(retried[0]["target_state"], "cancellation_requested");
        assert_eq!(retried[0]["http_status"], 202);
        assert_eq!(
            restarted
                .job_state_for_testing("tenant-a", &target_id)
                .await?,
            Some("cancellation_requested".to_owned())
        );
        let stop_events = restarted
            .claim_worker_stop_commands("tenant-a", "stop-worker", 10, 30_000, now + 31_003)
            .await?;
        assert_eq!(stop_events.len(), 1);
        assert_eq!(
            stop_events[0].payload["payload"]["cancellation_generation"],
            1
        );
        let final_counts = restarted.counts().await?;
        assert_eq!(
            (
                final_counts.audit,
                final_counts.consumed_events,
                final_counts.consumer_effects
            ),
            (1, 1, 1)
        );
        trace.record("consumer_restart_retry", json!({
            "target_job_id": target_id,
            "target_state_after_retry": "cancellation_requested",
            "stop_event_id": stop_events[0].event_id,
            "cancellation_generation": stop_events[0].payload["payload"]["cancellation_generation"],
            "audit": final_counts.audit,
            "consumed_events": final_counts.consumed_events,
            "consumer_effects": final_counts.consumer_effects,
        }));
        trace.flush().expect("write cancellation restart evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_reaper_defers_live_process_then_atomically_settles_and_replays_absent_proof(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let schema = "e002_v01_reaper_proof";
        let store = V01PostgresStore::connect_with_schema(&dsn, schema, 1).await?;
        store.reset_for_testing().await?;

        let adapter = store.adapters[0].as_ref();
        let target_id = Uuid::new_v4().to_string();
        let command_id = Uuid::new_v4().to_string();
        let submit_event_id = Uuid::new_v4().to_string();
        let stop_event_id = Uuid::new_v4().to_string();
        let process = crate::process_identity::current_process_identity()
            .map_err(|_| invalid("reaper_test_process_identity_unavailable"))?;
        let mut client = adapter.client.lock().await;
        let now: i64 = client
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let tx = client.transaction().await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,cancellation_generation,execution_generation,execution_worker_id,execution_host_id,execution_pid_namespace,execution_boot_id,execution_pid,execution_start_token,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit','{{}}','cancellation_requested',1,1,'worker-a',$2,$3,$4,$5,$6,$7)",
                adapter.table("e002_jobs")
            ),
            &[
                &target_id,
                &process.host_id,
                &process.pid_namespace_id,
                &process.boot_id,
                &(process.pid as i64),
                &process.start_token,
                &now,
            ],
        )
        .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit',$2::text::uuid,'{{}}',$3)",
                adapter.table("e002_outbox")
            ),
            &[&submit_event_id, &target_id, &now],
        )
        .await?;
        tx.execute(
            &format!(
                "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.stop','{{}}','queued',$2)",
                adapter.table("e002_jobs")
            ),
            &[&command_id, &now],
        )
        .await?;
        let stop_payload = encode_json(&json!({
            "payload": {
                "job_id": target_id,
                "cancellation_generation": 1,
                "execution_generation": 1,
                "terminal_state": "cancelled",
                "terminal_reason": "manual_cancellation"
            }
        }))?;
        tx.execute(
            &format!(
                "INSERT INTO {} (event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.stop',$2::text::uuid,$3,$4)",
                adapter.table("e002_outbox")
            ),
            &[&stop_event_id, &command_id, &stop_payload, &now],
        )
        .await?;
        tx.commit().await?;
        drop(client);

        let claimed = store
            .claim_worker_stop_commands("tenant-a", "worker-reaper", 1, 60_000, now)
            .await?;
        assert_eq!(claimed.len(), 1);
        let event = &claimed[0];
        assert_eq!(event.event_id, stop_event_id);
        assert!(
            store
                .reap_worker_stop_command(
                    &event.event_id,
                    "tenant-a",
                    &target_id,
                    1,
                    "worker-reaper",
                    event.lease_token,
                    now + 1,
                )
                .await
                .is_err(),
            "a live matching process must retain the job and capacity"
        );

        let absent_pid = (4_194_000_i32..=4_194_304)
            .find(|pid| !std::path::Path::new(&format!("/proc/{pid}")).exists())
            .ok_or_else(|| invalid("reaper_test_no_absent_pid_available"))?;
        let client = adapter.client.lock().await;
        client
            .execute(
                &format!(
                    "UPDATE {} SET execution_pid=$1 WHERE tenant_id='tenant-a' AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&(absent_pid as i64), &target_id],
            )
            .await?;
        drop(client);

        let settled = store
            .reap_worker_stop_command(
                &event.event_id,
                "tenant-a",
                &target_id,
                1,
                "worker-reaper",
                event.lease_token,
                now + 2,
            )
            .await?;
        assert_eq!(settled["terminal_state"], "cancelled");
        assert_eq!(
            settled["termination_proof"]["observation"],
            "process_absent"
        );
        assert_eq!(
            settled["termination_proof"]["original_worker_id"],
            "worker-a"
        );
        assert_eq!(
            settled["termination_proof"]["reaper_worker_id"],
            "worker-reaper"
        );

        let replayed = store
            .reap_worker_stop_command(
                &event.event_id,
                "tenant-a",
                &target_id,
                1,
                "worker-reaper",
                event.lease_token,
                now + 3,
            )
            .await?;
        assert_eq!(replayed["result"], "replayed");
        assert_eq!(
            replayed["termination_proof"]["proof_id"],
            settled["termination_proof"]["proof_id"]
        );
        assert_eq!(
            store.job_state_for_testing("tenant-a", &target_id).await?,
            Some("cancelled".to_owned())
        );
        let client = adapter.client.lock().await;
        let proof_count: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid",
                    adapter.table("e002_v01_reaper_proofs")
                ),
                &[&target_id],
            )
            .await?
            .get(0);
        let terminal_count: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid",
                    adapter.table("e002_v01_terminal_outbox")
                ),
                &[&target_id],
            )
            .await?
            .get(0);
        let audit_count: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE request_id=$1::text::uuid",
                    adapter.table("e002_v01_audit")
                ),
                &[&settled["acknowledgement_id"].as_str().unwrap()],
            )
            .await?
            .get(0);
        assert_eq!((proof_count, terminal_count, audit_count), (1, 1, 1));
        Ok(())
    }

    #[tokio::test]
    async fn v01_postgres_audit_ddl_matches_registered_schema_field_by_field() -> StorageResult<()>
    {
        let _guard = TEST_LOCK.lock().await;
        let adapter = open(true).await?;
        let spec: Value =
            serde_json::from_str(include_str!("../../v01-rust-go-control-plane.json"))?;
        let required = spec["audit_record_schema"]["required_fields"]
            .as_object()
            .ok_or_else(|| invalid("registered_audit_required_fields_missing"))?;
        let client = adapter.client.lock().await;
        let rows = client
            .query(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2",
                &[&SCHEMA, &"e002_v01_audit"],
            )
            .await?;
        let actual: std::collections::BTreeMap<String, (String, String)> = rows
            .into_iter()
            .map(|row| {
                (
                    row.get::<_, String>(0),
                    (row.get::<_, String>(1), row.get::<_, String>(2)),
                )
            })
            .collect();

        let mut compared = 0usize;
        for (field, contract_type) in required {
            let (sql_type, nullable) = if contract_type.is_array() {
                ("text", "NO")
            } else {
                match contract_type.as_str() {
                    Some("uuid") => ("uuid", "NO"),
                    Some("string_or_null")
                    | Some("canonical_route_template_or_null")
                    | Some("http_method_or_null")
                    | Some("stable_code_or_null") => ("text", "YES"),
                    Some("integer") => ("integer", "NO"),
                    Some("rfc3339_utc_timestamp") => ("timestamp with time zone", "NO"),
                    _ => {
                        return Err(invalid(format!(
                            "unmapped_registered_audit_type:{field}:{contract_type}"
                        )))
                    }
                }
            };
            let (actual_type, actual_nullable) = actual
                .get(field)
                .ok_or_else(|| invalid(format!("postgres_audit_column_missing:{field}")))?;
            if actual_type != sql_type || actual_nullable != nullable {
                return Err(invalid(format!(
                    "postgres_audit_column_mismatch:{field}:expected={sql_type}/{nullable}:actual={actual_type}/{actual_nullable}"
                )));
            }
            compared += 1;
        }
        if compared != required.len() {
            return Err(invalid("postgres_audit_schema_comparison_incomplete"));
        }
        Ok(())
    }

    #[tokio::test]
    async fn v01_worker_stop_ack_is_tenant_scoped_atomic_and_idempotent() -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_worker_stop_ack", 2).await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_worker_stop_ack_is_tenant_scoped_atomic_and_idempotent",
            "e002_v01_worker_stop_ack",
        )
        .await?;
        let now = 10_000_i64;
        let (target_id, _, _) =
            insert_cancellation_fixture(&store, "tenant-a", Some("running"), now).await?;
        let cancellation = store
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 1)
            .await?;
        assert_eq!(cancellation.len(), 1);
        assert_eq!(cancellation[0]["target_state"], "cancellation_requested");
        assert_eq!(
            store.job_state_for_testing("tenant-a", &target_id).await?,
            Some("cancellation_requested".to_owned())
        );

        let events = store
            .claim_worker_stop_commands("tenant-a", "worker-a", 10, 30_000, now + 2)
            .await?;
        assert_eq!(events.len(), 1);
        let event = events.into_iter().next().unwrap();
        assert_eq!(event.operation_id, "jobs.stop");
        trace.record(
            "worker_stop_claimed",
            json!({
                "tenant_id": event.tenant_id,
                "event_id": event.event_id,
                "command_job_id": event.job_id,
                "target_job_id": event.payload["payload"]["job_id"],
                "cancellation_generation": event.payload["payload"]["cancellation_generation"],
                "lease_owner": event.lease_owner,
                "lease_token": event.lease_token,
            }),
        );
        let generation = event.payload["payload"]["cancellation_generation"]
            .as_i64()
            .unwrap();
        assert_eq!(generation, 1);
        assert_eq!(event.payload["payload"]["job_id"], target_id);
        let ack_id = Uuid::new_v4().to_string();
        let ack_call_a = store.acknowledge_worker_stop(
            &event.event_id,
            "tenant-a",
            &target_id,
            generation,
            "worker-a",
            event.lease_token,
            &ack_id,
            now + 3,
        );
        let ack_call_b = store.acknowledge_worker_stop(
            &event.event_id,
            "tenant-a",
            &target_id,
            generation,
            "worker-a",
            event.lease_token,
            &ack_id,
            now + 3,
        );
        let (first_result, second_result) = tokio::join!(ack_call_a, ack_call_b);
        let first = first_result?;
        let second = second_result?;
        assert_eq!(first["result"], "acknowledged");
        assert_eq!(second["result"], "acknowledged");
        let replay_flags = [
            first["replayed"].as_bool().unwrap(),
            second["replayed"].as_bool().unwrap(),
        ];
        assert!(replay_flags.contains(&false));
        assert!(replay_flags.contains(&true));
        assert_eq!(
            store.job_state_for_testing("tenant-a", &target_id).await?,
            Some("cancelled".to_owned())
        );
        let counts = store.counts().await?;
        assert_eq!((counts.audit, counts.worker_stop_acks), (2, 1));

        let adapter = store.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        let outbox = client
            .query_one(
                &format!(
                    "SELECT delivered_at,lease_owner FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event.event_id],
            )
            .await?;
        let delivered_at: Option<i64> = outbox.get(0);
        let lease_owner: Option<String> = outbox.get(1);
        assert!(delivered_at.is_some());
        assert!(lease_owner.is_none());
        let command_state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&event.job_id],
            )
            .await?
            .get(0);
        assert_eq!(command_state, "completed");
        let audit = client
            .query_one(
                &format!(
                    "SELECT principal_id,tenant_id,route,method,authz_reason_code,execution_outcome,http_status FROM {} WHERE request_id=$1::text::uuid",
                    adapter.table("e002_v01_audit")
                ),
                &[&ack_id],
            )
            .await?;
        let principal: Option<String> = audit.get(0);
        let audit_tenant: Option<String> = audit.get(1);
        let route: Option<String> = audit.get(2);
        let method: Option<String> = audit.get(3);
        let reason: Option<String> = audit.get(4);
        let execution: String = audit.get(5);
        let status: i32 = audit.get(6);
        assert_eq!(principal.as_deref(), Some("worker:worker-a"));
        assert_eq!(audit_tenant.as_deref(), Some("tenant-a"));
        assert!(route.is_none());
        assert!(method.is_none());
        assert_eq!(reason.as_deref(), Some("WORKER_STOP_ACKNOWLEDGED"));
        assert_eq!(execution, "completed");
        assert_eq!(status, 200);
        trace.record(
            "worker_stop_ack_committed",
            json!({
                "tenant_id": "tenant-a",
                "target_job_id": target_id,
                "event_id": event.event_id,
                "acknowledgement_id": ack_id,
                "cancellation_generation": generation,
                "worker_id": "worker-a",
                "lease_token": event.lease_token,
                "concurrent_replay_flags": replay_flags,
                "target_state": "cancelled",
                "outbox_delivered": delivered_at.is_some(),
                "command_state": command_state,
                "audit_principal": principal,
                "audit_tenant": audit_tenant,
                "audit_reason": reason,
                "audit_execution": execution,
                "audit_http_status": status,
                "audit_count": counts.audit,
                "worker_stop_ack_count": counts.worker_stop_acks,
            }),
        );
        trace
            .flush()
            .expect("write worker stop acknowledgement evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_worker_stop_ack_rejects_stale_tenant_and_job_without_mutation() -> StorageResult<()>
    {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let store =
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_worker_stop_reject", 1).await?;
        store.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &store,
            "v01_worker_stop_ack_rejects_stale_tenant_and_job_without_mutation",
            "e002_v01_worker_stop_reject",
        )
        .await?;
        let now = 20_000_i64;
        let (target_id, _, _) =
            insert_cancellation_fixture(&store, "tenant-a", Some("running"), now).await?;
        store
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 1)
            .await?;
        let other_tenant_events = store
            .claim_worker_stop_commands("tenant-b", "worker-b", 10, 30_000, now + 2)
            .await?;
        assert!(other_tenant_events.is_empty());
        let event = store
            .claim_worker_stop_commands("tenant-a", "worker-a", 10, 30_000, now + 2)
            .await?
            .into_iter()
            .next()
            .unwrap();
        let generation = event.payload["payload"]["cancellation_generation"]
            .as_i64()
            .unwrap();
        let other_job_id = Uuid::new_v4().to_string();
        let adapter = store.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        client
            .execute(
                &format!(
                    "INSERT INTO {} (job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES ($1::text::uuid,'tenant-a','jobs.submit','{{}}','running',$2)",
                    adapter.table("e002_jobs")
                ),
                &[&other_job_id, &now],
            )
            .await?;
        drop(client);

        assert!(store
            .acknowledge_worker_stop(
                &event.event_id,
                "tenant-b",
                &target_id,
                generation,
                "worker-a",
                event.lease_token,
                &Uuid::new_v4().to_string(),
                now + 3,
            )
            .await
            .is_err());
        assert!(store
            .acknowledge_worker_stop(
                &event.event_id,
                "tenant-a",
                &other_job_id,
                generation,
                "worker-a",
                event.lease_token,
                &Uuid::new_v4().to_string(),
                now + 4,
            )
            .await
            .is_err());

        let adapter = store.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        client
            .execute(
                &format!(
                    "UPDATE {} SET execution_generation=2 WHERE tenant_id=$1 AND job_id=$2::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&"tenant-a", &target_id],
            )
            .await?;
        drop(client);
        assert!(store
            .acknowledge_worker_stop(
                &event.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-a",
                event.lease_token,
                &Uuid::new_v4().to_string(),
                now + 5,
            )
            .await
            .is_err());
        let client = adapter.client.lock().await;
        client
            .execute(
                &format!(
                    "UPDATE {} SET cancellation_generation=$1 WHERE tenant_id=$2 AND job_id=$3::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&(generation + 1), &"tenant-a", &target_id],
            )
            .await?;
        drop(client);
        assert!(store
            .acknowledge_worker_stop(
                &event.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-a",
                event.lease_token,
                &Uuid::new_v4().to_string(),
                now + 5,
            )
            .await
            .is_err());
        assert!(store
            .acknowledge_worker_stop(
                &event.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-a",
                event.lease_token,
                &Uuid::new_v4().to_string(),
                now + 30_003,
            )
            .await
            .is_err());

        assert_eq!(
            store.job_state_for_testing("tenant-a", &target_id).await?,
            Some("cancellation_requested".to_owned())
        );
        assert_eq!(
            store
                .job_state_for_testing("tenant-a", &other_job_id)
                .await?,
            Some("running".to_owned())
        );
        let counts = store.counts().await?;
        assert_eq!((counts.audit, counts.worker_stop_acks), (1, 0));
        let client = adapter.client.lock().await;
        let delivered: Option<i64> = client
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event.event_id],
            )
            .await?
            .get(0);
        assert!(delivered.is_none());
        trace.record(
            "worker_stop_ack_rejections",
            json!({
                "tenant_b_claim_count": other_tenant_events.len(),
                "tenant_mismatch_rejected": true,
                "wrong_job_rejected": true,
                "stale_generation_rejected": true,
                "expired_lease_rejected": true,
                "target_job_id": target_id,
                "target_state_after": "cancellation_requested",
                "other_job_id": other_job_id,
                "other_job_state_after": "running",
                "outbox_delivered": delivered.is_some(),
                "audit_count": counts.audit,
                "worker_stop_ack_count": counts.worker_stop_acks,
            }),
        );
        trace.flush().expect("write worker stop rejection evidence");
        Ok(())
    }

    #[tokio::test]
    async fn v01_worker_stop_ack_crash_rolls_back_and_retries_after_lease_expiry(
    ) -> StorageResult<()> {
        let _guard = TEST_LOCK.lock().await;
        let dsn = postgres_dsn()?;
        let schema = "e002_v01_worker_stop_restart";
        let failing = V01PostgresStore::connect_with_fault_hook(&dsn, schema, |stage| {
            stage == "after_worker_stop_state"
        })
        .await?;
        failing.reset_for_testing().await?;
        let mut trace = lifecycle_trace(
            &failing,
            "v01_worker_stop_ack_crash_rolls_back_and_retries_after_lease_expiry",
            schema,
        )
        .await?;
        let now = 30_000_i64;
        let (target_id, _, _) =
            insert_cancellation_fixture(&failing, "tenant-a", Some("running"), now).await?;
        failing
            .consume_cancellation_commands("cancel-worker", 10, 30_000, now + 1)
            .await?;
        let first = failing
            .claim_worker_stop_commands("tenant-a", "worker-a", 10, 30_000, now + 2)
            .await?
            .into_iter()
            .next()
            .unwrap();
        let generation = first.payload["payload"]["cancellation_generation"]
            .as_i64()
            .unwrap();
        assert!(failing
            .acknowledge_worker_stop(
                &first.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-a",
                first.lease_token,
                &Uuid::new_v4().to_string(),
                now + 3,
            )
            .await
            .is_err());
        assert_eq!(
            failing
                .job_state_for_testing("tenant-a", &target_id)
                .await?,
            Some("cancellation_requested".to_owned())
        );
        let rolled_back = failing.counts().await?;
        assert_eq!((rolled_back.audit, rolled_back.worker_stop_acks), (1, 0));
        let adapter = failing.adapters[0].as_ref();
        let client = adapter.client.lock().await;
        let delivered: Option<i64> = client
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&first.event_id],
            )
            .await?
            .get(0);
        assert!(delivered.is_none());
        let command_state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&first.job_id],
            )
            .await?
            .get(0);
        assert_eq!(command_state, "queued");
        trace.record(
            "worker_ack_crash_rollback",
            json!({
                "event_id": first.event_id,
                "target_job_id": target_id,
                "cancellation_generation": generation,
                "old_worker_id": "worker-a",
                "old_lease_token": first.lease_token,
                "target_state_after_failure": "cancellation_requested",
                "outbox_delivered": delivered.is_some(),
                "stop_command_state": command_state,
                "audit_count": rolled_back.audit,
                "ack_count": rolled_back.worker_stop_acks,
            }),
        );
        drop(client);

        let restarted = V01PostgresStore::connect_with_schema(&dsn, schema, 1).await?;
        let second = restarted
            .claim_worker_stop_commands("tenant-a", "worker-b", 10, 30_000, now + 31_003)
            .await?
            .into_iter()
            .next()
            .unwrap();
        assert_eq!(second.event_id, first.event_id);
        assert!(second.lease_token > first.lease_token);
        assert!(restarted
            .acknowledge_worker_stop(
                &first.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-a",
                first.lease_token,
                &Uuid::new_v4().to_string(),
                now + 31_003,
            )
            .await
            .is_err());
        trace.record(
            "worker_stop_lease_reclaimed",
            json!({
                "event_id": second.event_id,
                "old_lease_token": first.lease_token,
                "new_lease_token": second.lease_token,
                "new_worker_id": "worker-b",
                "old_lease_rejected": true,
            }),
        );
        let ack_id = Uuid::new_v4().to_string();
        let accepted = restarted
            .acknowledge_worker_stop(
                &second.event_id,
                "tenant-a",
                &target_id,
                generation,
                "worker-b",
                second.lease_token,
                &ack_id,
                now + 31_004,
            )
            .await?;
        assert_eq!(accepted["target_state"], "cancelled");
        assert_eq!(
            restarted
                .job_state_for_testing("tenant-a", &target_id)
                .await?,
            Some("cancelled".to_owned())
        );
        let final_counts = restarted.counts().await?;
        assert_eq!((final_counts.audit, final_counts.worker_stop_acks), (2, 1));
        trace.record(
            "worker_stop_ack_after_restart",
            json!({
                "event_id": second.event_id,
                "acknowledgement_id": ack_id,
                "target_job_id": target_id,
                "cancellation_generation": generation,
                "worker_id": "worker-b",
                "lease_token": second.lease_token,
                "target_state": "cancelled",
                "audit_count": final_counts.audit,
                "worker_stop_ack_count": final_counts.worker_stop_acks,
            }),
        );
        trace.flush().expect("write worker stop restart evidence");
        Ok(())
    }
}

/// Progress returned by one bounded items.rebuild page transaction.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RebuildPageOutcome {
    pub processed_items: i64,
    pub finished: bool,
    pub published: Option<bool>,
}

impl PostgresAdapter {
    async fn ensure_job_execution_schema(&self) -> StorageResult<()> {
        let statements = [
            format!("CREATE TABLE IF NOT EXISTS {} (tenant_id TEXT PRIMARY KEY, next_revision BIGINT NOT NULL DEFAULT 0 CHECK(next_revision >= 0), active_revision BIGINT NOT NULL DEFAULT 0 CHECK(active_revision >= 0))", self.table("e002_v01_item_catalog_state")),
            format!("CREATE TABLE IF NOT EXISTS {} (tenant_id TEXT NOT NULL, job_id UUID NOT NULL, revision BIGINT NOT NULL CHECK(revision > 0), cursor UUID, processed_items BIGINT NOT NULL DEFAULT 0 CHECK(processed_items >= 0), state TEXT NOT NULL CHECK(state IN ('running','completed','failed','cancelled')), created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY(tenant_id,job_id))", self.table("e002_v01_item_catalog_rebuild_runs")),
            format!("CREATE TABLE IF NOT EXISTS {} (tenant_id TEXT NOT NULL, revision BIGINT NOT NULL, item_id UUID NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, source_created_at BIGINT NOT NULL, PRIMARY KEY(tenant_id,revision,item_id))", self.table("e002_v01_item_catalog_projection")),
            format!("CREATE INDEX IF NOT EXISTS e002_v01_item_catalog_active_idx ON {} (tenant_id,revision,item_id)", self.table("e002_v01_item_catalog_projection")),
            format!("CREATE TABLE IF NOT EXISTS {} (tenant_id TEXT NOT NULL, job_id UUID NOT NULL, result_json TEXT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY(tenant_id,job_id))", self.table("e002_worker_job_results")),
        ];
        let client = self.client.lock().await;
        for statement in statements {
            client.batch_execute(&statement).await?;
        }
        for column in [
            "execution_host_id TEXT",
            "execution_worker_id TEXT",
            "execution_pid_namespace TEXT",
            "execution_boot_id TEXT",
            "execution_pid BIGINT",
            "execution_start_token TEXT",
        ] {
            client
                .batch_execute(&format!(
                    "ALTER TABLE {} ADD COLUMN IF NOT EXISTS {}",
                    self.table("e002_jobs"),
                    column
                ))
                .await?;
        }
        client
            .batch_execute(&format!(
                "CREATE TABLE IF NOT EXISTS {} (
                    proof_id UUID PRIMARY KEY, tenant_id TEXT NOT NULL, job_id UUID NOT NULL REFERENCES {}(job_id),
                    execution_generation BIGINT NOT NULL CHECK(execution_generation > 0),
                    cancellation_generation BIGINT NOT NULL CHECK(cancellation_generation > 0),
                    stop_event_id UUID NOT NULL, worker_id TEXT NOT NULL, reaper_worker_id TEXT NOT NULL,
                    host_id TEXT NOT NULL, pid_namespace_id TEXT NOT NULL, boot_id TEXT NOT NULL,
                    pid BIGINT NOT NULL CHECK(pid > 0), start_token TEXT NOT NULL,
                    observation TEXT NOT NULL CHECK(observation IN ('process_absent','pid_reused','host_rebooted')),
                    observed_at BIGINT NOT NULL, proof_json TEXT NOT NULL,
                    UNIQUE(tenant_id,job_id,execution_generation,cancellation_generation,stop_event_id)
                )",
                self.table("e002_v01_reaper_proofs"),
                self.table("e002_jobs")
            ))
            .await?;
        Ok(())
    }

    /// Execute at most one 100-row page, with the job, event, lease and
    /// execution-generation fence checked inside the same transaction.
    pub async fn run_items_rebuild_page(
        &self,
        event: &OutboxEvent,
        worker_id: &str,
        execution_generation: i64,
    ) -> StorageResult<RebuildPageOutcome> {
        validate_text(worker_id, "worker_id")?;
        if event.operation_id != "jobs.submit"
            || event.payload.get("topic").and_then(Value::as_str) != Some("jobs.submit")
            || event
                .payload
                .get("payload")
                .and_then(|v| v.get("operation"))
                .and_then(Value::as_str)
                != Some("items.rebuild")
            || execution_generation < 1
            || event.lease_token < 1
        {
            return Err(invalid("invalid_job_payload"));
        }
        let mut client = self.client.lock().await;
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL synchronous_commit = on")
            .await?;
        let now: i64 = tx
            .query_one(
                "SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint",
                &[],
            )
            .await?
            .get(0);
        let fence = format!(
            "SELECT 1 FROM {} o JOIN {} j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id WHERE o.event_id=$1::text::uuid AND o.job_id=$2::text::uuid AND o.tenant_id=$3 AND o.operation_id='jobs.submit' AND o.lease_owner=$4 AND o.lease_token=$5 AND o.lease_until>$6 AND o.delivered_at IS NULL AND j.state='running' AND j.execution_generation=$7 FOR UPDATE OF o,j",
            self.table("e002_outbox"), self.table("e002_jobs")
        );
        if tx
            .query_opt(
                &fence,
                &[
                    &event.event_id,
                    &event.job_id,
                    &event.tenant_id,
                    &worker_id,
                    &event.lease_token,
                    &now,
                    &execution_generation,
                ],
            )
            .await?
            .is_none()
        {
            tx.rollback().await?;
            return Ok(RebuildPageOutcome {
                processed_items: 0,
                finished: false,
                published: None,
            });
        }
        let state_table = self.table("e002_v01_item_catalog_state");
        tx.execute(
            &format!("INSERT INTO {state_table}(tenant_id,next_revision,active_revision) VALUES($1,0,0) ON CONFLICT(tenant_id) DO NOTHING"),
            &[&event.tenant_id],
        ).await?;
        let runs = self.table("e002_v01_item_catalog_rebuild_runs");
        let existing = tx.query_opt(
            &format!("SELECT revision,cursor::text,processed_items FROM {runs} WHERE tenant_id=$1 AND job_id=$2::text::uuid FOR UPDATE"),
            &[&event.tenant_id, &event.job_id],
        ).await?;
        let (revision, cursor, processed_before) = if let Some(row) = existing {
            (
                row.get::<_, i64>(0),
                row.get::<_, Option<String>>(1),
                row.get::<_, i64>(2),
            )
        } else {
            let revision: i64 = tx
                .query_one(
                    &format!("UPDATE {state_table} SET next_revision=next_revision+1 WHERE tenant_id=$1 RETURNING next_revision"),
                    &[&event.tenant_id],
                )
                .await?
                .get(0);
            tx.execute(
                &format!("INSERT INTO {runs}(tenant_id,job_id,revision,cursor,processed_items,state,created_at,updated_at) VALUES($1,$2::text::uuid,$3,NULL,0,'running',$4,$4)"),
                &[&event.tenant_id,&event.job_id,&revision,&now],
            ).await?;
            (revision, None, 0)
        };
        let items = self.table("e002_v01_items");
        let rows = tx.query(
            &format!("SELECT item_id::text,name,created_at FROM {items} WHERE tenant_id=$1 AND ($2::text IS NULL OR item_id>$2::text::uuid) ORDER BY item_id ASC LIMIT 100"),
            &[&event.tenant_id, &cursor],
        ).await?;
        if !rows.is_empty() {
            let projection = self.table("e002_v01_item_catalog_projection");
            let mut last_id = None;
            for row in &rows {
                let item_id: String = row.get(0);
                let name: String = row.get(1);
                let created_at: i64 = row.get(2);
                tx.execute(
                    &format!("INSERT INTO {projection}(tenant_id,revision,item_id,name,name_key,source_created_at) VALUES($1,$2,$3::text::uuid,$4,lower(btrim($4) COLLATE \"C\"),$5) ON CONFLICT(tenant_id,revision,item_id) DO UPDATE SET name=EXCLUDED.name,name_key=EXCLUDED.name_key,source_created_at=EXCLUDED.source_created_at"),
                    &[&event.tenant_id,&revision,&item_id,&name,&created_at],
                ).await?;
                last_id = Some(item_id);
            }
            let count = processed_before + rows.len() as i64;
            tx.execute(
                &format!("UPDATE {runs} SET cursor=$1::text::uuid,processed_items=$2,updated_at=$3 WHERE tenant_id=$4 AND job_id=$5::text::uuid AND revision=$6 AND state='running'"),
                &[&last_id,&count,&now,&event.tenant_id,&event.job_id,&revision],
            ).await?;
            tx.commit().await?;
            return Ok(RebuildPageOutcome {
                processed_items: count,
                finished: false,
                published: None,
            });
        }

        // Empty page is the publication boundary. The pointer, stable result,
        // terminal state, outbox delivery, and append-only audit commit together.
        let active: i64 = tx.query_one(
            &format!("UPDATE {state_table} SET active_revision=GREATEST(active_revision,$2) WHERE tenant_id=$1 RETURNING active_revision"),
            &[&event.tenant_id,&revision],
        ).await?.get(0);
        let published = active == revision;
        let result = json!({
            "operation":"items.rebuild",
            "status":"completed",
            "revision":revision,
            "processed_items":processed_before,
            "published":published
        });
        let result_json = encode_json(&result)?;
        let results = self.table("e002_worker_job_results");
        tx.execute(
            &format!("INSERT INTO {results}(tenant_id,job_id,result_json,created_at) VALUES($1,$2::text::uuid,$3,$4) ON CONFLICT(tenant_id,job_id) DO UPDATE SET result_json=EXCLUDED.result_json,created_at=EXCLUDED.created_at"),
            &[&event.tenant_id,&event.job_id,&result_json,&now],
        ).await?;
        let updated = tx.execute(
            &format!("UPDATE {} SET state='completed' WHERE job_id=$1::text::uuid AND tenant_id=$2 AND state='running' AND execution_generation=$3", self.table("e002_jobs")),
            &[&event.job_id,&event.tenant_id,&execution_generation],
        ).await?;
        if updated != 1 {
            tx.rollback().await?;
            return Ok(RebuildPageOutcome {
                processed_items: processed_before,
                finished: false,
                published: None,
            });
        }
        let delivered = tx.execute(
            &format!("UPDATE {} SET delivered_at=$1,lease_owner=NULL,lease_until=NULL WHERE event_id=$2::text::uuid AND tenant_id=$3 AND lease_owner=$4 AND lease_token=$5 AND lease_until>$1 AND delivered_at IS NULL", self.table("e002_outbox")),
            &[&now,&event.event_id,&event.tenant_id,&worker_id,&event.lease_token],
        ).await?;
        if delivered != 1 {
            tx.rollback().await?;
            return Ok(RebuildPageOutcome {
                processed_items: processed_before,
                finished: false,
                published: None,
            });
        }
        let audit_id = Uuid::new_v4().to_string();
        tx.execute(
            &format!("INSERT INTO {}(event_id,request_id,tenant_id,operation_id,decision,reason_code,outcome_json,created_at) VALUES($1::text::uuid,$2,$3,'jobs.submit','allow','JOB_COMPLETED',$4,$5)", self.table("e002_audit")),
            &[&audit_id,&format!("worker-{}",event.event_id),&event.tenant_id,&result_json,&now],
        ).await?;
        tx.execute(
            &format!("UPDATE {runs} SET state='completed',updated_at=$1 WHERE tenant_id=$2 AND job_id=$3::text::uuid AND revision=$4"),
            &[&now,&event.tenant_id,&event.job_id,&revision],
        ).await?;
        tx.commit().await?;
        Ok(RebuildPageOutcome {
            processed_items: processed_before,
            finished: true,
            published: Some(published),
        })
    }

    pub async fn execution_generation_for_cancellation(
        &self,
        tenant_id: &str,
        job_id: &str,
        cancellation_generation: i64,
    ) -> StorageResult<Option<i64>> {
        let sql = format!(
            "SELECT execution_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid AND state='cancellation_requested' AND cancellation_generation=$3 AND execution_generation>0",
            self.table("e002_jobs")
        );
        let client = self.client.lock().await;
        let row = client
            .query_opt(&sql, &[&tenant_id, &job_id, &cancellation_generation])
            .await?;
        Ok(row.map(|value| value.get(0)))
    }

    pub async fn current_cancellation_generation(
        &self,
        tenant_id: &str,
        job_id: &str,
        requested_generation: i64,
        execution_generation: i64,
    ) -> StorageResult<bool> {
        let sql = format!("SELECT state='cancellation_requested' AND cancellation_generation=$3 AND execution_generation=$4 FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid", self.table("e002_jobs"));
        let client = self.client.lock().await;
        let row = client
            .query_opt(
                &sql,
                &[
                    &tenant_id,
                    &job_id,
                    &requested_generation,
                    &execution_generation,
                ],
            )
            .await?;
        Ok(row.map(|value| value.get(0)).unwrap_or(false))
    }

    pub async fn pending_cancellation_generation(
        &self,
        tenant_id: &str,
        job_id: &str,
        execution_generation: i64,
    ) -> StorageResult<Option<i64>> {
        let sql = format!(
            "SELECT cancellation_generation FROM {} WHERE tenant_id=$1 AND job_id=$2::text::uuid AND state='cancellation_requested' AND execution_generation=$3 AND cancellation_generation>0",
            self.table("e002_jobs")
        );
        let client = self.client.lock().await;
        let row = client
            .query_opt(&sql, &[&tenant_id, &job_id, &execution_generation])
            .await?;
        Ok(row.map(|value| value.get(0)))
    }
}

impl V01PostgresStore {
    pub async fn execution_generation_for_cancellation(
        &self,
        tenant_id: &str,
        job_id: &str,
        cancellation_generation: i64,
    ) -> StorageResult<Option<i64>> {
        self.next_adapter()
            .execution_generation_for_cancellation(tenant_id, job_id, cancellation_generation)
            .await
    }

    pub async fn run_items_rebuild_page(
        &self,
        event: &OutboxEvent,
        worker_id: &str,
        execution_generation: i64,
    ) -> StorageResult<RebuildPageOutcome> {
        self.next_adapter()
            .run_items_rebuild_page(event, worker_id, execution_generation)
            .await
    }
    pub async fn current_cancellation_generation(
        &self,
        tenant_id: &str,
        job_id: &str,
        requested_generation: i64,
        execution_generation: i64,
    ) -> StorageResult<bool> {
        self.next_adapter()
            .current_cancellation_generation(
                tenant_id,
                job_id,
                requested_generation,
                execution_generation,
            )
            .await
    }

    pub async fn pending_cancellation_generation(
        &self,
        tenant_id: &str,
        job_id: &str,
        execution_generation: i64,
    ) -> StorageResult<Option<i64>> {
        self.next_adapter()
            .pending_cancellation_generation(tenant_id, job_id, execution_generation)
            .await
    }
}

#[cfg(test)]
mod job_execution_storage_tests {
    use super::*;
    use serde_json::Value;

    #[tokio::test]
    async fn items_rebuild_is_bounded_resumable_tenant_scoped_and_fenced() -> StorageResult<()> {
        let Ok(dsn) = env::var("AGENT_NATIVE_E002_POSTGRES_DSN") else {
            return Ok(());
        };
        let suffix = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| invalid("system_clock_before_epoch"))?
            .as_nanos();
        let schema = format!("e002_rebuild_{suffix}");
        let store = V01PostgresStore::connect_with_schema(&dsn, &schema, 1).await?;
        let adapter = store.adapters[0].as_ref();
        let job_id = Uuid::new_v4().to_string();
        let event_id = Uuid::new_v4().to_string();
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| invalid("system_clock_before_epoch"))?
            .as_millis() as i64;
        let payload = json!({"operation":"items.rebuild"});
        let outbox_payload = json!({"topic":"jobs.submit","payload":{"operation":"items.rebuild"}});
        let payload_json = encode_json(&payload)?;
        let outbox_json = encode_json(&outbox_payload)?;
        {
            let mut client = adapter.client.lock().await;
            let tx = client.transaction().await?;
            tx.execute(
                &format!("INSERT INTO {}(job_id,tenant_id,operation_id,payload_json,state,created_at) VALUES($1::text::uuid,'tenant-a','jobs.submit',$2,'queued',$3)", adapter.table("e002_jobs")),
                &[&job_id,&payload_json,&now],
            ).await?;
            tx.execute(
                &format!("INSERT INTO {}(event_id,tenant_id,operation_id,job_id,payload_json,created_at) VALUES($1::text::uuid,'tenant-a','jobs.submit',$2::text::uuid,$3,$4)", adapter.table("e002_outbox")),
                &[&event_id,&job_id,&outbox_json,&now],
            ).await?;
            for index in 0..250_i64 {
                let item_id = Uuid::new_v4().to_string();
                let name = format!("item-{index:03}");
                tx.execute(
                    &format!("INSERT INTO {}(item_id,tenant_id,name,created_at) VALUES($1::text::uuid,'tenant-a',$2,$3)", adapter.table("e002_v01_items")),
                    &[&item_id,&name,&(now+index)],
                ).await?;
            }
            let foreign_item = Uuid::new_v4().to_string();
            tx.execute(
                &format!("INSERT INTO {}(item_id,tenant_id,name,created_at) VALUES($1::text::uuid,'tenant-b','foreign-item',$2)", adapter.table("e002_v01_items")),
                &[&foreign_item,&now],
            ).await?;
            tx.commit().await?;
        }

        let first = store.claim_jobs("tenant-a", "worker-a", 1, 30_000).await?;
        assert_eq!(first.len(), 1);
        assert_eq!(first[0].execution_generation, 1);
        let stale = store
            .run_items_rebuild_page(&first[0].event, "worker-a", 2)
            .await?;
        assert!(!stale.finished);
        assert_eq!(stale.processed_items, 0);

        let page1 = store
            .run_items_rebuild_page(&first[0].event, "worker-a", first[0].execution_generation)
            .await?;
        assert!(!page1.finished);
        assert_eq!(page1.processed_items, 100);

        // Simulate process death after a committed page. Reclaim must advance
        // both durable fences while resuming the same revision and cursor.
        {
            let client = adapter.client.lock().await;
            client.execute(
                &format!("UPDATE {} SET lease_until=(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint-1 WHERE event_id=$1::text::uuid", adapter.table("e002_outbox")),
                &[&event_id],
            ).await?;
        }
        let reclaimed = store.claim_jobs("tenant-a", "worker-b", 1, 30_000).await?;
        assert_eq!(reclaimed.len(), 1);
        assert!(reclaimed[0].execution_generation > first[0].execution_generation);
        assert!(reclaimed[0].event.lease_token > first[0].event.lease_token);
        let stale_worker = store
            .run_items_rebuild_page(&first[0].event, "worker-a", first[0].execution_generation)
            .await?;
        assert!(!stale_worker.finished);

        loop {
            let page = store
                .run_items_rebuild_page(
                    &reclaimed[0].event,
                    "worker-b",
                    reclaimed[0].execution_generation,
                )
                .await?;
            if page.finished {
                assert_eq!(page.processed_items, 250);
                assert_eq!(page.published, Some(true));
                break;
            }
            assert!(
                store
                    .renew_job_lease(
                        &event_id,
                        "tenant-a",
                        "worker-b",
                        reclaimed[0].event.lease_token,
                        reclaimed[0].execution_generation,
                        30_000,
                    )
                    .await?
            );
        }

        let client = adapter.client.lock().await;
        let projection: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-a'",
                    adapter.table("e002_v01_item_catalog_projection")
                ),
                &[],
            )
            .await?
            .get(0);
        let foreign_projection: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE tenant_id='tenant-b'",
                    adapter.table("e002_v01_item_catalog_projection")
                ),
                &[],
            )
            .await?
            .get(0);
        let active_revision: i64 = client
            .query_one(
                &format!(
                    "SELECT active_revision FROM {} WHERE tenant_id='tenant-a'",
                    adapter.table("e002_v01_item_catalog_state")
                ),
                &[],
            )
            .await?
            .get(0);
        let result_json: String = client.query_one(
            &format!("SELECT result_json FROM {} WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid", adapter.table("e002_worker_job_results")),
            &[&job_id],
        ).await?.get(0);
        let result: Value = serde_json::from_str(&result_json)?;
        let state: String = client
            .query_one(
                &format!(
                    "SELECT state FROM {} WHERE tenant_id='tenant-a' AND job_id=$1::text::uuid",
                    adapter.table("e002_jobs")
                ),
                &[&job_id],
            )
            .await?
            .get(0);
        let delivered: Option<i64> = client
            .query_one(
                &format!(
                    "SELECT delivered_at FROM {} WHERE event_id=$1::text::uuid",
                    adapter.table("e002_outbox")
                ),
                &[&event_id],
            )
            .await?
            .get(0);
        let audit_count: i64 = client
            .query_one(
                &format!(
                    "SELECT COUNT(*) FROM {} WHERE request_id=$1",
                    adapter.table("e002_audit")
                ),
                &[&format!("worker-{event_id}")],
            )
            .await?
            .get(0);
        assert_eq!(projection, 250);
        assert_eq!(foreign_projection, 0);
        assert_eq!(active_revision, 1);
        assert_eq!(result["processed_items"], 250);
        assert_eq!(result["published"], true);
        assert_eq!(state, "completed");
        assert!(delivered.is_some());
        assert_eq!(audit_count, 1);
        Ok(())
    }
}
