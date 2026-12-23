# M3 agent image contract

The real-cohort workflow accepts an `agent_image` only from a validated, frozen tier run lock. The value must be an immutable OCI reference ending in `@sha256:<64 lowercase hex characters>`.

## Entrypoint

The image must provide `/usr/local/bin/m3-agent` as its entrypoint and accept:

```text
m3-agent \
  --cohort /input/cohort.json \
  --run-lock /input/run-lock.json \
  --task /input/task.json \
  --tier <strong|medium|weak> \
  --repetition <positive integer> \
  --output-dir /out
```

The workflow mounts only the public cohort manifest, the selected tier run lock, the selected public task, and a writable output directory. The image must be anonymously pullable by digest; the agent job has no registry credentials. The host-side orchestration may use a read-only GitHub token to reconcile prior workflow-run IDs, but that token is not passed into the container. It starts the container with `--network none`, a read-only root filesystem, no Linux capabilities, no-new-privileges, and the CPU, memory, PID, and wall-time limits pinned by the run lock.

## Required outputs

Each invocation must write exactly:

- `candidate.json`: one `m3-candidate-v1` candidate for the supplied task and tier. Its task identity must match the task input. Candidate hash continuity and no-apply requirements are checked again by the evaluator adapter.
- `trace.jsonl`: the corresponding trace, conforming byte-for-byte to the trace schema whose SHA-256 is pinned in the run lock.

The image must not write outside `/out`. It must not require network access, cloud credentials, provider API keys, PostgreSQL access, WireGuard configuration, hidden reference data, or evaluator secrets. Model weights and runtime dependencies must be included in the immutable image; model identity and revision must match the frozen run lock. No paid inference route is permitted.

## Isolation boundary

The agent job runs outside the `m3-evaluator` GitHub Environment and receives no evaluator secrets. Its container has no network. The private evaluator runs in a separate job and runner inside the protected Environment. Only the candidate and trace artifact cross that job boundary. The agent image must never contain the private oracle or evaluator credentials.

No qualifying M3 agent image is currently registered or pinned. This contract defines the interface only; it does not authorize or execute a cohort.
