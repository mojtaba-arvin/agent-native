//! HTTP/1.1 transport and route table for the v0.1 control-plane lifecycle.
//!
//! The router is dependency-injected. It deliberately does not provide an
//! identity provider, authorization policy, business handler, or durable store;
//! those are separate implementation slices.

use std::{collections::BTreeMap, sync::Arc};

use bytes::Bytes;
use http_body_util::{BodyExt, Full};
use hyper::{body::Incoming, header, HeaderMap, Method, Request, Response, StatusCode};
use serde_json::{json, Value};
use uuid::Uuid;

use crate::v01::{
    process_request, Authorizer, DurableStore, PrincipalResolver, RawRequest,
    RequestHandler, RequestValidator,
    Response as LifecycleResponse,
    MAX_REQUEST_BODY_BYTES,
};

#[derive(Clone)]
pub struct V01HttpDependencies {
    pub resolver: Arc<dyn PrincipalResolver>,
    pub authorizer: Arc<dyn Authorizer>,
    pub validator: Arc<dyn RequestValidator>,
    pub handler: Arc<dyn RequestHandler>,
    pub store: Arc<dyn DurableStore>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Route {
    method: &'static str,
    template: &'static str,
    capability: &'static str,
    path_parameters: BTreeMap<String, String>,
    idempotency_operation: Option<&'static str>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum RouteError {
    NotFound,
    MethodNotAllowed,
}

fn path_route(path: &str) -> Option<Route> {
    let mut params = BTreeMap::new();

    // Exact paths are checked before parameterized paths to avoid treating
    // "rebuild" or "by-name" as an item identifier.
    let (method, template, capability, idempotency_operation) = match path {
        "/items" => ("POST", "/items", "items.create", Some("items.create")),
        "/control/validate-plan" => ("POST", "/control/validate-plan", "contracts.plan", None),
        "/items/rebuild" => ("POST", "/items/rebuild", "jobs.submit", Some("jobs.submit")),
        _ => {
            let segments: Vec<&str> = path.split('/').collect();
            match segments.as_slice() {
                ["", "items", "by-name", name] if !name.is_empty() => {
                    params.insert("name".to_owned(), (*name).to_owned());
                    ("GET", "/items/by-name/{name}", "items.read", None)
                }
                ["", "items", id] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("GET", "/items/{id}", "items.read", None)
                }
                ["", "jobs", id] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("GET", "/jobs/{id}", "jobs.read", None)
                }
                ["", "jobs", id, "cancel"] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("POST", "/jobs/{id}/cancel", "jobs.cancel", None)
                }
                _ => return None,
            }
        }
    };

    Some(Route {
        method,
        template,
        capability,
        path_parameters: params,
        idempotency_operation,
    })
}

fn resolve_route(method: &Method, path: &str) -> Result<Route, RouteError> {
    let route = path_route(path).ok_or(RouteError::NotFound)?;
    if method.as_str() != route.method {
        return Err(RouteError::MethodNotAllowed);
    }
    Ok(route)
}

fn early_response(
    status: StatusCode,
    code: &'static str,
    trace_id: Option<&str>,
) -> Response<Full<Bytes>> {
    let request_id = Uuid::new_v4().to_string();
    let body = json!({
        "error": { "code": code },
        "request_id": request_id
    });
    response(status, body, &request_id, trace_id)
}

fn response(
    status: StatusCode,
    body: Value,
    request_id: &str,
    trace_id: Option<&str>,
) -> Response<Full<Bytes>> {
    let encoded = serde_json::to_vec(&body).unwrap_or_else(|_| {
        br#"{"error":{"code":"INTERNAL_ERROR"}}"#.to_vec()
    });
    let mut builder = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json")
        .header(header::CONNECTION, "close")
        .header("x-request-id", request_id);
    if let Some(trace) = trace_id {
        builder = builder.header("x-trace-id", trace);
    }
    builder
        .body(Full::new(Bytes::from(encoded)))
        .expect("static response headers are valid")
}

fn valid_trace_id(headers: &HeaderMap) -> Result<Option<String>, ()> {
    let values = headers.get_all("x-trace-id");
    if values.iter().count() > 1 {
        return Err(());
    }
    let Some(value) = values.iter().next() else {
        return Ok(None);
    };
    let value = value.to_str().map_err(|_| ())?;
    let parsed = Uuid::parse_str(value).map_err(|_| ())?;
    if parsed.is_nil() || parsed.to_string() != value {
        return Err(());
    }
    Ok(Some(value.to_owned()))
}

fn normalized_headers(headers: &HeaderMap) -> Result<BTreeMap<String, String>, ()> {
    let mut output = BTreeMap::new();
    for (name, value) in headers.iter() {
        let key = name.as_str().to_ascii_lowercase();
        if matches!(key.as_str(), "authorization" | "idempotency-key")
            && headers.get_all(name).iter().count() > 1
        {
            return Err(());
        }
        let value = value.to_str().map_err(|_| ())?;
        output.insert(key, value.to_owned());
    }
    Ok(output)
}

fn decimal_content_length(headers: &HeaderMap) -> Result<Option<usize>, ()> {
    let values = headers.get_all(header::CONTENT_LENGTH);
    if values.iter().count() > 1 {
        return Err(());
    }
    let Some(value) = values.iter().next() else {
        return Ok(None);
    };
    let value = value.to_str().map_err(|_| ())?;
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit()) {
        return Err(());
    }
    value.parse::<usize>().map(Some).map_err(|_| ())
}

async fn read_bounded_body(mut body: Incoming) -> Result<Vec<u8>, ()> {
    let mut output = Vec::new();
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| ())?;
        let data = frame.into_data().map_err(|_| ())?;
        if output.len().saturating_add(data.len()) > MAX_REQUEST_BODY_BYTES {
            return Err(());
        }
        output.extend_from_slice(&data);
    }
    Ok(output)
}

fn is_body_method(method: &Method) -> bool {
    matches!(method.as_str(), "POST" | "PUT" | "PATCH")
}

fn transport_body_is_valid(
    method: &Method,
    headers: &HeaderMap,
    content_length: Option<usize>,
    body_length: usize,
) -> bool {
    if headers.contains_key(header::TRANSFER_ENCODING) {
        return false;
    }
    if is_body_method(method) {
        let Some(expected) = content_length else {
            return false;
        };
        if expected != body_length || expected > MAX_REQUEST_BODY_BYTES {
            return false;
        }
        let Some(content_type) = headers.get(header::CONTENT_TYPE) else {
            return false;
        };
        let Ok(content_type) = content_type.to_str() else {
            return false;
        };
        if !content_type
            .split(';')
            .next()
            .is_some_and(|value| value.trim().eq_ignore_ascii_case("application/json"))
        {
            return false;
        }
    } else if content_length.unwrap_or(0) != 0 || body_length != 0 {
        return false;
    }
    true
}

