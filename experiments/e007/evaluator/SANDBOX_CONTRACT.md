# E-007 disposable execution and evaluator custody

## Trust boundaries

- Agent job: one sanitized public task prompt, pinned model/tool gateway policy,
  and disposable workspace. No oracle IDs/files, evaluator command, credentials,
  or evaluator paths are exposed.
- Agent sandbox: disposable container or VM with digest-pinned image, non-root
  UID, read-only root, no network by default, dropped capabilities,
  no-new-privileges, bounded CPU/RAM/PIDs/disk/wall time, and explicit mounts.
  Prefer a VM for hostile multi-tenant workloads. A container is acceptable
  only under a reviewed single-tenant threat model and hardened runtime.
- Evaluator job: separate ephemeral runner and disposable container/VM. It
  receives the candidate as untrusted data and the oracle from protected
  owner custody. No shared writable volumes, process namespaces, caches,
  home directories, credentials, or runner instances.
- Raw provider events and stdout/stderr are immutable evidence with hashes,
  timestamps, run ID, attempt, and source. Sanitized summaries are separate.

## OCI invocation contract

adapter.py constructs a Docker-compatible command with network disabled,
read-only root, all Linux capabilities dropped, no-new-privileges, bounded
CPU/RAM/PIDs, noexec tmpfs, candidate and oracle mounted read-only, and a
separate output mount. A digest-pinned image and fixed argv vector are
mandatory. The adapter does not create, fetch, or reveal the oracle.

This is defense-in-depth, not a universal sandbox guarantee. Production use
requires runtime-specific verification of seccomp/AppArmor/SELinux, cgroup v2,
user namespaces/rootless operation, mount propagation, storage quotas, kernel
patch level, and egress policy. Use a disposable VM/microVM when kernel escape
or mutually untrusted tenants are in scope. Destroy the container after each
trial; do not reuse it across candidates.

## Reproducibility lock

Pin exact provider model ID and immutable model revision; tool policy SHA-256
and tool catalog/version; context and generation limits; agent/evaluator image
digests including OS/runtime/dependencies; corpus/task prompt hashes; trace
schema; evaluator/oracle version; CPU, memory, process, disk, wall-time, retry,
and token budgets; randomization seed, trial order, and repetition count.
Missing pins block decision-grade cohorts. Mutable image tags are not pins.

## Failure attribution

- agent_failure: agent/model/tool behavior failed while sandbox and evaluator
  infrastructure remained healthy.
- sandbox_failure: isolation runtime, resource enforcement, or attestation
  failed; trial invalid and excluded from agent-quality scoring.
- evaluator_failure: evaluator crashed, timed out, or could not load its pinned
  oracle; acceptance is unknown, not rejected.
- telemetry_incomplete: measurements unavailable; known values retained and
  each missing metric remains unknown.
- Agent and evaluator timeouts are distinct outcomes.

Never return hidden assertion text, oracle paths, expected values, or evaluator
diagnostics to the agent. Only stable public failure classes may be reported
after the trial has ended.

## Explicit non-sandbox warning

prepare_workspace.py only materializes public files. It does not launch a
process, apply namespaces, restrict system calls, isolate networking, enforce
resource limits, or prevent filesystem access. It is not a process sandbox.


The adapter CLI requires explicit workspace, candidate, oracle, output, and lock
paths. Its boundary preflight reuses the owner-only oracle custody checks in
boundary.py before constructing the container command. The output bind mount
must reside on a runner filesystem with an externally enforced quota; Docker
CPU/RAM/PID flags do not themselves impose a host disk quota. The outer runner
must enforce the wall-clock timeout and destroy the container after each trial.

## Evaluator log confidentiality

Evaluator stdout/stderr may contain oracle-derived diagnostics. Retain raw
streams only in an owner-private directory on the evaluator runner, separate
from the agent workspace and score/candidate output mount. The adapter creates
the directory as `0700` and files as `0600` on POSIX, computes SHA-256 and
byte counts, and returns only stable status plus opaque filenames/hashes. Raw
logs must not be sent to the agent or included in agent-visible artifacts.
