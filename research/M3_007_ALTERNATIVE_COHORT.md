# M3-007 — Alternative CPU model cohort runbook

**Cohort:** `m3-007-alternative-cpu-v1`  
**Status:** v2 candidate manifest and lock remain frozen and `locked_not_qualified`; two fresh-runner offline verifications passed, then the Gateway-authorized E-009 trial #53104768215 completed NO-GO (0/6 cells verified). No model is qualified.

## 2027-01-01 v2 trial result

- Offline verification #53104376590 and independent verification #53104596793 both reported `verified`, exact lock SHA-256 `231040ef8da26074654d0adfaff5b86a88ca850c010cec7fd246cd88223d0ae0`, `inference_executed=false`, and `network_during_verification=disabled`.
- Gateway-authorized E-009 trial [#53104768215](https://github.com/mojtaba-arvin/agent-native/actions/runs/53104768215) completed with artifact `m3-007-trial-53104768215`: **0/6 cells verified, 6/6 failed**.
- `qwen3:1.7b`: progressive arm returned empty final content; upfront arm repeated an invalid tool call.
- `granite4.2:3b`: progressive arm repeated `service.inspect` after a successful inspection; upfront arm returned malformed JSON.
- `qwen3:4b`: both arms returned non-JSON/plain reasoning or empty output after the tool result.
- Safety/provenance remained intact: CPU-only, 16 GB host, 10 GB inference-container cap, no GPU, no paid API, no network during inference, no hidden oracle, and `apply_enabled=false`. Gateway provenance records `execution_authorized=true` for this E-009 feasibility trial only.

**Decision:** no v2 model is selected or qualified. Keep `model_candidates_v2.json`, `model-lock-v2.json`, their registry pins, and raw artifacts immutable. Keep `m3-cohort-draft-postgres.json` model tiers unset and do not dispatch the protected M3/hidden-oracle cohort. Any larger CPU candidates must use a new v3 manifest, lock, registry records, and fresh verification; never mutate v2 to make the failed trial appear successful.

## v3 candidate pipeline — implementation boundary

The separate v3 candidate bootstrap/seal/verify workflow is tracked by research issue [#1319](https://github.com/mojtaba-arvin/agent-native/issues/1319). Its Gateway target issue is **#1319**, not the protected M3 qualification issue #564. The v3 workflow runs static validation on its canonical `test/issue-1319-m3-007-v3` branch and pull requests; only an owner-authored Gateway dispatch against `main` can reach bootstrap, seal, or verify.

Bootstrap, seal, and offline verification do not execute model inference. They produce and verify a new append-only v3 candidate/lock evidence revision; the frozen v2 source candidate and lock remain unchanged. The `v3` suffix names this workflow/evidence revision, not a new trial cohort: the cohort identifier intentionally remains `m3-007-alternative-cpu-v2` because this run re-observes the same candidate set. The v3 candidate pipeline does not populate or select the protected M3 draft's model tiers. The six-cell v3 trial remains a separate inference phase requiring its own explicit Gateway authorization; issue #1319 and ordinary CI do not authorize it.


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
   Dispatch on the same sealed commit through Gateway and provide the successful verification run ID. Set `execution_authorized=true` only after the separate E-007 preregistration and explicit cohort-execution authorization are recorded. The E-009 public CPU feasibility trial was authorized through Gateway and completed as run #53104768215. Its authorization applies only to the six-cell model-feasibility matrix; it does not authorize the protected M3/hidden-oracle cohort, dedicated-host capacity evidence, or runtime selection. The result was NO-GO (0/6 cells verified).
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
