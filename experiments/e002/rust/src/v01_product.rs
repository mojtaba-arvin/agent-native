//! Production policy and transaction-bound command handlers for the v0.1 router.
//!
//! Reads deliberately return 501 until the separate async read-model adapter is
//! implemented. Mutations only produce durable command descriptors; the
//! PostgreSQL store owns all writes and the outbox transaction.

use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};

use crate::v01::{
    Authorization, Authorizer, CapabilityGrant, DurableEffect, HandlerResult, Principal,
    RequestHandler, RequestValidator,
};

#[derive(Debug, Clone, Copy, Default)]
pub struct V01CapabilityAuthorizer;

fn resource_matches(prefix: &str, route: &str) -> bool {
    prefix == "/"
        || route == prefix
        || route
            .strip_prefix(prefix)
            .is_some_and(|suffix| suffix.starts_with('/'))
}

impl Authorizer for V01CapabilityAuthorizer {
    fn authorize(&self, principal: &Principal, route: &str, capability: &str) -> Authorization {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_secs() as i64);
        let Ok(now) = now else {
            return Authorization::Error;
        };
        if principal.expires_at <= now {
            return Authorization::Deny;
        }
        if principal.grants.iter().any(|grant: &CapabilityGrant| {
            grant.capability == capability
                && grant.expires_at.is_none_or(|expires_at| expires_at > now)
                && resource_matches(&grant.resource_prefix, route)
        }) {
            Authorization::Allow
        } else {
            Authorization::Deny
        }
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct V01RequestValidator;

fn object(input: &Value) -> Result<&Map<String, Value>, &'static str> {
    input.as_object().ok_or("expected_json_object")
}

fn required_path_text<'a>(
    input: &'a std::collections::BTreeMap<String, String>,
    field: &str,
    max_bytes: usize,
) -> Result<&'a str, &'static str> {
    let value = input.get(field).map(String::as_str).ok_or("required_path_parameter")?;
    if value.trim().is_empty() || value.len() > max_bytes || value.chars().any(char::is_control) {
        return Err("invalid_path_parameter");
    }
    Ok(value)
}

fn only_fields(input: &Map<String, Value>, allowed: &[&str]) -> Result<(), &'static str> {
    if input.keys().any(|key| !allowed.contains(&key.as_str())) {
        return Err("unknown_field");
    }
    Ok(())
}

fn required_text<'a>(
    input: &'a Map<String, Value>,
    field: &str,
    max_bytes: usize,
) -> Result<&'a str, &'static str> {
    let value = input.get(field).and_then(Value::as_str).ok_or("required_text_field")?;
    if value.trim().is_empty() || value.len() > max_bytes || value.chars().any(char::is_control) {
        return Err("invalid_text_field");
    }
    Ok(value)
}

impl RequestValidator for V01RequestValidator {
    fn validate(
        &self,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
        input: &Value,
    ) -> Result<Value, &'static str> {
        let fields = object(input)?;
        match route {
            "/items" => {
                only_fields(fields, &["name"])?;
                required_text(fields, "name", 256)?;
            }
            "/items/rebuild" => {
                only_fields(fields, &[])?;
            }
            "/control/validate-plan" => {
                only_fields(fields, &["operation_name", "base_revision"])?;
                let operation_name = required_text(fields, "operation_name", 64)?;
                if !matches!(operation_name, "items.create" | "jobs.submit" | "jobs.cancel") {
                    return Err("operation_not_allowlisted");
                }
                required_text(fields, "base_revision", 128)?;
            }
            "/jobs/{id}/cancel" => {
                only_fields(fields, &[])?;
                required_path_text(path_parameters, "id", 128)?;
            }
            "/items/{id}" | "/items/by-name/{name}" | "/jobs/{id}" => {
                only_fields(fields, &[])?;
                let key = if route == "/items/by-name/{name}" { "name" } else { "id" };
                required_path_text(path_parameters, key, 128)?;
            }
            _ => return Err("route_not_validatable"),
        }
        Ok(input.clone())
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct V01CommandHandler;

impl V01CommandHandler {
    fn item_creation(
        principal: &Principal,
        idempotency_key: Option<&str>,
        payload: Value,
    ) -> Result<HandlerResult, &'static str> {
        let idempotency_key = idempotency_key.ok_or("idempotency_key_required")?;
        let name = payload
            .get("name")
            .and_then(Value::as_str)
            .ok_or("item_name_required")?;
        Ok(HandlerResult {
            data: json!({"name":name}),
            status: 201,
            durable_effect: Some(DurableEffect::ItemCreation {
                tenant_id: principal.tenant_id.clone(),
                idempotency_key: idempotency_key.to_owned(),
                payload,
            }),
        })
    }

