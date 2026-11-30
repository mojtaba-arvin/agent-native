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
    RequestHandler, RequestValidator, Response as LifecycleResponse,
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
    let (method, template, capability) = match path {
        "/items" => ("POST", "/items", "items.create"),
        "/control/validate-plan" => ("POST", "/control/validate-plan", "contracts.plan"),
        "/items/rebuild" => ("POST", "/items/rebuild", "jobs.submit"),
        _ => {
            let segments: Vec<&str> = path.split('/').collect();
            match segments.as_slice() {
                ["", "items", "by-name", name] if !name.is_empty() => {
                    params.insert("name".to_owned(), (*name).to_owned());
                    ("GET", "/items/by-name/{name}", "items.read")
                }
                ["", "items", id] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("GET", "/items/{id}", "items.read")
                }
                ["", "jobs", id] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("GET", "/jobs/{id}", "jobs.read")
                }
                ["", "jobs", id, "cancel"] if !id.is_empty() => {
                    params.insert("id".to_owned(), (*id).to_owned());
                    ("POST", "/jobs/{id}/cancel", "jobs.cancel")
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
    let trace_id = match valid_trace_id(&parts.headers) {
        Ok(value) => value,
        Err(()) => return early_response(StatusCode::BAD_REQUEST, "INVALID_REQUEST", None),
    };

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
    let transport_valid = content_length_result.is_ok()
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
    let headers = normalized.unwrap_or_default();
    let raw = RawRequest {
        method: parts.method.to_string(),
        route: route.template.to_owned(),
        capability: route.capability.to_owned(),
        headers,
        path_parameters: route.path_parameters,
        body,
    };
    let result = process_request(
        raw,
        dependencies.resolver.as_ref(),
        dependencies.authorizer.as_ref(),
        dependencies.validator.as_ref(),
        dependencies.handler.as_ref(),
        dependencies.store.as_ref(),
    );
    lifecycle_response(result, trace_id.as_deref())
}

#[cfg(test)]
mod tests {
    use super::*;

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

    #[test]
    fn trace_id_must_be_canonical_nonzero_uuid() {
        let mut headers = HeaderMap::new();
        headers.insert("x-trace-id", "550e8400-e29b-41d4-a716-446655440000".parse().unwrap());
        assert!(valid_trace_id(&headers).unwrap().is_some());
        headers.insert("x-trace-id", "00000000-0000-0000-0000-000000000000".parse().unwrap());
        assert!(valid_trace_id(&headers).is_err());
    }
}
