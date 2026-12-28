# E-007 disposable execution and evaluator custody

## Trust boundaries

- **Agent job:** one sanitized public task prompt, pinned model/tool policy, and a disposable workspace. It receives no PostgreSQL service, DSN, admin password, evaluator Environment, private reference data, or database route.
- **Agent sandbox:** a digest-pinned container with non-root UID, read-only root, `--network none`, dropped capabilities, no-new-privileges, bounded CPU/RAM/PIDs, noexec tmpfs, and explicit mounts. For the topology smoke, the only source mount is `experiments/e007/agent_smoke/`, which contains the public artifact contract, deterministic stub, and generic sandbox probe. It contains no evaluator modules, reference fixtures, acceptance rules, or oracle code.
- **Artifact handoff:** the agent emits `candidate.json` and `trace.jsonl`. A separate evaluator job receives them as untrusted, read-only input. No shared writable volumes, process namespaces, caches, home directories, or runner instances exist between jobs.
- **Evaluator job:** a separate ephemeral GitHub-hosted runner binds the protected `m3-evaluator` Environment and starts an ephemeral PostgreSQL service with no published host port. Only the PostgreSQL service and evaluator container join the per-job Docker internal network.
- **Host broker:** the trusted runner receives the agent artifact, validated public metadata contract, ephemeral PostgreSQL admin password, and pinned service-image identity. The public evaluator image is pulled by digest and verified anonymously; no registry token is passed to the container. It does not open a database connection or receive query results, raw evaluator stdout/stderr, or private logs. The public image contains no hidden fixture or decryption key; each run generates hidden fixture material inside the evaluator container's private tmpfs. This design does not protect live in-container data from a compromised runner/host. It does not mount the Docker socket or run the scoring command.
- **Evaluator container:** the container constructs the admin DSN in process, provisions a random read-only evaluator role and evaluator DSN, removes the admin password from its environment, and performs all PostgreSQL reads and scoring. It has no Docker socket and does not start nested Docker.
- **Public result:** only allowlisted score summaries, evidence hashes, and sanitized attestations are written to the host output mount. Database query results, SQL diagnostics, credentials, connection strings, and raw logs are never emitted from the container. Hidden fixture bytes and seeds generated inside evaluator tmpfs remain inaccessible to the agent and are never exported; they are not baked into the public image.

## Evaluator-only internal network

The active network policy is `m3-evaluator-internal-network-v1`:

- Per-job Docker internal subnet: `172.30.0.0/28`.
- PostgreSQL service address: `172.30.0.2:5432`.
- Evaluator database CIDR: `172.30.0.2/32`.
- No host port publishing and no host-side PostgreSQL connection.
- Agent container network: `none`.
- Evaluator container network: the dedicated internal network; public-IP egress probes must fail.
- TLS is disabled only for the isolated job-local internal-network service. Any future remote PostgreSQL endpoint must use a pinned private CIDR and `sslmode=verify-full`.

The PostgreSQL service image is pinned by digest in the workflow and run-lock schema v4. The service and network are created and destroyed with the protected job. No persistent database, paid managed service, manually provisioned endpoint, WireGuard peer, or stored DSN secret is required for this policy.

## OCI invocation contract

The host broker validates the authorization metadata and digest-pinned run lock, prepares the internal network, and starts the evaluator image. The container runs with:

- read-only root filesystem and non-root UID;
- all Linux capabilities dropped and no-new-privileges enabled;
- bounded CPU, RAM, PID count, and wall time;
- noexec/nosuid/nodev tmpfs mounts for `/tmp`, `/input`, `/output`, and `/private-logs`;
- read-only agent artifact mount at `/agent-input`;
- writable public output mount at `/public-output`;
- no Docker socket, no GitHub token, and no host DSN. The host broker may use a short-lived `packages:read` token only for a private agent image if one is configured. The public evaluator image is pulled by digest and verified anonymously. Any agent-image token is logged out and its temporary Docker config is deleted before container start; the token is never passed to either container.

The evaluator container's entrypoint verifies the runtime boundary, provisions and verifies PostgreSQL, and runs either the synthetic smoke, protected preflight, or real-cohort scoring. In protected scoring, `adapter.py` validates the run lock and candidate evidence, then executes the evaluator command directly inside the current container. It does not launch a nested Docker container. The evaluator command receives the container-created `M3_POSTGRES_DSN` and non-secret schema/dataset metadata only.

Raw evaluator stdout/stderr are written only under `/private-logs`, a private tmpfs that is not mounted into the host. The host broker discards container stdout/stderr and validates only JSON files in the public output mount. The public output allowlist rejects DSNs, passwords, reference rows, private paths, raw log fields, extra files, and unknown score fields.

The synthetic topology smoke uses a public fixture marked `qualification_eligible=false`. It validates isolation, database custody, and the score pipeline only; it is not a qualification run and cannot authorize a cohort.

## Reproducibility lock

Pin exact provider model ID and immutable model revision; tool policy SHA-256 and tool catalog/version; context and generation limits; agent/evaluator image digests including OS/runtime/dependencies; corpus/task prompt hashes; trace schema; PostgreSQL engine/version, schema and dataset revisions, canonical dataset digest, network policy ID, and database CIDR; CPU, memory, process, disk, wall-time, retry, and token budgets; randomization seed, trial order, and repetition count. Missing pins block decision-grade cohorts. Mutable image tags are not pins.

## Failure attribution

- `agent_failure`: agent/model/tool behavior failed while sandbox and evaluator infrastructure remained healthy.
- `sandbox_failure`: isolation runtime, resource enforcement, or attestation failed; trial invalid and excluded from agent-quality scoring.
- `evaluator_failure`: evaluator crashed, timed out, or could not query its pinned PostgreSQL dataset; acceptance is unknown, not rejected.
- `telemetry_incomplete`: measurements unavailable; known values retained and each missing metric remains unknown.
- Agent and evaluator timeouts are distinct outcomes.

Never return hidden assertion text, expected values, private SQL diagnostics, connection details, or evaluator logs to the agent. Only stable public failure classes may be reported after the trial has ended.

## Explicit non-sandbox warning

`prepare_workspace.py` only materializes public files. It does not launch a process, apply namespaces, restrict system calls, isolate networking, enforce resource limits, or prevent filesystem access. It is not a process sandbox.

The host broker is not the evaluator. It validates metadata, starts the pinned container, and checks public outputs. The evaluator container owns database reads and scoring. The output bind mount must reside on a runner filesystem with an externally enforced quota; Docker CPU/RAM/PID flags do not themselves impose a host disk quota. The outer runner enforces wall-clock timeout and destroys the container after each job.

This is defense-in-depth, not a universal sandbox guarantee. Production use requires runtime-specific verification of seccomp/AppArmor/SELinux, cgroup v2, user namespaces/rootless operation, mount propagation, storage quotas, kernel patch level, and egress policy. Use a disposable VM/microVM when kernel escape or mutually untrusted tenants are in scope.

## Evaluator log confidentiality

Evaluator stdout/stderr may contain private reference-derived diagnostics. Retain raw streams only in the evaluator container's private tmpfs during the job; do not mount that directory into the host or agent. The adapter records byte counts and SHA-256 digests in public evidence without returning log contents or absolute private paths. A separate owner-approved retention mechanism must be frozen before any decision-grade cohort; the synthetic smoke does not persist raw private logs.
