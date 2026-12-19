# E-007 disposable execution and evaluator custody

## Trust boundaries

- Agent job: one sanitized public task prompt, pinned model/tool gateway policy,
  and disposable workspace. No PostgreSQL credential, WireGuard peer config,
  evaluator Environment, private reference data, or database route is exposed.
- Agent sandbox: disposable container or VM with digest-pinned image, non-root
  UID, read-only root, no network, dropped capabilities, no-new-privileges,
  bounded CPU/RAM/PIDs/disk/wall time, and explicit mounts. Prefer a VM for
  hostile multi-tenant workloads. A container is acceptable only under a
  reviewed single-tenant threat model and hardened runtime.
- Evaluator job: separate ephemeral GitHub-hosted runner. Only this protected
  job binds the m3-evaluator Environment and receives M3_POSTGRES_DSN plus
  M3_EVALUATOR_WIREGUARD_CONFIG. It establishes a WireGuard route to the
  private database CIDR and receives the candidate as untrusted, read-only
  input. No shared writable volumes, process namespaces, caches, home
  directories, or runner instances exist between jobs.
- The evaluator container uses the host network only after the WireGuard route,
  DSN host, database CIDR, and frozen run lock have been validated. It receives
  the PostgreSQL DSN by environment-variable name, not as a command-line value.
  The WireGuard private key/config stays on the runner host and is never passed
  into the evaluator container.
- Raw provider events and stdout/stderr are immutable evidence with hashes,
  timestamps, run ID, attempt, and source. Sanitized summaries are separate.

## Evaluator-only private network

The repository is public, so the evaluator boundary uses an ephemeral
GitHub-hosted runner rather than a persistent self-hosted runner. GitHub
documents private networking for hosted runners, including a WireGuard overlay:
[Private networking with GitHub-hosted runners](https://docs.github.com/en/actions/concepts/runners/private-networking).
GitHub's security guidance warns that self-hosted runners should almost never
be used for public repositories because untrusted pull requests can compromise
the runner:
[Secure use reference](https://docs.github.com/en/actions/reference/security/secure-use).

The owner-provisioned WireGuard peer config is stored only as the
M3_EVALUATOR_WIREGUARD_CONFIG secret in the protected m3-evaluator
Environment. The peer must have exactly one AllowedIPs route equal to the
pinned private PostgreSQL CIDR; default routes, extra routes, DNS overrides,
and shell hooks are rejected. The M3_POSTGRES_DSN host must be an IP literal
inside that CIDR. The protected job serializes access to the shared peer key
with a repository-wide concurrency group; parallel evaluator jobs require
separate per-run WireGuard peers rather than reusing one key. The workflow
validates the configuration before bringing up wg0, checks the interface after
setup, performs TLS and PostgreSQL privilege preflight, and tears the tunnel
down in an always() cleanup step.

The agent job runs on a separate GitHub-hosted runner, has neither secret, and
runs the agent container with --network=none. It cannot access the private
WireGuard route or PostgreSQL endpoint. The evaluator job alone has the
WireGuard config and database credential. The evaluator container uses
--network=host to access the host's wg0 route; it does not receive the
WireGuard private key.

## OCI invocation contract

adapter.py validates the frozen run lock, private WireGuard route, DSN host,
candidate hash continuity, and no-apply evidence before constructing the
PostgreSQL-backed Docker invocation. The evaluator container uses a pinned
image digest, host networking only after private-route validation, read-only
root, all Linux capabilities dropped, no-new-privileges, bounded CPU/RAM/PIDs,
a noexec tmpfs, a read-only candidate mount, and a separate output mount. It
receives only M3_POSTGRES_DSN and non-secret schema/dataset metadata. It does
not mount an oracle file, receive the WireGuard config, or receive raw private
logs. The only permitted evaluator output is score.json matching
public-score.schema.json; the adapter rejects extra files, unknown fields,
private diagnostics, metadata mismatches, and inconsistent failure states.

The synthetic topology smoke is a separate contract: both its agent and
synthetic evaluator containers run with network disabled. Its synthetic
reference fixture is generated inside the evaluator container and is not the
real M3 reference store.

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
schema; PostgreSQL engine/version, schema and dataset revisions, canonical
dataset digest, network policy ID, and database CIDR; CPU, memory, process,
disk, wall-time, retry, and token budgets; randomization seed, trial order, and
repetition count. Missing pins block decision-grade cohorts. Mutable image
tags are not pins.

## Failure attribution

- agent_failure: agent/model/tool behavior failed while sandbox and evaluator
  infrastructure remained healthy.
- sandbox_failure: isolation runtime, resource enforcement, or attestation
  failed; trial invalid and excluded from agent-quality scoring.
- evaluator_failure: evaluator crashed, timed out, or could not query its
  pinned PostgreSQL dataset; acceptance is unknown, not rejected.
- telemetry_incomplete: measurements unavailable; known values retained and
  each missing metric remains unknown.
- Agent and evaluator timeouts are distinct outcomes.

Never return hidden assertion text, expected values, private SQL diagnostics,
connection details, or evaluator logs to the agent. Only stable public failure
classes may be reported after the trial has ended.

## Explicit non-sandbox warning

prepare_workspace.py only materializes public files. It does not launch a
process, apply namespaces, restrict system calls, isolate networking, enforce
resource limits, or prevent filesystem access. It is not a process sandbox.

The operational adapter requires explicit root, tier, workspace, candidate,
output, and run-lock paths. It invokes the same PostgreSQL custody preflight
before execution and again validates the pinned private route when constructing
the container command. The output bind mount must reside on a runner filesystem
with an externally enforced quota; Docker CPU/RAM/PID flags do not themselves
impose a host disk quota. The outer runner must enforce the wall-clock timeout
and destroy the container after each trial.

## Evaluator log confidentiality

Evaluator stdout/stderr may contain private reference-derived diagnostics.
Retain raw streams only in an owner-private directory on the evaluator runner,
separate from the agent workspace and score/candidate output mount. The adapter
creates the directory as 0700 and files as 0600 on POSIX, computes SHA-256
and byte counts, and returns only stable status plus opaque filenames/hashes.
Raw logs must not be sent to the agent or included in agent-visible artifacts.
