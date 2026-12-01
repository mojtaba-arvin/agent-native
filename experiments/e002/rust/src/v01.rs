//! Rust v0.1 authenticated control-plane lifecycle.
//!
//! This module is the first Rust implementation slice for #483. It keeps the
//! protocol ordering explicit and isolates durable commit behind one interface
//! so job admission and its final audit can share one database transaction.

use std::{collections::{BTreeMap, BTreeSet}, sync::Arc};

use sha2::{Digest, Sha256};

use async_trait::async_trait;
use serde_json::Value;
use uuid::Uuid;

pub const MAX_REQUEST_BODY_BYTES: usize = 1_048_576;
const MAX_JSON_DEPTH: usize = 64;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RequestState {
    pub request_id: String,
    pub principal_id: Option<String>,
    pub tenant_id: Option<String>,
    pub route: Option<String>,
    pub method: Option<String>,
    pub authz_decision: &'static str,
    pub validation_result: &'static str,
    pub admission_outcome: &'static str,
    pub execution_outcome: &'static str,
    pub audit_written_at: Option<String>,
}

impl RequestState {
    fn new(request_id: String, route: Option<String>, method: Option<String>) -> Self {
        Self {
            request_id,
            principal_id: None,
            tenant_id: None,
            route,
            method,
            authz_decision: "not_evaluated",
            validation_result: "skipped",
            admission_outcome: "rejected_parse",
            execution_outcome: "not_executed",
            audit_written_at: None,
        }
    }
}

