# V1 Plan (rules only)

Goal: one production-usable service on PostgreSQL: CRUD, list, jobs, capability tokens, single node. Out of scope until v0.1 ships: multi-node, E-011, WASI, BEAM, host-language handlers, auto-apply in production.

This file holds rules only. It holds no status, no task table and no progress notes.

## 1. Single sources of truth

| What | Where | Never |
|---|---|---|
| Task list, status, dependencies, attempts | GitHub Issues with label `v1`; each issue has one unique `Task: Txx` body field; legacy `[Txx]` title prefixes remain a temporary fallback during migration | in any file |
| Rules | this file, read from the base branch | from your own branch |
| Done-ness of a task | `acceptance/Txx.sh` passes on the merged head | by someone's claim |
| Enforcement | `task-gate` and `task-acceptance` workflows on the base branch | by agent discipline alone |

Read the rules from any branch with:

```bash
git fetch origin main
git show origin/main:docs/V1_PLAN.md
```

A branch that lacks this file is not an excuse. Merge `origin/main` into it, or read the file as above.

## 2. Resume protocol (no plan needs to be re-given)

Open the issue list with label `v1` and state open (via the host's issue browser or API; `gh` is not required).

Pick the lowest-numbered open task whose `Depends:` tasks are all closed and that is not labeled `blocked`. Parallel agents: claim by assigning yourself and commenting "claimed" first. If it is already assigned to someone else, pick the next one.

Open the issue list with label `v1` and state open (via the host's issue browser or API; `gh` is not required). Resolve each task from its unique `Task: Txx` body field; use a legacy `[Txx]` title prefix only when the body field is absent during migration. Then read Outputs, Acceptance script and Recovery. Issue titles follow `docs/issue-title-convention.md`; never put the task identifier in the title.

Work on a branch `task/Txx-short-name` created from `origin/main`.

## 3. Task contract

Every v1 task issue has exactly one well-formed `Task: Txx` body line, Outputs, a `Depends:` line, an `Attempt budget:` line (default 3), Recovery, and exactly one label `kind:code|docs|decision|research|process`. During migration, a legacy `[Txx]` title may supply the ID only when the body has no `Task:` line; conflicting, duplicate, malformed, or ambiguous IDs fail closed. Titles follow `docs/issue-title-convention.md`.

Every product, documentation, decision, or research task has an `acceptance/Txx.sh` script. A `kind:process` task may omit that script only for (a) workflow or task-gate maintenance that adds or updates automated tests for the changed enforcement behavior, or (b) a rules-only PR that changes exactly `docs/V1_PLAN.md` as described in section 8. Such process PRs still require `Task: Txx`, an open v1 issue, closed dependencies, and a passing task gate.

Order per task, always in separate PRs when an acceptance script is required:

**PR A:** only `acceptance/Txx.sh`. It must fail meaningfully on the current base and explain the missing behavior. The required `acceptance` status check passes PR A only when that expected failure is observed; if the script passes on the unchanged base, PR A fails. Merge PR A.

**PR B:** the implementation. PR body starts with `Task: Txx`. The acceptance script must pass in CI.

A task closes when PR B merges. Close the issue with `Closes #N` in the PR body.

## 4. Measuring progress

Progress is computed, never written:

- Tasks: closed issues with label `v1` / total issues with label `v1` (query the host's issue list).
- Product proof: the nightly acceptance run on the base branch (T19), listing which `acceptance/*.sh` pass.
- Process health: ratio of docs and state files in the last 50 merged commits, computed by T19.

Do not write status tables, handoff notes, progress logs or summaries into the repository. Put findings in the issue comment or the PR body.

## 5. Anti-bureaucracy rules (enforced by task-gate)

No docs-only PR for a `kind:code` task. A code task must change product or test files.

Live task state is maintained in GitHub Issues, Pull Requests, Projects, and Milestones. Immutable experiment preregistrations, decision-event integrity records, and run evidence live under `research/registry/`; only authorized `kind:decision` changes may append to the decision-event chain. Historical project-control snapshots are archived under `research/archive/` and are not an execution source.

An acceptance PR may touch only `acceptance/Txx*`.

An implementation PR is rejected if `acceptance/Txx.sh` is not already on the base branch.

The docs/state change ratio is reported as an informational engineering metric only. It never pauses work, blocks a task or PR, or changes merge eligibility. No threshold-triggered pause or reactivation mechanism is planned.

## 6. Not getting stuck

Attempt budget: each closed-without-merge PR for a task counts as one attempt. At the budget, label the issue `blocked`, comment with what failed, and move to the next unblocked task. Do not retry the same approach.

A failing acceptance script that is itself wrong is fixed by a new acceptance PR (kind unchanged), explained in the issue.

Never wait for human approval for anything inside the v0.1 scope. Pick the reasonable option, record it in the issue, continue. Stop only for irreversible actions outside scope (spending money, publishing a release).

Runtime rule (T02/T10): no v0.1 runtime is selected. Keep Rust/Tokio + Hyper and Go/net/http as candidates until the registered T02 product workload has complete, comparable evidence and every hard gate passes. Selection additionally requires a weighted-score margin of at least 5 points, a paired 95% bootstrap interval excluding zero, and no rank reversal under ±20% weight sensitivity. Missing startup duration, per-run failure-assertion counts, or the preregistered bootstrap seed are not measured, never zero or a pass; no weighted score or runtime selection is permitted while they remain missing. The 20 December 2026 T02 report remains `no_selection` (see D-0015, D-0016, and issue #484).

## 7. Parallel branches

Every PR targets `main`. The gate runs from the target branch, so source branches need not contain any of these files.

Long-lived feature branches must merge the base at least before opening a PR.

Two agents never work on the same task: the assignee owns it.

## 8. Maintenance

Adding a task: open an issue from the template. Changing the rules: a `kind:process` PR editing this file, with a note in the issue that explains why.

A `kind:process` PR that changes only `docs/V1_PLAN.md` is permitted as the exact one-file rules-maintenance exception. Any additional path must satisfy the normal `kind:process` CI/test requirements. Workflow/gate-maintenance process tasks may omit a task acceptance script only when they add or update automated tests for the behavior they change.

A gate false positive: fix `scripts/task_gate.py` plus a new unit test in a `kind:process` PR. Never bypass the gate by editing the workflow to skip it.

## 9. Definition of done for v1

T01 to T19 closed, the nightly acceptance run green for 7 consecutive days on the base branch, and the pilot (T18) running the container image from T15 against PostgreSQL.
## 10. Evidence discipline (applies to every task)

These rules exist so that every claim made in this repository — in a PR, an issue, a report, or a decision record — can be traced to a reproducible artifact. They are not optional and do not depend on the task kind.

**10.1 Pre-registration for measurement tasks.**
Before running any benchmark, capacity test, or agent evaluation, write a `prereg.json` in the task's evidence directory with:
- the exact command,
- the commit SHA,
- the number of repetitions,
- the metric thresholds (p99, success rate, CPU budget),
- the decision rule ("if X then Y").
Commit it **before** the run. A result produced without a matching `prereg.json` committed earlier is not evidence; it is an observation and must be labeled as such.

**10.2 Run ledger.**
Every measurement run appends one JSON line to `evidence/ledger.jsonl`:
`{"run_id", "task", "sha", "prereg_hash", "command", "started_at", "finished_at", "status", "metrics": {...}}`.
Cancelled runs are recorded with `"status": "cancelled"` and are **excluded from any denominator** used to compute rates or averages. A rate computed without excluding cancelled runs is invalid.

**10.3 Hash-bound claims.**
Any sentence in a PR body, issue comment, or `docs/` file that says "passed", "accepted", "p99 is X", or "success rate is Y" must carry the `run_id` from the ledger. A claim without a `run_id` is a draft note, not a result.

**10.4 No silent threshold changes.**
Once a `prereg.json` is committed, changing a metric threshold or a decision rule requires a new `prereg.json` with a new timestamp and a written rationale in the issue. Editing the old file is forbidden. The gate can check this mechanically later.

**10.5 Reference implementation is the oracle, not the product.**
When the Python reference and the production runtime disagree, the reference is the definition of correct behavior *for the contract*, and the production runtime is fixed. The reference itself is validated against the JSON Schema and the black-box conformance suite, not against "what Python happens to do." If the schema and the reference disagree, the schema wins.

**10.6 Negative results are evidence.**
A failed experiment, a rejected hypothesis, or a run where the agent did not solve the task is recorded in the ledger and referenced in the issue. Do not delete failed-run records to make a summary look better. A clean history that contains only successes is a red flag, not a proof.