fn lifecycle_response(
    result: LifecycleResponse,
    trace_id: Option<&str>,
) -> Response<Full<Bytes>> {
    let status = StatusCode::from_u16(result.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    let request_id = result.state.request_id;
    let mut body = result.body;
    body["request_id"] = Value::String(request_id.clone());
    response(status, body, &request_id, trace_id)
}

/// Route one HTTP request into the shared v0.1 lifecycle core.
///
/// Transport errors are normalized to stable JSON responses. For a recognized
/// route, malformed transport framing is converted into an invalid bounded body
/// so the lifecycle records the request's final parse rejection before replying.
pub async fn handle(
    request: Request<Incoming>,
    dependencies: Arc<V01HttpDependencies>,
) -> Response<Full<Bytes>> {
    let (parts, incoming) = request.into_parts();
    let trace_result = valid_trace_id(&parts.headers);
    let trace_invalid = trace_result.is_err();
    let trace_id = trace_result.unwrap_or(None);

    let route = match resolve_route(&parts.method, parts.uri.path()) {
        Ok(route) => route,
        Err(RouteError::NotFound) => {
            return early_response(StatusCode::NOT_FOUND, "NOT_FOUND", trace_id.as_deref())
        }
        Err(RouteError::MethodNotAllowed) => {
            return early_response(
                StatusCode::METHOD_NOT_ALLOWED,
                "METHOD_NOT_ALLOWED",
                trace_id.as_deref(),
            )
        }
    };

    let content_length_result = decimal_content_length(&parts.headers);
    let content_length = content_length_result.as_ref().ok().copied().flatten();
    let body_result = if content_length.is_some_and(|length| length > MAX_REQUEST_BODY_BYTES) {
        Err(())
    } else {
        read_bounded_body(incoming).await
    };
    let normalized = normalized_headers(&parts.headers);
    let body_length = body_result.as_ref().map(Vec::len).unwrap_or(0);
    let transport_valid = !trace_invalid
        && content_length_result.is_ok()
        && body_result.is_ok()
        && normalized.is_ok()
        && parts.uri.query().is_none()
        && transport_body_is_valid(
            &parts.method,
            &parts.headers,
            content_length,
            body_length,
        );
    let body = if transport_valid {
        body_result.expect("validated body result")
    } else {
        // The lifecycle core records this as one bounded parse rejection.
        b"{".to_vec()
    };
    let mut headers = normalized.unwrap_or_default();
    // A malformed Authorization scheme/header is a malformed HTTP request
    // (400). A syntactically valid Bearer credential with a missing, invalid,
    // or expired signature reaches the resolver and is unauthenticated (401).
    let malformed_authorization = headers.get("authorization").is_some_and(|value| {
        let Some(token) = value.strip_prefix("Bearer ") else { return true; };
        token.is_empty() || !token.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'|' | b'.' | b'~' | b'-' | b'_' | b',' | b'/')
        })
    });
    if malformed_authorization {
        headers.remove("authorization");
    }
    let body = if malformed_authorization { b"{".to_vec() } else { body };
    let idempotency_key = headers.get("idempotency-key").cloned();
    let raw = RawRequest {
        method: parts.method.to_string(),
        route: route.template.to_owned(),
        capability: route.capability.to_owned(),
        headers,
        path_parameters: route.path_parameters,
        body,
        idempotency_operation: route.idempotency_operation.map(str::to_owned),
        idempotency_key,
    };
    let result = process_request(
        raw,
        dependencies.resolver.as_ref(),
        dependencies.authorizer.as_ref(),
        dependencies.validator.as_ref(),
        Arc::clone(&dependencies.handler),
        dependencies.store.as_ref(),
    ).await;
    lifecycle_response(result, trace_id.as_deref())
}

#[cfg(test)]
mod tests {
    use super::*;
    use async_trait::async_trait;
    use crate::lifecycle_evidence::LifecycleEvidence;
    use serde_json::json;

    #[test]
    fn route_table_matches_all_seven_registered_operations() {
        let cases = [
            ("POST", "/items", "/items", "items.create"),
            ("GET", "/items/550e8400-e29b-41d4-a716-446655440000", "/items/{id}", "items.read"),
            ("GET", "/items/by-name/widget", "/items/by-name/{name}", "items.read"),
            ("POST", "/control/validate-plan", "/control/validate-plan", "contracts.plan"),
            ("POST", "/items/rebuild", "/items/rebuild", "jobs.submit"),
            ("GET", "/jobs/550e8400-e29b-41d4-a716-446655440000", "/jobs/{id}", "jobs.read"),
            ("POST", "/jobs/550e8400-e29b-41d4-a716-446655440000/cancel", "/jobs/{id}/cancel", "jobs.cancel"),
        ];
        for (method, path, template, capability) in cases {
            let route = resolve_route(&Method::from_bytes(method.as_bytes()).unwrap(), path).unwrap();
            assert_eq!(route.template, template);
            assert_eq!(route.capability, capability);
        }
    }

    #[test]
    fn mutation_routes_declare_only_registered_idempotency_operations() {
        let create = resolve_route(&Method::POST, "/items").unwrap();
        assert_eq!(create.idempotency_operation, Some("items.create"));
        let rebuild = resolve_route(&Method::POST, "/items/rebuild").unwrap();
        assert_eq!(rebuild.idempotency_operation, Some("jobs.submit"));
        let cancel = resolve_route(
            &Method::POST,
            "/jobs/550e8400-e29b-41d4-a716-446655440000/cancel",
        ).unwrap();
        assert_eq!(cancel.idempotency_operation, None);
        let plan = resolve_route(&Method::POST, "/control/validate-plan").unwrap();
        assert_eq!(plan.idempotency_operation, None);
    }

    #[test]
    fn route_table_distinguishes_unknown_paths_and_wrong_methods() {
        assert_eq!(
            resolve_route(&Method::GET, "/missing"),
            Err(RouteError::NotFound)
        );
        assert_eq!(
            resolve_route(&Method::GET, "/items"),
            Err(RouteError::MethodNotAllowed)
        );
    }

    #[test]
    fn route_parameters_are_extracted_without_path_ambiguity() {
        let route = resolve_route(&Method::GET, "/items/by-name/a-name").unwrap();
        assert_eq!(route.path_parameters.get("name").map(String::as_str), Some("a-name"));
        let route = resolve_route(&Method::GET, "/items/123").unwrap();
        assert_eq!(route.path_parameters.get("id").map(String::as_str), Some("123"));
    }

