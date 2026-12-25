# E-007 evaluator isolation preflight

This directory contains evaluator boundary contracts and tests. It contains no
private M3 reference fixtures, provider credentials, or hidden expected answers.

## Target real-evaluation topology

1. The agent job receives public task prompts and writes a candidate artifact.
2. The agent job has no PostgreSQL credential, database route, evaluator
   Environment, or private reference-data material.
3. A separate protected evaluator job downloads only the candidate artifact.
4. The evaluator job connects to the owner-provisioned PostgreSQL reference
   store using a dedicated read-only role and a credential plus WireGuard peer
   configuration scoped only to the protected `m3-evaluator` Environment.
5. The evaluator checks proposal/validation/plan candidate-hash continuity,
   `no_apply`, database role privileges, schema/dataset revision, and dataset
   digest before scoring.
6. Only score summaries, raw-trace references, and evidence hashes leave the
   evaluator job. Reference rows, SQL diagnostics, credentials, and connection
   details are never uploaded as artifacts.

## PostgreSQL custody contract

See [POSTGRES_CUSTODY.md](POSTGRES_CUSTODY.md) for the authoritative M3
reference-store architecture, least-privilege grants, network/TLS requirements,
fail-closed preflight, and owner provisioning checklist.

## Protected PostgreSQL preflight mode

The manual `postgres-preflight` mode in `.github/workflows/m3-evaluator.yml`
runs only on `main` and binds the `m3-evaluator` Environment and its
`M3_POSTGRES_DSN` and `M3_EVALUATOR_WIREGUARD_CONFIG` secrets to a dedicated
preflight job. The `M3_EVALUATOR_DATABASE_CIDR` Environment variable must match
the frozen cohort and run locks. The job validates a single private WireGuard
route to that CIDR before bringing up `wg0`, then verifies the database TLS
and read-only custody. The protected job serializes use of its shared WireGuard
peer key; parallel evaluator jobs require separate per-run peers. The agent
and synthetic evaluator jobs do not run in this mode and receive no database
or WireGuard secret or Environment access. The preflight entrypoint requires a frozen, registered
M3 cohort manifest plus digest-pinned per-tier run locks before it opens a
database connection. It emits only a sanitized custody attestation.

This mode by itself does not dispatch a model or evaluate a candidate. The
workflow also exposes an owner-gated `real-cohort` mode described in
[REAL_COHORT_DISPATCH.md](REAL_COHORT_DISPATCH.md). It validates Gateway
provenance and frozen preregistration/run-locks, runs protected PostgreSQL
preflight, then generates a candidate in a separate no-network agent job
outside the Environment and scores it in a protected evaluator job. The agent
job never receives database or WireGuard secrets. This path remains inert until
the owner-provisioned prerequisites exist and a successful owner-authored
Gateway request explicitly authorizes one preregistered cell.

See [AGENT_IMAGE_CONTRACT.md](AGENT_IMAGE_CONTRACT.md) for the public,
digest-pinned, no-network agent image interface.
The current PostgreSQL design is an unregistered draft at
`experiments/e007/m3-cohort-draft-postgres.json`. The earlier
`experiments/e007/m3-cohort-draft.json` is an immutable historical snapshot
pinned by `research/registry/preregistrations.json` and must not be edited.
No frozen M3 manifest or per-tier run locks exist, so dispatch remains
fail-closed until owner decisions and provisioning are complete.

PostgreSQL replaces the previously described external oracle service and
encrypted oracle package. This does not expose expected outcomes to agents or
weaken the evaluator trust boundary. The store and dataset are not yet
provisioned; no credentials have been created or accessed.

## What is implemented here

- `boundary.py` rejects private reference paths inside the workspace,
  symlinks, non-regular files, additional hard links, wrong file/directory
  ownership, group/world accessible private files or parent directories, and
  candidate artifacts outside the agent workspace.
- It validates that proposal, semantic validation, and safe plan use one
  candidate hash and that apply was not invoked.
- These checks are defense-in-depth preflight checks only. They do not provide
  process, filesystem, network, container, or VM isolation and do not claim
  that the evaluator is safe to run against an untrusted agent on the same host.

## Topology smoke implementation

`.github/workflows/m3-evaluator.yml` provides a no-cost synthetic topology
smoke. It runs only on relevant pushes to `main` or by manual
dispatch on that branch. It uses two separate GitHub-hosted jobs:

- The agent job has no evaluator Environment or database input. A deterministic
  stub runs in a non-root Docker container with no network, bounded CPU/RAM/PIDs,
  a read-only root filesystem, and one output mount. It uploads only
  `candidate.json` and `trace.jsonl`.
- The evaluator job downloads only those two files on a separate runner,
  rejects unexpected/symlink/hard-link entries, and reads candidate JSON as
  data. It creates a synthetic reference fixture inside its private container
  and uploads only `score.json`.

The Python 3.12 slim image is pinned by its multi-platform manifest digest.
This is a topology smoke, not an LLM run, PostgreSQL integration, or M3
acceptance evidence. Runtime probes enforce non-root UID, read-only root,
noexec tmpfs, no-new-privileges, zero effective capabilities, blocked outbound
networking, and cgroup limits. The integrated runtime-probe rerun passed in
[run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958).
The `m3-evaluator` Environment is configured through Gateway and independently
read back with exactly one branch-policy rule for `main`,
`can_admins_bypass=false`, no required reviewers, and no wait timer (policy
ID `71303783`; configuration SHA-256
`aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`).
GitHub's policy-list response omits branch/tag type, so the submitted
`branch` type cannot be independently confirmed by read-back.

