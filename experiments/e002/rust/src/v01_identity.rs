//! Trusted bearer-token principal resolution for the v0.1 lifecycle.
//!
//! The resolver consumes the existing AN-CAP-V1 HMAC-SHA256 capability-token
//! contract. Credentials are never copied into request state or audit records.

use std::{collections::BTreeMap, env};

use crate::{
    t16_auth::{decode_hex, verify_bearer},
    v01::{CapabilityGrant, Principal, PrincipalResolver},
};

pub const SIGNING_KEY_ENV: &str = "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX";

#[derive(Clone)]
pub struct HmacBearerPrincipalResolver {
    signing_key: Vec<u8>,
}

impl HmacBearerPrincipalResolver {
    pub fn new(signing_key: Vec<u8>) -> Result<Self, &'static str> {
        if signing_key.len() < 32 {
            return Err("invalid_signing_key");
        }
        Ok(Self { signing_key })
    }

    /// Build a resolver from the deployment-provided hexadecimal secret.
    /// Missing or invalid server configuration is an infrastructure error.
    pub fn from_env() -> Result<Self, &'static str> {
        let encoded = env::var(SIGNING_KEY_ENV).ok();
        Self::from_encoded(encoded.as_deref())
    }

    /// Validate an optional deployment-provided hexadecimal secret.
    /// Keeping this separate makes the missing-key fail-closed contract testable
    /// without mutating process-global environment variables in parallel tests.
    fn from_encoded(encoded: Option<&str>) -> Result<Self, &'static str> {
        let encoded = encoded.ok_or("signing_key_unavailable")?;
        let key = decode_hex(encoded).map_err(|_| "invalid_signing_key")?;
        Self::new(key)
    }
}

impl PrincipalResolver for HmacBearerPrincipalResolver {
    fn resolve(&self, headers: &BTreeMap<String, String>) -> Result<Option<Principal>, ()> {
        let Some(authorization) = headers.get("authorization") else {
            return Ok(None);
        };

        match verify_bearer(authorization, &self.signing_key) {
            Ok(identity) => Ok(Some(Principal {
                principal_id: identity.principal_id,
                tenant_id: identity.tenant_id,
                expires_at: identity.expires_at,
                grants: identity.grants.into_iter().map(|grant| CapabilityGrant {
                    capability: grant.capability,
                    resource_prefix: grant.resource_prefix,
                    expires_at: grant.expires_at,
                }).collect(),
            })),
            Err(reason) if matches!(
                reason.as_str(),
                "trusted_clock_unavailable" | "hmac_sha256_failed" | "invalid_signing_key"
            ) => Err(()),
            // Malformed, expired, unknown, or tampered credentials are
            // authentication failures, not identity-provider outages.
            Err(_) => Ok(None),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    use crate::t16_auth::verify_bearer;

    #[repr(C)]
    struct EvpMd { _private: [u8; 0] }

    #[link(name = "crypto")]
    extern "C" {
        fn EVP_sha256() -> *const EvpMd;
        fn HMAC(
            evp_md: *const EvpMd,
            key: *const u8,
            key_len: i32,
            data: *const u8,
            data_len: usize,
            output: *mut u8,
            output_len: *mut u32,
        ) -> *mut u8;
    }

    fn signed_token(key: &[u8], payload: &str) -> String {
        let mut digest = [0u8; 32];
        let mut length = 0u32;
        let result = unsafe {
            HMAC(
                EVP_sha256(), key.as_ptr(), key.len() as i32,
                payload.as_ptr(), payload.len(), digest.as_mut_ptr(), &mut length,
            )
        };
        assert!(!result.is_null());
        assert_eq!(length, 32);
        let signature = digest.iter().map(|byte| format!("{byte:02x}")).collect::<String>();
        format!("Bearer {payload}.{signature}")
    }

    #[test]
    fn resolves_verified_principal_tenant_and_capability_grants() {
        let key = b"0123456789abcdef0123456789abcdef";
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let payload = format!(
            "AN-CAP-V1|agent-native|agent-native-api|{}|{}|principal-a|tenant-a|items.read~/items~-~0",
            now - 1, now + 60
        );
        let mut headers = BTreeMap::new();
        headers.insert("authorization".to_owned(), signed_token(key, &payload));
        let resolver = HmacBearerPrincipalResolver::new(key.to_vec()).unwrap();

        let principal = resolver.resolve(&headers).unwrap().unwrap();
        assert_eq!(principal.principal_id, "principal-a");
        assert_eq!(principal.tenant_id, "tenant-a");
        assert_eq!(principal.grants.len(), 1);
        assert_eq!(principal.grants[0].capability, "items.read");
        assert_eq!(principal.grants[0].resource_prefix, "/items");
    }

    #[test]
    fn missing_malformed_expired_and_tampered_credentials_fail_as_unauthenticated() {
        let key = b"0123456789abcdef0123456789abcdef";
        let resolver = HmacBearerPrincipalResolver::new(key.to_vec()).unwrap();
        assert!(resolver.resolve(&BTreeMap::new()).unwrap().is_none());

        let mut headers = BTreeMap::new();
        headers.insert("authorization".to_owned(), "Bearer not-a-token".to_owned());
        assert!(resolver.resolve(&headers).unwrap().is_none());

        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let payload = format!(
            "AN-CAP-V1|agent-native|agent-native-api|{}|{}|principal-a|tenant-a|items.read~/items~-~0",
            now - 100, now - 1
        );
        headers.insert("authorization".to_owned(), signed_token(key, &payload));
        assert!(resolver.resolve(&headers).unwrap().is_none());

        let valid_payload = format!(
            "AN-CAP-V1|agent-native|agent-native-api|{}|{}|principal-a|tenant-a|items.read~/items~-~0",
            now - 1, now + 60
        );
        let mut token = signed_token(key, &valid_payload);
        token.push('0');
        headers.insert("authorization".to_owned(), token);
        assert!(resolver.resolve(&headers).unwrap().is_none());
    }

    #[test]
    fn rejects_short_signing_key_and_missing_server_secret() {
        assert!(HmacBearerPrincipalResolver::new(vec![0; 31]).is_err());
        assert!(HmacBearerPrincipalResolver::from_encoded(None).is_err());
        assert!(HmacBearerPrincipalResolver::from_encoded(Some("not-hex")).is_err());
    }

    #[test]
    fn resolver_uses_the_same_token_verifier_as_the_t16_fixture_contract() {
        let key = b"0123456789abcdef0123456789abcdef";
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() as i64;
        let payload = format!(
            "AN-CAP-V1|agent-native|agent-native-api|{}|{}|principal-a|tenant-a|items.read~/items~-~0",
            now - 1, now + 60
        );
        let token = signed_token(key, &payload);
        assert_eq!(verify_bearer(&token, key).unwrap().principal_id, "principal-a");
    }
}
