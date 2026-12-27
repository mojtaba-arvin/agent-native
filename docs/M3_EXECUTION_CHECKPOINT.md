# Agent Native execution checkpoint

**Snapshot date:** 2026-12-16 UTC (historical snapshot)  
**Default branch at snapshot:** `research/reboot-core`  
**Default SHA at snapshot:** `266b8f19003243c180af443e1dfc5ac77a65ad2f`  
**Current default branch (2026-12-17):** `main`  
**Current default SHA (2026-12-17 live read-back):** `609115b2b27408377c120720f7988b88ee83ee50`

This is a historical, test-backed evidence snapshot, not a live roadmap or task board. The former project-control snapshots are now archived under `research/archive/project-control-2026-12-26/`; immutable preregistration, decision-event, and run-ledger evidence is in `research/registry/`. Current task and dependency status must be read from GitHub Issues, Pull Requests, Projects, and Milestones.

## Verified implementation and integration

- **CP-010:** PR #309 is merged and issue #308 is closed. The governance change is implemented; C3 remains pending because implementer self-review is not independent peer review.
- **M3-003:** workflow run #49319467714 completed its smoke/evaluator check. This is not a model qualification.
- **M3-008:** implementation is merged in PR #181. Post-fix workflow run #45792882422 completed and artifact #15102834012 was retained. The six model outcomes remained failures; the implementation is evidenced, but no model qualified.
- **PR #913:** merged through the normal rebase-merge path at `266b8f19003243c180af443e1dfc5ac77a65ad2f`. Exact-head Layer 0 passed 21/21 suites and the scorecard validated 1,536 known tests. Layer 1 native/container/database validation, task gate, acceptance, commit identity, and commit-message checks all passed. Its head branch was automatically deleted.
- **T02 branch lifecycle:** GH-005 request #6919 completed successfully in Gateway run #49720598640. `fix/t02-storage-mount-identity` is absent. Both changed paths remain on the default tree with the same blob IDs; no unique content was discarded and no archive tag was created.

## M3-007 alternate CPU cohort: v2 is registered, not yet verified or trialed

The immutable v2 inputs are present on the default branch and pinned by governance issue #879:

- Candidate manifest Git blob: `cf1adc8e41ad151faf960bde81b17adadbe845dc`
- Candidate manifest SHA-256 pinned in the lock: `f92172855ae546c6204b7f975caa983e7bd8b1cd9aeaa100a2548767cfa8f824`
- Model-lock Git blob: `aa2ff64ac9b77c77f35d75f0e14f91955f3bc97c`
- Model-lock SHA-256 sidecar: `231040ef8da26074654d0adfaff5b86a88ca850c010cec7fd246cd88223d0ae0`
- Both preregistration records remain `ready_for_manual_dispatch`, `no_apply=true`, with empty `run_ids`.

On the new default, push workflow run #49720892295 completed with `static-validation=success`, `guard=success`, and `cohort=skipped`, as expected for a push event. This proves workflow registration/guard health only; it is not the manual verification or trial.

The Dec-12 verification/trial runs #48986840084 and #48987424683 used different candidate/lock blobs and are not evidence for the current v2 lock. A fresh manual `phase=verify` followed by `phase=trial` has not been dispatched.

## Historical task-state snapshot and pause disposition

The repository's task files still show the following snapshot:

- CP-010: `in_progress` despite merged PR #309.
- M3-008: `in_progress` despite merged PR #181 and its post-fix artifact.
- M3-007: `pending`, dependent on M3-008.
- M3-001: `blocked` on protected hidden-oracle custody and an independent evaluator.
- M3-002: `pending`, dependent on M3-001.
- M4-001/M4-002 and M5-001/M5-002 remain pending behind M3-002.

The archived snapshot `research/archive/project-control-2026-12-26/STATE.json` named M3-008 as active at the time. This snapshot is retained only for historical audit and is not authoritative. Current M3-007 eligibility and dependencies are determined by the corresponding GitHub Issues and their linked evidence. Issue #298 records the historical dependency boundary.

The historical scheduled refresh-pending-work runs #49720895561 and #49720895974 ended in startup_failure before jobs started; this evidence remains historical only. The former pause decision is superseded: process-health ratios are informational only, the pause mechanism is retired, and the repository no longer pauses roadmap work based on that metric.

## Roadmap disposition

- M3 remains in progress; no M3 exit criterion is claimed verified.
- C3 remains pending.
- No model is selected or qualified.
- No hidden-oracle evaluation, paid API, GPU spend, or apply action is claimed.
- M3-007 v2 verification/trial waits for an owner-authorized reconciliation of the frozen M3-008 dependency state.
- M3-001 requires protected hidden-oracle custody and independent evaluation before M3-002 can begin.
- M4 and M5 remain dependency-blocked; no premature implementation is started.

## Branch inventory at snapshot

- `research/reboot-core`: former protected default at the 2026-12-16 snapshot, SHA `266b8f19003243c180af443e1dfc5ac77a65ad2f`; no longer the default. E-007 dispatch and runner dependencies have since moved to `main`; guarded retirement is tracked in `research/archive/project-control-2026-12-26/BRANCH_INVENTORY.md`.
- `main`: protected legacy branch at the 2026-12-16 snapshot; it became the verified default on 2026-12-17.
- `docs/issue-13-document-protocol-adapters`: open PR #902 head; retained.
- `research/issue-13-protocol-adapters`: ancestor of PR #902; retained until its content is merged or explicitly resolved.

The obsolete T02 branch and merged PR #913 branch have been deleted. No direct default-branch push, force push, ruleset bypass, or content discard was used.


