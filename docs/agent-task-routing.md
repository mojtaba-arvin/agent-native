# Agent task request routing

The repository-owned `.github/workflows/agent-task.yml` has exactly one supported entry point: a `workflow_dispatch` issued by the pinned central GitHub Agent Gateway.

Direct target-repository Issue-body ingress and `issue_comment` ingress are disabled. A target Issue body is not a task execution channel. Comments are not task ingress. The human requester creates a Gateway Issue Inbox request; Gateway authenticates the Issue author and dispatches the target workflow with the exact `agent-task:v1` payload in the `task_body` input.

The target workflow admits the dispatch only when:
- the event is `workflow_dispatch`;
- `github.actor` is `mojtaba-repository-automation[bot]`;
- the dispatch targets the protected default branch;
- the Gateway source Issue is a `gateway-request:v1` Issue authored by the authenticated requester; and
- the request ID, target repository, workflow/ref, exact task body, and requester ID/login match the dispatched inputs.

Event admission runs inside the `validate` job as the first `id: trigger` step. There is no job-level event-admission `if:`. The validate step then loads the immutable Gateway revision from `.github/agent-gateway.json`, validates the Task-v1 payload against the canonical policy plus the ephemeral request overlay, and requires the task ref to be an ancestor of the protected default branch.

Only the fixed repository-owned `inspect`, `test`, and `build` scripts can execute, with `contents: read` permissions. The workflow does not accept a task-supplied shell command, arbitrary script, write permission, secret, or deployment action.

This routing boundary does not enable mutation, expose secrets, or grant a task script write access. Request-specific Task-v1 data is carried only by the Gateway dispatch input; it is not written into the canonical `.github/agent-policy.json`.
