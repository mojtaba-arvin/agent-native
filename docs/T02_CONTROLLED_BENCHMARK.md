# T02 controlled-host benchmark operator guide

## What the current source captures

The current T02 runner source already implements all three fields required for a **new** cohort:

- `startup_ms` is measured on the controlled host from candidate container launch to the first successful `GET /health` response and written into each run manifest.
- The preregistered D-0015 failure suite records passed, failed, unmeasured, and total assertion counts for each candidate repetition. Its suite digest is bound to the preregistration and run.
- `prepare-preregistration.py` generates and freezes a distinct unsigned 64-bit `bootstrap_seed` before any candidate run. It is included in the immutable schema-v2 preregistration and is never added after measurement.

These fields are **not** present in the historical December 20 cohort and must not be retrofitted into it. The published OCI image remains pinned to the historical source `c29572fc6e9588feed6fb6085d39a548a88e5938`; source readiness is not image readiness.

## Image publication boundary

The `T02 self-contained image acceptance` workflow exposes Gateway correlation inputs (`gateway_request_id`, source Issue number, actor ID, and actor login). After the workflow change is merged, dispatch it on `main` with `publish_image=true` through the configured Gateway. The workflow builds and validates the exact Linux/amd64 image, then publishes that same tested image to GHCR with an immutable digest, SBOM, provenance attestation, and a source-SHA release lock.

Image publication does not start a controlled-host cohort and does not authorize runtime selection.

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
