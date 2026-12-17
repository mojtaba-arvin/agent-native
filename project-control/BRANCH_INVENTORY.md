# Branch and unique-artifact inventory

**Inventory date:** 2026-12-17  
**Default branch:** `main`  
**Default SHA:** `556152549bbd52c1a664f3c78867f6131c8a9c6f`  
**Method:** live GitHub branch enumeration, open-PR inventory, exact commit comparisons, and direct ref read-back.

## Live refs

| Branch | Exact head | Protection | Relation to `main` | Disposition |
|---|---|---|---|---|
| `main` | `556152549bbd52c1a664f3c78867f6131c8a9c6f` | Protected | Default | PRESERVE |
| `fix/issue-923-gateway-only-event-paths` | `16fa0df9172d5cf58f22284424d4c89f27dbb4d5` | Unprotected | 6 commits ahead, 0 behind | MERGE via [PR #946](https://github.com/mojtaba-arvin/agent-native/pull/946); keep until merged, then verify automatic deletion |
| `research/reboot-core` | `580e1d9c6af08c1784b2a9e8f6333f4943670cf0` | Protected | 0 commits ahead, 93 behind | DELETE after this migration PR is merged and exact-SHA Gateway GH-005 preflight succeeds |

The open-PR inventory at this checkpoint contains PR #946 only. Its branch is active work and is not eligible for deletion. PR #945 is merged at the current `main` SHA. The default-branch workflow and E-007 runner/documentation now target `main`.

## Legacy research ref disposition

The former integration ref `research/reboot-core` contains no commits absent from `main` (compare: 93 commits behind, 0 ahead). The following dependencies were migrated:

- E-007 manual pilot runbook and dispatch envelope now select `main`.
- `experiments/e007/run_factorial_pilot.sh` rejects any ref other than `main`.
- The E-007 evaluator setup and README describe the `m3-evaluator` Environment branch policy as `main`.
- The synthetic evaluator workflow already filters and validates `main`.
- Regression tests now assert the active E-007 dispatch path uses `main`.

Historical run IDs and commit provenance remain historical evidence; they do not establish an active dependency on the old branch. No E-007 model dispatch or apply operation is authorized by this documentation migration. The existing `execution_allowed=false` gate remains unchanged.

## Required closeout

1. Merge PR #946 only after all required checks pass on its exact current head.
2. Merge this documentation/runner migration PR and verify its post-merge checks.
3. Re-read the complete branch and open-PR inventories, exact default SHA, the old ref, rulesets, branch protection, linked Issues, and active workflow runs.
4. Retire `research/reboot-core` only through Gateway GH-005 with exact expected branch SHA `580e1d9c6af08c1784b2a9e8f6333f4943670cf0`, current default SHA, and `lifecycle_disposition=DELETE`. Do not bypass or weaken protection to make deletion possible. If GH-005 rejects the protected ref or a matching ruleset, record the exact policy blocker and resolve it through the registered Gateway governance capability before retrying.
5. Verify the ref is absent and update this inventory with the terminal Gateway request and final two-ref/one-ref inventory.

No branch history was rewritten. No unique commit or artifact is being discarded.