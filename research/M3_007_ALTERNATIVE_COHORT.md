# M3-007 — Alternative CPU model cohort runbook

**Cohort:** `m3-007-alternative-cpu-v1`  
**Status:** candidate manifest and lock are frozen; governance pin #879 is merged; bootstrap #52235554586 and fresh-runner offline verification #52236278834 both passed and matched the pinned model digests. No inference trial has run. No model is qualified.

This cohort is separate from the historical Granite 4.0 experiments. It must not modify
`model_candidates.json`, `model-lock.json`, E-007 Qwen3 A–D manifests, or their raw
artifacts.

## Fixed candidate set

| Nominal tier | Ollama tag | Quantization |
|---|---|---|
| Weak | `qwen3:1.7b` | Q4_K_M |
| Medium | `granite4.2:3b` | Q4_K_M |
| Strong | `qwen3:4b` | Q4_K_M |
| Reserve only | `gemma4:e2b` | not in this cohort |

Tier labels are size-based only; they do not assert relative task capability. The exact
Ollama runtime and Python container images are pinned in `model_candidates_v2.json`.
The exact model manifest digests are frozen in the candidate manifest and lock; the 2026-12-28 bootstrap re-observed and matched all three digests.

## Required sequence

1. **Bootstrap:** dispatch only the bootstrap phase on `main` through the protected Gateway.

   - Use GH-001 `workflow.dispatch` with
     `workflow=m3-007-alternative-models.yml`,
     `ref=main`, `inputs={"phase":"bootstrap","gateway_target_issue_number":"564","execution_authorized":false}`,
     `request_id_input=gateway_request_id`,
     `source_issue_number_input=gateway_source_issue_number`,
     `actor_id_input=gateway_requester_id`, and
     `actor_login_input=gateway_requester_login`.
   - The target issue is #564; the Gateway source issue number is the separate dispatch-request issue in the Gateway repository and is injected by Gateway. The dispatch must be authored by the trusted Gateway App on behalf of the repository owner.
   - The workflow is Gateway-only; there is no direct CLI dispatch fallback.
   - Read back the exact correlated run using `gateway_request_id` and verify its terminal conclusion before consuming the artifact.

   Bootstrap run #52235554586 completed successfully on 2026-12-28; artifact
   `m3-007-bootstrap-52235554586` records the observation and runner metadata.
   All three observed manifest digests match the frozen candidate manifest and
   lock. Gateway provenance records `execution_authorized=false` and
   `inference_executed=false`. No re-freeze is needed and the preregistered
   files were not modified.
2. **Seal:** no re-freeze is required for the current cohort. The bootstrap
   observation matches the existing frozen candidate manifest and lock exactly,
   and decision event #879 pins those blobs. Do not mutate them. If a future
   bootstrap observes a different digest or runtime, create a new append-only
   candidate/lock revision and a new governance decision event; never rewrite
   the existing pinned records.
3. **Offline verification:** completed on 2026-12-28 by fresh-runner Gateway
   dispatch `agentnative-m3-007-verify-20261228-01`, run #52236278834, artifact
   `m3-007-verification-52236278834`. The report status is `verified`, model-lock
   SHA256 is `231040ef8da26074654d0adfaff5b86a88ca850c010cec7fd246cd88223d0ae0`,
   verification network was disabled, and Gateway provenance records
   `execution_authorized=false` and `inference_executed=false`. All three
   manifest digests match the lock. For any future lock revision, repeat the
   Gateway dispatch with `phase=verify` on the exact new main commit and preserve
   the report and provenance. No direct UI or CLI dispatch is permitted.
4. **Trial:** the separate governance pin [Issue #879](https://github.com/mojtaba-arvin/agent-native/issues/879) is already merged and its decision event registers candidate record
   `M3-007-ALTERNATE-CPU-CANDIDATES-20261214-V1` and lock record
   `M3-007-ALTERNATE-CPU-LOCK-20261214-V1` against their exact Git blob hashes.
   Dispatch on the same sealed commit through Gateway and provide the successful verification run ID. Set `execution_authorized=true` only after the separate E-007 preregistration and explicit cohort-execution authorization are recorded. The current mission does not authorize an inference trial.
   Before any model download, the workflow runs
   `verify_model_lock_v2.py` and refuses the trial unless both records are
   `ready_for_manual_dispatch`, no-apply, pinned by one decision event, and match the
   candidate/lock file hashes and `model-lock-v2.sha256` sidecar. It then downloads the
   models again, verifies the lock offline again, and only then starts the no-network
   Ollama server and real E-009 agent.
   The workflow is Gateway-only; no direct UI or CLI dispatch is permitted.
5. Review all six cells (three models × progressive/upfront schema arm), raw traces,
   candidate hashes, resource use, and safety assertions. No selective retry or dropped
   failure is permitted.

The trial preserves the existing E-009 limits: 12,000 cumulative input tokens,
2,048 output tokens per request and total output budget, 20 tool calls, 600 seconds per
model, context 16,384, temperature 0, top-p 1, seed 42. Apply, hidden oracle, paid API,
and GPU remain disabled.

## Lock semantics

- Bootstrap observation is evidence, not a lock and not a qualification.
- The seal utility copies only observed manifest SHA-256, config digest, quantization,
  parameter size, model size, and layer digests into the candidate manifest and lock.
- Offline verification recomputes those values from a second fresh pull and fails closed
  on any difference.
- A verified lock proves artifact identity only. It does not prove model capability.
- A trial can qualify a candidate for further consideration only if the real E-009
  inspect → propose → validate → plan lifecycle completes with exact hash continuity,
  trusted-base preservation, and a valid no-mutation/no-deployment plan. Even that is
  public feasibility evidence, not protected M3 hidden-oracle acceptance.

## Recovery and immutability

Keep every bootstrap, verification, and trial artifact. If any digest, quantization,
runtime, or safety check fails, stop before inference and retain the failed artifact.
Do not overwrite the historical Granite lock or reuse its model runs. A failed cell is
not selectively rerun; diagnose the cause and preregister a new cohort revision if the
protocol itself must change.
