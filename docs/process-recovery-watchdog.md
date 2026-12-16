# Process Recovery and Watchdog Decision

**Status:** Accepted architecture decision (2026-12-16)  
**Related issues:** [Agent Native #928](https://github.com/mojtaba-arvin/agent-native/issues/928), [scheduled streak #476](https://github.com/mojtaba-arvin/agent-native/issues/476), [zero-job startup investigation #923](https://github.com/mojtaba-arvin/agent-native/issues/923), [Gateway watchdog #7506](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7506).

## Decision

Recovery must not depend on the next cron occurrence. The 03:17 UTC nightly schedule remains a periodic acceptance/evidence requirement, not the recovery trigger or control plane.

- **Agent Native** owns acceptance semantics, task-gate rules, and process-health measurements.
- **GitHub Agent Gateway** owns independent workflow observation, missed-run detection, recovery orchestration, bounded retry, dispatch, and audit.
- Agent Native exposes an independently dispatchable recovery/preflight workflow. It must not depend on the failed run's jobs, artifacts, outputs, or runner.
- Gateway observes workflow lifecycle events where available and reconciles them with a periodic watchdog. It detects startup_failure/zero-job runs and expected scheduled runs that did not appear within a grace window.
- Recovery is dispatched immediately through the authorized Gateway GitHub App. A manual/recovery run is never counted as a scheduled-night pass.
- Retry is idempotent, bounded, and classified: transient startup/platform failures may be retried with exponential backoff; permission, configuration, deterministic test, and code failures are diagnosed/escalated rather than blindly retried.
- Alternate runners are used only if already provisioned, authorized, and materially independent. No paid capacity is provisioned without explicit approval.
- The watchdog records repository, workflow, ref, source SHA, event, run ID, attempt, conclusion, job count, timestamps, decision, dispatch, and terminal outcome. Watchdog failure itself must be observable and escalated.

## NEW_WORK_PAUSED invariants

NEW_WORK_PAUSED remains authoritative. This decision permits only the process/recovery work already allowed by the existing task gate. It does not authorize product implementation, merging non-process PRs, weakening required checks, changing protected task-gate policy, or clearing the pause.

Pause release remains a separate owner-authorized Gateway GH-025 operation after sustained, source-SHA-bound acceptance and process-health evidence. Neither a manual dispatch nor one successful recovery run is sufficient to clear the pause.

## Required verification

Test zero-job startup failure, transient startup failure, missed scheduled run, duplicate/out-of-order events, rate limiting, retry exhaustion, permission/configuration failure, recovery failure, and pause preservation. Verify a qualifying failure can trigger recovery without waiting for cron and that scheduled evidence semantics remain unchanged.

## Non-goals

- Replacing the seven-consecutive-scheduled-night requirement with push/manual runs.
- Automatic pause release.
- Infinite retries or unbounded dispatch.
- Silent addition of paid infrastructure.
