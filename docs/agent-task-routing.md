# Agent task request routing

The repository-owned `.github/workflows/agent-task.yml` has two supported entry points:

1. A newly opened GitHub Issue whose body contains an `agent-task:v1` request.
2. A `workflow_dispatch` issued by the pinned central GitHub Agent Gateway.

Comments are not task ingress. GitHub's `issue_comment` event is also emitted for pull-request comments, and the repository observed repeated pre-job `startup_failure` runs on that event with zero jobs and no repository-side diagnostic. The trigger is intentionally scoped out rather than weakening actor checks or adding a direct-dispatch fallback.

For follow-up work, open a new task Issue or create a Gateway Issue Inbox request that references the source Issue. Do not rely on comments to start execution.

Gateway dispatch remains restricted to `mojtaba-repository-automation[bot]`. The workflow verifies the source Gateway Issue, request ID, target repository, workflow/ref, exact task body, and authenticated requester ID/login before validation. Only the fixed repository-owned `inspect`, `test`, and `build` scripts can execute, with `contents: read` permissions.

This routing change does not enable mutation, expose secrets, or grant a task script write access.
