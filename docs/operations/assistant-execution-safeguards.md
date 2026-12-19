# Assistant-led execution safeguards

**Status:** Historical retrospective through 2026-11-18. This document records process lessons from earlier assistant-led repository work; it is not a statement of current workflow or roadmap status.

## Failure modes and corrective safeguards

| Mistake | Observable consequence | Corrective safeguard |
|---|---|---|
| I pinned a runner to the PR #31 feature-head SHA after squash merge instead of the resulting integration SHA. | The workflow checkout was not guaranteed to contain the pinned commit; PR #32 was required to realign pins. | Verify commit reachability from the exact post-merge checkout. After squash, pin the new integration SHA; preserve a feature SHA only with an explicit merge commit. |
| I updated dispatch manifests in closely spaced integration changes. | Push-triggered E-007/E-010 runs were cancelled or superseded before producing valid repeat evidence, including runs 44260499142, 44260499159, and 44260660103. | Treat every manifest edit as an experiment launch. Wait for the current run to finish, make one manifest change, and verify exactly one resulting run. Do not bundle manifest changes with normal implementation or documentation commits. |
| I relied on a stale conversational PR-status summary for PR #23. | I described it as open although GitHub showed it had already merged into the E-007 research branch. | Re-read live PR state, merge SHA, base/head, and changed files before every status report or merge decision. Memory and history summaries are navigation aids, not authoritative state. |
| I accepted `runner_result_missing` as a sufficiently useful evaluator diagnosis without checking whether child-process stderr was retained. | Second Light 44260660138 failed before a model request, but its actual subprocess startup error was lost. | PR #34 added bounded stdout/stderr, argv, cwd, interpreter, exit code, timing, and hashes to a private artifact. A missing run record with nonzero exit is a distinct `runner_process_failed` class. |
| I updated progress/evidence notes before always rechecking whether the workflow had completed. | Some “in progress” statements became stale within the same work window. | Before publishing status, query the current workflow run and artifact state; record exact timestamps and run IDs. |

## Limits

These are process defects with observable consequences. The safeguards reduce recurrence; they do not prove that a real-model lifecycle succeeds. Workflow completion, successful preflight, or preserved subprocess diagnostics are not substitutes for a valid lifecycle trace and independently adjudicated evidence.

## Current mandatory command-generation policy

The historical safeguards above are supplemented by the current, test-enforced [Verified command and script execution policy](verified-command-execution.md). Before sharing an executable repository URL, resolve the exact path and full revision from live GitHub state, read the file at that revision, inspect its effects and dependencies, and fail closed on 404. Never infer a filename or describe a full-run launcher as preflight-only. The T02 installer incident and its exact verified path/effect classification are documented in that policy.
