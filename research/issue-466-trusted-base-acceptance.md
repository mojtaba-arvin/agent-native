# Trusted-base task and research acceptance harness

**Research issue:** #466  
**Assessment date:** 2026-11-30

## Problem

A required acceptance check must not let a pull request replace the decision logic or oracle used to evaluate that same pull request. The previous `task-acceptance.yml` checked out the PR head and executed `scripts/task_acceptance.py`, `scripts/run_research_test_suites.py`, and (for task PRs) `acceptance/Txx.sh` from that untrusted checkout. A PR could therefore alter its own gate helper or acceptance script.

The separate `task-gate.yml` already checks out the trusted base branch before running `scripts/task_gate.py`; it is intentionally unchanged by this issue.

## Trust model after the change

- The PR checkout is the subject under test. It is the working directory for code, changed test discovery, and the code exercised by acceptance.
- A second checkout pins the exact `github.event.pull_request.base.sha` into `base/`, with `persist-credentials: false`.
- The decision helpers `task_acceptance.py` and `run_research_test_suites.py` are executed from `base/`, while the current working directory remains `pr/`. Thus the trusted helper reads PR changed paths and runs PR-head tests without loading its own implementation from PR code.
- Task acceptance scripts are resolved from `base/acceptance/Txx.sh`, not from the PR head. A task oracle must be merged into the base before the implementation PR can use it.
- Both checkouts have credentials disabled. The workflow retains read-only permissions and receives no secrets.

## Scope and limitations

This change hardens the task/research acceptance harness. It does not make self-authored PR tests equivalent to hidden independent oracles, and it does not replace the separate disposable evaluator sandbox required by Issue #15. Research acceptance still runs deterministic PR-head test files; evaluator custody and hidden-oracle isolation remain separate requirements.

## Verification

`scripts/test_trusted_acceptance_harness.py` checks that the workflow:
- checks out the exact base SHA with credentials disabled;
- invokes decision helpers from `../base/scripts/`;
- resolves task acceptance scripts from `../base/acceptance/`; and
- leaves the already base-trusted `task-gate.yml` unchanged.

The exact-head CI and acceptance workflow are the final verification. No production authorization or agent cohort is enabled by this change.
