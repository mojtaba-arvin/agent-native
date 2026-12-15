# E-007 evaluator isolation preflight

This directory contains only the evaluator boundary contract and tests. It
contains no oracle fixtures, provider credentials, or hidden expected answers.

## Required execution topology

1. The agent job receives public task prompts and writes a candidate artifact.
2. The agent job has no oracle mount, decryption key, evaluator environment, or
   provider credential beyond the separately approved model-call credential.
3. A separate protected evaluator job downloads only the candidate artifact.
4. The evaluator job receives the oracle through an owner-provisioned,
   owner-only file outside the agent workspace. The oracle key is available only
   to the protected evaluator environment.
5. The evaluator checks proposal/validation/plan candidate-hash continuity,
   no_apply, and oracle path separation before scoring.
6. Only score summaries, raw-trace references, and evidence hashes leave the
   evaluator job. Oracle contents and paths are never uploaded as artifacts.

## What is implemented here

- `boundary.py` rejects oracle paths inside the workspace, symlinks, non-regular
  files, additional hard links, wrong file/directory ownership, group/world
  accessible oracle files or parent directories, and candidate artifacts
  outside the agent workspace.
- It validates that proposal, semantic validation, and safe plan use one
  candidate hash and that apply was not invoked.
- These checks are defense-in-depth preflight checks only. They do not provide
  process, filesystem, network, container, or VM isolation and do not claim
  that the evaluator is safe to run against an untrusted agent on the same host.

## Topology smoke implementation

`.github/workflows/m3-evaluator.yml` provides a no-cost synthetic topology
smoke. It runs only on relevant pushes to `research/reboot-core` or by manual
dispatch on that branch. It uses two separate GitHub-hosted jobs:

- The agent job has no evaluator environment or oracle input. A deterministic
  stub runs in a non-root Docker container with no network, bounded CPU/RAM/PIDs,
  a read-only root filesystem, and one output mount. It uploads only
  `candidate.json` and `trace.jsonl`.
- The evaluator job downloads only those two files on a separate runner,
  rejects unexpected/symlink/hard-link entries, and reads candidate JSON as
  data. It creates a synthetic oracle inside its private container and uploads
  only `score.json`.

The Python 3.12 slim image is pinned by its multi-platform manifest digest.
This is a topology smoke, not an LLM run, hidden-oracle evaluation, or M3
acceptance evidence. The updated workflow now performs fail-closed runtime
probes for non-root UID, read-only root, noexec tmpfs, no-new-privileges, zero
effective capabilities, blocked outbound networking, and cgroup limits. The
integrated runtime-probe rerun passed in [run #46981151958](https://github.com/mojtaba-arvin/agent-native/actions/runs/46981151958); even a successful synthetic
attestation does not replace independent review or prove a production-grade
VM/tenant boundary. The `m3-evaluator` Environment is now configured through
Gateway and independently read back with exactly one branch-policy rule for
`research/reboot-core`, `can_admins_bypass=false`, no required reviewers, and
no wait timer (policy ID `70796353`; configuration SHA-256
`aa59680da08ca16646cbbeb4c1eebce4aa9a34c41c49f5d3f7662e9825d45773`). GitHub's
policy-list response omits branch/tag type, so the submitted `branch` type
cannot be independently confirmed by read-back. No oracle secret or fixture
has been provisioned; that owner-controlled custody gate remains open.

## Owner setup still required

See [OWNER_SETUP.md](OWNER_SETUP.md) for the complete security, runner, model-budget, preregistration, and preflight checklist.

- The `m3-evaluator` Environment branch policy is already configured and read back as `research/reboot-core`, with no required reviewers or wait timer and no admin bypass. The synthetic smoke and its agent job do not bind to this Environment. Do not treat this configuration as oracle custody or as authorization to run a cohort.
- Provision the oracle decryption key only to that environment (never to the
  agent job).
- Keep the smoke image pinned by digest and separately pin any future real-agent runtime.
- Select free/open-weight model identities, versions, repetitions, and sampling parameters; paid API/GPU use is not authorized.
- Freeze the preregistration only after a qualifying zero-cost model path and protected oracle custody are verified.

Until those owner-side controls are configured and automated checks pass,
`evaluator_isolation.implemented` remains false and the M3 cohort remains a
non-executable draft.


## Issue #15 operational evaluator components

- adapter.py validates a complete immutable run lock and constructs a network-disabled, read-only OCI evaluator invocation. It classifies agent, sandbox, and evaluator failures separately. It does not contain an oracle.
- telemetry.py normalizes common OpenAI-compatible and Ollama usage envelopes plus arbitrary provider field mappings. Missing token, cost, tool-call, retry, or intervention values remain null; conflicting usage fields fail. Raw provider records must be retained separately; normalized records include a SHA-256 reference.
- repeated_trials.py aggregates randomized repeated trials per task/candidate, reports Wilson 95% acceptance intervals and deterministic percentile bootstrap intervals for observed numeric metrics. Missing observations remain explicitly incomplete.
- run-lock.schema.json requires exact model/revision, provider, tool-policy digest, tool catalog version, context limit, agent/evaluator image digests, corpus/schema hashes, oracle version/hash, randomization seed, repetitions, and resource limits.

These are preparation/evaluation primitives, not authorization to run an agent cohort. Real evaluation remains blocked until protected oracle custody, a separate ephemeral evaluator runner, and all owner setup requirements are verified. No productivity or cost claim is supported by these components.

The public trace schema and metrics aggregator accept partial model-usage events. Token completeness and cost completeness are evaluated independently, so a cost-only record can contribute known cost while token totals remain null; a partial token record is never padded with zero.

## Evaluator output confidentiality

The operational adapter never returns evaluator stdout/stderr content: evaluator
output can contain hidden oracle details or expected values. For execution,
`--private-log-dir` is required and must be disjoint from both the agent
workspace and the candidate/score output directory. Raw stdout/stderr are
retained only in that owner-private directory (directory mode `0700`, files
mode `0600` on POSIX); the adapter returns stable status, byte counts, and
SHA-256 digests, not log contents or absolute paths. Keep this directory on the
protected evaluator runner and do not upload it to agent-visible artifacts.