## Owner setup still required

See [OWNER_SETUP.md](OWNER_SETUP.md) for the complete security, runner,
PostgreSQL, model-budget, preregistration, and preflight checklist.

- The `m3-evaluator` Environment branch policy is already configured and read
  back as `main`, with no required reviewers or wait timer and no admin bypass.
  The synthetic smoke and its agent job do not bind to this Environment.
- Provision the PostgreSQL reference store and a dedicated read-only evaluator
  role; scope its connection credential only to the protected preflight/evaluator job.
- Keep the smoke image pinned by digest and separately pin any future real
  evaluator runtime.
- Select free/open-weight model identities, versions, repetitions, and sampling
  parameters; paid API/GPU use is not authorized.
- Freeze the preregistration only after a qualifying zero-cost model path,
  PostgreSQL custody, and evaluator isolation are verified.

Until those owner-side controls are configured and automated checks pass,
`evaluator_isolation.implemented` remains false and the M3 cohort remains a
non-executable draft.

## Issue #15 operational evaluator components

- `public-score.schema.json` defines the only evaluator output that may leave
  the protected boundary. The adapter rejects extra files, unknown fields,
  hidden diagnostics, and mismatches against the pinned cohort, candidate,
  model, and dataset.
- `adapter.py` validates a complete immutable run lock, the private
  WireGuard route, the DSN host, candidate-hash continuity, and no-apply
  evidence before constructing a PostgreSQL-backed OCI evaluator invocation.
  The evaluator container uses host networking only after route validation;
  the agent sandbox remains network-disabled. It classifies agent, sandbox,
  and evaluator failures separately.
- `telemetry.py` normalizes common OpenAI-compatible and Ollama usage
  envelopes plus arbitrary provider field mappings. Missing token, cost,
  tool-call, retry, or intervention values remain null; conflicting usage
  fields fail. Raw provider records must be retained separately; normalized
  records include a SHA-256 reference.
- `repeated_trials.py` aggregates randomized repeated trials per
  task/candidate, reports Wilson 95% acceptance intervals and deterministic
  percentile bootstrap intervals for observed numeric metrics. Missing
  observations remain explicitly incomplete.
- `run-lock.schema.json` v3 requires exact model/revision, provider, tool-policy
  digest, tool catalog version, context limit, agent/evaluator image digests,
  corpus/schema hashes, PostgreSQL secret-variable name, evaluator role,
  schema/manifest identifiers, immutable schema and dataset revisions, dataset
  SHA-256, TLS requirement, WireGuard secret-variable name, private database
  CIDR, network policy/interface/mode, randomization seed, repetitions, and
  resource limits.
- `postgres_reference.py` uses only the named Environment-scoped secret, forces
  TLS certificate/hostname verification (`sslmode=verify-full`), rejects
  SUPERUSER/CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS attributes and membership
  in any other role, rejects excess schema/table grants, and checks exactly one
  active manifest against the frozen revisions and digest. Database diagnostics
  and reference rows are never returned. Tests use a DB-API fake and a disposable
  local PostgreSQL service in CI; the owner-provisioned M3 database has not yet
  been integration-tested. The protected preflight-only workflow invokes this
  entrypoint, but the real scoring workflow still needs to consume agent output
  and run the evaluator after custody verification.

The workflow path is implemented but is not authorization to run an agent
cohort. Real evaluation remains blocked until PostgreSQL reference custody, a
pinned public agent image, frozen preregistration/run-locks, owner Gateway
authorization, a separate ephemeral evaluator runner, and all owner setup
requirements are verified. No cohort has been dispatched by this
implementation. No productivity or cost claim is supported by these
components.

The public trace schema and metrics aggregator accept partial model-usage
events. Token completeness and cost completeness are evaluated independently,
so a cost-only record can contribute known cost while token totals remain null;
a partial token record is never padded with zero.

## Evaluator output confidentiality

The operational adapter never returns evaluator stdout/stderr content:
evaluator output can contain private reference details or expected values. For
execution, `--private-log-dir` is required and must be disjoint from both the
agent workspace and the candidate/score output directory. Raw stdout/stderr are
retained only in that owner-private directory (directory mode `0700`, files
mode `0600` on POSIX); the adapter returns stable status, byte counts, and
SHA-256 digests, not log contents or absolute paths. Keep this directory on the
protected evaluator runner and do not upload it to agent-visible artifacts.


## Effective PostgreSQL privilege audit

The reference-store preflight verifies effective database and object privileges, not only direct grants on the pinned manifest table. It requires database CONNECT while rejecting database CREATE/TEMP, checks effective privileges (including PUBLIC grants) across non-system relations and sequences, permits SELECT only on the exact pinned manifest table, and rejects schema CREATE privileges. Disposable PostgreSQL integration tests exercise unrelated-table grants, PUBLIC SELECT, sequence access, and database TEMP grants. This remains a testable policy contract; it does not establish custody or privileges on the owner's protected database.
