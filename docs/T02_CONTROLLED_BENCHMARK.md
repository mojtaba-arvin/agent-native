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


## Gateway-precreated global cohort claim

The one-time claim uses the same opaque run ID as the protected preflight runtime-state directory. The preflight publisher accepts that ID explicitly, and the public preflight receipt names it as `t02-preflight-receipt-<run-id>.json`; the host measured launcher derives `cohort_run_id` from the runtime-state directory basename. This makes the exact claim JSON reconstructible from the preflight Release without exposing protected host state or relying on live Actions logs. The receipt's `run_id` field, receipt asset basename, and `cohort_run_id` must match byte-for-byte.

For an image-triggered full-path rehearsal:

1. While the `t02-end-to-end-ci-rehearsal.yml` `workflow_run` is active, read `source_sha`, `image_ref`, `preregistration_sha256`, and the preflight receipt run ID from the Gateway-precreated preflight Release.
2. Create the annotated `t02-cohort-claim-<preregistration_sha256>` tag at the exact source SHA with Gateway `rest.tags.create`.
3. Create the claim Release with Gateway `rest.releases.create_evidence`, role `claim`, workflow path `.github/workflows/t02-end-to-end-ci-rehearsal.yml`, and the exact active workflow run ID/attempt. Its `t02-cohort-claim:v1` JSON must use the receipt run ID and keep `capacity_evidence_authorized=false`, `selection_authorized=false`, and `decision=not_selected`.
4. The host publisher uploads `t02-cohort-claim.json` and verifies exact-byte read-back before the measured phase continues.

The Gateway claim role intentionally requires an active `workflow_run`; a manually dispatched full-path workflow is not eligible. This is a one-time preregistration claim only. It does not authorize dedicated-host capacity evidence, runtime selection, or a production cohort.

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

## Owner execution — one pinned curl command

The operator-facing interface is exactly one command, run from any working directory on the dedicated Linux amd64 host. The installer performs no repository clone or checkout, manual archive download/extraction, host build, language-package installation, or second launcher command.

The command is published only after the exact same reviewed source SHA has both:
- a digest-pinned `t02-image-<source-sha>` Release with lock, checksum sidecar, SBOM, and provenance; and
- a checksum-verified `t02-host-launcher-<source-sha>` Release containing the complete reviewed host orchestration bundle.

The full-path GitHub Actions rehearsal must also have succeeded for that exact SHA by executing this same curl entry point and verifying the resulting evidence. Until those three conditions are satisfied, do not hand the command to the owner.

```bash
curl -fsSL https://raw.githubusercontent.com/mojtaba-arvin/agent-native/<reviewed-40-character-merge-sha>/experiments/e002/t02/install-t02-host.sh | T02_EXPECTED_SOURCE_SHA=<reviewed-40-character-merge-sha> bash
```

Replace the placeholder only with the exact reviewed merge SHA recorded by the successful image publication, launcher publication, and full-path rehearsal runs. Do not use a mutable `main` URL.

The installer requires the full source SHA passed by the one-curl command, then resolves the complete T02 image Release and host-launcher Release for that exact SHA. It never silently advances to a newer image or launcher.

The installer automatically:
1. verifies the pinned image and matching launcher Releases and their complete assets;
2. downloads the launcher archive and SHA-256 sidecar, verifies the checksum, and rejects unsafe paths, links, extra files, missing files, or a mismatched release;
3. extracts only into a private temporary directory and invokes the bundled `run-t02-complete.sh`;
4. validates the host, cgroup-v2/Docker envelope, immutable image lock, and protected state; provisions the two separately isolated/equivalent PostgreSQL instances; runs the embedded host probe and load-generator calibration; freezes schema-v2 preregistration including the distinct `bootstrap_seed`; then performs the registered ten matched Rust/Go pairs in the same invocation;
5. records monotonic host-side `startup_ms` and all nine failure assertions for each candidate repetition; publishes preflight/claim/measured evidence and verifies the uploaded bytes and SHA-256 by downloading them again; and performs ownership-checked cleanup.

The immutable image contains and executes the accepted Rust and Go candidates, Go open-loop generator, trusted fixtures, migrations, runner, assertion executor, and runtime dependencies. The standalone launcher performs only host-specific orchestration, isolation, credentials, preregistration, evidence transport, and cleanup. No source checkout, build, language package installation, or secondary candidate image pull is performed on the host.

The host must already provide Linux amd64, unified cgroup v2, Docker Engine using cgroup v2, and the small set of launcher utilities (`bash`, `curl`, `python3`, `sha256sum`, `tar`, `tee`, `ss`, and standard core utilities). The launcher fails closed if prerequisites or resource limits are not met; it does not install host packages or silently provision paid infrastructure. The complete run needs a GitHub token with repository Contents: write permission to publish preregistration and evidence. It uses `gh auth token` when available or prompts for the token without echoing it. If GHCR cannot be pulled anonymously, it prompts for a package-read credential. Never put credentials in command-line arguments or logs.

## Full-path GitHub Actions rehearsal — mandatory before owner handoff

The workflow `.github/workflows/t02-end-to-end-ci-rehearsal.yml` runs after the image workflow's explicit publish dispatch succeeds. The host-launcher workflow must already have published its Release from that same source SHA. The rehearsal verifies both Releases exist and match, then fetches the pinned `install-t02-host.sh` through the same raw-GitHub curl path the owner will use and pipes it to Bash. It does not bypass the installer by invoking `run-t02-complete.sh` directly.

The rehearsal executes the released launcher and exact immutable image through host preflight, Docker/PostgreSQL provisioning, probe, calibration, schema-v2 preregistration, all ten matched pairs/twenty candidate runs, evidence publishing, receipt and asset download/read-back SHA-256 verification, and cleanup. It verifies the distinct preregistered `bootstrap_seed` in the preregistration and `startup_ms` plus all nine assertion counts and suite digest in every one of the twenty run manifests. Every CI run must report nine passed, zero failed, and zero unmeasured assertions; missing, incomplete, or unmeasured evidence fails the rehearsal.

CI uses run-scoped release prefixes and explicit `measurement_class=ci_rehearsal_non_capacity`, `controlled_host=false`, `capacity_evidence_authorized=false`, and `selection_authorized=false`. CI evidence proves the installer and scripts work end-to-end; it is not controlled-host capacity evidence, does not satisfy D-0015 host gates, and must never change D-0016.

The owner-operated one-curl invocation is a new, separately preregistered attempt. It does not rerun or alter the historical attempt `20261219T190520Z-f1be6c850209`, and it does not select a runtime by itself. D-0016 remains **No Selection** until the new controlled-host evidence is audited under #484.

## Open-loop drop diagnostics

The fixed-arrival generator summary reports the aggregate `counters.dropped` value and its mutually exclusive causes:

- `counters.dropped_late`: the planned arrival exceeded the preregistered maximum scheduler lateness.
- `counters.dropped_concurrency`: the arrival was on time enough to be considered, but all preregistered in-flight slots were occupied.

The runner requires both reason counters and verifies that their sum equals `counters.dropped`. The raw trace retains the per-request `outcome` field. These diagnostics do not change the fixed 100-RPS / 32-concurrency workload, the 10-ms late threshold, the 250-ms maximum lateness, or the zero-drop acceptance rule. A CI drop remains non-capacity evidence; inspect the reason breakdown and raw trace before diagnosing a candidate.
