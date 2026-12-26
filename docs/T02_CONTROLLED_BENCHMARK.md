# T02 controlled-host benchmark operator guide

## What the current source captures

The current T02 runner source already implements all three fields required for a **new** cohort:

- `startup_ms` is measured on the controlled host from candidate container launch to the first successful `GET /health` response and written into each run manifest.
- The preregistered D-0015 failure suite records passed, failed, unmeasured, and total assertion counts for each candidate repetition. Its suite digest is bound to the preregistration and run.
- `prepare-preregistration.py` generates and freezes a distinct unsigned 64-bit `bootstrap_seed` before any candidate run. It is included in the immutable schema-v2 preregistration and is never added after measurement.

These fields are **not** present in the historical December 20 cohort and must not be retrofitted into it. The December 20 historical cohort remains pinned to its original image/source `c29572fc6e9588feed6fb6085d39a548a88e5938`; it must not be retrofitted or rewritten. A refreshed, immutable Linux/amd64 image has since been built and published from source `cb899f3e1ceb6371141cedfa6b5848c1af62fb04` (details below). Source readiness, image publication, and cohort authorization are separate gates.

## Image publication boundary

The `T02 self-contained image acceptance` workflow exposes Gateway correlation inputs (`gateway_request_id`, source Issue number, actor ID, and actor login). The Gateway dispatch is complete: request [#16569](https://github.com/mojtaba-arvin/github-agent-gateway/issues/16569), target run [#51849137390](https://github.com/mojtaba-arvin/agent-native/actions/runs/51849137390), source SHA `cb899f3e1ceb6371141cedfa6b5848c1af62fb04`. Both exact-image validation and publication jobs succeeded. The exact tested image was published to GHCR with an immutable digest, SBOM, provenance attestation, and a source-SHA release lock.

Image publication does not start a controlled-host cohort and does not authorize runtime selection.


## Latest immutable artifacts — 2026-12-25 UTC

The current image and matching standalone host launcher were both published from the same immutable `main` source SHA:

- Source: `cb899f3e1ceb6371141cedfa6b5848c1af62fb04`
- Tested and published image (Linux/amd64): `ghcr.io/mojtaba-arvin/agent-native-t02@sha256:fd1044f13f78d8ee6b6919dc632848fb1e356cf883b7f03296820a14f6cb6143`
- Image workflow: [run #51849137390](https://github.com/mojtaba-arvin/agent-native/actions/runs/51849137390); both jobs succeeded.
- Gateway dispatch receipt: [request #16569](https://github.com/mojtaba-arvin/github-agent-gateway/issues/16569).
- Image Release (lock + SBOM): [t02-image-cb899f3e1ceb6371141cedfa6b5848c1af62fb04](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-image-cb899f3e1ceb6371141cedfa6b5848c1af62fb04).
- Provenance attestation: [GitHub attestation #86892425](https://github.com/mojtaba-arvin/agent-native/attestations/86892425); the workflow reports successful Sigstore transparency-log publication.
- Matching host-launcher workflow: [run #51848875783](https://github.com/mojtaba-arvin/agent-native/actions/runs/51848875783); validation and publication jobs succeeded.
- Host-launcher Release: [t02-host-launcher-cb899f3e1ceb6371141cedfa6b5848c1af62fb04](https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-host-launcher-cb899f3e1ceb6371141cedfa6b5848c1af62fb04).

This publication does **not** contain or claim new benchmark results. It does not change the historical December 20 cohort, authorize a new controlled-host run, or select Rust/Go. A new cohort still requires a fresh preregistration and separate explicit authorization.

## Operator execution after the refreshed image is published

After the refreshed image release and matching launcher release are available:

1. Download the matching `t02-host-launcher-<source-sha>.tar.gz` release and checksum file.
2. Verify and extract the bundle:

```sh
sha256sum -c t02-host-launcher-<source-sha>.tar.gz.sha256
mkdir -m 700 t02-host-launcher
tar -xzf t02-host-launcher-<source-sha>.tar.gz -C t02-host-launcher
cd t02-host-launcher
```

3. Prepare a dedicated Linux x86_64 host with unified cgroup v2, Docker Engine/daemon, `bash`, `curl`, `sha256sum`, `python3`, `tee`, and `ss`. The launcher verifies the one-CPU/1-GiB candidate cgroup contract and provisions the two separately isolated, equivalently configured local PostgreSQL containers/volumes itself; do not point it at the historical cohort's databases or manually reuse an old protected state directory.

The complete launcher needs a GitHub token with repository Contents: write permission to publish preregistration and evidence assets. It uses `gh auth token` when available or prompts for the token without echoing it. If the GHCR image cannot be pulled anonymously, it prompts for a package-read credential. Do not put credentials in command-line arguments or commit them to files.

4. The following command performs host preflight, creates and freezes the new preregistration, publishes/read-backs its receipt, and then **starts the measured ten-pair cohort in the same invocation**. It is not a preflight-only command:

```sh
./run-t02-complete.sh
```

The launcher performs host preflight, provisions the PostgreSQL pair, freezes a fresh preregistration (including `bootstrap_seed`) before any measured request, then runs and publishes the measured cohort. It retains failed/interrupted evidence and does not infer a runtime winner. Run it only on a clean dedicated host with no existing protected state for the new image digest. If a compatible state directory already exists, or the command exits nonzero/interrupted, stop and preserve it for review; do not rerun the same cohort or reuse its preregistration. Running this command is the explicit start of a new cohort; do not execute it until the updated immutable image release is available and the repository owner has separately authorized that cohort.

## Full host-path CI rehearsal

The workflow \`.github/workflows/t02-end-to-end-ci-rehearsal.yml\` runs the same
\`run-t02-complete.sh\` entry point used for dedicated-host acceptance on a
standard `ubuntu-24.04` Linux amd64 GitHub-hosted runner. It executes the real
immutable image pull and verification, Docker/PostgreSQL provisioning, host
probe, preregistration freeze, ten matched pairs, measured evidence publisher,
authenticated Release asset uploads, download/read-back SHA-256 verification,
and ownership-checked cleanup.

CI uploads are isolated from production evidence by per-run Release tag
prefixes:

- \`t02-ci-<run-id>-<attempt>-preflight-*\`
- \`t02-ci-<run-id>-<attempt>-measured-*\`

The measured runner sets \`T02_CI_REHEARSAL=1\`. Its per-run manifests and
cohort manifest use \`measurement_class=ci_rehearsal_non_capacity\` and
\`controlled_host=false\`; capacity and selection authorization remain false.
The CI workflow also publishes a redacted Actions artifact containing the
rehearsal receipt. The two production evidence publishers independently
download every uploaded evidence/receipt asset and compare exact byte length
and SHA-256 before returning success.

A successful CI rehearsal proves that the host procedure and evidence transport
work end-to-end on that CI runner. It is not a controlled-host result, does not
satisfy D-0015 capacity gates, does not authorize a dedicated-host cohort, and
must never change D-0016. The dedicated-host run remains separately gated by
owner authorization. The rehearsal requires the \`ubuntu-24.04-8core\` runner
label because the production host preflight intentionally retains its minimum
CPU, RAM, cgroup-v2, and storage checks; it does not weaken those checks for CI.



## Open-loop drop diagnostics

The fixed-arrival generator summary reports the aggregate `counters.dropped` value and its mutually exclusive causes:

- `counters.dropped_late`: the planned arrival exceeded the preregistered maximum scheduler lateness.
- `counters.dropped_concurrency`: the arrival was on time enough to be considered, but all preregistered in-flight slots were occupied.

The runner requires both reason counters and verifies that their sum equals `counters.dropped`. The raw trace retains the per-request `outcome` field. These diagnostics do not change the fixed 100-RPS / 32-concurrency workload, the 10-ms late threshold, the 250-ms maximum lateness, or the zero-drop acceptance rule. A CI drop remains non-capacity evidence; inspect the reason breakdown and raw trace before diagnosing a candidate.