    #[test]
    fn content_length_requires_canonical_decimal_and_json_for_body_methods() {
        let mut headers = HeaderMap::new();
        headers.insert(header::CONTENT_LENGTH, "2".parse().unwrap());
        headers.insert(header::CONTENT_TYPE, "application/json".parse().unwrap());
        assert_eq!(decimal_content_length(&headers), Ok(Some(2)));
        assert!(transport_body_is_valid(&Method::POST, &headers, Some(2), 2));
        assert!(!transport_body_is_valid(&Method::POST, &headers, None, 2));
        headers.insert(header::TRANSFER_ENCODING, "chunked".parse().unwrap());
        assert!(!transport_body_is_valid(&Method::POST, &headers, Some(2), 2));
    }

    use std::{
        collections::HashMap,
        convert::Infallible,
        sync::{atomic::{AtomicUsize, Ordering}, Arc, Mutex},
        time::{SystemTime, UNIX_EPOCH},
    };
    use tokio::{io::{AsyncReadExt, AsyncWriteExt}, net::TcpListener};
    use hyper::{server::conn::http1, service::service_fn};
    use hyper_util::rt::TokioIo;
    use crate::v01::{
        Authorization, DurableEffect, FinalAuditRecord, HandlerResult,
        IdempotencyCommit, IdempotencyScope, LifecycleCommit, Principal, ResourceAuthorization,
        RequestValidator, DurableStore,
    };
    use crate::v01_identity::HmacBearerPrincipalResolver;
    use crate::storage::V01PostgresStore;
    use crate::v01_product::{V01CapabilityAuthorizer, V01CommandHandler, V01RequestValidator};

    const TEST_KEY: &[u8] = b"0123456789abcdef0123456789abcdef";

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

