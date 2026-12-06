# E-002 paired candidate Gate 7 evidence review

Research issue: #483

## Accepted candidate source SHAs

Rust accepted source SHA: `d84302138b1ac4fce2d971d2ea8a673d2432605e`

Go accepted source SHA: `1a9a41af5e55ba960329ed9cd5635024bf1f23b7`

These are candidate-local accepted source SHAs, not a claim that the two historical Gate 7 runs were produced on one commit. The paired workflow's preflight verifies that each candidate tree and the shared workload/contract inputs are unchanged from its reviewed accepted SHA to the current integration SHA. The paired workload itself will then build and execute both candidates from one exact current integration SHA.

## Rust Gate 5/6/7 — source `d84302138b1ac4fce2d971d2ea8a673d2432605e`

- Gate 5 run #47681724412; artifact #16001546434; `run_manifest.json` SHA-256: `6bdd0c04ac7539779c22895ae38539093478a079dcf5f81150a62aa5fee7901d`.
- Gate 5 manifest: `status=pass`, 5,000 requests, 0 failures, 5,006 raw trace records. Measurement class is `functional_conformance_only`; `capacity_score=null`.
- Gate 6 run #47681724302; artifact #16000174550; `manifest.json` SHA-256: `0b3ef564460e9c15430be9c028813ed8b8ea2e3d0b71353f3700f9c8a36fcb24`.
- Gate 6: 8 lifecycle records on PostgreSQL 16.4; recovery advances attempt/generation from 1/1 to 2/2; one rebuild run, one delivered event, one worker result; idempotency replay returns the same job without a duplicate outbox event.
- Gate 7 run #47681724401; artifact #16001815501; `rust-attempt-1-acceptance.json` SHA-256: `b8a416e7befa46bd09e3e5c70132da770b34eacc80b15a8b0f34e2e44fc6efc0`.
- Gate 7 acceptance status is `pass`; gates 1–7 are recorded accepted for the Rust candidate. Gate 5 and Gate 6 manifest checksums were independently recomputed and match the Gate 7 acceptance record.

## Go Gate 5/6/7 — source `1a9a41af5e55ba960329ed9cd5635024bf1f23b7`

- Gate 5 run #47678970722; artifact #15999968786; manifest SHA-256: `26b14a6dba24b7de85af3d122505464e76893cb946f897231a254ceced2046c0`.
- Gate 6 run #47678970857; artifact #15999239395; manifest SHA-256: `3ba0b82bf51cc8d2dcdfeca01cd6d35442a3a372505047c78537764a29fcb313`.
- Gate 7 run #47678970754; artifact #16000440832; `gate7_manifest.json` SHA-256: `bde1c828952510c273c85cf03c94fe8a43c89f0710067b1789acdfa8790252c2`.
- Go Gate 7 manifest reports `status=pass`, `attempt=2`, and gates 1–7 accepted. Its Gate 5/6 manifests are accepted and their hashes are embedded in the Gate 7 manifest. The Gate 7 manifest checksum was independently recomputed and matches its `.sha256` file.

## Decision boundary

Both candidate-local Gate 7 acceptance packages are reviewed and checksum-verified. This is not yet paired semantic/trace equivalence. The paired workflow must run both candidates with its registered identical seed on one exact current integration SHA, and its output must be inspected before #483 can close.

The accepted Gate 5 evidence is functional conformance only. No controlled-host benchmark, capacity score, throughput/latency claim, production-SLO claim, or runtime choice is authorized. Keep `capacity_score=null`, `performance_claim=false`, and `runtime_selection=No Selection` until a separate decision explicitly authorizes otherwise.
