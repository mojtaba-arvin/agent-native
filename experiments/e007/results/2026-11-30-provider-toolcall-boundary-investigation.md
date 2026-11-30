# E-007 provider tool-call generation-boundary investigation

**Date:** 2026-11-30  
**Tracking:** [Issue #426](https://github.com/mojtaba-arvin/agent-native/issues/426), prerequisite to [Issue #61](https://github.com/mojtaba-arvin/agent-native/issues/61)  
**Evidence source:** workflow run [46186628502](https://github.com/mojtaba-arvin/agent-native/actions/runs/46186628502), artifact 15281728768  
**Pinned source:** `c00277a290cb87ac5963204a329d848d7235bc23`  
**Artifact SHA-256:** `276b7ef750bfb7b6b9fa65b0627f5bf68cefbea0dcd7ad2dca305633b643b944`

## Finding

The failed A-cell request is strongly correlated with the per-request output-generation ceiling. The Ollama/llama-server log records **exactly 2,048 generated tokens** for the failed `POST /api/chat` request, matching `num_predict=2048`. The same request returned HTTP 500 after approximately 15 minutes 50 seconds. The runner classified it as invalid tool-call arguments for `service.propose`, with `unexpected end of JSON input`.

This is stronger evidence than the earlier aggregate `output_tokens=2170` observation. That aggregate spans multiple provider responses and is not itself a per-request cap measurement. The decisive evidence is the server-side per-request count of 2,048.

The diagnosis is **strongly supported, not proven**: the artifact does not retain the failed response body or the raw generated tool-call arguments. Therefore it is not possible to independently parse the truncated response or prove that the token ceiling, rather than a coincident server/parser defect, caused the malformed JSON. The eight successful provider-response metadata records do not include the failed response.

## Recovered provenance

- Ollama server version: `0.40.19`.
- llama-server build identifier in the server log: `52f6e0247`.
- Model tag: `qwen3:8b`; Ollama tag short ID: `500a1f067a9f`.
- Modelfile `FROM` blob SHA-256: `a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f`. This is a model blob digest, **not** a recovered immutable manifest digest.
- Context: 16,384; per-request generation ceiling: 2,048.
- Host reported as AMD EPYC 7763, 15.6 GiB memory, CPU inference.
- The failed run lasted about 2,399.8 seconds; 30,954 input tokens, 2,170 aggregate output tokens and eight completed tool calls were recorded.
- The failed runner stderr was empty. The failed HTTP response body and raw tool-call arguments were not retained.

## What this does and does not establish

It establishes that the failing provider request reached the configured per-request generation ceiling immediately before the server returned the malformed-tool-arguments HTTP 500. It justifies a deterministic investigation of response truncation and provider error handling.

It does **not** establish a tool-schema mismatch, model-quality failure, a complete A–D factorial, or acceptance. It does not show that the full output cap was exhausted across the entire run; the limit is per request. It also does not establish a model-quality or performance result.

## Deterministic classification

`provider_toolcall_diagnostic.py` classifies only the conjunction of:
- HTTP 500 / `provider_http_500`;
- `service.propose`;
- the exact invalid-tool-arguments / unexpected-end diagnostic; and
- server-side generated-token count equal to `num_predict`.

It reports `generation_limit_correlated` with `strongly_supported_not_proven` when the failed response body is absent. Below-cap, over-cap, missing-measurement, unrelated-tool and timeout negative controls are covered by deterministic tests. This analyzer deliberately does not convert correlation into a proven causal claim.

## Required next evidence

1. Preserve raw request/response bytes and the failed generated tool-call payload at the provider boundary, with size limits and secret redaction policy.
2. Record request-scoped generation counts, prompt counts, finish reason, server build, model manifest digest, and exact request configuration for both successful and failed calls.
3. Add a provider-independent fixture reproducing incomplete tool-call JSON at the output ceiling and negative controls for schema mismatch, tool-name mismatch, timeout, protocol errors, and non-provider agent failures.
4. Only after this diagnostic and a separately preregistered decision may Issue #61 consider a changed experiment. The frozen A–D manifest/order/settings/budgets must not be edited by this diagnostic.

## Safety and evidence boundary

No model run was dispatched for this investigation. The original A–D manifest and settings were not changed. The 28 November cohort remains incomplete (C completed; A failed; D and B not started). No `service.apply` invocation occurred. No automatic runner-side validation was introduced into the model-invoked lifecycle.
