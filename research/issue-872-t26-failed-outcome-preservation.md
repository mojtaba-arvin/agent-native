# T26 failed-outcome preservation

## Invariant

E-009 compaction may combine repeated successful outcomes only when their request identity is collision-safe. Failed outcomes are evidence of distinct attempted positions and must remain individually visible, even when the same tool request fails repeatedly.

## Key design

- Successful request identities remain structured tuples, so a request name and normalized arguments cannot collide with an unrelated serialized key.
- Failed outcomes use an explicit `failed:<position>` key. The position is unique within the original ordered outcome list and is not derived from an error message that may repeat.
- Failed outcomes are never assigned `repeat_count`; their individual diagnostics and order remain observable.

## Regression coverage

The E-009 regression test exercises repeated failures and asserts that both diagnostics survive independently. The T26 acceptance script checks the explicit failure marker and the behavioral test name. The CI harness invokes the unchanged `acceptance/T26.sh` on the exact PR head.

## Evidence

- Implementation: PR #876, merged on 2026-12-14.
- Exact-base CI: run [#49328881932](https://github.com/mojtaba-arvin/agent-native/actions/runs/49328881932) on base SHA `605e490c088af0589d6f3b48a068dcc30a78b1f4`.
- T26 acceptance harness: PR #878; its research-issue acceptance run is [#49358897505](https://github.com/mojtaba-arvin/agent-native/actions/runs/49358897505).
- The attempted acceptance-script rewrite in PRs #873 and #875 was rejected by the task gate and is not part of the accepted implementation.

This note records the failure-preservation invariant and validation provenance. It does not change model selection, budgets, provider behavior, or any acceptance/gate file.