    struct TestValidator;
    impl RequestValidator for TestValidator {
        fn validate(&self, _route: &str, _params: &BTreeMap<String, String>, input: &Value) -> Result<Value, &'static str> {
            Ok(input.clone())
        }
    }

    struct TestHandler;
    impl RequestHandler for TestHandler {
        fn execute(&self, _route: &str, _params: &BTreeMap<String, String>, _principal: &Principal, _idempotency_key: Option<&str>, input: Value) -> Result<HandlerResult, &'static str> {
            Ok(HandlerResult { data: input, status: 201, durable_effect: None })
        }
    }

    struct CountingHandler(Arc<AtomicUsize>);
    impl RequestHandler for CountingHandler {
        fn execute(&self, _route: &str, _params: &BTreeMap<String, String>, _principal: &Principal, _idempotency_key: Option<&str>, input: Value) -> Result<HandlerResult, &'static str> {
            self.0.fetch_add(1, Ordering::SeqCst);
            Ok(HandlerResult { data: input, status: 201, durable_effect: None })
        }
    }

    #[derive(Default)]
    struct TestStore {
        records: Mutex<Vec<FinalAuditRecord>>,
        idempotency: Mutex<HashMap<(String, String, String), (String, u16, Value)>>,
    }
    #[async_trait]
    impl DurableStore for TestStore {
        async fn commit_final(&self, record: &FinalAuditRecord, _effect: Option<&DurableEffect>) -> Result<String, ()> {
            self.records.lock().unwrap().push(record.clone());
            Ok("2026-12-01T00:00:00Z".to_owned())
        }

        async fn execute_idempotent(
            &self,
            scope: &IdempotencyScope,
            replay_record: &FinalAuditRecord,
            conflict_record: &FinalAuditRecord,
            execute: Box<dyn FnOnce() -> Result<LifecycleCommit, ()> + Send + 'static>,
        ) -> Result<IdempotencyCommit, ()> {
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
                    return Ok(IdempotencyCommit::Replayed {
                        status: *status,
                        body: body.clone(),
                        state: record.state,
                        committed_at: "2026-12-01T00:00:00Z".to_owned(),
                    });
                }
                let record = conflict_record.clone();
                self.records.lock().unwrap().push(record.clone());
                return Ok(IdempotencyCommit::Conflict {
                    state: record.state,
                    committed_at: "2026-12-01T00:00:00Z".to_owned(),
                });
            }
            let committed = execute()?;
            self.records.lock().unwrap().push(committed.record.clone());
            entries.insert(
                key,
                (scope.request_hash.clone(), committed.status, committed.body.clone()),
            );
            Ok(IdempotencyCommit::Executed {
                status: committed.status,
                body: committed.body,
                state: committed.record.state,
                committed_at: "2026-12-01T00:00:00Z".to_owned(),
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

    fn signed_test_bearer(expiry: i64, capability: &str) -> String {
        signed_test_bearer_for(expiry, capability, "principal-a", "tenant-a", "/items")
    }

    fn signed_test_bearer_for(
        expiry: i64,
        capability: &str,
        principal_id: &str,
        tenant_id: &str,
        resource_prefix: &str,
    ) -> String {
        #[repr(C)]
        struct EvpMd { _private: [u8; 0] }
        #[link(name = "crypto")]
        extern "C" {
            fn EVP_sha256() -> *const EvpMd;
            fn HMAC(evp_md: *const EvpMd, key: *const u8, key_len: i32,
                data: *const u8, data_len: usize, output: *mut u8,
                output_len: *mut u32) -> *mut u8;
        }
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let payload = format!(
            "AN-CAP-V1|agent-native|agent-native-api|{}|{}|{}|{}|{}~{}~-~0",
            now - 1, expiry, principal_id, tenant_id, capability, resource_prefix
        );
        let mut digest = [0u8; 32];
        let mut length = 0u32;
        let result = unsafe { HMAC(EVP_sha256(), TEST_KEY.as_ptr(), TEST_KEY.len() as i32,
            payload.as_ptr(), payload.len(), digest.as_mut_ptr(), &mut length) };
        assert!(!result.is_null());
        assert_eq!(length, 32);
        let signature = digest.iter().map(|byte| format!("{byte:02x}")).collect::<String>();
        format!("Bearer {payload}.{signature}")
    }

    async fn request_status_to(
        dependencies: Arc<V01HttpDependencies>,
        method: &str,
        path: &str,
        authorization: Option<&str>,
        idempotency_key: Option<&str>,
        body: &str,
    ) -> (u16, String) {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server_dependencies = Arc::clone(&dependencies);
        let server = tokio::spawn(async move {
            let (stream, _) = listener.accept().await.unwrap();
            let service = service_fn(move |request| {
                let dependencies = Arc::clone(&server_dependencies);
                async move { Ok::<_, Infallible>(handle(request, dependencies).await) }
            });
            http1::Builder::new().serve_connection(TokioIo::new(stream), service).await.unwrap();
        });
        let mut stream = tokio::net::TcpStream::connect(address).await.unwrap();
        let auth = authorization.map(|value| format!("Authorization: {value}\r\n")).unwrap_or_default();
        let idempotency = idempotency_key.map(|value| format!("Idempotency-Key: {value}\r\n")).unwrap_or_default();
        let body_headers = if method == "GET" || method == "HEAD" {
            String::new()
        } else {
            format!("Content-Type: application/json\r\nContent-Length: {}\r\n", body.len())
        };
        let request = format!(
            "{method} {path} HTTP/1.1\r\nHost: localhost\r\n{auth}{idempotency}{body_headers}Connection: close\r\n\r\n{}",
            body,
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        let mut response = Vec::new();
        stream.read_to_end(&mut response).await.unwrap();
        server.await.unwrap();
        let response = String::from_utf8_lossy(&response).to_string();
        let status = response.lines().next().unwrap().split_whitespace().nth(1).unwrap().parse().unwrap();
        (status, response)
    }

    async fn request_status_with(
        dependencies: Arc<V01HttpDependencies>,
        authorization: Option<&str>,
        idempotency_key: Option<&str>,
        body: &str,
    ) -> (u16, String) {
        request_status_to(dependencies, "POST", "/items", authorization, idempotency_key, body).await
    }

    async fn request_status(authorization: Option<&str>) -> (u16, String) {
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(TestAuthorizer),
            validator: Arc::new(TestValidator),
            handler: Arc::new(TestHandler),
            store: Arc::new(TestStore::default()),
        });
        request_status_with(dependencies, authorization, None, "{}").await
    }

    #[tokio::test]
    async fn http_same_key_replay_skips_handler_and_digest_conflict_returns_409() {
        let calls = Arc::new(AtomicUsize::new(0));
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(TestAuthorizer),
            validator: Arc::new(TestValidator),
            handler: Arc::new(CountingHandler(Arc::clone(&calls))),
            store: Arc::new(TestStore::default()),
        });
        let expiry = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let token = signed_test_bearer(expiry, "items.create");

        let (first_status, first_raw) = request_status_with(
            Arc::clone(&dependencies),
            Some(&token),
            Some("http-create-1"),
            r#"{"name":"lamp"}"#,
        ).await;
        let (replay_status, replay_raw) = request_status_with(
            Arc::clone(&dependencies),
            Some(&token),
            Some("http-create-1"),
            r#"{"name":"lamp"}"#,
        ).await;
        assert_eq!(first_status, 201, "{first_raw}");
        assert_eq!(replay_status, 201, "{replay_raw}");
        let first_body: Value = serde_json::from_str(first_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        let replay_body: Value = serde_json::from_str(replay_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(first_body["data"], replay_body["data"]);
        assert_eq!(calls.load(Ordering::SeqCst), 1);

        let (conflict_status, conflict_raw) = request_status_with(
            dependencies,
            Some(&token),
            Some("http-create-1"),
            r#"{"name":"desk"}"#,
        ).await;
        assert_eq!(conflict_status, 409, "{conflict_raw}");
        let conflict_body: Value = serde_json::from_str(conflict_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(conflict_body["error"]["code"], "CONFLICT");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn http_postgres_same_key_replay_returns_original_job_without_reexecution() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").unwrap();
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_http_replay", 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let token = signed_test_bearer_for(
            expiry,
            "jobs.submit",
            "principal-a",
            "tenant-a",
            "/items/rebuild",
        );
        let first = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            "/items/rebuild",
            Some(&token),
            Some("http-pg-replay-1"),
            "{}",
        ).await;
        let replay = request_status_to(
            dependencies,
            "POST",
            "/items/rebuild",
            Some(&token),
            Some("http-pg-replay-1"),
            "{}",
        ).await;
        assert_eq!(first.0, 202, "{}", first.1);
        assert_eq!(replay.0, 202, "{}", replay.1);
        let first_body: Value = serde_json::from_str(first.1.split("\r\n\r\n").last().unwrap()).unwrap();
        let replay_body: Value = serde_json::from_str(replay.1.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(first_body["data"]["id"], replay_body["data"]["id"]);
        assert_eq!(first_body["data"]["state"], "queued");
        let counts = store.counts().await.unwrap();
        assert_eq!((counts.jobs, counts.outbox, counts.idempotency_records), (1, 1, 1));
        assert_eq!((counts.idempotency_reservations, counts.idempotency_results), (1, 1));
        assert_eq!(counts.audit, 2);
    }

    #[tokio::test]
    async fn http_postgres_rolls_back_job_outbox_reservation_result_and_audit_together() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").unwrap();
        let store = Arc::new(
            V01PostgresStore::connect_with_fault_hook(
                &dsn,
                "e002_v01_http_rollback",
                |stage| stage == "after_v01_audit",
            )
            .await
            .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let token = signed_test_bearer_for(
            expiry,
            "items.create",
            "principal-a",
            "tenant-a",
            "/items",
        );
        let (status, response) = request_status_to(
            dependencies,
            "POST",
            "/items",
            Some(&token),
            Some("http-pg-rollback-1"),
            r#"{"name":"lamp"}"#,
        ).await;
        assert_eq!(status, 500, "{response}");
        assert_eq!(store.counts().await.unwrap(), crate::storage::V01StorageCounts::default());
    }

    #[tokio::test]
    async fn http_cancel_command_is_consumed_and_transitions_queued_job() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").unwrap();
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_http_cancel_consumer", 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let create_token = signed_test_bearer_for(
            expiry, "jobs.submit", "principal-a", "tenant-a", "/items/rebuild",
        );
        let created = request_status_to(
            Arc::clone(&dependencies), "POST", "/items/rebuild", Some(&create_token),
            Some("cancel-target-create-1"), "{}",
        ).await;
        assert_eq!(created.0, 202, "{}", created.1);
        let created_body: Value =
            serde_json::from_str(created.1.split("\r\n\r\n").last().unwrap()).unwrap();
        let job_id = created_body["data"]
            .get("id")
            .or_else(|| created_body["data"].get("job_id"))
            .and_then(Value::as_str)
            .unwrap()
            .to_owned();

        let cancel_token = signed_test_bearer_for(
            expiry, "jobs.cancel", "principal-a", "tenant-a", "/jobs",
        );
        let cancelled = request_status_to(
            Arc::clone(&dependencies), "POST", &format!("/jobs/{job_id}/cancel"),
            Some(&cancel_token), None, "{}",
        ).await;
        assert_eq!(cancelled.0, 200, "{}", cancelled.1);
        let cancelled_body: Value =
            serde_json::from_str(cancelled.1.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(cancelled_body["data"]["id"], job_id);
        assert_eq!(cancelled_body["data"]["state"], "cancelled");

        let now_millis = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_millis() as i64
            + 1;
        let outcomes = store
            .consume_cancellation_commands("http-cancel-worker", 10, 30_000, now_millis)
            .await
            .unwrap();
        assert_eq!(outcomes.len(), 1);
        assert_eq!(outcomes[0]["target_job_id"], job_id);
        assert_eq!(outcomes[0]["target_state"], "cancelled");
        assert_eq!(
            store.job_state_for_testing("tenant-a", &job_id).await.unwrap(),
            Some("cancelled".to_owned())
        );
        let before_duplicate = store.counts().await.unwrap().outbox;
        let duplicate = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            &format!("/jobs/{job_id}/cancel"),
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(duplicate.0, 200, "{}", duplicate.1);
        let duplicate_body: Value =
            serde_json::from_str(duplicate.1.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(duplicate_body["data"]["state"], "cancelled");
        assert_eq!(store.counts().await.unwrap().outbox, before_duplicate);
        let counts = store.counts().await.unwrap();
        assert_eq!(counts.jobs, 2);
        assert_eq!(counts.outbox, 2);
        assert_eq!(counts.audit, 4);
        assert_eq!(counts.consumed_events, 1);
        assert_eq!(counts.consumer_effects, 1);
    }


    #[tokio::test]
    async fn http_cancel_returns_running_requested_terminal_and_missing_work_tickets() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").expect("PostgreSQL DSN");
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_http_cancel_states", 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let postgres_version = store.server_version_for_testing().await.unwrap();
        let mut evidence = LifecycleEvidence::new(
            "http_cancel_returns_running_requested_terminal_and_missing_work_tickets",
            "e002_v01_http_cancel_states",
            postgres_version,
        );
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64
            + 60;
        let submit_token = signed_test_bearer_for(
            expiry, "jobs.submit", "principal-a", "tenant-a", "/items/rebuild",
        );
        let cancel_token = signed_test_bearer_for(
            expiry, "jobs.cancel", "principal-a", "tenant-a", "/jobs",
        );

        async fn create_job(
            dependencies: Arc<V01HttpDependencies>,
            token: &str,
            key: &str,
        ) -> String {
            let (status, raw) = request_status_to(
                dependencies,
                "POST",
                "/items/rebuild",
                Some(token),
                Some(key),
                "{}",
            )
            .await;
            assert_eq!(status, 202, "{raw}");
            let body: Value =
                serde_json::from_str(raw.split("\r\n\r\n").last().unwrap()).unwrap();
            body["data"]
                .get("id")
                .or_else(|| body["data"].get("job_id"))
                .and_then(Value::as_str)
                .unwrap()
                .to_owned()
        }

        let running_job = create_job(
            Arc::clone(&dependencies),
            &submit_token,
            "cancel-running-create",
        )
        .await;
        store
            .set_job_state_for_testing("tenant-a", &running_job, "running")
            .await
            .unwrap();
        let running_path = format!("/jobs/{running_job}/cancel");
        let (running_status, running_raw) = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            &running_path,
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(running_status, 200, "{running_raw}");
        let running_body: Value = serde_json::from_str(
            running_raw.split("\r\n\r\n").last().unwrap(),
        )
        .unwrap();
        assert_eq!(running_body["data"]["id"], running_job);
        assert_eq!(running_body["data"]["state"], "cancellation_requested");
        assert_eq!(
            store.job_state_for_testing("tenant-a", &running_job).await.unwrap(),
            Some("cancellation_requested".to_owned())
        );
        let now_millis = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_millis() as i64
            + 1;
        let stop_commands = store
            .claim_worker_stop_commands("tenant-a", "worker-a", 10, 30_000, now_millis)
            .await
            .unwrap();
        assert_eq!(stop_commands.len(), 1);
        assert_eq!(stop_commands[0].operation_id, "jobs.stop");
        assert_eq!(stop_commands[0].payload["payload"]["job_id"], running_job);
        assert_eq!(stop_commands[0].payload["payload"]["cancellation_generation"], 1);
        assert_eq!(stop_commands[0].payload["payload"]["execution_generation"], 1);
        assert_eq!(
            store.job_state_for_testing("tenant-a", &running_job).await.unwrap(),
            Some("cancellation_requested".to_owned())
        );
        let outbox_after_first_cancel = store.counts().await.unwrap().outbox;
        let (repeat_status, repeat_raw) = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            &running_path,
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(repeat_status, 200, "{repeat_raw}");
        let repeat_body: Value =
            serde_json::from_str(repeat_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(repeat_body["data"]["cancellation_generation"], 1);
        assert_eq!(repeat_body["data"]["state"], "cancellation_requested");
        assert_eq!(store.counts().await.unwrap().outbox, outbox_after_first_cancel);
        evidence.record(
            "running_cancel_generation_and_replay",
            json!({
                "job_id": running_job,
                "generation": repeat_body["data"]["cancellation_generation"],
                "state": repeat_body["data"]["state"],
                "stop_command_count": stop_commands.len(),
                "outbox_count_after_replay": outbox_after_first_cancel,
            }),
        );

        let requested_job = create_job(
            Arc::clone(&dependencies),
            &submit_token,
            "cancel-requested-create",
        )
        .await;
        store
            .set_job_state_for_testing("tenant-a", &requested_job, "cancellation_requested")
            .await
            .unwrap();
        let before_requested = store.counts().await.unwrap().outbox;
        let requested_path = format!("/jobs/{requested_job}/cancel");
        let (requested_status, requested_raw) = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            &requested_path,
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(requested_status, 200, "{requested_raw}");
        let requested_body: Value = serde_json::from_str(
            requested_raw.split("\r\n\r\n").last().unwrap(),
        )
        .unwrap();
        assert_eq!(requested_body["data"]["state"], "cancellation_requested");
        assert_eq!(store.counts().await.unwrap().outbox, before_requested);

        let terminal_job = create_job(
            Arc::clone(&dependencies),
            &submit_token,
            "cancel-terminal-create",
        )
        .await;
        store
            .set_job_state_for_testing("tenant-a", &terminal_job, "completed")
            .await
            .unwrap();
        let before_terminal = store.counts().await.unwrap().outbox;
        let terminal_path = format!("/jobs/{terminal_job}/cancel");
        let (terminal_status, terminal_raw) = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            &terminal_path,
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(terminal_status, 200, "{terminal_raw}");
        let terminal_body: Value = serde_json::from_str(
            terminal_raw.split("\r\n\r\n").last().unwrap(),
        )
        .unwrap();
        assert_eq!(terminal_body["data"]["state"], "completed");
        assert_eq!(store.counts().await.unwrap().outbox, before_terminal);

        let missing_path = "/jobs/550e8400-e29b-41d4-a716-446655440099/cancel";
        let (missing_status, missing_raw) = request_status_to(
            dependencies,
            "POST",
            missing_path,
            Some(&cancel_token),
            None,
            "{}",
        )
        .await;
        assert_eq!(missing_status, 404, "{missing_raw}");
        evidence.record(
            "terminal_and_missing_cancel_outcomes",
            json!({"terminal_status": terminal_status, "missing_status": missing_status}),
        );
        evidence.flush().unwrap();
    }


    #[tokio::test]
    async fn http_cancel_rolls_back_target_command_outbox_and_audit_at_fault_points() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").expect("PostgreSQL DSN");
        for (index, fault_point) in [
            "after_cancellation_target_update",
            "after_cancellation_command_job",
            "after_cancellation_outbox",
            "after_cancellation_audit",
        ]
        .iter()
        .enumerate()
        {
            let schema = format!("e002_v01_http_cancel_fault_{index}");
            let target = (*fault_point).to_owned();
            let store = Arc::new(
                V01PostgresStore::connect_with_fault_hook(&dsn, &schema, move |stage| {
                    stage == target.as_str()
                })
                .await
                .unwrap(),
            );
            store.reset_for_testing().await.unwrap();
            let dependencies = Arc::new(V01HttpDependencies {
                resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
                authorizer: Arc::new(V01CapabilityAuthorizer),
                validator: Arc::new(V01RequestValidator),
                handler: Arc::new(V01CommandHandler),
                store: store.clone(),
            });
            let expiry = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_secs() as i64
                + 60;
            let submit_token = signed_test_bearer_for(
                expiry, "jobs.submit", "principal-a", "tenant-a", "/items/rebuild",
            );
            let cancel_token = signed_test_bearer_for(
                expiry, "jobs.cancel", "principal-a", "tenant-a", "/jobs",
            );
            let (create_status, create_raw) = request_status_to(
                Arc::clone(&dependencies),
                "POST",
                "/items/rebuild",
                Some(&submit_token),
                Some("cancel-fault-create"),
                "{}",
            )
            .await;
            assert_eq!(create_status, 202, "{create_raw}");
            let create_body: Value =
                serde_json::from_str(create_raw.split("\r\n\r\n").last().unwrap())
                    .unwrap();
            let job_id = create_body["data"]
                .get("id")
                .or_else(|| create_body["data"].get("job_id"))
                .and_then(Value::as_str)
                .unwrap()
                .to_owned();

            let cancel_path = format!("/jobs/{job_id}/cancel");
            let (cancel_status, cancel_raw) = request_status_to(
                dependencies,
                "POST",
                &cancel_path,
                Some(&cancel_token),
                None,
                "{}",
            )
            .await;
            assert_eq!(cancel_status, 500, "{fault_point}: {cancel_raw}");
            let cancel_body: Value =
                serde_json::from_str(cancel_raw.split("\r\n\r\n").last().unwrap())
                    .unwrap();
            assert_eq!(cancel_body["error"]["code"], "AUDIT_UNAVAILABLE");
            assert_eq!(
                store.job_state_for_testing("tenant-a", &job_id).await.unwrap(),
                Some("queued".to_owned()),
                "fault point {fault_point} must roll back target state"
            );
            let counts = store.counts().await.unwrap();
            assert_eq!((counts.jobs, counts.outbox, counts.audit), (1, 1, 1));
            assert_eq!(
                (
                    counts.idempotency_records,
                    counts.idempotency_reservations,
                    counts.idempotency_results,
                ),
                (1, 1, 1)
            );
        }
    }

    #[tokio::test]
    async fn http_tenant_mismatch_returns_403_before_cancel_handler() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").unwrap();
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_http_tenant_guard", 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let tenant_b_token = signed_test_bearer_for(
            expiry,
            "jobs.submit",
            "principal-b",
            "tenant-b",
            "/items/rebuild",
        );
        let (create_status, create_raw) = request_status_to(
            Arc::clone(&dependencies),
            "POST",
            "/items/rebuild",
            Some(&tenant_b_token),
            Some("tenant-b-create-1"),
            "{}",
        ).await;
        assert_eq!(create_status, 202, "{create_raw}");
        let create_body: Value = serde_json::from_str(create_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        let job_id = create_body["data"]
            .get("id")
            .or_else(|| create_body["data"].get("job_id"))
            .and_then(Value::as_str)
            .unwrap();

        let tenant_a_token = signed_test_bearer_for(
            expiry,
            "jobs.cancel",
            "principal-a",
            "tenant-a",
            "/jobs",
        );
        let path = format!("/jobs/{job_id}/cancel");
        let (cancel_status, cancel_raw) = request_status_to(
            dependencies,
            "POST",
            &path,
            Some(&tenant_a_token),
            None,
            "{}",
        ).await;
        assert_eq!(cancel_status, 403, "{cancel_raw}");
        let cancel_body: Value = serde_json::from_str(cancel_raw.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(cancel_body["error"]["code"], "TENANT_MISMATCH");

        let counts = store.counts().await.unwrap();
        assert_eq!((counts.jobs, counts.outbox, counts.idempotency_records), (1, 1, 1));
        assert_eq!((counts.idempotency_reservations, counts.idempotency_results), (1, 1));
        assert_eq!(counts.audit, 2);
    }

    #[tokio::test]
    async fn malformed_authorization_header_returns_http_400() {
        let (status, _) = request_status(Some("Basic abc")).await;
        assert_eq!(status, 400);
        let (status, _) = request_status(Some("Bearer ???")).await;
        assert_eq!(status, 400);
    }

    #[tokio::test]
    async fn unsigned_tampered_and_expired_bearer_tokens_return_http_401() {
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let unsigned = format!("Bearer AN-CAP-V1|agent-native|agent-native-api|{}|{}|principal-a|tenant-a|items.create~/items~-~0", now - 1, now + 60);
        let (status, _) = request_status(Some(&unsigned)).await;
        assert_eq!(status, 401);

        let mut tampered = signed_test_bearer(now + 60, "items.create");
        tampered.push('0');
        let (status, _) = request_status(Some(&tampered)).await;
        assert_eq!(status, 401);

        let expired = signed_test_bearer(now - 1, "items.create");
        let (status, _) = request_status(Some(&expired)).await;
        assert_eq!(status, 401);
    }

    #[tokio::test]
    async fn valid_bearer_without_required_capability_returns_http_403() {
        let token = signed_test_bearer(
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60,
            "items.read",
        );
        let (status, _) = request_status(Some(&token)).await;
        assert_eq!(status, 403);
    }

    #[test]
    fn trace_id_must_be_canonical_nonzero_uuid() {
        let mut headers = HeaderMap::new();
        headers.insert("x-trace-id", "550e8400-e29b-41d4-a716-446655440000".parse().unwrap());
        assert!(valid_trace_id(&headers).unwrap().is_some());
        headers.insert("x-trace-id", "00000000-0000-0000-0000-000000000000".parse().unwrap());
        assert!(valid_trace_id(&headers).is_err());
    }

    #[tokio::test]
    async fn http_plan_operation_returns_registered_shape_and_only_final_audit() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").expect("PostgreSQL DSN");
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, "e002_v01_http_plan_contract", 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64
            + 60;
        let token = signed_test_bearer_for(
            expiry, "contracts.plan", "principal-a", "tenant-a", "/control",
        );
        let (status, raw) = request_status_to(
            dependencies,
            "POST",
            "/control/validate-plan",
            Some(&token),
            None,
            r#"{"operation_name":"items.create","base_revision":"v0.1"}"#,
        )
        .await;
        assert_eq!(status, 200, "{raw}");
        let body: Value = serde_json::from_str(raw.split("\r\n\r\n").last().unwrap()).unwrap();
        assert_eq!(body["data"], json!({
            "valid": true,
            "will_mutate": false,
            "will_deploy": false,
            "operation": "items.create",
            "revision": "v0.1",
        }));
        let counts = store.counts().await.unwrap();
        assert_eq!(counts.items, 0);
        assert_eq!(counts.jobs, 0);
        assert_eq!(counts.outbox, 0);
        assert_eq!(counts.idempotency_records, 0);
        assert_eq!(counts.idempotency_reservations, 0);
        assert_eq!(counts.idempotency_results, 0);
        assert_eq!(counts.audit, 1);
    }


    async fn assert_read_request(
        store: &V01PostgresStore,
        dependencies: Arc<V01HttpDependencies>,
        method: &str,
        path: &str,
        token: &str,
        expected_status: u16,
        expected_data: Option<Value>,
        handler_calls: &AtomicUsize,
        evidence: &mut LifecycleEvidence,
        stage: &str,
    ) -> Value {
        let before = store.counts().await.unwrap();
        let (status, response) = request_status_to(
            dependencies,
            method,
            path,
            Some(token),
            None,
            "",
        )
        .await;
        let after = store.counts().await.unwrap();
        assert_eq!(status, expected_status, "{method} {path}: {response}");
        let body: Value =
            serde_json::from_str(response.split("\r\n\r\n").last().unwrap()).unwrap();
        if expected_status < 400 {
            if let Some(expected) = expected_data {
                assert_eq!(body["data"], expected, "{method} {path}: {response}");
            } else {
                assert!(body.get("data").is_some(), "{method} {path}: {response}");
            }
        } else {
            assert!(body.get("data").is_none(), "{method} {path} leaked response data: {response}");
        }

        assert_eq!(after.items, before.items, "{method} {path} mutated items");
        assert_eq!(after.jobs, before.jobs, "{method} {path} mutated jobs");
        assert_eq!(
            after.cancellation_generation_total,
            before.cancellation_generation_total,
            "{method} {path} mutated cancellation generations"
        );
        assert_eq!(after.outbox, before.outbox, "{method} {path} mutated outbox");
        assert_eq!(
            after.idempotency_records,
            before.idempotency_records,
            "{method} {path} mutated idempotency records"
        );
        assert_eq!(
            after.idempotency_reservations,
            before.idempotency_reservations,
            "{method} {path} mutated idempotency reservations"
        );
        assert_eq!(
            after.idempotency_results,
            before.idempotency_results,
            "{method} {path} mutated idempotency results"
        );
        assert_eq!(
            after.consumed_events,
            before.consumed_events,
            "{method} {path} mutated consumed events"
        );
        assert_eq!(
            after.consumer_effects,
            before.consumer_effects,
            "{method} {path} mutated consumer effects"
        );
        assert_eq!(
            after.worker_stop_acks,
            before.worker_stop_acks,
            "{method} {path} mutated worker stop acknowledgements"
        );
        assert_eq!(
            after.audit,
            before.audit + 1,
            "{method} {path} must commit exactly one final audit row"
        );
        assert_eq!(
            handler_calls.load(Ordering::SeqCst),
            0,
            "{method} {path} executed the mutation handler"
        );

        evidence.record(
            stage,
            json!({
                "method": method,
                "path": path,
                "status": status,
                "response_data": body.get("data"),
                "error": body.get("error"),
                "audit_delta": after.audit - before.audit,
                "counts_before": {
                    "items": before.items,
                    "jobs": before.jobs,
                    "cancellation_generation_total": before.cancellation_generation_total,
                    "outbox": before.outbox,
                    "idempotency_records": before.idempotency_records,
                    "idempotency_reservations": before.idempotency_reservations,
                    "idempotency_results": before.idempotency_results,
                    "worker_stop_acks": before.worker_stop_acks,
                },
                "counts_after": {
                    "items": after.items,
                    "jobs": after.jobs,
                    "cancellation_generation_total": after.cancellation_generation_total,
                    "outbox": after.outbox,
                    "idempotency_records": after.idempotency_records,
                    "idempotency_reservations": after.idempotency_reservations,
                    "idempotency_results": after.idempotency_results,
                    "worker_stop_acks": after.worker_stop_acks,
                },
                "mutation_handler_calls": handler_calls.load(Ordering::SeqCst),
            }),
        );
        body
    }

    #[tokio::test]
    async fn http_postgres_reads_are_tenant_scoped_audited_and_read_only() {
        let dsn = std::env::var("AGENT_NATIVE_E002_POSTGRES_DSN").unwrap();
        let schema = "e002_v01_http_reads";
        let store = Arc::new(
            V01PostgresStore::connect_with_schema(&dsn, schema, 4)
                .await
                .unwrap(),
        );
        store.reset_for_testing().await.unwrap();
        let postgres_version = store.server_version_for_testing().await.unwrap();
        let mut evidence = LifecycleEvidence::new(
            "http_postgres_reads_are_tenant_scoped_audited_and_read_only",
            schema,
            postgres_version,
        );
        let setup_dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(V01CommandHandler),
            store: store.clone(),
        });
        let expiry =
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64 + 60;
        let item_create_token = signed_test_bearer_for(
            expiry,
            "items.create",
            "principal-a",
            "tenant-a",
            "/items",
        );
        let item_created = request_status_to(
            Arc::clone(&setup_dependencies),
            "POST",
            "/items",
            Some(&item_create_token),
            Some("http-pg-read-item-create"),
            r#"{"name":"widget"}"#,
        )
        .await;
        assert_eq!(item_created.0, 201, "{}", item_created.1);
        evidence.record(
            "fixture_item_created",
            json!({"status": item_created.0, "name": "widget"}),
        );

        let job_submit_token = signed_test_bearer_for(
            expiry,
            "jobs.submit",
            "principal-a",
            "tenant-a",
            "/items/rebuild",
        );
        let job_created = request_status_to(
            setup_dependencies,
            "POST",
            "/items/rebuild",
            Some(&job_submit_token),
            Some("http-pg-read-job-submit"),
            "{}",
        )
        .await;
        assert_eq!(job_created.0, 202, "{}", job_created.1);
        let job_body: Value =
            serde_json::from_str(job_created.1.split("\r\n\r\n").last().unwrap()).unwrap();
        let job_id = job_body["data"]["id"].as_str().unwrap().to_owned();
        evidence.record(
            "fixture_job_created",
            json!({"status": job_created.0, "job_id": job_id}),
        );
        let setup_counts = store.counts().await.unwrap();

        let handler_calls = Arc::new(AtomicUsize::new(0));
        let read_dependencies = Arc::new(V01HttpDependencies {
            resolver: Arc::new(HmacBearerPrincipalResolver::new(TEST_KEY.to_vec()).unwrap()),
            authorizer: Arc::new(V01CapabilityAuthorizer),
            validator: Arc::new(V01RequestValidator),
            handler: Arc::new(CountingHandler(Arc::clone(&handler_calls))),
            store: store.clone(),
        });
        let item_read_token = signed_test_bearer_for(
            expiry,
            "items.read",
            "principal-a",
            "tenant-a",
            "/items",
        );
        let job_read_token = signed_test_bearer_for(
            expiry,
            "jobs.read",
            "principal-a",
            "tenant-a",
            "/jobs",
        );
        let tenant_b_item_read_token = signed_test_bearer_for(
            expiry,
            "items.read",
            "principal-b",
            "tenant-b",
            "/items",
        );
        let tenant_b_job_read_token = signed_test_bearer_for(
            expiry,
            "jobs.read",
            "principal-b",
            "tenant-b",
            "/jobs",
        );

        let by_name = assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/items/by-name/widget",
            &item_read_token,
            200,
            None,
            &handler_calls,
            &mut evidence,
            "item_read_by_name",
        )
        .await;
        assert_eq!(by_name["data"]["name"], "widget");
        let item_id = by_name["data"]["id"].as_str().unwrap().to_owned();

        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            &format!("/items/{item_id}"),
            &item_read_token,
            200,
            Some(json!({"id": item_id, "name": "widget"})),
            &handler_calls,
            &mut evidence,
            "item_read_by_id",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            &format!("/jobs/{job_id}"),
            &job_read_token,
            200,
            Some(json!({"id": job_id, "state": "queued"})),
            &handler_calls,
            &mut evidence,
            "job_read_by_id",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            &format!("/items/{item_id}"),
            &tenant_b_item_read_token,
            403,
            None,
            &handler_calls,
            &mut evidence,
            "item_cross_tenant_denied",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/items/by-name/widget",
            &tenant_b_item_read_token,
            403,
            None,
            &handler_calls,
            &mut evidence,
            "item_name_cross_tenant_denied",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/items/00000000-0000-4000-8000-000000000001",
            &item_read_token,
            404,
            None,
            &handler_calls,
            &mut evidence,
            "item_missing",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/items/by-name/missing-widget",
            &item_read_token,
            404,
            None,
            &handler_calls,
            &mut evidence,
            "item_name_missing",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/items/not-a-uuid",
            &item_read_token,
            404,
            None,
            &handler_calls,
            &mut evidence,
            "item_malformed_id",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            &format!("/jobs/{job_id}"),
            &tenant_b_job_read_token,
            403,
            None,
            &handler_calls,
            &mut evidence,
            "job_cross_tenant_denied",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/jobs/00000000-0000-4000-8000-000000000002",
            &job_read_token,
            404,
            None,
            &handler_calls,
            &mut evidence,
            "job_missing",
        )
        .await;
        assert_read_request(
            &store,
            Arc::clone(&read_dependencies),
            "GET",
            "/jobs/not-a-uuid",
            &job_read_token,
            404,
            None,
            &handler_calls,
            &mut evidence,
            "job_malformed_id",
        )
        .await;

        assert_eq!(handler_calls.load(Ordering::SeqCst), 0);
        let final_counts = store.counts().await.unwrap();
        assert_eq!(final_counts.items, setup_counts.items);
        assert_eq!(final_counts.jobs, setup_counts.jobs);
        assert_eq!(final_counts.cancellation_generation_total, setup_counts.cancellation_generation_total);
        assert_eq!(final_counts.outbox, setup_counts.outbox);
        assert_eq!(final_counts.idempotency_records, setup_counts.idempotency_records);
        assert_eq!(final_counts.idempotency_reservations, setup_counts.idempotency_reservations);
        assert_eq!(final_counts.idempotency_results, setup_counts.idempotency_results);
        assert_eq!(final_counts.audit, setup_counts.audit + 11);
        evidence.record(
            "read_matrix_complete",
            json!({
                "requests": 11,
                "mutation_handler_calls": handler_calls.load(Ordering::SeqCst),
                "setup_counts": {
                    "items": setup_counts.items,
                    "jobs": setup_counts.jobs,
                    "cancellation_generation_total": setup_counts.cancellation_generation_total,
                    "outbox": setup_counts.outbox,
                    "idempotency_records": setup_counts.idempotency_records,
                    "idempotency_reservations": setup_counts.idempotency_reservations,
                    "idempotency_results": setup_counts.idempotency_results,
                    "audit": setup_counts.audit,
                },
                "final_counts": {
                    "items": final_counts.items,
                    "jobs": final_counts.jobs,
                    "cancellation_generation_total": final_counts.cancellation_generation_total,
                    "outbox": final_counts.outbox,
                    "idempotency_records": final_counts.idempotency_records,
                    "idempotency_results": final_counts.idempotency_results,
                    "audit": final_counts.audit,
                }
            }),
        );
        evidence.flush().unwrap();
    }

}
