# Agent Native execution checkpoint

**Snapshot date:** 2026-12-16 UTC (historical snapshot)  
**Default branch at snapshot:** `research/reboot-core`  
**Default SHA at snapshot:** `266b8f19003243c180af443e1dfc5ac77a65ad2f`  
**Current default branch (2026-12-17):** `main`  
**Current default SHA (2026-12-17 live read-back):** `609115b2b27408377c120720f7988b88ee83ee50`

This is a test-backed evidence overlay for the current roadmap. It deliberately does not mutate frozen project-control state, preregistration, decision-event, or run-ledger files.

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

## Frozen project-control dependency and pause

The repository's task files still show the following snapshot:

- CP-010: `in_progress` despite merged PR #309.
- M3-008: `in_progress` despite merged PR #181 and its post-fix artifact.
- M3-007: `pending`, dependent on M3-008.
- M3-001: `blocked` on protected hidden-oracle custody and an independent evaluator.
- M3-002: `pending`, dependent on M3-001.
- M4-001/M4-002 and M5-001/M5-002 remain pending behind M3-002.

`project-control/STATE.json` still names M3-008 as active. The task gate freezes this file and does not provide an authorized mutation path for it. Dispatching M3-007 now would bypass the recorded M3-008 dependency. No state file has been edited and no task dependency has been silently changed. Issue #298 is reopened to track this boundary.

`NEW_WORK_PAUSED=true` remains active. After PR #913 merged, refresh-pending-work runs #49720895561 and #49720895974 both ended in `startup_failure` before jobs started. These are not successful nightly runs and do not clear the pause. PR #902 remains held; GH-020 request #6923 has been submitted to refresh its branch to the new default, but its preview is pending and merge remains prohibited by the pause.

## Roadmap disposition

- M3 remains in progress; no M3 exit criterion is claimed verified.
- C3 remains pending.
- No model is selected or qualified.
- No hidden-oracle evaluation, paid API, GPU spend, or apply action is claimed.
- M3-007 v2 verification/trial waits for an owner-authorized reconciliation of the frozen M3-008 dependency state.
- M3-001 requires protected hidden-oracle custody and independent evaluation before M3-002 can begin.
- M4 and M5 remain dependency-blocked; no premature implementation is started.

## Branch inventory at snapshot

- `research/reboot-core`: former protected default at the 2026-12-16 snapshot, SHA `266b8f19003243c180af443e1dfc5ac77a65ad2f`; no longer the default. E-007 dispatch and runner dependencies have since moved to `main`; guarded retirement is tracked in `project-control/BRANCH_INVENTORY.md`.
- `main`: protected legacy branch at the 2026-12-16 snapshot; it became the verified default on 2026-12-17.
- `docs/issue-13-document-protocol-adapters`: open PR #902 head; retained.
- `research/issue-13-protocol-adapters`: ancestor of PR #902; retained until its content is merged or explicitly resolved.

The obsolete T02 branch and merged PR #913 branch have been deleted. No direct default-branch push, force push, ruleset bypass, or content discard was used.


## Live branch lifecycle closeout — 2026-12-17

GitHub read-back after PR #955 and Gateway GH-005 confirms `main` is the protected default at `609115b2b27408377c120720f7988b88ee83ee50`. The former protected integration ref `research/reboot-core` has been deleted after its active E-007/E-002/M3-007 guidance was migrated by PR #955; Gateway result: [request #7726](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7726), execution [run #49996046570](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49996046570). The superseded `fix/issue-923-nightly-diagnostics-clean` ref was also deleted after its history was confirmed reachable from `main`; Gateway result: [request #7722](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7722), execution [run #49994689365](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49994689365).

PR #956 merged the process-health full-history calculation and the narrowly scoped owner-authorized T36 follow-up gate into `main` at `609115b2b27408377c120720f7988b88ee83ee50`. Its working branch was automatically deleted. The sole remaining non-default ref is `fix/issue-931-t36-host-assertion`, retained for the separate T36 host-assertion repair in progress. The older branch inventory above is a historical snapshot, not the live inventory.