## Live branch lifecycle closeout — 2026-12-17

GitHub read-back after PR #955 and Gateway GH-005 confirms `main` is the protected default at `609115b2b27408377c120720f7988b88ee83ee50`. The former protected integration ref `research/reboot-core` has been deleted after its active E-007/E-002/M3-007 guidance was migrated by PR #955; Gateway result: [request #7726](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7726), execution [run #49996046570](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49996046570). The superseded `fix/issue-923-nightly-diagnostics-clean` ref was also deleted after its history was confirmed reachable from `main`; Gateway result: [request #7722](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7722), execution [run #49994689365](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49994689365).

PR #956 merged the process-health full-history calculation and the narrowly scoped owner-authorized T36 follow-up gate into `main` at `609115b2b27408377c120720f7988b88ee83ee50`. Its working branch was automatically deleted. The sole remaining non-default ref is `fix/issue-931-t36-host-assertion`, retained for the separate T36 host-assertion repair in progress. The older branch inventory above is a historical snapshot, not the live inventory.


## E-007 hidden-oracle custody preflight — 2026-12-27

- Issue #1192's generator, AES-GCM private-evidence archive, digest/provenance checks, and redacted public-output validator were merged by PR #1213 at `c70db697001594f553a1902ee9d332d432eed00a`.
- Protected workflow integration and PR-CI rehearsal are tracked by process Issue #1214 / PR #1215. The preflight is main-only and Gateway-authorized for Issue #1192; it requires `execution_authorized=false`, reports `qualification_eligible=false`, and cannot dispatch a model, cohort, controlled-host workload, or apply action.
- PostgreSQL remains the authoritative private reference-data store. The per-run encrypted evidence package is an audit/read-back artifact, not a separate oracle service or a qualification dataset; plaintext fixture material remains evaluator-only and is never published in the public repository or public workflow artifacts.
- The evaluator image and evidence package must both be verified private before sensitive material is stored. The host may upload and read back ciphertext by immutable digest; decryption, seed reproduction, and fixture verification occur only in the evaluator container.
- Issue #1192 remains open until the protected main-branch preflight succeeds and its redacted attestation/read-back evidence is recorded. This synthetic preflight does not satisfy M3's real scoring-data or model-qualification criteria; M3 remains in progress and no model is qualified.


## Gateway GH-001 result-protocol reconciliation — 2026-12-28

The first E-007 hidden-oracle dispatch (Gateway request #18187, target run #52171966563) was accepted by GitHub and its run ID was read back, but the authorization job failed closed because the validator still required the retired Mutation evidence comment shape. The live Gateway result uses a gateway-result:v1 JSON envelope, top-level GH-001 mutation_evidence, Status: dispatched, and read-back observation read.

PR #1219 merged the first status-label compatibility adjustment, but did not parse the current JSON result envelope or its read-back observation. Process issue #1220 was reopened for the remaining contract work. The complete parser/test/doc correction is tracked by PR #1221 and validates exactly one accepted POST, exactly one successful GET read-back, the target repository/workflow/main ref, request ID, workflow ID, run ID, and response digests. It retains the earlier result format for existing fixtures.

The original request's idempotency key was consumed and is not retried. After the complete validator correction merges, a new request ID/key will be used for a non-executing hidden-oracle preflight with execution_authorized=false. No model or cohort was dispatched by the failed first attempt.


## Gateway result publisher identity correction — 2026-12-28

The second fresh Gateway request (#18222) passed the generic guard and was dispatched with a successful HTTP 200 POST and GET read-back (target run #52174876160). Its result comment is published by github-actions[bot] using the repository workflow token; the comment envelope separately declares Gateway App: mojtaba-repository-automation[bot]. The validator still required the App login to be the GitHub comment author, so the protected authorization job remained in its result-comment poll.

The follow-up to Process issue #1220 accepts the actual current publisher github-actions[bot] only when the comment also declares the expected Gateway App identity, while retaining compatibility with legacy direct-App comments. Unrelated bot authors and workflow-bot comments missing the declared App identity are rejected. The request's idempotency key is consumed and will not be reused; after this correction merges, the next preflight uses a new request ID/key.

The target run remains non-executing. No hidden evidence, model, cohort, agent, or apply action has been executed by this attempt.


## Same-run Gateway App actor validation — 2026-12-28

The third preflight dispatch (#18231, target run #52176885786) confirmed the target run's \`actor\` and \`triggering_actor\` are both \`mojtaba-repository-automation[bot]\` (App bot ID 365439602) and the event is \`workflow_dispatch\` on \`main\`. The authorization job then failed because the target repository's \`GITHUB_TOKEN\` cannot read the private Gateway source repository; the Gateway source issue is not public to that token.

The authorization path now validates the same-run GitHub event instead of making a cross-repository API request. It requires the exact Gateway App actor and event sender, workflow-dispatch event, target repository, workflow ref/path, main ref, maintainer ID/login, source issue number, request ID, mode, execution flag, and run attempt. The hidden-oracle path also checks the target issue locally with the target repository's read-only token. It remains non-executing: \`execution_authorized=false\`, no model/cohort fields, \`execution_allowed=false\`, \`model_or_cohort_dispatched=false\`, and \`no_apply=true\`.

This uses the Gateway App installation identity as the cross-repository trust proof: the Gateway validates the owner-authored private request before dispatch, and the target workflow verifies that the current run was actually dispatched by that App. It requires no PAT, shared secret, or owner setup. A fourth request must use a new request ID/idempotency key after this validator change.
