# v0.1 execution and branch disposition — 2026-12-02

Tracking issue: [#577](https://github.com/mojtaba-arvin/agent-native/issues/577). This is a dated audit snapshot, not a second task tracker. GitHub Issues remain authoritative for task status; exact run manifests and merged source SHAs remain authoritative for acceptance evidence.

## Verified integration state

- Integration/default branch: `research/reboot-core`
- Initial audit SHA: `e94c8ccda800dbf32457bbbef5ddbd0d712562e9`
- Current integration HEAD after PR #570 and #574: `1c19061742167a69fbfdedfdb8d5a636de71048b`
- Current inventory after #570/#574 merges and closure of #573/#575: 160 branches (100 on page 1, 60 on page 2), 0 open PRs.
- Merged documentation PRs: #570 (execution sequence/branch audit) and #574 (Go supervisor design note). #573 and #575 were closed without merging.
- No runtime is selected. D-0016 remains **No Selection**; D-0015 and all registered thresholds are unchanged.

## Work remaining

| Track | Current state | Next required work |
|---|---|---|
| #483 Rust Attempt 1 | 5/7. Gates 1–3 merged; Gate 4 accepted with six proofs on PR #515. | Candidate-local Gate 5 E2E, Gate 6 PostgreSQL crash/restart/recovery, Gate 7 raw traces + immutable provenance manifest. |
| #483 Go Attempt 2 | Not started. | Start only after Rust reaches 7/7 and the escalation rules permit continuation. Repeat all seven gates; then paired Rust/Go semantic and trace parity. |
| #568 Go Option A | Open; Go implementation has not yet been shown to conform to the normative atomic reservation/callback contract. | Trace both mutation routes; implement/prove unique reservation, owner-only transaction-bound callback, replay/conflict audit, concurrency, rollback and crash/retry. Must be resolved before Go Gate 5 acceptance. |
| #514 lifecycle readiness | 7/10 children complete. Remaining #556, #565, #566. | Implement both real supervisors and live execution-handle registries; then equivalent health/readiness/metrics/redaction. #565's design note merged in #574, but #565 remains open for implementation. Close parent only after exact-head evidence is merged. |
| #484 controlled cohort | Blocked. | Requires accepted #483, completed #514, and #571's controlled host, equivalent PostgreSQL setup, generator calibration, and immutable preregistration. Then run the unchanged 10 × 5,000-request cohort and apply D-0015. |
| #571 host/preregistration | Newly tracked; not started. | Prepare host and draft preregistration in parallel, but freeze exact source SHAs and dispatch only after #483 and #514 are accepted. |
| #476 nightly | Open; scheduled startup failures continue. Latest paired scheduled runs created zero jobs. | Restore scheduled job startup, then collect seven consecutive successful nightly runs on exact source SHAs. Push CI does not count. |

## Correct execution order

1. Finish Rust Attempt 1 Gates 5 → 6 → 7. Preserve the three-attempt budget and stop/escalate after two consecutive Gate 6 rejections.
2. In parallel where dependencies allow, implement #556 Rust and #565 Go supervisors. They are product-readiness work under #514 and do not replace #483 workload gates.
3. Complete #566 only after both supervisors expose stable observable lifecycle state; prove equivalent signals and redaction.
4. Only after Rust 7/7 and permitted continuation, start Go Attempt 2 and repeat all seven gates. Resolve #568 before accepting Go Gate 5.
5. After both candidate Attempts pass, perform paired semantic/trace parity on identical fixtures, schedule and seeds.
6. Unblock #484 only after #483 and #514 are both accepted, the controlled host exists, and preregistration is committed.
7. Keep #476's nightly acceptance streak as a separate continuous gate. It cannot be substituted with push CI.

## Branch disposition

No branch was deleted, force-updated, or merged merely because its name matched an issue. After merging #570 and #574 and closing #573/#575, the current inventory has 160 branches and zero open PRs. The audited #483/#484/#556/#565 branches are not under active PR review.

### #556 Rust supervisor branch

- Branch: `feat/issue-556-rust-job-supervisor`
- Head: `f5ebd0d8dee52fc840ad487b10feb500ea19e6d5`
- Compared with integration base: 8 commits ahead, 27 behind; diverged.
- Changed paths: `experiments/e002/rust/src/storage.rs`, `experiments/e002/rust/src/v01_http.rs`, `experiments/e002/rust/src/v01_product.rs`, `research/e002-rust-job-supervisor.md`, `research/e002-rust-v01-http-postgres.md`.
- Source review from the prior branch audit found PostgreSQL cancellation/worker-stop storage and HTTP-test changes, but no complete general job claim/lease execution loop, generation-bound live-handle registry, or service lifecycle startup.
- **Disposition:** preserve as a source of potentially reusable commits; do not merge wholesale. Rebuild #556 on a clean branch from the current integration SHA, port only reviewed changes still needed, and implement/test the missing supervisor lifecycle. Re-evaluate the old branch after the replacement is merged; do not delete it before commit-level reconciliation.

### #565 Go supervisor branch

- Branch: `feat/issue-565-go-job-supervisor`
- Head: `4109f0c6f31774dc9f0a129b66c918b0b6f5f26a`
- Compared with current integration base: 1 commit ahead, 24 behind; diverged.
- Its only changed path is `research/e002-go-job-supervisor.md`; the design content was ported and merged via PR #574, with a clarification and test on the clean-base branch. Issue #565 was reopened because its actual Go supervisor implementation remains outstanding.
- **Disposition:** retain this original branch as historical source until #572's commit-level audit; do not treat it as implementation progress or delete its unique original commit merely because the document was ported.

### Historical #483 implementation branches

The prior exact-base comparison found these branches substantially diverged from the integration line: `feat/issue-483-harness` (5 ahead / 194 behind), `feat/issue-483-pr-a-current-base` (41 / 135), `feat/issue-483-pr-b-postgres-production-wiring` (36 / 131), `feat/issue-483-postgres-async-lifecycle` (20 / 152), `feat/issue-483-rust-control-plane` (6 / 179), `research/issue-483-lifecycle-idempotency-slice` (35 / 135), and `test/issue-483-harness-current` (3 / 187). The accepted work is already represented by merged PRs #513, #515, #553, #561 and #562. **Disposition:** do not merge or delete these historical branches by pattern. The next Gate 5–7 work must start from the current base; any additional cherry-pick requires commit-level review and proof it is not already merged.

### #484 cohort-preparation branches

- `feat/issue-484-analysis-prep`: 5 commits ahead / 166 behind; changes only `experiments/e002/t02/README.md` and `analyze_cohort.py`.
- `prep/issue-484-analysis-current-base`: 6 ahead / 144 behind; changes the T02 README, analyzer, and analyzer tests.
- The target branch already contains byte-identical T02 README/analyzer content from the current-base prep branch, but not its 128-line analyzer test. A clean-base test-only port was attempted in #575; the acceptance gate correctly rejected it because #484 is still labelled `blocked`. #575 was closed without merging; its clean port branch and both original prep branches are preserved.
- **Disposition:** do not merge wholesale or delete. Reintroduce the regression test only when #484 becomes eligible; reconcile all remaining commits under #572.

### Repository branch hygiene

Issue [#572](https://github.com/mojtaba-arvin/agent-native/issues/572) tracks the lossless default-branch migration and legacy-ref retirement as a separate, non-blocking governance workstream. A fresh compare after #570/#574 shows `research/reboot-core` is 528 commits ahead and 1 commit behind `main`; the refs are diverged. Current inventory is 160 branches and zero open PRs. Both refs have active rulesets, but they differ: `research/reboot-core` requires PRs, resolved review threads, and required `gate` + `acceptance` checks; `main` currently blocks only deletion and non-fast-forward updates. This is not a fast-forward migration. The branch-policy document's stale 131-ahead count has been corrected. Issue #572 now tracks lossless main-default migration, ruleset/workflow verification, full ref inventory, and evidence-based branch retirement. Do not switch the default, rewrite either ref, or delete historical branches as part of v0.1. Historical branch names are not automatically approved for new work.

## Scheduled CI evidence

Latest scheduled pair observed on 2026-12-01 UTC, both against `e94c8ccda800dbf32457bbbef5ddbd0d712562e9`:

- Agent Native CI: run [46745893255](https://github.com/mojtaba-arvin/agent-native/actions/runs/46745893255), `startup_failure`, zero jobs.
- nightly-acceptance: run [46743910415](https://github.com/mojtaba-arvin/agent-native/actions/runs/46743910415), `startup_failure`, zero jobs.

These are workflow startup failures, not application test results. They do not count as nightly passes or product failures. Seven consecutive successful scheduled nights have not been established.

## Guardrails unchanged

- Attempt budget remains three; only a rejected full-DoD Attempt consumes one.
- Two consecutive Gate 6 rejections require Protocol Owner escalation.
- Six Gate 4 proofs remain mandatory.
- No scoring before #484; no runtime selection before full D-0015 decision rule.
- WASI/BEAM and the broader E-002 four-candidate work remain outside the T02 Rust/Go cohort.
- No branch history rewrite, force-push, or bulk deletion is authorized by this audit.
