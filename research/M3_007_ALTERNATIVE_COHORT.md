# M3-007 — Alternative CPU model cohort runbook

**Cohort:** `m3-007-alternative-cpu-v1`  
**Status:** candidate manifest and lock are frozen; governance pin #879 is merged and its append-only decision event is present; no bootstrap, offline verification, or inference trial has been run. No model is qualified.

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
The model digests are deliberately absent until a bootstrap run observes them.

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

   This downloads only the three public Ollama tags and uploads
   `bootstrap-observation.json`. It performs no inference. The current locked
   candidate file may be re-frozen: the collector accepts both
   `bootstrap_pending` and `manifest_locked_not_qualified`. This phase remains
   a download/manifest-observation step only.
2. **Seal:** download the `m3-007-bootstrap-<run-id>` artifact and inspect the complete
   observation. Generate the candidate manifest and lock only from that observation:
   ```bash
   SOURCE_SHA="$(jq -r .source_sha bootstrap-observation.json)"
   python3 experiments/e007/m3_alt_model_cohort.py seal \
     --candidates experiments/e007/model_candidates_v2.json \
     --observation bootstrap-observation.json \
     --source-sha "$SOURCE_SHA" \
     --candidates-output /tmp/model_candidates_v2.json \
     --lock-output /tmp/model-lock-v2.json \
     --lock-sha256-output /tmp/model-lock-v2.sha256
   ```
   Replace the candidate manifest with the generated file and add
   `experiments/e007/model-lock-v2.json` plus
   `experiments/e007/model-lock-v2.sha256` in the same commit. Never type or infer digest
   values by hand. The lock remains `locked_not_qualified`.
3. **Offline verification:** dispatch on the exact commit containing the sealed manifest and lock through Gateway with `phase=verify`, `gateway_target_issue_number=564`, and `execution_authorized=false`. This is a fresh hosted runner and a fresh model download; the verification container has no network. Preserve the uploaded `verification-report.json`, Gateway dispatch provenance, and exact workflow run ID. There is no direct UI or CLI dispatch fallback.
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