#[derive(Debug, Clone)]
pub struct RawRequest {
    pub method: String,
    pub route: String,
    pub capability: String,
    pub headers: BTreeMap<String, String>,
    pub path_parameters: BTreeMap<String, String>,
    pub body: Vec<u8>,
    /// Operation identifier for routes whose mutation semantics require idempotency.
    pub idempotency_operation: Option<String>,
    /// Untrusted request key, validated by the lifecycle before reservation.
    pub idempotency_key: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CapabilityGrant {
    pub capability: String,
    pub resource_prefix: String,
    pub expires_at: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Principal {
    pub principal_id: String,
    pub tenant_id: String,
    pub expires_at: i64,
    pub grants: Vec<CapabilityGrant>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Authorization {
    Allow,
    Deny,
    Error,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ResourceAuthorization {
    NotApplicable,
    Owned,
    NotFound,
    TenantMismatch,
}

#[derive(Debug, Clone, PartialEq)]
pub enum DurableEffect {
    ItemCreation {
        tenant_id: String,
        idempotency_key: String,
        payload: Value,
    },
    JobAdmission {
        tenant_id: String,
        operation_id: String,
        idempotency_key: String,
        payload: Value,
    },
    JobCancellation {
        tenant_id: String,
        target_job_id: String,
    },
}

#[derive(Debug, Clone, PartialEq)]
pub struct HandlerResult {
    pub data: Value,
    pub status: u16,
    /// When present, the store must commit this effect and the final audit
    /// record in one transaction. A partial job/outbox/idempotency/audit commit
    /// is forbidden by the v0.1 contract.
    pub durable_effect: Option<DurableEffect>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IdempotencyScope {
    pub tenant_id: String,
    pub operation_id: String,
    pub key: String,
    pub request_hash: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct LifecycleCommit {
    pub status: u16,
    pub body: Value,
    pub record: FinalAuditRecord,
    pub effect: Option<DurableEffect>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum IdempotencyCommit {
    Executed { status: u16, body: Value, state: RequestState, committed_at: String },
    Replayed { status: u16, body: Value, state: RequestState, committed_at: String },
    Conflict { state: RequestState, committed_at: String },
}

#[derive(Debug, Clone, PartialEq)]
pub struct FinalAuditRecord {
    pub state: RequestState,
    pub authz_reason_code: Option<String>,
    pub validation_error_code: Option<String>,
    pub execution_error_code: Option<String>,
    pub http_status: u16,
}

#[derive(Debug, Clone, PartialEq)]
pub struct FinalCommitResult {
    pub committed_at: String,
    pub status: u16,
    /// Optional store-owned response projection, used when a transaction
    /// determines the final resource state (for example job cancellation).
    pub body: Option<Value>,
    pub state: RequestState,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Response {
    pub status: u16,
    pub body: Value,
    pub state: RequestState,
    pub stage_events: Vec<&'static str>,
}

pub trait PrincipalResolver: Send + Sync {
    fn resolve(&self, headers: &BTreeMap<String, String>) -> Result<Option<Principal>, ()>;
}

pub trait Authorizer: Send + Sync {
    fn authorize(&self, principal: &Principal, route: &str, capability: &str) -> Authorization;
}

pub trait RequestValidator: Send + Sync {
    fn validate(
        &self,
        route: &str,
        path_parameters: &BTreeMap<String, String>,
        input: &Value,
    ) -> Result<Value, &'static str>;
}

/// Execute application logic for one validated request.
///
/// For idempotent mutation routes this callback runs only after the durable
/// store owns the unique reservation and while its transaction is open. It
/// must not perform non-transactional external side effects; return a
/// transaction-bound DurableEffect descriptor for the store to persist.
pub trait RequestHandler: Send + Sync {
    fn execute(
        &self,
        route: &str,
        path_parameters: &BTreeMap<String, String>,
        principal: &Principal,
        idempotency_key: Option<&str>,
        input: Value,
    ) -> Result<HandlerResult, &'static str>;
}

#[async_trait]
pub trait DurableStore: Send + Sync {
    /// Atomically persist exactly one final audit record and any supplied
    /// durable effect. For JobAdmission this includes job, outbox,
    /// idempotency result, and audit in the same database transaction.
    async fn commit_final(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> Result<String, ()>;

    /// Commit the final audit/effect and optionally return a transaction-owned
    /// response projection. Existing stores inherit the status/body/state
    /// unchanged; stores with state-dependent effects may override it.
    async fn commit_final_response(
        &self,
        record: &FinalAuditRecord,
        effect: Option<&DurableEffect>,
    ) -> Result<FinalCommitResult, ()> {
        let committed_at = self.commit_final(record, effect).await?;
        Ok(FinalCommitResult {
            committed_at,
            status: record.http_status,
            body: None,
            state: record.state.clone(),
        })
    }

    /// Reserve a tenant/operation/key tuple and execute the handler callback
    /// only for the reservation owner. The reservation, callback-produced
    /// durable effect, stored HTTP response, and final audit must share one
    /// database transaction. Replay and digest-conflict paths must not call
    /// the callback and must still persist their own final audit.
    async fn execute_idempotent(
        &self,
        scope: &IdempotencyScope,
        replay_record: &FinalAuditRecord,
        conflict_record: &FinalAuditRecord,
        execute: Box<dyn FnOnce() -> Result<LifecycleCommit, ()> + Send + 'static>,
    ) -> Result<IdempotencyCommit, ()>;

    /// Enforce tenant ownership for resource-addressed routes. NotApplicable
    /// means the route has no tenant-owned resource lookup in this store.
    async fn authorize_resource(
        &self,
        tenant_id: &str,
        route: &str,
        path_parameters: &BTreeMap<String, String>,
    ) -> Result<ResourceAuthorization, ()>;

    /// Read a tenant-owned resource after authorization and validation. The
    /// lifecycle commits the final audit before returning the selected result.
    async fn read_resource(
        &self,
        _tenant_id: &str,
        _route: &str,
        _path_parameters: &BTreeMap<String, String>,
    ) -> Result<Option<Value>, ()> {
        Ok(None)
    }
}


fn valid_idempotency_key(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'~' | b'-')
        })
}

fn idempotency_digest(
    method: &str,
    route: &str,
    path_parameters: &BTreeMap<String, String>,
    input: &Value,
) -> Result<String, ()> {
    let canonical = serde_json::to_vec(&serde_json::json!({
        "method": method,
        "route": route,
        "path_parameters": path_parameters,
        "input": input,
    }))
    .map_err(|_| ())?;
    let mut digest = Sha256::new();
    digest.update(b"agent-native-v0.1-idempotency-v1");
    digest.update([0]);
    digest.update(canonical);
    Ok(format!("{:x}", digest.finalize()))
}

struct ParsedInput(Value);

fn parse_bounded_object(body: &[u8]) -> Result<ParsedInput, &'static str> {
    if body.len() > MAX_REQUEST_BODY_BYTES {
        return Err("BODY_TOO_LARGE");
    }
    if body.is_empty() {
        return Ok(ParsedInput(Value::Object(Default::default())));
    }
    let text = std::str::from_utf8(body).map_err(|_| "INVALID_REQUEST")?;
    let mut scanner = UniqueJsonScanner::new(text);
    scanner.parse_value(0).map_err(|_| "INVALID_REQUEST")?;
    scanner.skip_whitespace();
    if scanner.offset != scanner.bytes.len() {
        return Err("INVALID_REQUEST");
    }
    let value: Value = serde_json::from_slice(body).map_err(|_| "INVALID_REQUEST")?;
    if !value.is_object() {
        return Err("INVALID_REQUEST");
    }
    Ok(ParsedInput(value))
}

struct UniqueJsonScanner<'a> {
    bytes: &'a [u8],
    offset: usize,
}

impl<'a> UniqueJsonScanner<'a> {
    fn new(value: &'a str) -> Self {
        Self { bytes: value.as_bytes(), offset: 0 }
    }

    fn skip_whitespace(&mut self) {
        while self.offset < self.bytes.len()
            && matches!(self.bytes[self.offset], b' ' | b'\n' | b'\r' | b'\t')
        {
            self.offset += 1;
        }
    }

    fn parse_string(&mut self) -> Result<String, ()> {
        let start = self.offset;
        if self.bytes.get(self.offset) != Some(&b'"') {
            return Err(());
        }
        self.offset += 1;
        while self.offset < self.bytes.len() {
            match self.bytes[self.offset] {
                b'"' => {
                    self.offset += 1;
                    return serde_json::from_slice(&self.bytes[start..self.offset]).map_err(|_| ());
                }
                b'\\' => {
                    self.offset += 1;
                    if self.offset >= self.bytes.len() {
                        return Err(());
                    }
                    self.offset += 1;
                }
                byte if byte < 0x20 => return Err(()),
                _ => self.offset += 1,
            }
        }
        Err(())
    }

    fn parse_value(&mut self, depth: usize) -> Result<(), ()> {
        if depth > MAX_JSON_DEPTH {
            return Err(());
        }
        self.skip_whitespace();
        match self.bytes.get(self.offset).copied() {
            Some(b'{') => self.parse_object(depth + 1),
            Some(b'[') => self.parse_array(depth + 1),
            Some(b'"') => self.parse_string().map(|_| ()),
            Some(_) => {
                let start = self.offset;
                while self.offset < self.bytes.len()
                    && !matches!(self.bytes[self.offset], b',' | b']' | b'}' | b' ' | b'\n' | b'\r' | b'\t')
                {
                    self.offset += 1;
                }
                if start == self.offset { Err(()) } else { Ok(()) }
            }
            None => Err(()),
        }
    }

    fn parse_object(&mut self, depth: usize) -> Result<(), ()> {
        self.offset += 1;
        self.skip_whitespace();
        if self.bytes.get(self.offset) == Some(&b'}') {
            self.offset += 1;
            return Ok(());
        }
        let mut keys = BTreeSet::new();
        loop {
            self.skip_whitespace();
            let key = self.parse_string()?;
            if !keys.insert(key) {
                return Err(());
            }
            self.skip_whitespace();
            if self.bytes.get(self.offset) != Some(&b':') {
                return Err(());
            }
            self.offset += 1;
            self.parse_value(depth)?;
            self.skip_whitespace();
            match self.bytes.get(self.offset) {
                Some(b',') => self.offset += 1,
                Some(b'}') => {
                    self.offset += 1;
                    return Ok(());
                }
                _ => return Err(()),
            }
        }
    }

    fn parse_array(&mut self, depth: usize) -> Result<(), ()> {
        self.offset += 1;
        self.skip_whitespace();
        if self.bytes.get(self.offset) == Some(&b']') {
            self.offset += 1;
            return Ok(());
        }
        loop {
            self.parse_value(depth)?;
            self.skip_whitespace();
            match self.bytes.get(self.offset) {
                Some(b',') => self.offset += 1,
                Some(b']') => {
                    self.offset += 1;
                    return Ok(());
                }
                _ => return Err(()),
            }
        }
    }
}

pub async fn process_request(
    request: RawRequest,
    resolver: &dyn PrincipalResolver,
    authorizer: &dyn Authorizer,
    validator: &dyn RequestValidator,
    handler: Arc<dyn RequestHandler>,
    store: &dyn DurableStore,
) -> Response {
    let request_id = Uuid::new_v4().to_string();
    let mut state = RequestState::new(
        request_id.clone(),
        Some(request.route.clone()),
        Some(request.method.clone()),
    );
    let mut stages = vec!["bounded_parse"];
    let mut authz_reason = None;
    let mut validation_error = None;
    let mut execution_error = None;
    let mut effect = None;
    let mut response_status = 400;
    let mut response_body = serde_json::json!({"error":{"code":"INVALID_REQUEST"}});

    let parsed = match parse_bounded_object(&request.body) {
        Ok(value) => value,
        Err(code) => {
            response_status = 400;
            response_body = serde_json::json!({"error":{"code":code}});
            state.admission_outcome = "rejected_parse";
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
    };

    stages.push("principal_resolution");
    let principal = match resolver.resolve(&request.headers) {
        Ok(Some(value)) => value,
        Ok(None) => {
            state.admission_outcome = "rejected_principal";
            response_status = 401;
            response_body = serde_json::json!({"error":{"code":"UNAUTHENTICATED"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
        Err(()) => {
            state.admission_outcome = "rejected_principal";
            response_status = 503;
            response_body = serde_json::json!({"error":{"code":"IDENTITY_UNAVAILABLE"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
    };
    state.principal_id = Some(principal.principal_id.clone());
    state.tenant_id = Some(principal.tenant_id.clone());

    stages.push("authorization");
    match authorizer.authorize(&principal, &request.route, &request.capability) {
        Authorization::Allow => {
            state.authz_decision = "allow";
            authz_reason = Some("ALLOW".to_owned());
        }
        Authorization::Deny => {
            state.authz_decision = "deny";
            state.admission_outcome = "rejected_authz";
            authz_reason = Some("DENIED".to_owned());
            response_status = 403;
            response_body = serde_json::json!({"error":{"code":"FORBIDDEN"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
        Authorization::Error => {
            state.authz_decision = "error";
            state.admission_outcome = "rejected_authz";
            authz_reason = Some("AUTHORIZATION_UNAVAILABLE".to_owned());
            response_status = 503;
            response_body = serde_json::json!({"error":{"code":"AUTHORIZATION_UNAVAILABLE"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
    }

    match store
        .authorize_resource(&principal.tenant_id, &request.route, &request.path_parameters)
        .await
    {
        Ok(ResourceAuthorization::NotApplicable | ResourceAuthorization::Owned) => {}
        Ok(ResourceAuthorization::TenantMismatch) => {
            state.authz_decision = "deny";
            state.admission_outcome = "rejected_authz";
            authz_reason = Some("TENANT_MISMATCH".to_owned());
            response_status = 403;
            response_body = serde_json::json!({"error":{"code":"TENANT_MISMATCH"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
        Ok(ResourceAuthorization::NotFound) => {
            state.validation_result = "fail";
            state.admission_outcome = "rejected_validation";
            validation_error = Some("RESOURCE_NOT_FOUND".to_owned());
            response_status = 404;
            response_body = serde_json::json!({"error":{"code":"NOT_FOUND"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
        Err(()) => {
            state.authz_decision = "error";
            state.admission_outcome = "rejected_authz";
            authz_reason = Some("RESOURCE_AUTHORIZATION_UNAVAILABLE".to_owned());
            response_status = 503;
            response_body = serde_json::json!({"error":{"code":"AUTHORIZATION_UNAVAILABLE"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
    }

    stages.push("validation");
    let validated = match validator.validate(&request.route, &request.path_parameters, &parsed.0) {
        Ok(value) => {
            state.validation_result = "pass";
            value
        }
        Err(code) => {
            state.validation_result = "fail";
            state.admission_outcome = "rejected_validation";
            validation_error = Some(code.to_owned());
            response_status = 400;
            response_body = serde_json::json!({"error":{"code":code}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
    };

    state.admission_outcome = "admitted";

    if let Some(operation_id) = request.idempotency_operation.clone() {
        let Some(key) = request.idempotency_key.as_deref() else {
            state.admission_outcome = "rejected_validation";
            state.validation_result = "fail";
            validation_error = Some("IDEMPOTENCY_KEY_REQUIRED".to_owned());
            response_status = 400;
            response_body = serde_json::json!({"error":{"code":"IDEMPOTENCY_KEY_REQUIRED"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        };
        if !valid_idempotency_key(key) {
            state.admission_outcome = "rejected_validation";
            state.validation_result = "fail";
            validation_error = Some("IDEMPOTENCY_KEY_INVALID".to_owned());
            response_status = 400;
            response_body = serde_json::json!({"error":{"code":"IDEMPOTENCY_KEY_INVALID"}});
            return finalize(state, stages, authz_reason, validation_error, execution_error,
                response_status, response_body, effect, store).await;
        }
        let request_hash = match idempotency_digest(
            &request.method,
            &request.route,
            &request.path_parameters,
            &parsed.0,
        ) {
            Ok(value) => value,
            Err(()) => {
                response_status = 500;
                response_body = serde_json::json!({"error":{"code":"REQUEST_DIGEST_UNAVAILABLE"}});
                return finalize(state, stages, authz_reason, validation_error, execution_error,
                    response_status, response_body, effect, store).await;
            }
        };
        let scope = IdempotencyScope {
            tenant_id: principal.tenant_id.clone(),
            operation_id,
            key: key.to_owned(),
            request_hash,
        };
        stages.push("idempotency_reservation_if_required");

        let mut replay_state = state.clone();
        replay_state.admission_outcome = "replayed";
        replay_state.execution_outcome = "not_executed";
        let replay_record = FinalAuditRecord {
            state: replay_state,
            authz_reason_code: authz_reason.clone(),
            validation_error_code: None,
            execution_error_code: None,
            http_status: 200,
        };

        let mut conflict_state = state.clone();
        conflict_state.admission_outcome = "rejected_idempotency_conflict";
        conflict_state.execution_outcome = "not_executed";
        let conflict_record = FinalAuditRecord {
            state: conflict_state,
            authz_reason_code: authz_reason.clone(),
            validation_error_code: None,
            execution_error_code: None,
            http_status: 409,
        };

        let route = request.route.clone();
        let path_parameters = request.path_parameters.clone();
        let idempotency_key = scope.key.clone();
        let owner_state = state.clone();
        let owner_authz_reason = authz_reason.clone();
        let execute = Box::new(move || {
            let mut committed_state = owner_state;
            committed_state.admission_outcome = "admitted";
            committed_state.execution_outcome = "not_executed";
            let mut status = 500;
            let mut body = serde_json::json!({"error":{"code":"HANDLER_FAILED"}});
            let mut durable_effect = None;
            let mut execution_error = None;
            match handler.execute(&route, &path_parameters, &principal, Some(&idempotency_key), validated) {
                Ok(result) => {
                    committed_state.execution_outcome = "completed";
                    status = result.status;
                    body = serde_json::json!({"data":result.data});
                    durable_effect = result.durable_effect;
                }
                Err(code) => {
                    committed_state.execution_outcome = "failed";
                    execution_error = Some(code.to_owned());
                    status = 500;
                    body = serde_json::json!({"error":{"code":code}});
                }
            }
            let record = FinalAuditRecord {
                state: committed_state,
                authz_reason_code: owner_authz_reason,
                validation_error_code: None,
                execution_error_code: execution_error,
                http_status: status,
            };
            Ok(LifecycleCommit {
                status,
                body,
                record,
                effect: durable_effect,
            })
        });

        return match store
            .execute_idempotent(&scope, &replay_record, &conflict_record, execute)
            .await
        {
            Ok(IdempotencyCommit::Executed { status, mut body, mut state, committed_at }) => {
                stages.push("handler_execution_if_reservation_owner");
                stages.push("single_durable_audit");
                state.audit_written_at = Some(committed_at);
                stages.push("response");
                body["request_id"] = Value::String(state.request_id.clone());
                Response { status, body, state, stage_events: stages }
            }
            Ok(IdempotencyCommit::Replayed { status, mut body, mut state, committed_at }) => {
                stages.push("single_durable_audit");
                state.admission_outcome = "replayed";
                state.execution_outcome = "not_executed";
                state.audit_written_at = Some(committed_at);
                stages.push("response");
                body["request_id"] = Value::String(state.request_id.clone());
                Response { status, body, state, stage_events: stages }
            }
            Ok(IdempotencyCommit::Conflict { mut state, committed_at }) => {
                stages.push("single_durable_audit");
                state.admission_outcome = "rejected_idempotency_conflict";
                state.execution_outcome = "not_executed";
                state.audit_written_at = Some(committed_at);
                stages.push("response");
                let body = serde_json::json!({
                    "error":{"code":"IDEMPOTENCY_PAYLOAD_CONFLICT"},
                    "request_id":state.request_id
                });
                Response { status: 409, body, state, stage_events: stages }
            }
            Err(()) => {
                state.execution_outcome = "failed";
                state.audit_written_at = None;
                Response {
                    status: 500,
                    body: serde_json::json!({"error":{"code":"AUDIT_UNAVAILABLE"}}),
                    state,
                    stage_events: stages,
                }
            }
        };
    }

    if request.method == "GET"
        && matches!(
            request.route.as_str(),
            "/items/{id}" | "/items/by-name/{name}" | "/jobs/{id}"
        )
    {
        stages.push("handler_execution");
        match store
            .read_resource(&principal.tenant_id, &request.route, &request.path_parameters)
            .await
        {
            Ok(Some(data)) => {
                state.execution_outcome = "completed";
                response_status = 200;
                response_body = serde_json::json!({"data":data});
            }
            Ok(None) => {
                state.validation_result = "fail";
                state.admission_outcome = "rejected_validation";
                validation_error = Some("RESOURCE_NOT_FOUND".to_owned());
                response_status = 404;
                response_body = serde_json::json!({"error":{"code":"NOT_FOUND"}});
            }
            Err(()) => {
                state.execution_outcome = "failed";
                execution_error = Some("READ_MODEL_UNAVAILABLE".to_owned());
                response_status = 503;
                response_body = serde_json::json!({"error":{"code":"READ_MODEL_UNAVAILABLE"}});
            }
        }
        return finalize(
            state,
            stages,
            authz_reason,
            validation_error,
            execution_error,
            response_status,
            response_body,
            effect,
            store,
        )
        .await;
    }

    stages.push("handler_execution");
    match handler.execute(&request.route, &request.path_parameters, &principal, request.idempotency_key.as_deref(), validated) {
        Ok(result) => {
            state.execution_outcome = "completed";
            response_status = result.status;
            response_body = serde_json::json!({"data":result.data});
            effect = result.durable_effect;
        }
        Err(code) => {
            state.execution_outcome = "failed";
            execution_error = Some(code.to_owned());
            response_status = 500;
            response_body = serde_json::json!({"error":{"code":code}});
        }
    }

    finalize(state, stages, authz_reason, validation_error, execution_error,
        response_status, response_body, effect, store).await
}

async fn finalize(
    mut state: RequestState,
    mut stages: Vec<&'static str>,
    authz_reason: Option<String>,
    validation_error: Option<String>,
    execution_error: Option<String>,
    mut response_status: u16,
    mut response_body: Value,
    effect: Option<DurableEffect>,
    store: &dyn DurableStore,
) -> Response {
    stages.push("single_durable_audit");
    let record = FinalAuditRecord {
        state: state.clone(),
        authz_reason_code: authz_reason,
        validation_error_code: validation_error,
        execution_error_code: execution_error.clone(),
        http_status: response_status,
    };
    let committed = match store.commit_final_response(&record, effect.as_ref()).await {
        Ok(result) => result,
        Err(()) => {
            if state.validation_result == "pass" {
                state.execution_outcome = "failed";
            }
            state.audit_written_at = None;
            response_status = 500;
            response_body = serde_json::json!({"error":{"code":"AUDIT_UNAVAILABLE"}});
            return Response { status: response_status, body: response_body, state, stage_events: stages };
        }
    };
    state = committed.state;
    state.audit_written_at = Some(committed.committed_at);
    response_status = committed.status;
    if let Some(body) = committed.body {
        response_body = body;
    }
    stages.push("response");
    response_body["request_id"] = Value::String(state.request_id.clone());
    Response { status: response_status, body: response_body, state, stage_events: stages }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{collections::HashMap, sync::{atomic::{AtomicUsize, Ordering}, Arc, Mutex}};

    struct Resolver(Option<Principal>);
    impl PrincipalResolver for Resolver {
        fn resolve(&self, _: &BTreeMap<String, String>) -> Result<Option<Principal>, ()> {
            Ok(self.0.clone())
        }
    }

    struct Policy(Authorization);
    impl Authorizer for Policy {
        fn authorize(&self, _: &Principal, _: &str, _: &str) -> Authorization { self.0 }
    }

    struct Validator(Result<Value, &'static str>);
    impl RequestValidator for Validator {
        fn validate(&self, _: &str, _: &BTreeMap<String, String>, _: &Value) -> Result<Value, &'static str> { self.0.clone() }
    }

    struct Handler(Result<HandlerResult, &'static str>);
    impl RequestHandler for Handler {
        fn execute(&self, _: &str, _: &BTreeMap<String, String>, _: &Principal, _: Option<&str>, _: Value) -> Result<HandlerResult, &'static str> { self.0.clone() }
    }

    struct CountingHandler(Arc<AtomicUsize>);
    impl RequestHandler for CountingHandler {
        fn execute(
            &self,
            _: &str,
            _: &BTreeMap<String, String>,
            _: &Principal,
            _: Option<&str>,
            input: Value,
        ) -> Result<HandlerResult, &'static str> {
            self.0.fetch_add(1, Ordering::SeqCst);
            Ok(HandlerResult {
                data: serde_json::json!({"accepted":input["name"]}),
                status: 201,
                durable_effect: None,
            })
        }
    }

    #[derive(Default)]
    struct Store {
        records: Mutex<Vec<FinalAuditRecord>>,
        effects: Mutex<Vec<Option<DurableEffect>>>,
        idempotency: Mutex<HashMap<(String, String, String), (String, u16, Value)>>,
        fail: bool,
    }
    #[async_trait]
    impl DurableStore for Store {
        async fn commit_final(&self, record: &FinalAuditRecord, effect: Option<&DurableEffect>) -> Result<String, ()> {
            if self.fail { return Err(()); }
            self.records.lock().unwrap().push(record.clone());
            self.effects.lock().unwrap().push(effect.cloned());
            Ok("2026-11-30T00:00:00Z".to_owned())
        }

        async fn execute_idempotent(
            &self,
            scope: &IdempotencyScope,
            replay_record: &FinalAuditRecord,
            conflict_record: &FinalAuditRecord,
            execute: Box<dyn FnOnce() -> Result<LifecycleCommit, ()> + Send + 'static>,
        ) -> Result<IdempotencyCommit, ()> {
            if self.fail {
                return Err(());
            }
            let key = (
                scope.tenant_id.clone(),
                scope.operation_id.clone(),
                scope.key.clone(),
            );
            let mut entries = self.idempotency.lock().unwrap();
            if let Some((prior_hash, status, body)) = entries.get(&key) {
                if prior_hash == &scope.request_hash {
                    let mut record = replay_record.clone();
                    record.http_status = *status;
                    self.records.lock().unwrap().push(record.clone());
                    self.effects.lock().unwrap().push(None);
                    return Ok(IdempotencyCommit::Replayed {
                        status: *status,
                        body: body.clone(),
                        state: record.state,
                        committed_at: "2026-11-30T00:00:00Z".to_owned(),
                    });
                }
                let record = conflict_record.clone();
                self.records.lock().unwrap().push(record.clone());
                self.effects.lock().unwrap().push(None);
                return Ok(IdempotencyCommit::Conflict {
                    state: record.state,
                    committed_at: "2026-11-30T00:00:00Z".to_owned(),
                });
            }
            let committed = execute()?;
            self.records.lock().unwrap().push(committed.record.clone());
            self.effects.lock().unwrap().push(committed.effect.clone());
            entries.insert(
                key,
                (
                    scope.request_hash.clone(),
                    committed.status,
                    committed.body.clone(),
                ),
            );
            Ok(IdempotencyCommit::Executed {
                status: committed.status,
                body: committed.body,
                state: committed.record.state,
                committed_at: "2026-11-30T00:00:00Z".to_owned(),
            })
        }
        async fn authorize_resource(
            &self,
            _tenant_id: &str,
            _route: &str,
            _path_parameters: &BTreeMap<String, String>,
        ) -> Result<ResourceAuthorization, ()> {
            Ok(ResourceAuthorization::NotApplicable)
        }
    }

    fn req(body: &[u8]) -> RawRequest {
        RawRequest {
            method: "POST".to_owned(),
            route: "/items".to_owned(),
            capability: "items.create".to_owned(),
            headers: BTreeMap::new(),
            path_parameters: BTreeMap::new(),
            body: body.to_vec(),
            idempotency_operation: None,
            idempotency_key: None,
        }
    }

    fn principal() -> Principal {
        Principal { principal_id: "principal-1".to_owned(), tenant_id: "tenant-1".to_owned(), expires_at: i64::MAX, grants: Vec::new() }
    }

    fn handler() -> Handler {
        Handler(Ok(HandlerResult { data: serde_json::json!({"id":"item-1"}), status:201, durable_effect:None }))
    }

    #[tokio::test]
    async fn idempotency_replay_skips_handler_and_conflicting_digest_is_409() {
        let store = Store::default();
        let calls = Arc::new(AtomicUsize::new(0));
        let handler: Arc<dyn RequestHandler> = Arc::new(CountingHandler(Arc::clone(&calls)));
        let mut request = req(br#"{"name":"lamp"}"#);
        request.idempotency_operation = Some("items.create".to_owned());
        request.idempotency_key = Some("create-lamp-1".to_owned());

        let first = process_request(
            request.clone(),
            &Resolver(Some(principal())),
            &Policy(Authorization::Allow),
            &Validator(Ok(serde_json::json!({"name":"lamp"}))),
            Arc::clone(&handler),
            &store,
        ).await;
        let replay = process_request(
            request.clone(),
            &Resolver(Some(principal())),
            &Policy(Authorization::Allow),
            &Validator(Ok(serde_json::json!({"name":"lamp"}))),
            Arc::clone(&handler),
            &store,
        ).await;

        assert_eq!(first.status, 201);
        assert_eq!(replay.status, 201);
        assert_eq!(first.body["data"], replay.body["data"]);
        assert_eq!(replay.state.admission_outcome, "replayed");
        assert_eq!(replay.state.execution_outcome, "not_executed");
        assert!(!replay.stage_events.contains(&"handler_execution_if_reservation_owner"));
        assert_eq!(calls.load(Ordering::SeqCst), 1);

        request.body = br#"{"name":"desk"}"#.to_vec();
        let conflict = process_request(
            request,
            &Resolver(Some(principal())),
            &Policy(Authorization::Allow),
            &Validator(Ok(serde_json::json!({"name":"desk"}))),
            Arc::clone(&handler),
            &store,
        ).await;
        assert_eq!(conflict.status, 409);
        assert_eq!(conflict.body["error"]["code"], "IDEMPOTENCY_PAYLOAD_CONFLICT");
        assert_eq!(conflict.state.admission_outcome, "rejected_idempotency_conflict");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        assert_eq!(store.records.lock().unwrap().len(), 3);
    }

    #[tokio::test]
    async fn authz_deny_skips_validation_and_commits_one_final_audit() {
        let store = Store::default();
        let response = process_request(req(br#"{"name":"x"}"#), &Resolver(Some(principal())),
            &Policy(Authorization::Deny), &Validator(Ok(Value::Null)), Arc::new(handler()), &store).await;
        assert_eq!(response.status, 403);
        assert_eq!(response.state.authz_decision, "deny");
        assert_eq!(response.state.validation_result, "skipped");
        assert_eq!(response.state.admission_outcome, "rejected_authz");
        assert!(!response.stage_events.contains(&"validation"));
        assert_eq!(store.records.lock().unwrap().len(), 1);
    }

    #[tokio::test]
    async fn authorization_allow_validation_failure_is_a_valid_rejected_state() {
        let store = Store::default();
        let response = process_request(req(br#"{"name":""}"#), &Resolver(Some(principal())),
            &Policy(Authorization::Allow), &Validator(Err("INVALID_INPUT")), Arc::new(handler()), &store).await;
        assert_eq!(response.status, 400);
        assert_eq!(response.state.authz_decision, "allow");
        assert_eq!(response.state.validation_result, "fail");
        assert_eq!(response.state.admission_outcome, "rejected_validation");
        assert_eq!(response.state.execution_outcome, "not_executed");
    }

    #[tokio::test]
    async fn missing_principal_never_evaluates_authorization_or_validation() {
        let store = Store::default();
        let response = process_request(req(br#"{"name":"x"}"#), &Resolver(None),
            &Policy(Authorization::Allow), &Validator(Ok(Value::Null)), Arc::new(handler()), &store).await;
        assert_eq!(response.status, 401);
        assert_eq!(response.state.authz_decision, "not_evaluated");
        assert_eq!(response.state.validation_result, "skipped");
        assert_eq!(response.state.admission_outcome, "rejected_principal");
    }

    #[tokio::test]
    async fn parse_failure_is_audited_once_without_identity_or_validation() {
        let store = Store::default();
        let response = process_request(req(br#"{"name":"x","name":"y"}"#), &Resolver(Some(principal())),
            &Policy(Authorization::Allow), &Validator(Ok(Value::Null)), Arc::new(handler()), &store).await;
        assert_eq!(response.status, 400);
        assert_eq!(response.state.admission_outcome, "rejected_parse");
        assert_eq!(store.records.lock().unwrap().len(), 1);
        assert_eq!(response.state.validation_result, "skipped");
    }

    #[tokio::test]
    async fn durable_effect_is_submitted_with_the_single_final_audit() {
        let store = Store::default();
        let effect = DurableEffect::JobAdmission {
            tenant_id: "tenant-1".to_owned(),
            operation_id: "rebuild".to_owned(),
            idempotency_key: "key-1".to_owned(),
            payload: serde_json::json!({"item":"all"}),
        };
        let handler = Handler(Ok(HandlerResult {
            data: serde_json::json!({"id":"job-1","state":"queued"}),
            status:202,
            durable_effect:Some(effect.clone()),
        }));
        let response = process_request(req(br#"{"name":"x"}"#), &Resolver(Some(principal())),
            &Policy(Authorization::Allow), &Validator(Ok(serde_json::json!({"name":"x"}))),
            Arc::new(handler), &store).await;
        assert_eq!(response.status, 202);
        assert_eq!(store.records.lock().unwrap().len(), 1);
        assert_eq!(store.effects.lock().unwrap()[0], Some(effect));
        assert_eq!(response.stage_events.last(), Some(&"response"));
    }

    #[tokio::test]
    async fn audit_failure_never_returns_success_or_sets_audit_timestamp() {
        let store = Store { fail:true, ..Store::default() };
        let response = process_request(req(br#"{"name":"x"}"#), &Resolver(Some(principal())),
            &Policy(Authorization::Allow), &Validator(Ok(serde_json::json!({"name":"x"}))),
            Arc::new(handler()), &store).await;
        assert_eq!(response.status, 500);
        assert_eq!(response.body["error"]["code"], "AUDIT_UNAVAILABLE");
        assert_eq!(response.state.audit_written_at, None);
        assert_eq!(response.state.execution_outcome, "failed");
        assert!(!response.stage_events.contains(&"response"));
    }

    #[test]
    fn parser_enforces_size_top_level_object_and_json_key_uniqueness() {
        assert!(parse_bounded_object(&vec![b'a'; MAX_REQUEST_BODY_BYTES + 1]).is_err());
        assert!(parse_bounded_object(br#"[1,2]"#).is_err());
        assert!(parse_bounded_object(br#"{"name":"x","\u006eame":"y"}"#).is_err());
        assert!(parse_bounded_object(br#"{"name":"x","nested":{"id":1,"id":2}}"#).is_err());
        assert!(parse_bounded_object(br#"{"name":"x","ok":true}"#).is_ok());
    }
}
