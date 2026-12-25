# Main Default-Branch Migration

**Status: Complete**

## Default-branch migration completion snapshot — 2026-12-17 (historical; current closeout follows)

- GitHub repository metadata independently reports `default_branch=main`.
- Protected `main` is at `bd59db25d575ec281c1709b1685d23db5012d8ff`; protected `research/reboot-core` is at `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`.
- GitHub compare reports `main` 50 commits ahead and 0 behind `research/reboot-core`. All commits from the old integration ref are reachable from `main`.
- [PR #934](https://github.com/mojtaba-arvin/agent-native/pull/934) preserved the original integration history with merge commit `e2be5d6f629b9de1300cad627943494e15349070`.
- [PR #939](https://github.com/mojtaba-arvin/agent-native/pull/939) merged operational CI, task-gate, acceptance, and documentation alignment at `227f24ecc7293ccc875d8b88e3c5b537987599c3`.
- [PR #937](https://github.com/mojtaba-arvin/agent-native/pull/937) merged E-005 protocol-adapter documentation and regression tests at `bd59db25d575ec281c1709b1685d23db5012d8ff`.
- The default-branch change was executed by Gateway GH-026 in [Gateway Issue #7556](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7556). It changed only `default_branch`; Gateway and independent GitHub read-back both verified `main` and the exact target SHA `bd59db25d575ec281c1709b1685d23db5012d8ff`.

## History preservation

The original shared migration base was `f0ca627fef4392ebe538caaec6e66b50b76c3c98`.

- The original `main` integration line included `6dbd86b691fa0f915fbd28033770d6978bd8cfee`; preservation commit `6807eef334efe08457ddaeabdeec97bd480e26fa` connected that line to the shared base without rewriting either parent.
- The original target commit `6dbd86b691fa0f915fbd28033770d6978bd8cfee` is a two-parent merge whose tree `815e98d1430b70e5ec4a704833d05bb3af543760` is identical to its second parent `ff626effaa7c2c490407e56060b23ef02fc04400`, already reachable from the integration line.
- Preservation merge `6807eef334efe08457ddaeabdeec97bd480e26fa` has parents `f0ca627fef4392ebe538caaec6e66b50b76c3c98` and `6dbd86b691fa0f915fbd28033770d6978bd8cfee`.

No existing commit or protected ref is rewritten.

## Governance and CI

- Both active rulesets remain enabled with no bypass actors.
- Both protected refs retain PR-only updates, resolved review threads, required status checks `gate` and `acceptance`, deletion protection, and non-fast-forward protection. Both allow merge and rebase.
- The `m3-evaluator` Environment branch policy names `main`. GitHub read-back verifies the policy name and environment, but does not expose per-policy branch/tag type.
- Active GitHub Actions workflow branch filters, checkout refs, evidence lookups, task-gate targeting, and T19 acceptance now target `main`.
- The standard `task-gate.yml` listens for PRs targeting `main`. The temporary `task-gate-repair.yml` was used only for the owner-authored migration PRs while the old default branch prevented the new protected workflow from activating; it is removed in this closeout PR.
- Required CI on PR #939 passed: `gate`, `acceptance`, commit-message, commit identity, deterministic Layer 0, Layer 1 native/container/database validation, security, recovery, immutable image validation, and Go/Rust gates. Non-required exact-image T02 execution was tracked separately and is not represented as a required status check.

No force-push, direct protected-branch update, or protection bypass was used. The Gateway operation changed only the repository `default_branch` field after exact current-default and target-SHA preflight, then independently read back the unchanged `main` ref and the new default.

## Gateway capability and installation

- Guarded default-branch update GH-026 merged in [Gateway PR #7549](https://github.com/mojtaba-arvin/github-agent-gateway/pull/7549), merge commit `e11e3affb8dfa1ec61d2db27e5eb6b257f3c1477`, Gateway version `0.1.0-rc.7`.
- The Agent Native App installation was qualified against that exact immutable source in [Gateway Issue #7554](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7554): `administration:write`, `actions:read`, `contents:write`, and `pull_requests:write` were verified; attestation digest `f94bd56c53fe2a65b538e54e80d3f002b99f7cb211340a52c10350a128871fdc`.
- The target repository's local Gateway skill/config lock and Bootstrap manifest remain pinned to qualified `0.1.0-rc.5`; upgrade to rc.7 remains a separate managed-template PR. The default-branch operation was executed by the central Gateway and backed by the rc.7 App qualification.

## Remaining branch lifecycle

The E-007 manual pilot runbook, dispatch envelope, runner guard, evaluator setup, and regression tests have now been migrated to `main`. The old `research/reboot-core` ref has no unique commits (93 behind, 0 ahead) and no remaining active workflow dependency. It is eligible for exact-SHA Gateway GH-005 retirement after the migration PR is merged and a fresh linked-work/ruleset/active-run preflight passes.

The remaining obsolete migration branches are being audited against the current default SHA, merged PRs, branch-specific file content, open issues, and active workflow references. Delete only refs with no unique useful content or active dependency, using Gateway GH-005 and exact expected SHAs. The superseded operational-alignment attempt contains unmerged E-007 documentation changes and an obsolete Gateway pin; those changes are not to be merged into the process migration.

## Completion evidence

The default branch migration is complete: current default is `main`, all prior integration history is reachable, required rulesets remain active, Environment policy names `main`, operational CI/docs target `main`, and Gateway GH-026 independently verified the exact default-branch and target-SHA read-back. The remaining work is limited to managed Gateway pin refresh and evidence-based cleanup of superseded branches; neither changes the completed default-branch migration.


## E-007 branch-reference migration and legacy-ref retirement — 2026-12-17

The former E-007 branch dependency has been removed from active execution:

- New manual E-007 dispatches use `main`; the previous run record remains historical evidence.
- The local factorial runner validates `main` as its only accepted ref.
- The evaluator setup and README describe the Environment policy as `main`, consistent with the live migration closeout record above.
- The synthetic topology workflow already targets `main`.
- Regression tests assert the new contract.

The E-007 model cohort remains manual, Gateway-authorized, no-apply, and disabled until the existing owner-controlled gates are satisfied. Changing the ref does not dispatch a model or authorize apply.

At the live inventory checkpoint, `main` was `556152549bbd52c1a664f3c78867f6131c8a9c6f`; `research/reboot-core` was `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`, with 93 commits behind and zero ahead. The ref remains protected pending guarded GH-005 retirement; it is not deleted by this PR. The archived branch inventory remains a historical snapshot until a separate owner-authorized state update records the terminal GH-005 result.


### Post-PR #946 live comparison — 2026-12-17

After PR #946 merged, GitHub read-back reports `main` at `41b32f63bcfa6b1c81557f766a04dcb66665dfec`. The protected legacy ref remains at `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`; compare reports zero commits ahead and 103 behind. The 93-behind figure above is the earlier checkpoint and is superseded by this current comparison. The active PR inventory and guarded deletion sequence are maintained in `research/archive/project-control-2026-12-26/BRANCH_INVENTORY.md`.


The archived `research/archive/project-control-2026-12-26/BRANCH_INVENTORY.md` and `research/archive/project-control-2026-12-26/HANDOFF.md` are frozen historical artifacts and were intentionally left unchanged by this migration PR. Do not treat their old snapshots as the live branch inventory or current handoff. Use this governance record, the live GitHub branch/PR APIs, and the exact-SHA Gateway GH-005 preflight for current branch decisions.


### Environment policy read-back — 2026-12-17 (GH-019)

The `m3-evaluator` Environment has ID `27838139012` and configuration SHA-256 `aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`. Its branch-policy rule (ID `76443400`) uses custom deployment branch policies; the active policy ID `71303783` is named `main`. `can_admins_bypass=false`; no wait timer or required reviewers are configured. GitHub does not expose branch-versus-tag policy type in read-back (`branch_policy_types_read_back=false`), so that dimension remains explicitly unverified.


### Current live comparison — 2026-12-17 (after PR #953)

- Default branch: `main`, independently read back at `7e854f9e33edc63172a3bf8108508a31f5e552ba`.
- Protected legacy ref: `research/reboot-core`, SHA `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`.
- GitHub compare reports `main` 114 commits ahead and zero commits behind the legacy ref. The legacy ref contains no unique commits.
- The active E-007 dispatch/runbook/runner/evaluator instructions and E-002 paired/Rust/Go evidence workflows now target `main`. The nightly/pending-index recovery changes are integrated by PR #953.
- The legacy ref remains protected pending a separate exact-SHA Gateway GH-005 preflight and deletion. This PR does not delete it.


### Current live comparison — 2026-12-17 (after PR #955)

- Default branch: `main`, independently read back at `6bb6d48aab1a7363bf14046d59674d5c0f5a7bf6`.
- Protected legacy ref: `research/reboot-core`, SHA `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`.
- GitHub compare reports `main` 146 commits ahead and zero commits behind the legacy ref; the legacy ref contains no unique commits.
- [PR #955](https://github.com/mojtaba-arvin/agent-native/pull/955) merged the active E-007/E-002/M3-007 guidance migration to `main`.
- Four unprotected superseded working refs are undergoing exact-SHA GH-005 cleanup. The protected legacy ref is intentionally excluded until its active protection rule is separately authorized for retirement.


### Current live closeout — 2026-12-17 (after PR #955 and GH-005)

- Default branch: `main`, independently read back at `f96e88493c98b7e57440c37c8b8033ecd7d64250` at this closeout checkpoint.
- [PR #955](https://github.com/mojtaba-arvin/agent-native/pull/955) merged the active E-007/E-002/M3-007 guidance migration to `main`.
- The former protected `research/reboot-core` ref was deleted through exact-SHA Gateway GH-005 after the active guidance migration and live linked-work/active-run preflight. Gateway request [#7726](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7726) completed successfully in [run #49996046570](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49996046570).
- The superseded `fix/issue-923-nightly-diagnostics-clean` ref was deleted through exact-SHA GH-005 because it had zero commits ahead and its history was already reachable from `main`. Gateway request [#7722](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7722) completed successfully in [run #49994689365](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/49994689365).
- At this checkpoint, the live branch inventory contained protected `main` and the working branch for PR #956.

### Post-PR #956 merge and T36 follow-up — 2026-12-17

- PR #956 merged through the normal PR path at merge commit `609115b2b27408377c120720f7988b88ee83ee50`; its required checks passed and its working branch was automatically deleted.
- PR #956 completed the full-first-parent-history ratio calculation and added the narrow owner-authorized T36 acceptance-path exception. It did not itself change `acceptance/T36.sh`.
- The separate owner-authored T36 host-assertion repair is being carried on `fix/issue-931-t36-host-assertion`. The branch is retained only until its PR is merged and the nightly acceptance suite is re-run.
- The repository's current live branch inventory is available from GitHub; the machine-maintained branch inventory and handoff remain historical snapshots.

The archived `research/archive/project-control-2026-12-26/BRANCH_INVENTORY.md` and `research/archive/project-control-2026-12-26/HANDOFF.md` remain historical snapshots; use the live GitHub branch/PR APIs and exact-SHA Gateway results for current lifecycle decisions.
