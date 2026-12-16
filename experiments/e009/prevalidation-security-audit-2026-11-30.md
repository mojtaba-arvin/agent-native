# E-009 prevalidation and trusted-identity boundary audit

Date: 2026-11-30
Base: `research/reboot-core`
Related: [Issue #334](https://github.com/mojtaba-arvin/agent-native/issues/334), completed [Issue #226](https://github.com/mojtaba-arvin/agent-native/issues/226), merged [PR #228](https://github.com/mojtaba-arvin/agent-native/pull/228), merged [PR #18](https://github.com/mojtaba-arvin/agent-native/pull/18)

## Scope and evidence

This focused audit records how E-009 runner prevalidation and the HTTP host's trusted-identity boundary interact. It adds integration evidence for request metadata validation, authentication, and state mutation. It does not claim to complete Issue #334's broader prompt-injection matrix.

## Findings

- Runner-side `prevalidate_tool_call` is an early rejection and repair mechanism over the Gateway session surface. It does not construct `RequestContext`, grant capabilities, or replace Gateway/kernel validation and authorization.
- The HTTP host rejects duplicate headers and invalid trace identifiers before calling the identity provider.
- `MemoryIdentityProvider` compares the supplied bearer credential against configured tokens before invoking a trusted context factory. Missing, malformed, and nonmatching credentials return no context and do not invoke the factory. Factory output is type-checked.
- The HTTP host authenticates before parsing the request body. For a valid credential, a context may therefore be constructed before a malformed body is rejected. This is not a dispatch or state mutation: the runtime is called only after bounded body framing, content-type checks, strict JSON parsing, and object-shape validation succeed.
- Client-supplied principal, tenant, and capability headers do not replace the identity-provider context. Existing tests also reject identity claims embedded in the item body.
- Rejected metadata/authentication paths do not reach runtime dispatch. The added integration test checks that these paths leave tenant item state unchanged and that a valid request is attributed to the factory-created tenant despite forged identity headers.

## Regression coverage

The added `test_invalid_request_metadata_and_auth_never_construct_trusted_context_or_mutate_state` test covers:

1. Invalid trace metadata is rejected before the trusted context factory runs.
2. Duplicate Authorization headers are rejected before identity-provider invocation.
3. Missing and nonmatching bearer credentials do not invoke the factory.
4. Rejected POST requests leave the tenant's item state unchanged.
5. A matching bearer credential invokes the factory exactly once.
6. Forged tenant, principal, and capability headers cannot redirect the resulting write or alter audit identity.

Existing `test_identity.py`, `test_http_server.py`, and `test_local_agent.py` coverage remains relevant for factory return-type validation, per-authentication context freshness, body validation, client identity claims, and runner prevalidation behavior.

## Boundary and limitations

- `MemoryIdentityProvider` remains a local test/demo fixture, not production authentication.
- This test does not establish cryptographic workload identity, revocation, production isolation, or deep immutability.
- This is not a prompt-injection acceptance matrix. Issue #334 still requires its provider-double adversarial cases and exact-head Layer 0/Layer 1 evidence.
- No model dispatch, paid API, apply, deployment, or production execution is authorized by this change.