    fn admission(
        principal: &Principal,
        idempotency_key: Option<&str>,
        operation_id: &str,
        payload: Value,
    ) -> Result<HandlerResult, &'static str> {
        let idempotency_key = idempotency_key.ok_or("idempotency_key_required")?;
        Ok(HandlerResult {
            data: json!({"state":"queued"}),
            status: 202,
            durable_effect: Some(DurableEffect::JobAdmission {
                tenant_id: principal.tenant_id.clone(),
                operation_id: operation_id.to_owned(),
                idempotency_key: idempotency_key.to_owned(),
                payload,
            }),
        })
    }
}

impl RequestHandler for V01CommandHandler {
    fn execute(
        &self,
        route: &str,
        path_parameters: &std::collections::BTreeMap<String, String>,
        principal: &Principal,
        idempotency_key: Option<&str>,
        input: Value,
    ) -> Result<HandlerResult, &'static str> {
        match route {
            "/items" => Self::item_creation(principal, idempotency_key, input),
            "/items/rebuild" => Self::admission(principal, idempotency_key, "jobs.submit", json!({"operation":"items.rebuild"})),
            "/jobs/{id}/cancel" => {
                let target_job_id = path_parameters.get("id").ok_or("job_id_required")?;
                Ok(HandlerResult {
                    data: json!({
                        "id": target_job_id,
                        "state": "cancellation_requested",
                    }),
                    status: 200,
                    durable_effect: Some(DurableEffect::JobCancellation {
                        tenant_id: principal.tenant_id.clone(),
                        target_job_id: target_job_id.clone(),
                    }),
                })
            },
            "/control/validate-plan" => Ok(HandlerResult {
                data: json!({
                    "valid": true,
                    "will_mutate": false,
                    "will_deploy": false,
                    "operation": input["operation_name"],
                    "revision": input["base_revision"],
                }),
                status: 200,
                durable_effect: None,
            }),
            // Read routes are dispatched by the shared lifecycle directly
            // to DurableStore::read_resource before this command handler runs.
            // Keep a defensive error here so a future routing regression can
            // never turn a placeholder response into a successful HTTP 501.
            "/items/{id}" | "/items/by-name/{name}" | "/jobs/{id}" => {
                Err("read_routes_must_use_postgres_durable_store")
            },
            _ => Err("route_not_implemented"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeMap;

    fn principal(expires_at: i64, capability: &str, prefix: &str) -> Principal {
        Principal {
            principal_id: "principal-a".to_owned(),
            tenant_id: "tenant-a".to_owned(),
            expires_at,
            grants: vec![CapabilityGrant {
                capability: capability.to_owned(),
                resource_prefix: prefix.to_owned(),
                expires_at: None,
            }],
        }
    }

    #[test]
    fn capability_authorizer_is_deny_by_default_and_resource_scoped() {
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let authorizer = V01CapabilityAuthorizer;
        let allowed = principal(now + 60, "items.create", "/items");
        assert_eq!(authorizer.authorize(&allowed, "/items", "items.create"), Authorization::Allow);
        assert_eq!(authorizer.authorize(&allowed, "/jobs/{id}", "items.create"), Authorization::Deny);
        assert_eq!(authorizer.authorize(&allowed, "/items", "jobs.submit"), Authorization::Deny);
        let expired = principal(now - 1, "items.create", "/items");
        assert_eq!(authorizer.authorize(&expired, "/items", "items.create"), Authorization::Deny);
    }

    #[test]
    fn validator_rejects_unknown_or_invalid_mutation_fields() {
        let validator = V01RequestValidator;
        let params = BTreeMap::new();
        assert_eq!(
            validator.validate("/items", &params, &json!({"name":"lamp"})),
            Ok(json!({"name":"lamp"}))
        );
        assert_eq!(
            validator.validate("/items", &params, &json!({"name":""})),
            Err("invalid_text_field")
        );
        assert_eq!(
            validator.validate("/items", &params, &json!({"name":"lamp","admin":true})),
            Err("unknown_field")
        );
    }

    #[test]
    fn mutation_handler_returns_only_transaction_bound_effect_descriptors() {
        let handler = V01CommandHandler;
        let principal = principal(i64::MAX, "items.create", "/items");
        let result = handler.execute(
            "/items",
            &BTreeMap::new(),
            &principal,
            Some("request-key"),
            json!({"name":"lamp"}),
        ).unwrap();
        assert_eq!(result.status, 201);
        assert_eq!(result.data, json!({"name":"lamp"}));
        match result.durable_effect.unwrap() {
            DurableEffect::ItemCreation { tenant_id, idempotency_key, payload } => {
                assert_eq!(tenant_id, "tenant-a");
                assert_eq!(idempotency_key, "request-key");
                assert_eq!(payload, json!({"name":"lamp"}));
            }
            _ => panic!("items.create must use the item-creation effect"),
        }
        assert_eq!(
            handler.execute("/items", &BTreeMap::new(), &principal, None, json!({"name":"lamp"})),
            Err("idempotency_key_required")
        );
    }
    #[test]
    fn cancellation_handler_returns_target_effect_without_idempotency_key() {
        let handler = V01CommandHandler;
        let principal = principal(i64::MAX, "jobs.cancel", "/jobs");
        let mut path_parameters = BTreeMap::new();
        path_parameters.insert(
            "id".to_owned(),
            "550e8400-e29b-41d4-a716-446655440000".to_owned(),
        );
        let result = handler.execute(
            "/jobs/{id}/cancel",
            &path_parameters,
            &principal,
            None,
            json!({}),
        ).unwrap();
        assert_eq!(result.status, 200);
        assert_eq!(
            result.data,
            json!({
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "state": "cancellation_requested",
            })
        );
        match result.durable_effect.unwrap() {
            DurableEffect::JobCancellation { tenant_id, target_job_id } => {
                assert_eq!(tenant_id, "tenant-a");
                assert_eq!(target_job_id, "550e8400-e29b-41d4-a716-446655440000");
            }
            DurableEffect::JobAdmission { .. } => panic!("cancellation must not enqueue a generic admission"),
            DurableEffect::ItemCreation { .. } => panic!("cancellation must not use item creation"),
        }
    }

    #[test]
    fn plan_validator_accepts_only_registered_fields_and_allowlisted_operations() {
        let validator = V01RequestValidator;
        let params = BTreeMap::new();
        let valid = json!({"operation_name":"items.create","base_revision":"v0.1"});
        assert_eq!(validator.validate("/control/validate-plan", &params, &valid), Ok(valid));
        assert_eq!(
            validator.validate("/control/validate-plan", &params,
                &json!({"operation":"items.create","resource_id":"item-1"})),
            Err("unknown_field")
        );
        assert_eq!(
            validator.validate("/control/validate-plan", &params,
                &json!({"operation_name":"items.create"})),
            Err("required_text_field")
        );
        assert_eq!(
            validator.validate("/control/validate-plan", &params,
                &json!({"operation_name":"unknown.operation","base_revision":"v0.1"})),
            Err("operation_not_allowlisted")
        );
    }

    #[test]
    fn plan_handler_returns_exact_non_mutating_registered_result() {
        let handler = V01CommandHandler;
        let principal = principal(i64::MAX, "contracts.plan", "/control");
        let result = handler.execute(
            "/control/validate-plan",
            &BTreeMap::new(),
            &principal,
            None,
            json!({"operation_name":"items.create","base_revision":"v0.1"}),
        ).unwrap();
        assert_eq!(result.status, 200);
        assert_eq!(result.data, json!({
            "valid": true,
            "will_mutate": false,
            "will_deploy": false,
            "operation": "items.create",
            "revision": "v0.1",
        }));
        assert!(result.durable_effect.is_none());
    }

}

