# E-007 provider response capture

**Issue:** #437  
**Implementation:** `experiments/e009/local_agent.py`  
**Regression coverage:** `experiments/e009/test_local_agent.py`

## Capture contract

Each provider exchange writes one request-correlated diagnostic JSONL record for successful responses and HTTP failures. Records bind the request payload SHA-256, prompt-state and message hashes, turn number, model, configured context/output limits, runner budgets, and any explicitly supplied Ollama runtime version.

The response record retains:
- HTTP status and a small allowlist of response headers
- Exact received-body SHA-256 and byte count
- A base64-encoded, redacted response-body prefix capped at 64 KiB
- Captured byte count, truncation flag, and redaction flag
- Provider finish reason and token counts when the response is parseable

The HTTP response reader retains its existing 8 MiB hard limit. Captures never exceed 64 KiB before base64 encoding. Common Authorization bearer values and JSON/plain-text API-key, token, password, and secret fields are redacted before persistence. The digest is computed over the exact received bytes before redaction; the retained body is explicitly identified as redacted and may be truncated. No unredacted response bytes are persisted.

When a transport fails before response headers/body are available, status, response body, and body digest are represented as unknown/empty evidence rather than fabricated values. Provider token counts and finish reason remain null when unavailable.

## Failure classification

- Non-200 HTTP status: `provider_http_error`, preserving bounded redacted response bytes.
- Invalid provider JSON / duplicate-key / non-finite JSON: `malformed_or_oversized_response`, preserving the response bytes.
- Response over the existing provider read cap: `provider_response_too_large`.
- Connection/transport failure without a response: `transport_failure`, with explicit empty body and unknown status.

The existing tool-call mapping and Gateway semantics are unchanged. Valid JSON containing malformed tool arguments is retained as a successful HTTP response body and can be reclassified from the raw diagnostic record.

## Verification

Synthetic HTTP fixtures cover:
- A 500 response with useful diagnostic text and a credential-like token, verifying redaction and exact-body digest.
- A 200 response containing malformed JSON, verifying preserved body bytes and digest.
- Capture size capping and truncation metadata.

The existing E-009 provider deadline, response-size, and protocol tests remain part of the exact-head suite.

## Limits

This is bounded diagnostic capture, not a secret scanner or a guarantee that every provider-specific secret format is recognized. Captures contain redacted bytes only; the raw digest allows integrity comparison without retaining the unredacted body. A runtime version is recorded only when explicitly supplied via `OLLAMA_VERSION` or `OLLAMA_RUNTIME_VERSION`; otherwise it remains unknown. No model dispatch is performed by this issue, no Issue #61 manifest/order/budget is changed, and `service.apply` remains disabled.
